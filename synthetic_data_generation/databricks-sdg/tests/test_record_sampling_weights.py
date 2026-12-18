from copy import deepcopy
from datetime import date,datetime

import pytest

from telco_synthetic_data_framework.behavior_records import build_records,validate_records
from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.generate import KeyedRandom,World
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


def fixture():
    spec=spec_from_ddl('''CREATE TABLE x.owner(id TEXT PRIMARY KEY);
CREATE TABLE x.job(id TEXT PRIMARY KEY,owner_id TEXT REFERENCES x.owner(id));
CREATE TABLE x.channel(id TEXT PRIMARY KEY,owner_id TEXT REFERENCES x.owner(id),name TEXT);
CREATE TABLE x.event(id TEXT PRIMARY KEY,job_id TEXT REFERENCES x.job(id),channel_id TEXT REFERENCES x.channel(id));''',name='sampling')
    cfg={'kind':'records','table':'x.event','parent':'x.job','parent_column':'job_id',
         'fields':{},'needs':['x.job','x.channel'],'reference_choices':{
             'channel_id':{'table':'x.channel','required':True,'match':{'owner_id':'owner_id'}}}}
    def row(identity,**kw):return {'id':identity,'__start':datetime(2026,1,1),'__end':None,**kw}
    data={'x.job':[row(str(i),owner_id=str(i%2)) for i in range(1000)],
          'x.owner':[row('0'),row('1')],
          'x.channel':[row(str(i)+label,owner_id=str(i),name=label) for i in range(2) for label in ['phone','store']]}
    world=World(seed=473,start=date(2026,1,1),end=date(2026,3,31),customers=1000,volumes={})
    return spec,cfg,data,world


def build(spec,cfg,data,world):
    return build_records(Behaviors(spec,{},None),cfg,data,world,KeyedRandom(world.seed))


def test_record_admission_is_keyed_per_parent_with_unchanged_omitted_defaults():
    spec,cfg,data,world=fixture()
    baseline=build(spec,cfg,data,world)
    cfg['share']=1
    assert build(spec,cfg,data,world)==baseline
    cfg['share']=.3
    sampled=build(spec,cfg,data,world)
    assert 250<len(sampled)<350
    assert sampled==build(spec,cfg,data,world)
    data['x.job'].reverse()
    assert {r['__i']:r for r in sampled}=={r['__i']:r for r in build(spec,cfg,data,world)}
    cfg['share']=0
    assert not build(spec,cfg,data,world)


def test_weighted_choices_retain_owner_filters_and_input_order_independence():
    spec,cfg,data,world=fixture()
    cfg['reference_choices']['channel_id']['weights']={'path':'name','values':{'phone':9,'store':1}}
    assert not validate_records(spec,{},cfg,'cfg')
    rows=build(spec,cfg,data,world)
    assert 850<sum(r['__preset']['channel_id'].endswith('phone') for r in rows)<950
    jobs={r['id']:r['owner_id'] for r in data['x.job']}
    channels={r['id']:r['owner_id'] for r in data['x.channel']}
    assert all(channels[r['__preset']['channel_id']]==jobs[r['__preset']['job_id']] for r in rows)
    data['x.channel'].reverse()
    assert rows==build(spec,cfg,data,world)


@pytest.mark.parametrize('value',[True,-.1,1.1,float('nan'),'all'])
def test_invalid_admission_probabilities_fail_validation(value):
    spec,cfg,_,_=fixture();cfg['share']=value
    assert any('share' in e for e in validate_records(spec,{},cfg,'cfg'))


@pytest.mark.parametrize('value',[{}, {'path':'missing','values':{'phone':1}},
    {'path':'name','values':{}},{'path':'name','values':{'phone':0}},
    {'path':'name','values':{'phone':-1}},{'path':'name','values':{'phone':float('nan')}}])
def test_invalid_reference_weights_fail_validation(value):
    spec,cfg,_,_=fixture();cfg['reference_choices']['channel_id']['weights']=value
    assert validate_records(spec,{},cfg,'cfg')


def test_missing_positive_supply_never_chooses_a_zero_weight_reference():
    spec,cfg,data,world=fixture()
    cfg['reference_choices']['channel_id']['weights']={'path':'name','values':{'unavailable':1}}
    with pytest.raises(ValueError,match='positive weighted supply'):build(spec,cfg,data,world)
