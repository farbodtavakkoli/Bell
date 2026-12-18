"""Bounded staged writes retain financial rows, dependency barriers and failure safety."""
from collections import defaultdict
from threading import Event, Lock
import json
import time

import pytest

from telco_synthetic_data_framework import staged_publication
from telco_synthetic_data_framework.spec import table_index
from test_serverless_staging import managed_engine, forbid_cache
from test_staged_credit_publication import staged_fixture


def fixture_with_reports():
    spec,binding,world,data=staged_fixture()
    for name in ['report.left','report.right','report.total']:
        spec['tables'].append({'name':name,'primary_key':['key'],'columns':[
            {'name':'key','type':'string','nullable':False},
            {'name':'amount','type':'double','nullable':False}]})
        data[name]=[]
    for side in ['left','right']:
        binding['derived']['report.'+side]="SELECT '"+side+"' AS key, SUM(debt) AS amount FROM {money.statement}"
    binding['derived']['report.total']="SELECT 'total' AS key, l.amount+r.amount AS amount FROM {report.left} l CROSS JOIN {report.right} r"
    return spec,binding,world,data


def public_snapshot(engine,spec):
    return {name:sorted(json.dumps(row,sort_keys=True,default=str) for row in engine.rows('SELECT * FROM '+engine.table_ref(name)))
            for name in table_index(spec)}


@pytest.mark.parametrize('environment',[
    'TELCO_SYNTHETIC_DATA_WRITE_PARALLELISM','TELCO_SYNTHETIC_DATA_DERIVE_PARALLELISM'])
@pytest.mark.parametrize('value',['0','-1','abc','1.5'])
def test_invalid_parallelism_fails_before_any_spark_operation(monkeypatch,environment,value):
    monkeypatch.setenv(environment,value)
    class NoSpark:
        def __getattr__(self,name):raise AssertionError('parallelism validation must precede Spark calls')
    spec,binding,world,data=staged_fixture()
    with pytest.raises(ValueError,match='parallelism must be a positive integer'):
        staged_publication.publish_staged(NoSpark(),spec,data,binding,lambda name:name,world)


def test_concurrent_managed_publication_matches_serial_rows_and_waits_for_dependency_layers(managed_engine,monkeypatch):
    from pyspark.sql.readwriter import DataFrameWriter
    engine,namespace=managed_engine;spark=engine.spark
    spec,binding,world,data=fixture_with_reports();forbid_cache(monkeypatch,spark)
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_WRITE_PARALLELISM','1')
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_DERIVE_PARALLELISM','1')
    serial=engine.publish_staged(spec,data,binding,world)
    expected=public_snapshot(engine,spec)
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_WRITE_PARALLELISM','3')
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_DERIVE_PARALLELISM','2')
    real_save=DataFrameWriter.saveAsTable;lock=Lock();state={'phase':None,'active':0}
    peaks=defaultdict(int);stages=[];events=[]
    def save(self,name,*args,**kwargs):
        if name.endswith('.`_telco_publication_state`'):
            record=self._df.first().asDict()
            with lock:
                assert state['active']==0,'a phase marker raced unfinished writers'
                state['phase']=record['phase']
                events.append(('marker',record['phase'],record['status']))
            return real_save(self,name,*args,**kwargs)
        with lock:
            state['active']+=1;phase=state['phase']
            peaks[phase]=max(peaks[phase],state['active'])
            if '.`_telco_stage_' in name:stages.append(name)
        try:return real_save(self,name,*args,**kwargs)
        finally:
            with lock:state['active']-=1
    monkeypatch.setattr(DataFrameWriter,'saveAsTable',save)
    callback_active=Lock();completed=set();projection_round=0
    def progress(event):
        nonlocal projection_round
        if 'event' in event:return
        assert callback_active.acquire(blocking=False),'progress callbacks overlap'
        try:
            name=event['table'];phase=state['phase']
            if event['phase']=='staged_table_ready' and phase in {'initial_derived','final_derived'}:
                if projection_round!=phase:completed.clear();projection_round=phase
                if name=='report.total':assert {'report.left','report.right'}<=completed
                completed.add(name)
            events.append(('table',phase,name))
        finally:callback_active.release()
    result=engine.publish_staged(spec,data,binding,world,progress=progress)
    assert result['counts']==serial['counts'] and list(result['counts'])==list(table_index(spec))
    assert public_snapshot(engine,spec)==expected
    assert result['stage_versions']==len(stages)==len(set(stages))
    for phase in ['staging','initial_derived','credit_posting','final_derived','publishing']:
        assert 1<peaks[phase]<=({'initial_derived':2,'final_derived':2}.get(phase,3)),(phase,dict(peaks))
    assert events[-1]==('marker','complete','complete')
    assert engine.rows('SELECT * FROM '+engine.table_ref('contract.credit'))[0]['amount']==20
    assert not any(t.name.startswith('_telco_stage_'+result['publication_id']) for t in spark.catalog.listTables(namespace))


@pytest.mark.parametrize('failure_phase',['staging','publishing'])
def test_worker_failure_joins_other_writes_before_failed_marker_cleanup_and_return(managed_engine,monkeypatch,failure_phase):
    from pyspark.sql.readwriter import DataFrameWriter
    engine,namespace=managed_engine;spark=engine.spark
    spec,binding,world,data=staged_fixture();forbid_cache(monkeypatch,spark)
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_WRITE_PARALLELISM','2')
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_DERIVE_PARALLELISM','2')
    real_save=DataFrameWriter.saveAsTable;real_sql=spark.sql
    started=Event();failed=Event();finished=Event();lock=Lock()
    state={'phase':None,'ordinal':0,'active':0,'failure_started':False}
    def save(self,name,*args,**kwargs):
        if name.endswith('.`_telco_publication_state`'):
            record=self._df.first().asDict()
            with lock:
                assert state['active']==0
                state['phase']=record['phase']
            if record['status']=='failed':assert finished.is_set()
            return real_save(self,name,*args,**kwargs)
        with lock:
            state['active']+=1
            selected=state['phase']==failure_phase
            if selected:state['ordinal']+=1
            ordinal=state['ordinal'] if selected else 0
        try:
            if ordinal==1:
                assert started.wait(30),'second worker did not start'
                state['failure_started']=True;failed.set()
                raise RuntimeError('simulated concurrent '+failure_phase+' failure')
            if ordinal==2:
                started.set();assert failed.wait(30)
                # Finish a real Delta write after the other worker has failed.
                result=real_save(self,name,*args,**kwargs)
                finished.set();return result
            return real_save(self,name,*args,**kwargs)
        finally:
            with lock:state['active']-=1
    def sql(query,*args,**kwargs):
        if query.startswith('DROP TABLE IF EXISTS ') and state['failure_started']:
            assert finished.is_set() and state['active']==0,'cleanup raced an in-flight stage'
        return real_sql(query,*args,**kwargs)
    monkeypatch.setattr(DataFrameWriter,'saveAsTable',save)
    monkeypatch.setattr(spark,'sql',sql)
    with pytest.raises(RuntimeError,match='simulated concurrent '+failure_phase+' failure'):
        engine.publish_staged(spec,data,binding,world)
    assert finished.is_set() and state['active']==0
    marker=engine.rows(f'SELECT * FROM `{namespace}`.`_telco_publication_state`')[0]
    assert marker['status']=='failed' and marker['phase']==failure_phase
    remaining={t.name for t in spark.catalog.listTables(namespace)}
    assert not any(name.startswith('_telco_stage_'+marker['publication_id']) for name in remaining)
    if failure_phase=='staging':assert not {name.replace('.','__') for name in table_index(spec)}&remaining
