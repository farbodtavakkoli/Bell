"""Private-stage cleanup retains exact ownership, bounded concurrency and joins."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock
from types import SimpleNamespace

import pytest

from telco_synthetic_data_framework import staged_publication as staged

TOKEN = '0123456789abcdef0123456789abcdef'
SCHEMA = '`catalog`.`private_schema`'


def target(index):
    return SCHEMA + '.`_telco_stage_' + TOKEN + '_v' + str(index) + '`'


@pytest.mark.parametrize('workers', [1, 3])
def test_cleanup_attempts_only_listed_exact_schema_uuid_and_version(workers):
    valid = [target(0), target(1), target(25)]
    invalid = [SCHEMA + '.`_telco_publication_state`', SCHEMA + '.`customer_data`',
               target(1).replace(TOKEN, 'f' * 32), target(1).replace('private_schema', 'other'),
               target(1) + '; DROP TABLE customer_data', target(1) + '_suffix',
               target(1).replace('_v1`', '_vbad`')]
    class Spark:
        def __init__(self):self.sqls=[];self.lock=Lock()
        def sql(self, statement):
            with self.lock:self.sqls.append(statement)
    spark=Spark()
    staged._cleanup_owned_stages(spark,valid+invalid,SCHEMA,TOKEN,workers)
    assert sorted(spark.sqls)==sorted('DROP TABLE IF EXISTS '+value for value in valid)
    assert 'DROP TABLE IF EXISTS '+target(99) not in spark.sqls
    if workers==1:
        assert spark.sqls==['DROP TABLE IF EXISTS '+value for value in reversed(valid)]


@pytest.mark.parametrize('workers', [1, 3])
def test_one_drop_failure_does_not_prevent_remaining_cleanup(workers):
    class Spark:
        def __init__(self):self.calls=[];self.lock=Lock()
        def sql(self, statement):
            with self.lock:self.calls.append(statement)
            if statement.endswith(target(2)):raise RuntimeError('drop unavailable')
    spark=Spark();owned=[target(i) for i in range(8)]
    staged._cleanup_owned_stages(spark,owned,SCHEMA,TOKEN,workers)
    assert sorted(spark.calls)==sorted('DROP TABLE IF EXISTS '+value for value in owned)


def test_cleanup_uses_worker_bound_and_joins_every_drop_before_return():
    started=Event();release=Event();lock=Lock()
    state={'active':0,'peak':0,'finished':0}
    class Spark:
        def sql(self, statement):
            with lock:
                state['active']+=1
                state['peak']=max(state['peak'],state['active'])
                if state['active']==3:started.set()
            try:assert release.wait(5)
            finally:
                with lock:state['active']-=1;state['finished']+=1
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(staged._cleanup_owned_stages,Spark(),[target(i) for i in range(9)],SCHEMA,TOKEN,3)
        try:
            assert started.wait(5)
            assert not future.done()
            assert state['peak']==3 and state['finished']==0
        finally:release.set()
        future.result(timeout=5)
    assert state=={'active':0,'peak':3,'finished':9}


def test_executor_unavailable_falls_back_to_best_effort_serial_cleanup(monkeypatch):
    def unavailable(*args,**kwargs):raise RuntimeError('executor unavailable')
    monkeypatch.setattr(staged,'_parallel_map',unavailable)
    class Spark:
        def __init__(self):self.calls=[]
        def sql(self, statement):self.calls.append(statement)
    spark=Spark()
    staged._cleanup_owned_stages(spark,[target(1),target(2)],SCHEMA,TOKEN,3)
    assert spark.calls==['DROP TABLE IF EXISTS '+target(2),'DROP TABLE IF EXISTS '+target(1)]


def view(index):
    return '_telco_stage_'+TOKEN+'_'+str(index)


@pytest.mark.parametrize('workers',[1,3])
def test_view_cleanup_requires_exact_generated_uuid_index_and_suffix(workers):
    views={
        'a':view(0),'b':view(1).replace(TOKEN,'f'*32),'c':view(2),
        'd':view(300),'e':view(4)+'_stored','f':'public_report',
        'g':view(6)+'; DROP VIEW public_report'}
    calls=[];lock=Lock()
    def drop(name):
        with lock:calls.append(name)
    spark=SimpleNamespace(catalog=SimpleNamespace(dropTempView=drop))
    staged._cleanup_owned_views(spark,views,TOKEN,workers)
    expected=[view(0),view(0)+'_stored',view(2),view(2)+'_stored']
    assert sorted(calls)==sorted(expected)
    if workers==1:assert calls==expected


@pytest.mark.parametrize('workers',[1,3])
def test_view_failure_does_not_skip_stored_alias_or_other_views(workers):
    calls=[];lock=Lock()
    def drop(name):
        with lock:calls.append(name)
        if name in {view(0),view(1)+'_stored'}:raise RuntimeError('view unavailable')
    spark=SimpleNamespace(catalog=SimpleNamespace(dropTempView=drop))
    views={str(i):view(i) for i in range(3)}
    staged._cleanup_owned_views(spark,views,TOKEN,workers)
    assert sorted(calls)==sorted(alias for base in views.values() for alias in (base,base+'_stored'))


def test_view_cleanup_is_bounded_and_joins_all_alias_deletions():
    started=Event();release=Event();lock=Lock()
    state={'active':0,'peak':0,'finished':0}
    def drop(name):
        with lock:
            state['active']+=1;state['peak']=max(state['peak'],state['active'])
            if state['active']==3:started.set()
        try:assert release.wait(5)
        finally:
            with lock:state['active']-=1;state['finished']+=1
    spark=SimpleNamespace(catalog=SimpleNamespace(dropTempView=drop))
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(staged._cleanup_owned_views,spark,{str(i):view(i) for i in range(4)},TOKEN,3)
        try:
            assert started.wait(5)
            assert not future.done()
            assert state['peak']==3 and state['finished']==0
        finally:release.set()
        future.result(timeout=5)
    assert state=={'active':0,'peak':3,'finished':8}


def test_view_executor_failure_falls_back_to_serial_cleanup(monkeypatch):
    def unavailable(*args,**kwargs):raise RuntimeError('executor unavailable')
    monkeypatch.setattr(staged,'_parallel_map',unavailable)
    calls=[]
    spark=SimpleNamespace(catalog=SimpleNamespace(dropTempView=calls.append))
    staged._cleanup_owned_views(spark,{'a':view(0),'b':view(1)},TOKEN,3)
    assert calls==[view(0),view(0)+'_stored',view(1),view(1)+'_stored']
