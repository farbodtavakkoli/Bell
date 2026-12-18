"""Validate a post-derived credit world privately before publishing its tables."""
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
from threading import Lock
from time import monotonic
import json
from decimal import Decimal
import re
import uuid

from .credit_posting import CreditPosting
from .generate import public_rows
from .spec import table_index
from .writers import BATCH_ROWS, PLACEHOLDER, derived_layers, render_derived_sql, validate_derived


def _frame(spark, table, rows):
    from pyspark.sql import types as T
    simple={'string':T.StringType(),'int':T.IntegerType(),'long':T.LongType(),'bigint':T.LongType(),
            'float':T.FloatType(),'double':T.DoubleType(),'boolean':T.BooleanType(),'date':T.DateType(),'timestamp':T.TimestampType()}
    columns=table['columns']
    def dtype(column):
        kind=column['type']
        if kind in simple:return simple[kind]
        match=re.fullmatch(r'decimal\((\d+),(\d+)\)',kind)
        if match:return T.DecimalType(int(match[1]),int(match[2]))
        raise ValueError('unsupported staged column type: '+kind)
    schema=T.StructType([T.StructField(c['name'],dtype(c),True) for c in columns])
    values=[]
    for row in public_rows(rows):
        record=[]
        for column in columns:
            value=row.get(column['name'])
            if column['type'].startswith('decimal') and value is not None:value=Decimal(str(value))
            if column['type'] in {'double','float'} and value is not None:value=float(value)
            if column['type']=='timestamp' and isinstance(value,datetime) and value.tzinfo is None:value=value.replace(tzinfo=timezone.utc)
            record.append(value)
        values.append(tuple(record))
    frame=None
    for start in range(0,max(1,len(values)),BATCH_ROWS):
        batch=spark.createDataFrame(values[start:start+BATCH_ROWS],schema)
        frame=batch if frame is None else frame.unionByName(batch)
    return frame.selectExpr(*[f"CAST(`{c['name']}` AS {c['type'].upper()}) AS `{c['name']}`" for c in columns])



def _workers(environment, label):
    try:
        value=int(os.environ.get(environment,'1'))
    except ValueError:
        raise ValueError(label+' parallelism must be a positive integer') from None
    if value<1:raise ValueError(label+' parallelism must be a positive integer')
    return value


def _parallel_map(operation, items, workers):
    # Exiting the executor waits for every submitted worker, including when an
    # earlier result raises. No phase marker or cleanup can race a live worker.
    if workers==1:return [operation(item) for item in items]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(operation,items))


def _cleanup_owned_stages(spark, owned_stages, target_schema, token, workers):
    # Writers have already joined. Delete only successful creates owned by this
    # run, and retain the exact UUID-qualified name check before every DROP.
    def drop(target):
        if not re.fullmatch(re.escape(target_schema)+r'\.`_telco_stage_'+token+r'_v[0-9]+`',target):
            return
        try:spark.sql('DROP TABLE IF EXISTS '+target)
        except Exception:pass
    targets=list(reversed(owned_stages))
    try:_parallel_map(drop,targets,workers)
    except Exception:
        # Pool setup/submission is also best effort. The executor barrier joins
        # any submitted work before a serial retry can touch the same targets.
        for target in targets:drop(target)


def _cleanup_owned_views(spark, views, token, workers):
    targets=[]
    for index, view in enumerate(views.values()):
        # Match the exact alias generated at this index. A suffix, another UUID
        # or another index cannot expand the cleanup namespace.
        if view!='_telco_stage_'+token+'_'+str(index):continue
        targets.extend((view,view+'_stored'))
    owned=frozenset(targets)
    def drop(view):
        if view not in owned:return
        try:spark.catalog.dropTempView(view)
        except Exception:pass
    try:_parallel_map(drop,targets,workers)
    except Exception:
        for view in targets:drop(view)



def _affected_derived(derived, changed, frozen):
    """Select the full downstream closure while retaining frozen valuation rows."""
    mapping = {name: sql for name, sql in derived.items() if name not in frozen}
    affected = set(changed)
    selected = {}
    for layer in derived_layers(mapping):
        for name in layer:
            if set(PLACEHOLDER.findall(mapping[name])) & affected:
                selected[name] = mapping[name]
                affected.add(name)
    return selected


