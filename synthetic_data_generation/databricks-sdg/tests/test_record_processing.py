from copy import deepcopy
from datetime import date, datetime, timedelta

import pytest

from telco_synthetic_data_framework.generate import KeyedRandom, World, generate
from telco_synthetic_data_framework.record_processing import apply, validate, validate_readback


def settings():
    table = {'name':'parcel', 'primary_key':['id'], 'columns':[
        {'name':'id','type':'string','nullable':False},
        {'name':'order_id','type':'string','nullable':False},
        {'name':'opened_at','type':'timestamp','role':'created_at'},
        {'name':'updated_at','type':'timestamp','role':'event_time'},
        {'name':'state','type':'string','role':'status','allowed_values':['inProgress','completed']}],
        'foreign_keys':[{'columns':['order_id'],'references_table':'order','references_columns':['id']}],
        'temporal_order':[['opened_at','updated_at']]}
    cfg = {'kind':'records','table':'parcel','parent':'order','parent_column':'order_id',
        'fields':{'start':'opened_at'},'needs':['order'],'lifetime':'event',
        'historical_references':['order'], 'processing':{
            'state':'state','updated':'updated_at','hours':[24,72],
            'pending':'inProgress','completed':'completed'}}
    return table,cfg


@pytest.mark.parametrize('before_snapshot', [True,False])
def test_censoring_never_records_future_completion(before_snapshot):
    table,cfg=settings()
    world=World(seed=4,start=date(2026,8,1),end=date(2026,8,31),customers=10,volumes={})
    at=world.end_ts-timedelta(days=10 if before_snapshot else .1)
    skeleton={'__start':at,'__end':None,'__preset':{},'__meta':{}}
    assert not validate(table,cfg,'test')
    apply(skeleton,cfg,world,KeyedRandom(4),('parcel','A'))
    assert (skeleton['__end'] is not None)==before_snapshot
    values=skeleton['__preset']
    assert values['state']==('completed' if before_snapshot else 'inProgress')
    assert at<=values['updated_at']<=world.end_ts
    row={**values,'__start':at,'__end':skeleton['__end'],'__meta':skeleton['__meta']}
    validate_readback({'parcel':[row]})
    row['updated_at']+=timedelta(microseconds=1)
    with pytest.raises(ValueError,match='observation'):
        validate_readback({'parcel':[row]})


def test_native_generation_keeps_processing_independent_of_parent_completion():
    table,cfg=settings()
    parent={'name':'order','primary_key':['id'],'columns':[
        {'name':'id','type':'string','nullable':False},
        {'name':'created_at','type':'timestamp','role':'created_at'},
        {'name':'completed_at','type':'timestamp','role':'end_time'},
        {'name':'state','type':'string','role':'status','allowed_values':['completed']}],
        'durations':{'by':'state','hours':{'completed':[.1,.2]}},'end_share':1}
    spec={'tables':[parent,table]}
    world=World(seed=2,start=date(2026,8,1),end=date(2026,8,5),customers=10,
        volumes={'order':{'rows':40,'in_window':True},'parcel':{'per':'order','via':['order_id'],'mean':0}})
    data=generate(spec,world,{'concepts':{},'behaviors':[cfg]})
    assert len(data['parcel'])==len(data['order'])==40
    assert {r['state'] for r in data['parcel']}=={'completed','inProgress'}
    orders={r['id']:r for r in data['order']}
    for row in data['parcel']:
        assert row['opened_at']==orders[row['order_id']]['created_at']
        if row['state']=='completed':
            assert row['updated_at']>row['opened_at']+timedelta(hours=23)
            if orders[row['order_id']]['completed_at'] is not None:
                assert row['updated_at']>orders[row['order_id']]['completed_at']
        else:
            assert row['updated_at']==row['opened_at']
    assert data==generate(spec,world,{'concepts':{},'behaviors':[cfg]})


@pytest.mark.parametrize('failure',['negative','infinite','state','observation','producer','parent','inherited','completion'])
def test_invalid_processing_policy_is_rejected(failure):
    table,cfg=settings()
    policy=cfg['processing']
    if failure=='negative':policy['hours']=[-1,10]
    elif failure=='infinite':policy['hours']=[1,float('inf')]
    elif failure=='state':policy['pending']='completed'
    elif failure=='observation':policy['updated']='opened_at'
    elif failure=='producer':cfg['preset']={'state':'completed'}
    elif failure=='parent':cfg['historical_references']=[]
    elif failure=='inherited':cfg['lifetime']='inherit'
    else:table['columns'].append({'name':'end','type':'timestamp','role':'end_time'})
    assert validate(table,cfg,'test')


def test_historical_reference_choice_keeps_evidence_without_admitting_future_rows():
    from telco_synthetic_data_framework.behavior_records import _reference_covers
    start=datetime(2026,8,1)
    old={'__start':start,'__end':start+timedelta(hours=1)}
    at=start+timedelta(days=1)
    assert not _reference_covers(None,{},'e',old,{},at,None,True)
    assert _reference_covers(None,{},'e',old,{},at,None,True,historical=True)
    assert not _reference_covers(None,{},'e',old,{},start-timedelta(seconds=1),None,True,historical=True)
    class Builder:
        def path_value(self,data,name,row,path):
            return row[path]
    explicit={**old,'effective_start':start,'effective_end':start+timedelta(hours=1)}
    choice={'effective_interval':{'start':'effective_start','end':'effective_end'}}
    assert not _reference_covers(Builder(),{},'e',explicit,choice,at,None,True,historical=True)
