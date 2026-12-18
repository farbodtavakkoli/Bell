from datetime import date,datetime,timedelta
from copy import deepcopy

import pytest

from telco_synthetic_data_framework.generate import World,KeyedRandom,apply_offsets,generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


def table():
    return {'name':'x.event','columns':[
        {'name':'requested','type':'timestamp','offset':{'from':'started','hours':[1,2]}},
        {'name':'started','type':'timestamp','offset':{'from':'created','hours':[3,4]}},
        {'name':'created','type':'timestamp'}]}


def test_offsets_follow_dependencies_regardless_of_column_order_and_keep_microseconds():
    t=table();rng=KeyedRandom(31);base=datetime(2026,8,1,12,0,0,123456)
    original={'created':base,'started':base,'requested':base,'__end':None}
    a,b=deepcopy(original),deepcopy(original)
    apply_offsets(t,a,rng,('row',1),base+timedelta(days=10))
    t['columns'].reverse()
    apply_offsets(t,b,rng,('row',1),base+timedelta(days=10))
    assert a==b
    assert 3<=(a['started']-base).total_seconds()/3600<=4
    assert 1<=(a['requested']-a['started']).total_seconds()/3600<=2
    assert a['started'].microsecond!=0


def test_protected_or_null_sources_preserve_their_existing_values():
    t=table();rng=KeyedRandom(1);base=datetime(2026,8,1)
    row={'created':base,'started':base,'requested':base,'__end':None}
    apply_offsets(t,row,rng,('x',),base+timedelta(days=10),protected={'started'})
    assert row['started']==base and row['requested']>base
    row={'created':None,'started':None,'requested':None,'__end':None}
    apply_offsets(t,row,rng,('x',),base+timedelta(days=10))
    assert row=={'created':None,'started':None,'requested':None,'__end':None}


def test_offset_cycles_fail_before_generating_even_an_empty_table():
    spec=spec_from_ddl('CREATE TABLE x.event(id TEXT PRIMARY KEY,a TIMESTAMP,b TIMESTAMP);',name='cycle')
    cols={c['name']:c for c in spec['tables'][0]['columns']}
    cols['a']['offset']={'from':'b','hours':[0,1]}
    cols['b']['offset']={'from':'a','hours':[0,1]}
    world=World(seed=1,start=date(2026,8,1),end=date(2026,10,31),customers=0,volumes={'x.event':{'rows':0}})
    with pytest.raises(ValueError,match='x.event: cyclic temporal offsets'):
        generate(spec,world,{'concepts':{}})


def test_unconfigured_offsets_preserve_ordinary_values():
    t=table()
    for col in t['columns']:col.pop('offset',None)
    row={'created':datetime(2026,8,1),'started':None,'requested':None};before=deepcopy(row)
    apply_offsets(t,row,KeyedRandom(1),('row',),datetime(2026,11,1))
    assert row==before



@pytest.mark.parametrize('hours',[-1,0,1])
def test_self_relative_offsets_shift_once_without_creating_dependency_cycles(hours):
    base=datetime(2026,8,1,12,0,0,123456)
    table={'name':'x.event','columns':[{'name':'clock','type':'timestamp',
            'offset':{'from':'clock','hours':[hours,hours]}}]}
    row={'clock':base}
    apply_offsets(table,row,KeyedRandom(3),('clock',),base+timedelta(days=1))
    assert row['clock']==base+timedelta(hours=hours)
