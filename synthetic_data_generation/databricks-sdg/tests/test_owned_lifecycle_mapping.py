"""Owned intervals reject public lifecycle clocks outside their declared mapping."""
from datetime import datetime

import pytest

from telco_synthetic_data_framework.behavior_records import validate_records
from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.generate import generate
from test_record_lifetime_ownership import fixture as owner_fixture
from test_expanded_lifetime import fixture as expansion_fixture


def fixture(mode):
    if mode == 'ownership':
        spec,cfg,world=owner_fixture()
    else:
        spec,cfg,_,world=expansion_fixture()
        world.volumes={'registry.design':{'rows':1,'age_days':[2500,2500]},
                       'plant.unit':{'rows':3,'age_days':[2400,2400]}}
    return spec,cfg,world


@pytest.mark.parametrize('mode',['ownership','expansion'])
@pytest.mark.parametrize('name,role,value',[
    ('retired_at','end_time','2024-02-01T00:00:00'),
    ('introduced_at','start_time','2000-02-01T00:00:00'),
    ('registered_at','created_at','2000-02-01T00:00:00'),
])
def test_unmapped_lifecycle_presets_fail_before_any_generation(mode,name,role,value,monkeypatch):
    spec,cfg,world=fixture(mode)
    spec['tables'][-1]['columns'].append({'name':name,'type':'timestamp','nullable':True,'role':role})
    cfg['preset'][name]=value
    errors=validate_records(spec,{},cfg,'cfg')
    assert any(f'owned lifecycle column {name}' in error for error in errors)
    calls=[]
    monkeypatch.setattr(Behaviors,'build',lambda *args,**kwargs:calls.append(args))
    with pytest.raises(ValueError,match=f'owned lifecycle column {name}'):
        generate(spec,world,{'behaviors':[cfg],'concepts':{}})
    assert calls==[]


@pytest.mark.parametrize('mode',['ownership','expansion'])
@pytest.mark.parametrize('role',['created_at','start_time','end_time'])
def test_unmapped_nullable_lifecycle_columns_are_rejected_without_presets(mode,role):
    spec,cfg,_=fixture(mode)
    spec['tables'][-1]['columns'].append({'name':'another_clock','type':'timestamp','nullable':True,'role':role})
    assert any('owned lifecycle column another_clock' in error for error in validate_records(spec,{},cfg,'cfg'))


@pytest.mark.parametrize('mode',['ownership','expansion'])
def test_independent_observation_clock_remains_supported(mode):
    spec,cfg,world=fixture(mode)
    spec['tables'][-1]['columns'].append({'name':'observed_at','type':'timestamp','nullable':True,'role':'event_time'})
    cfg['preset']['observed_at']='2000-02-01T00:00:00'
    assert not validate_records(spec,{},cfg,'cfg')
    rows=generate(spec,world,{'behaviors':[cfg],'concepts':{}})[cfg['table']]
    assert rows and all(row['observed_at']==datetime(2000,2,1) for row in rows)


@pytest.mark.parametrize('mode',['ownership','expansion'])
def test_the_guard_is_opt_in(mode):
    spec,cfg,_=fixture(mode)
    cfg.pop('lifetime_ownership' if mode=='ownership' else 'expanded_lifetime')
    spec['tables'][-1]['columns'].append({'name':'another_clock','type':'timestamp','nullable':True,'role':'end_time'})
    cfg['preset']['another_clock']='2024-02-01T00:00:00'
    assert not validate_records(spec,{},cfg,'cfg')
