"""Publication metadata follows actual stored results without changing writer work."""
from collections import defaultdict
from io import StringIO
import json
import sqlite3
from threading import Barrier, Lock
from types import SimpleNamespace

import pytest

from test_derived_parallelism import Session, model
from test_generation_progress import progress_case
from telco_synthetic_data_framework.writers import write_spark, derive_spark
from telco_synthetic_data_framework.engines import SparkEngine


class BaseSession:
    """SQL-backed local sink exercising the base writer's real batch/concurrency control."""
    def __init__(self, concurrent=False, failure=None):
        self.db=sqlite3.connect(':memory:',check_same_thread=False)
        self.lock=Lock();self.barrier=Barrier(8)if concurrent else None
        self.calls=[];self.failure=failure

    def createDataFrame(self,rows,schema):
        return BaseFrame(self,rows)

    def snapshot(self):
        with self.lock:
            names=[r[0]for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            return {name:self.db.execute(f'SELECT * FROM {name} ORDER BY id').fetchall()for name in names}


class BaseFrame:
    def __init__(self,session,rows):
        self.session,self.rows=session,rows;self.write=self
    def selectExpr(self,*expressions):
        assert expressions==('`id`',)
        return self
    def format(self,value):
        assert value=='delta';return self
    def mode(self,value):
        self.mode_value=value;return self
    def option(self,*values):
        assert values==('overwriteSchema','true');return self
    def saveAsTable(self,name):
        if self.session.barrier and self.mode_value=='overwrite' and name!='base_empty':
            self.session.barrier.wait(timeout=5)
        if name==self.session.failure:
            raise RuntimeError('publication failed')
        with self.session.lock:
            if self.mode_value=='overwrite':
                self.session.db.execute(f'CREATE TABLE {name}(id INTEGER)')
            self.session.db.executemany(f'INSERT INTO {name} VALUES (?)',self.rows)
            self.session.calls.append((name,self.mode_value,list(self.rows)))
    save=saveAsTable


def base_model():
    names=['base.table_'+str(i)for i in range(8)]+['base.empty']
    spec={'tables':[{'name':name,'columns':[{'name':'id','type':'int'}]}for name in names]}
    data={name:[{'id':i,'__private':'hidden'}for i in range(5 if index==0 else 1)]
          for index,name in enumerate(names)}
    data['base.empty']=[]
    return spec,data


@pytest.mark.parametrize('external',[False,True])
@pytest.mark.parametrize('workers',[1,8])
def test_base_progress_follows_last_batch_and_keeps_stored_rows_and_write_calls(external,workers):
    spec,data=base_model();ref=lambda name:name.replace('.','_')
    plain,observed=BaseSession(concurrent=workers==8),BaseSession(concurrent=workers==8)
    options={'parallelism':workers,'batch_rows':2,'location':ref if external else None}
    write_spark(plain,spec,data,ref,**options)
    events=[]
    def progress(event):
        if event['phase']=='base_table_published':
            assert len(observed.snapshot()[ref(event['table'])])==event['row_count']==len(data[event['table']])
        events.append(event)
    assert write_spark(observed,spec,data,ref,progress=progress,**options)is None
    assert observed.snapshot()==plain.snapshot()
    def grouped(calls):
        result=defaultdict(list)
        for name,mode,rows in calls:result[name].append((mode,rows))
        return dict(result)
    assert grouped(observed.calls)==grouped(plain.calls)
    assert events[0]['phase']=='base_publication_started' and events[-1]['phase']=='base_publication_complete'
    tables=events[1:-1]
    assert [e['table_index']for e in tables]==list(range(1,10))
    assert {e['table']for e in tables}==set(data)
    assert events[-1]['row_count']==sum(len(rows)for rows in data.values())==12
    assert all(e['table_count']==9 for e in events)
    assert [e['elapsed_seconds']for e in events]==sorted(e['elapsed_seconds']for e in events)
    assert all('hidden'not in json.dumps(e)and'__private'not in json.dumps(e)for e in events)
    assert next(e for e in tables if e['table']=='base.empty')['row_count']==0


def test_derived_progress_counts_stored_results_and_keeps_layer4_queries_counts_and_order():
    spec,projections=model();ref=lambda name:name.replace('.','_')
    plain,observed=Session(concurrent=True),Session(concurrent=True)
    expected=derive_spark(plain,spec,projections,ref,{},parallelism=4)
    events=[]
    def progress(event):
        if event['phase']=='derived_table_published':
            assert len(observed.snapshot()[ref(event['table'])])==event['row_count']
        events.append(event)
    actual=derive_spark(observed,spec,projections,ref,{},parallelism=4,progress=progress)
    assert actual==expected and list(actual)==list(expected)
    assert observed.snapshot()==plain.snapshot()
    assert sorted(observed.queries)==sorted(plain.queries)
    assert sorted(observed.reads)==sorted(plain.reads)
    assert len(observed.reads)==4
    assert events[0]['phase']=='derived_publication_started'and events[-1]['phase']=='derived_publication_complete'
    tables=events[1:-1]
    assert {e['table']for e in tables[:2]}=={'result.a','result.b'}
    assert [e['table']for e in tables[2:]]==['result.joined','result.empty']
    assert [e['table_index']for e in tables]==[1,2,3,4]
    assert events[-1]['row_count']==3


def test_default_publication_does_not_read_clock(monkeypatch):
    import telco_synthetic_data_framework.writers as writers
    def unexpected():raise AssertionError('timing clock used without callback')
    monkeypatch.setattr(writers,'monotonic',unexpected)
    spec,data=base_model();write_spark(BaseSession(),spec,data,lambda name:name.replace('.','_'))
    spec,projections=model();derive_spark(Session(),spec,projections,lambda name:name.replace('.','_'),{})


@pytest.mark.parametrize('kind',['base','derived'])
def test_publication_failure_has_no_failed_table_or_stage_completion(kind):
    events=[]
    if kind=='base':
        spec,data=base_model()
        with pytest.raises(RuntimeError,match='publication failed'):
            write_spark(BaseSession(failure='base_table_0'),spec,data,lambda name:name.replace('.','_'),progress=events.append)
        assert not any(e['phase']=='base_table_published'for e in events)
    else:
        spec,projections=model();session=Session(concurrent=True,failure='SELECT 2 AS id')
        with pytest.raises(RuntimeError,match='publication failed'):
            derive_spark(session,spec,projections,lambda name:name.replace('.','_'),{},parallelism=4,progress=events.append)
        assert not any(e.get('table')in['result.b','result.joined','result.empty']for e in events)
    assert not any(e['phase']==kind+'_publication_complete'for e in events)


def test_engine_forwards_only_requested_observer_and_keeps_prepare_order(monkeypatch):
    import telco_synthetic_data_framework.writers as writers
    calls=[];observer=lambda event:None
    engine=SparkEngine(None,lambda name:name)
    monkeypatch.setattr(engine,'prepare',lambda spec:calls.append('prepare'))
    def write(*args,**kwargs):calls.append(('write',kwargs))
    def derive(*args,**kwargs):calls.append(('derive',kwargs));return {'summary':7}
    monkeypatch.setattr(writers,'write_spark',write);monkeypatch.setattr(writers,'derive_spark',derive)
    engine.write({},{});assert calls==['prepare',('write',{'location':None}),'prepare']
    calls.clear();engine.write({},{},progress=observer)
    assert calls==['prepare',('write',{'location':None,'progress':observer}),'prepare']
    calls.clear();assert engine.derive({}, {}, {},progress=observer)=={'summary':7}
    assert calls==[('derive',{'location':None,'progress':observer}),'prepare']


def test_cli_progress_reaches_both_publishers_without_changing_stdout(tmp_path,monkeypatch,capsys):
    from telco_synthetic_data_framework import cli
    spec,world,binding=progress_case();table=spec['tables'][-1]['name']
    binding['derived']={table:'SELECT 1 AS id'}
    for name,value in [('schema_spec',spec),('world',world.to_dict()),('binding',binding)]:
        (tmp_path/(name+'.json')).write_text(json.dumps(value))
    calls=[]
    def write(spec,data,**kwargs):
        calls.append(('write',data,kwargs))
        if kwargs:
            kwargs['progress']({'phase':'base_table_published','table':'example.table','table_index':1,
                                'table_count':1,'row_count':3,'elapsed_seconds':1.5})
    def derive(spec,derived,world,**kwargs):
        calls.append(('derive',derived,kwargs))
        if kwargs:
            kwargs['progress']({'phase':'derived_table_published','table':table,'table_index':1,
                                'table_count':1,'row_count':5,'elapsed_seconds':2.5})
        return {table:5}
    monkeypatch.setattr(cli,'_engine',lambda args:SimpleNamespace(warehouse='memory',write=write,derive=derive))
    args=['generate',str(tmp_path/'schema_spec.json'),str(tmp_path/'world.json'),'--binding',str(tmp_path/'binding.json'),'--engine','oss']
    assert cli.main(args)==0;plain=capsys.readouterr()
    assert plain.err==''and calls[0][2]==calls[1][2]=={}
    assert cli.main(args+['--progress'])==0;observed=capsys.readouterr()
    assert observed.out==plain.out and calls[0][1]==calls[2][1]and calls[1][1]==calls[3][1]
    assert calls[2][2]['progress']is calls[3][2]['progress']
    assert 'published base table 1/1: example.table (3 rows; elapsed 1.5s)'in observed.err
    assert 'published derived table 1/1:'in observed.err


@pytest.mark.parametrize('phase,expected',[
    ('base_publication_started','publishing 2 base tables (elapsed 3.2s)\n'),
    ('base_table_published','published base table 1/2: a.b (7 rows; elapsed 3.2s)\n'),
    ('derived_publication_complete','finished publishing 2 derived tables (7 rows; elapsed 3.2s)\n'),
])
def test_cli_publication_messages_flush(monkeypatch,phase,expected):
    from telco_synthetic_data_framework import cli
    class Stream(StringIO):
        flushed=0
        def flush(self):self.flushed+=1;super().flush()
    stream=Stream();monkeypatch.setattr(cli.sys,'stderr',stream)
    cli._publication_progress({'phase':phase,'table_index':1,'table_count':2,'table':'a.b','row_count':7,'elapsed_seconds':3.25})
    assert stream.getvalue()==expected and stream.flushed==1


def test_stored_count_failure_has_no_derived_table_completion(monkeypatch):
    from test_derived_parallelism import Stored
    spec,projections=model();events=[];session=Session()
    def failed_count(self):raise RuntimeError('stored count failed')
    monkeypatch.setattr(Stored,'count',failed_count)
    with pytest.raises(RuntimeError,match='stored count failed'):
        derive_spark(session,spec,projections,lambda name:name.replace('.','_'),{},progress=events.append)
    assert session.snapshot()=={'result_b':[(2,)]}
    assert [e['phase']for e in events]==['derived_publication_started']


def test_publication_observer_failure_propagates_after_committed_table():
    spec,data=base_model();events=[];session=BaseSession()
    def failed_observer(event):
        events.append(event)
        if event['phase']=='base_table_published':raise RuntimeError('observer failed')
    with pytest.raises(RuntimeError,match='observer failed'):
        write_spark(session,spec,data,lambda name:name.replace('.','_'),progress=failed_observer)
    assert session.snapshot()=={'base_table_0':[(i,)for i in range(5)]}
    assert [e['phase']for e in events]==['base_publication_started','base_table_published']


@pytest.mark.parametrize('phase,expected', [
    ('staged_table_ready', 'staged table a.b (7 rows)\n'),
    ('validated_table_published', 'published validated table a.b (7 rows)\n'),
])
def test_cli_staged_publication_accepts_metadata_without_elapsed(phase, expected, capsys):
    from telco_synthetic_data_framework import cli
    cli._publication_progress({'phase': phase, 'table': 'a.b', 'row_count': 7})
    assert capsys.readouterr().err == expected


@pytest.mark.parametrize('show_progress', [False, True])
def test_cli_credit_publication_progress_completes(tmp_path, monkeypatch, capsys, show_progress):
    from telco_synthetic_data_framework import cli
    spec, world, binding = progress_case()
    native_rows = cli.generate(spec, world, binding)
    monkeypatch.setattr(cli, 'generate', lambda *args, **kwargs: native_rows)
    binding.setdefault('parameters', {})['credit_posting'] = {'enabled_test': True}
    for name, value in [('schema_spec', spec), ('world', world.to_dict()), ('binding', binding)]:
        (tmp_path / (name + '.json')).write_text(json.dumps(value))
    observed = []
    def publish(specification, rows, configuration, snapshot, **options):
        observed.append((specification, rows, configuration, snapshot))
        for phase in ['staged_table_ready', 'validated_table_published']:
            if options:
                options['progress']({'phase': phase, 'table': 'a.b', 'row_count': 7})
        return {'status': 'complete', 'counts': {'a.b': 7}}
    monkeypatch.setattr(cli, '_engine', lambda args: SimpleNamespace(publish_staged=publish))
    args = ['generate', str(tmp_path/'schema_spec.json'), str(tmp_path/'world.json'),
            '--binding', str(tmp_path/'binding.json'), '--engine', 'oss']
    assert cli.main(args + (['--progress'] if show_progress else [])) == 0
    output = capsys.readouterr()
    assert len(observed) == 1 and 'validated publication:' in output.out
    assert ('published validated table a.b (7 rows)' in output.err) is show_progress