def publish_staged(spark, spec, data, binding, table_ref, world, *, location=None, progress=None):
    """Publish only after source, posting and all hard checks pass in private staging.

    Delta tables commit separately. The publication marker remains incomplete or
    failed until every table is stored and its hard checks pass again.
    """
    write_workers=_workers('TELCO_SYNTHETIC_DATA_WRITE_PARALLELISM','write')
    derive_workers=_workers('TELCO_SYNTHETIC_DATA_DERIVE_PARALLELISM','derived')
    state_lock=Lock();progress_lock=Lock()
    processor=CreditPosting(spec,binding,world)
    if not processor.enabled:raise ValueError('staged publication requires credit_posting')
    derived=(binding or {}).get('derived',{})
    problems=validate_derived(spec,derived)
    if problems:raise ValueError('; '.join(problems))
    tables=table_index(spec);token=uuid.uuid4().hex
    views={name:'_telco_stage_'+token+'_'+str(index) for index,name in enumerate(tables)}
    stage_ref=lambda name:'`'+views[name]+'`'
    frames={};cached=[];owned_stages=[];stage_version=0;phase='staging'
    first=next(iter(tables));marker_name=first.rsplit('.',1)[0]+'._telco_publication_state'
    if marker_name in tables:raise ValueError('publication marker collides with a schema table')
    target_schema=table_ref(first).rsplit('.',1)[0]
    marker_target=target_schema+'.`_telco_publication_state`'
    marker_location=location(marker_name) if location else None
    started=datetime.now(timezone.utc).isoformat()
    progress_started=monotonic() if progress else None
    publication_failed=False

    def mark(state, detail=None):
        record={'publication_id':token,'status':state,'phase':phase,'started_at':started,
                'updated_at':datetime.now(timezone.utc).isoformat(),'detail':detail or ''}
        frame=spark.createDataFrame([record])
        writer=frame.write.format('delta').mode('overwrite').option('overwriteSchema','true')
        if marker_location:writer.save(marker_location)
        else:writer.saveAsTable(marker_target)

    def next_stage():
        nonlocal stage_version
        with state_lock:
            stage_version+=1
            version=stage_version
        return target_schema+'.`_telco_stage_'+token+'_v'+str(version)+'`'

    def notify(event):
        if progress:
            with progress_lock:progress(event)

    @contextmanager
    def observe_phase(name, *, cleanup=False):
        if not progress:
            yield
            return
        began=monotonic()
        callback_error=None
        def report(event, error=None, suppress=False):
            nonlocal callback_error
            now=monotonic()
            metadata={'event':event,'phase':name,'phase_seconds':now-began,
                      'elapsed_seconds':now-progress_started}
            if error is not None:metadata['error_type']=type(error).__name__
            try:notify(metadata)
            except BaseException as failure:
                if not suppress:raise
                if callback_error is None:callback_error=failure
        try:
            report('staged_phase_started',suppress=cleanup)
            yield
            report('staged_phase_complete',suppress=cleanup)
        except BaseException as error:
            report('staged_phase_failed',error,suppress=True)
            raise
        # Cleanup notifications cannot prevent resource release or replace the
        # publication exception. A standalone observer error propagates after cleanup.
        if cleanup and callback_error is not None and not publication_failed:
            raise callback_error

    def publish_view(name, frame):
        count=int(frame.count())
        frame.createOrReplaceTempView(views[name])
        with state_lock:frames[name]=frame
        notify({'phase':'staged_table_ready','table':name,'row_count':count})

    def register(name, frame):
        frame=frame.selectExpr(*[f"CAST(`{c['name']}` AS {c['type'].upper()}) AS `{c['name']}`" for c in tables[name]['columns']])
        if location:
            frame=frame.persist()
            with state_lock:cached.append(frame)
        else:
            # Serverless Connect does not support cache/persist. Materialize a
            # fresh internal Delta version before changing any dependency view.
            # No stage table is ever overwritten or reused by a later version.
            target=next_stage()
            frame.write.format('delta').mode('error').saveAsTable(target)
            with state_lock:owned_stages.append(target)
            frame=spark.table(target)
        publish_view(name,frame)

    def register_rows(name, rows):
        if location:
            register(name,_frame(spark,tables[name],rows))
            return
        # Keep each Connect request bounded by the same native-row batch size
        # used by the ordinary writer. A large table never becomes one deeply
        # nested union of Python-backed DataFrame plans.
        target=next_stage()
        for start in range(0,max(1,len(rows)),BATCH_ROWS):
            frame=_frame(spark,tables[name],rows[start:start+BATCH_ROWS])
            frame.write.format('delta').mode('error' if start==0 else 'append').saveAsTable(target)
            if start==0:
                with state_lock:owned_stages.append(target)
        publish_view(name,spark.table(target))

    def projections(mapping):
        def project(name):
            frame=spark.sql(render_derived_sql(mapping[name],stage_ref,world,set(tables)))
            missing=[c['name'] for c in tables[name]['columns'] if c['name'] not in frame.columns]
            source=processor.cfg['source']
            posting_outputs={source['adjustment'],source['posted_at'],source['posting_status']}
            if name==source['table'] and missing and set(missing)<=posting_outputs:
                # These nullable outputs belong to the later posting stage.
                # Existing valuation SQL can remain unchanged.
                kinds={c['name']:c['type'] for c in tables[name]['columns']}
                frame=frame.selectExpr('*',*[f'CAST(NULL AS {kinds[field]}) AS `{field}`' for field in missing])
                missing=[]
            if missing:raise ValueError('derived SQL for '+name+' does not return '+', '.join(missing))
            register(name,frame)
        for layer in derived_layers(mapping):
            _parallel_map(project,layer,derive_workers)

    def hard_checks(ref):
        from .controls import compile_checks
        from .benchmarks import compile_concept_checks
        from .engines import SparkEngine
        checks=[check for check in compile_checks(spec,ref,binding=binding)+compile_concept_checks(spec,binding,ref) if check['severity']=='hard']
        values=SparkEngine(spark,ref).scalars([check['sql'] for check in checks])
        failed=[check['check_id']+': '+str(value) for check,value in zip(checks,values) if value is None or int(value)!=0]
        if failed:raise ValueError('staged world hard checks failed: '+'; '.join(failed))

    mark('incomplete')
    try:
        with observe_phase('staging'):
            _parallel_map(lambda name:register_rows(name,data.get(name,[])),tables,write_workers)
        phase='initial_derived'
        with observe_phase(phase):
            mark('incomplete');projections(derived)
        phase='credit_posting'
        with observe_phase(phase):
            mark('incomplete')
            inputs={name:[row.asDict(recursive=True) for row in frames[name].collect()] for name in processor.required}
            result=processor.process(inputs)
            _parallel_map(lambda name:register_rows(name,result['data'][name]),sorted(result['changed']),write_workers)
        # Keep accrual valuation frozen. Rebuild downstream reports against the
        # exact posted credits, final debt and credit-aware collection episodes.
        phase='final_derived'
        with observe_phase(phase):
            mark('incomplete')
            final_derived = _affected_derived(derived, result['changed'], {processor.cfg['source']['table']})
            projections(final_derived)
        phase='validation'
        with observe_phase(phase):
            mark('incomplete');hard_checks(stage_ref)
        phase='publishing'
        def publish(name):
            writer=frames[name].write.format('delta').mode('overwrite').option('overwriteSchema','true')
            if location:writer.save(location(name))
            else:writer.saveAsTable(table_ref(name))
            count=int(frames[name].count())
            notify({'phase':'validated_table_published','table':name,'row_count':count})
            return name,count
        with observe_phase(phase):
            mark('incomplete')
            counts=dict(_parallel_map(publish,tables,write_workers))
        # The caller registers OSS paths before readback validation.
        with observe_phase('stored_validation'):
            if location:
                for name in tables:
                    spark.read.format('delta').load(location(name)).createOrReplaceTempView(views[name]+'_stored')
                stored_ref=lambda name:'`'+views[name]+'_stored`'
            else:stored_ref=table_ref
            phase='stored_validation';mark('incomplete');hard_checks(stored_ref)
        phase='complete';mark('complete')
        return {'counts':counts,'posted_credits':result['posted_credits'],'credit_ledger_entries':result['ledger_entries'],
                'publication_id':token,'publication_marker':marker_location or marker_target,'status':'complete',
                'staging_materialization':'local_cache' if location else 'internal_delta','stage_versions':stage_version,
                'recomputed_derived':list(final_derived)}
    except BaseException as error:
        publication_failed=True
        try:mark('failed',str(error)[:2000])
        except Exception:pass
        raise
    finally:
        with observe_phase('cleanup',cleanup=True):
            for frame in reversed(cached):
                try:frame.unpersist()
                except Exception:pass
            _cleanup_owned_views(spark,views,token,write_workers)
            _cleanup_owned_stages(spark,owned_stages,target_schema,token,write_workers)
