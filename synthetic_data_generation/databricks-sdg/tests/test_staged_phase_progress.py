"""Native publication observers preserve work, failures and resource ownership."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from io import StringIO
import json
import re
from threading import Event, Lock
from types import SimpleNamespace

import pytest

from telco_synthetic_data_framework import staged_publication as staged


TOKEN = '0123456789abcdef0123456789abcdef'
PHASES = ['staging', 'initial_derived', 'credit_posting', 'final_derived',
          'validation', 'publishing', 'stored_validation', 'cleanup']


class Session:
    """In-memory Spark surface that records existing queries, writes and counts."""
    def __init__(self):
        self.calls=[]; self.tables={'unrelated.stage': [{'id': 99}]}
        self.views={'unrelated_view': [{'id': 99}]}; self.lock=Lock()
        self.marker={}; self.active=0; self.write_hook=None; self.fail_validation=None
        self.catalog=SimpleNamespace(dropTempView=self.drop_view)
        self.read=self

    def record(self, *call):
        with self.lock:self.calls.append(call)

    def createDataFrame(self, rows):
        return Frame(self, deepcopy(rows))

    def table(self, name):
        self.record('table', name)
        return Frame(self, deepcopy(self.tables[name]))

    def sql(self, statement):
        self.record('sql', statement)
        if statement.startswith('DROP TABLE IF EXISTS '):
            self.tables.pop(statement[len('DROP TABLE IF EXISTS '):], None)
            return None
        source=re.fullmatch(r'SELECT id FROM `([^`]+)`', statement)
        assert source, statement
        return Frame(self, deepcopy(self.views[source[1]]))

    def drop_view(self, name):
        self.record('drop_view', name); self.views.pop(name, None)

    def format(self, kind):
        assert kind=='delta'; return self

    def load(self, path):
        self.record('load', path)
        return Frame(self, deepcopy(self.tables[path]))


class Frame:
    def __init__(self, spark, rows):
        self.spark,self.rows=spark,rows
        self.columns=list(rows[0]) if rows else ['id']

    @property
    def write(self):return Writer(self)

    def selectExpr(self, *expressions):
        self.spark.record('select', expressions)
        assert expressions==('CAST(`id` AS INT) AS `id`',)
        return self

    def count(self):
        self.spark.record('count', deepcopy(self.rows)); return len(self.rows)

    def collect(self):
        self.spark.record('collect', deepcopy(self.rows))
        return [SimpleNamespace(asDict=lambda recursive, row=row: deepcopy(row)) for row in self.rows]

    def createOrReplaceTempView(self, name):
        self.spark.record('view', name, deepcopy(self.rows))
        self.spark.views[name]=deepcopy(self.rows)

    def persist(self):self.spark.record('persist', deepcopy(self.rows)); return self
    def unpersist(self):self.spark.record('unpersist', deepcopy(self.rows)); return self


class Writer:
    def __init__(self, frame):self.frame=frame
    def format(self, kind):assert kind=='delta'; return self
    def mode(self, mode):self.mode_value=mode; return self
    def option(self, *values):assert values==('overwriteSchema', 'true'); return self

    def saveAsTable(self, name):
        spark=self.frame.spark; rows=deepcopy(self.frame.rows)
        if rows and 'publication_id' in rows[0]:
            marker=rows[0]; spark.marker=marker
            spark.record('marker', name, marker['status'], marker['phase'], marker['detail'])
            spark.tables[name]=rows
            return
        with spark.lock:spark.active+=1
        try:
            if spark.write_hook:spark.write_hook(name)
            spark.record('write', name, self.mode_value, rows)
            if self.mode_value=='append':spark.tables[name].extend(rows)
            else:spark.tables[name]=rows
        finally:
            with spark.lock:spark.active-=1

    save=saveAsTable


class Posting:
    enabled=True
    cfg={'source': {'table':'source.credit', 'adjustment':'adjustment',
                   'posted_at':'posted_at', 'posting_status':'posting_status'}}
    required=['source.input','source.credit']

    def __init__(self, *args):pass

    def process(self, inputs):
        assert inputs=={'source.input':[{'id':1}], 'source.credit':[{'id':1}]}
        return {'data':{'source.input':[{'id':2}]}, 'changed':{'source.input'},
                'posted_credits':1, 'ledger_entries':2}


def prepare(monkeypatch, module=staged):
    from telco_synthetic_data_framework import controls, benchmarks
    from telco_synthetic_data_framework.engines import SparkEngine
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_WRITE_PARALLELISM','1')
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_DERIVE_PARALLELISM','1')
    monkeypatch.setattr(module.uuid,'uuid4',lambda:SimpleNamespace(hex=TOKEN))
    monkeypatch.setattr(module,'CreditPosting',Posting)
    monkeypatch.setattr(module,'_frame',lambda spark,table,rows:Frame(spark,deepcopy(rows)))
    monkeypatch.setattr(controls,'compile_checks',lambda spec,ref,binding: [
        {'check_id':'required', 'severity':'hard', 'sql':'CHECK '+ref('source.input')}])
    monkeypatch.setattr(benchmarks,'compile_concept_checks',lambda *args:[])
    def scalars(engine, statements):
        spark=engine.spark; spark.record('scalars', tuple(statements))
        return [1 if spark.marker['phase']==spark.fail_validation else 0]
    monkeypatch.setattr(SparkEngine,'scalars',scalars)
    names=['source.input','source.credit','result.report']
    spec={'tables':[{'name':name,'columns':[{'name':'id','type':'int'}]} for name in names]}
    binding={'derived':{'source.credit':'SELECT id FROM {source.input}',
                        'result.report':'SELECT id FROM {source.input}'}}
    data={name:[{'id':1}] for name in names}
    return spec,data,binding


def publish(spark, inputs, progress=None, *, local=False, module=staged):
    spec,data,binding=inputs
    return module.publish_staged(spark,spec,data,binding,lambda name:'`catalog`.`test`.`'+name+'`',{},
                                 location=(lambda name:'path/'+name) if local else None,progress=progress)


def snapshot(spark):
    return {name:rows for name,rows in spark.tables.items()
            if not name.endswith('_telco_publication_state`') and not name.endswith('_telco_publication_state')}


@pytest.mark.parametrize('local',[False,True])
def test_progress_preserves_exact_queries_counts_writes_rows_and_cleanup(monkeypatch,local):
    inputs=prepare(monkeypatch); plain=Session(); observed=Session(); events=[]
    expected=publish(plain,inputs,local=local)
    def progress(event):
        if 'event' in event:
            assert observed.active==0
        events.append(event)
    actual=publish(observed,inputs,progress,local=local)
    assert actual==expected
    assert observed.calls==plain.calls
    assert snapshot(observed)==snapshot(plain)
    assert observed.views=={'unrelated_view':[{'id':99}]}
    phases=[event for event in events if 'event' in event]
    assert [(event['phase'],event['event']) for event in phases]==[
        (phase,event) for phase in PHASES for event in ('staged_phase_started','staged_phase_complete')]
    assert all(set(event)=={'event','phase','phase_seconds','elapsed_seconds'} for event in phases)
    assert all(0<=event['phase_seconds']<=event['elapsed_seconds'] for event in phases)
    assert [event['elapsed_seconds'] for event in phases]==sorted(event['elapsed_seconds'] for event in phases)
    assert len([event for event in events if event.get('table')])==10
    assert actual['recomputed_derived']==['result.report']
    assert actual['posted_credits']==1 and actual['credit_ledger_entries']==2
    if local:assert len([call for call in observed.calls if call[0]=='unpersist'])==7
    else:assert not any('_telco_stage_' in name for name in observed.tables)


@pytest.mark.parametrize('disabled',[None,False])
def test_disabled_staged_progress_never_reads_clock(monkeypatch,disabled):
    inputs=prepare(monkeypatch)
    def unexpected():raise AssertionError('observer clock read while disabled')
    monkeypatch.setattr(staged,'monotonic',unexpected)
    assert publish(Session(),inputs,disabled)['status']=='complete'


@pytest.mark.parametrize('phase',['validation','stored_validation'])
def test_validation_failure_preserves_exception_and_cleans_owned_resources(monkeypatch,phase):
    inputs=prepare(monkeypatch); spark=Session(); spark.fail_validation=phase; events=[]
    with pytest.raises(ValueError,match='staged world hard checks failed: required: 1'):
        publish(spark,inputs,events.append)
    failed=[event for event in events if event.get('event')=='staged_phase_failed']
    assert len(failed)==1 and failed[0]['phase']==phase and failed[0]['error_type']=='ValueError'
    assert not any(event.get('event')=='staged_phase_complete' and event['phase']==phase for event in events)
    assert [(event['phase'],event.get('event')) for event in events[-2:]]==[
        ('cleanup','staged_phase_started'),('cleanup','staged_phase_complete')]
    assert spark.marker['status']=='failed' and spark.marker['phase']==phase
    assert spark.views=={'unrelated_view':[{'id':99}]}
    assert not any('_telco_stage_' in name for name in spark.tables)
    public=[name for name in spark.tables if name.endswith('source.input`')]
    assert bool(public)==(phase=='stored_validation')


@pytest.mark.parametrize('local',[False,True])
def test_primary_table_observer_failure_survives_failed_phase_and_cleanup_observers(monkeypatch,local):
    inputs=prepare(monkeypatch); spark=Session(); primary=RuntimeError('table observer failed'); events=[]
    def progress(event):
        events.append(event)
        if event.get('table'):raise primary
        if event.get('event')=='staged_phase_failed' or event['phase']=='cleanup':
            raise AssertionError('secondary observer failed')
    with pytest.raises(RuntimeError) as caught:publish(spark,inputs,progress,local=local)
    assert caught.value is primary
    assert spark.views=={'unrelated_view':[{'id':99}]}
    assert not any('_telco_stage_' in name for name in spark.tables)
    assert events[-1]['event']=='staged_phase_complete' and events[-1]['phase']=='cleanup'
    if local:assert len([call for call in spark.calls if call[0]=='unpersist'])==1


@pytest.mark.parametrize('event_kind',['staged_phase_started','staged_phase_complete'])
def test_phase_observer_failure_remains_original_and_still_cleans(monkeypatch,event_kind):
    inputs=prepare(monkeypatch); spark=Session(); primary=RuntimeError('phase observer failed'); events=[]
    def progress(event):
        events.append(event)
        if event.get('event')==event_kind and event['phase']=='credit_posting':raise primary
        if event.get('event')=='staged_phase_failed':raise AssertionError('failure observer failed')
    with pytest.raises(RuntimeError) as caught:publish(spark,inputs,progress)
    assert caught.value is primary and spark.marker['status']=='failed'
    assert spark.views=={'unrelated_view':[{'id':99}]}
    assert not any('_telco_stage_' in name for name in spark.tables)
    assert events[-1]['phase']=='cleanup' and events[-1]['event']=='staged_phase_complete'


@pytest.mark.parametrize('event_kind',['staged_phase_started','staged_phase_complete'])
def test_cleanup_observer_error_propagates_only_after_resources_are_released(monkeypatch,event_kind):
    inputs=prepare(monkeypatch); spark=Session(); failure=RuntimeError('cleanup observer failed')
    def progress(event):
        if event.get('event')==event_kind and event['phase']=='cleanup':raise failure
    with pytest.raises(RuntimeError) as caught:publish(spark,inputs,progress,local=True)
    assert caught.value is failure
    assert spark.marker['status']=='complete'
    assert spark.views=={'unrelated_view':[{'id':99}]}
    assert len([call for call in spark.calls if call[0]=='unpersist'])==7


def test_failed_workers_join_before_phase_failure_and_cleanup_notifications(monkeypatch):
    inputs=prepare(monkeypatch); monkeypatch.setenv('TELCO_SYNTHETIC_DATA_WRITE_PARALLELISM','2')
    spark=Session(); blocked=Event(); release=Event(); failed=Event(); events=[]
    primary=RuntimeError('writer failed')
    def write_hook(name):
        if name.endswith('_v1`'):
            assert blocked.wait(5); failed.set(); raise primary
        if name.endswith('_v2`'):
            blocked.set(); assert release.wait(5)
    spark.write_hook=write_hook
    def progress(event):
        if 'event' in event:assert spark.active==0
        events.append(event)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(publish,spark,inputs,progress)
        try:
            assert failed.wait(5) and not future.done()
            assert not any(event.get('event')=='staged_phase_failed' for event in events)
            assert not any(event['phase']=='cleanup' for event in events)
        finally:release.set()
        with pytest.raises(RuntimeError) as caught:future.result(timeout=5)
    assert caught.value is primary and spark.active==0
    assert any(event.get('event')=='staged_phase_failed' and event['phase']=='staging' for event in events)
    assert spark.views=={'unrelated_view':[{'id':99}]}
    assert not any('_telco_stage_' in name for name in spark.tables)


@pytest.mark.parametrize('kind,action',[
    ('staged_phase_started','started'),('staged_phase_complete','completed'),('staged_phase_failed','failed')])
def test_cli_phase_metadata_renders_and_flushes(monkeypatch,kind,action):
    from telco_synthetic_data_framework import cli
    class Stream(StringIO):
        flushed=0
        def flush(self):self.flushed+=1; super().flush()
    stream=Stream(); monkeypatch.setattr(cli.sys,'stderr',stream)
    cli._publication_progress({'event':kind,'phase':'credit_posting','phase_seconds':1.25,
                               'elapsed_seconds':12.75,'error_type':'RuntimeError'})
    assert stream.getvalue()==f'{action} credit processing (phase 1.2s; total 12.8s)\n'
    assert stream.flushed==1


def test_cli_unknown_structured_publication_event_is_descriptive():
    from telco_synthetic_data_framework import cli
    with pytest.raises(ValueError,match='unknown publication progress event: bad_event'):
        cli._publication_progress({'event':'bad_event'})


def test_cli_staged_phase_progress_preserves_default_stdout(tmp_path,monkeypatch,capsys):
    from telco_synthetic_data_framework import cli
    from test_generation_progress import progress_case
    spec,world,binding=progress_case()
    rows=cli.generate(spec,world,binding)
    monkeypatch.setattr(cli,'generate',lambda *args,**kwargs:rows)
    binding.setdefault('parameters',{})['credit_posting']={'enabled_test':True}
    for name,value in [('schema_spec',spec),('world',world.to_dict()),('binding',binding)]:
        (tmp_path/(name+'.json')).write_text(json.dumps(value))
    calls=[]
    def publication(*args,**options):
        calls.append((args,options))
        if options:
            for kind in ['staged_phase_started','staged_phase_complete']:
                options['progress']({'event':kind,'phase':'stored_validation',
                                     'phase_seconds':1.25,'elapsed_seconds':12.75})
        return {'status':'complete','counts':{'a.b':7}}
    monkeypatch.setattr(cli,'_engine',lambda args:SimpleNamespace(publish_staged=publication))
    args=['generate',str(tmp_path/'schema_spec.json'),str(tmp_path/'world.json'),
          '--binding',str(tmp_path/'binding.json'),'--engine','oss']
    assert cli.main(args)==0
    plain=capsys.readouterr()
    assert calls[0][1]=={} and plain.err==''
    assert cli.main(args+['--progress'])==0
    observed=capsys.readouterr()
    assert observed.out==plain.out and calls[1][0]==calls[0][0]
    assert observed.err==('started stored hard validation (phase 1.2s; total 12.8s)\n'
                          'completed stored hard validation (phase 1.2s; total 12.8s)\n')
