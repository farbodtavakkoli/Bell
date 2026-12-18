from copy import deepcopy
from datetime import date

import pytest

from telco_synthetic_data_framework.behavior_records import validate_records
from telco_synthetic_data_framework.generate import World, generate


def inputs():
    spec={'tables':[{'name':'request','primary_key':['id'],'columns':[
        {'name':'id','type':'string','nullable':False}]},
        {'name':'member','primary_key':['id'],'columns':[
            {'name':'id','type':'string','nullable':False},
            {'name':'request_id','type':'string','nullable':False}],
         'foreign_keys':[{'columns':['request_id'],'references_table':'request','references_columns':['id']}]}]}
    cfg={'kind':'records','table':'member','parent':'request','parent_column':'request_id',
         'fields':{},'needs':['request'],'lifetime':'inherit','repeat_range':[3,8]}
    world=World(seed=7,start=date(2026,8,1),end=date(2026,8,31),customers=10,
                volumes={'request':{'rows':30},'member':{'per':'request','via':['request_id'],'mean':0}})
    return spec,cfg,world


def test_keyed_parent_counts_vary_within_declared_bounds():
    from collections import Counter
    spec,cfg,world=inputs()
    binding={'concepts':{},'behaviors':[cfg]}
    first=generate(spec,world,binding)
    assert first==generate(spec,world,binding)
    counts=Counter(r['request_id'] for r in first['member'])
    assert set(counts)=={r['id'] for r in first['request']}
    assert len(set(counts.values()))>1
    assert all(3<=v<=8 for v in counts.values())


@pytest.mark.parametrize('bounds',[[-1,2],[3,2],[1,1001],[1,2.5],[True,3],'3,8'])
def test_invalid_count_bounds_fail_before_generation(bounds):
    spec,cfg,_=inputs()
    cfg['repeat_range']=bounds
    assert validate_records(spec,{},cfg,'test')


@pytest.mark.parametrize('extra',[{'repeat':2},{'repeat_from':'id'},{'expand_choice':'request_id'}])
def test_count_producers_cannot_compete(extra):
    spec,cfg,_=inputs()
    cfg.update(extra)
    assert validate_records(spec,{},cfg,'test')


def test_parent_requires_an_actual_source_association():
    from telco_synthetic_data_framework.behavior_records import validate_parent_links
    spec,cfg,world=inputs()
    source=deepcopy(spec['tables'][1])
    source['name']='permission'
    spec['tables'].append(source)
    cfg['parent_has']={'table':'permission','column':'request_id'}
    cfg['needs'].append('permission')
    permission={**cfg,'table':'permission','needs':['request'],'share':.5}
    permission.pop('parent_has')
    permission.pop('repeat_range')
    world.volumes['permission']={'per':'request','via':['request_id'],'mean':0}
    data=generate(spec,world,{'concepts':{},'behaviors':[permission,cfg]})
    eligible={r['request_id'] for r in data['permission']}
    assert 0<len(eligible)<30
    assert {r['request_id'] for r in data['member']}==eligible
    copied=deepcopy(data)
    copied['member'][0]['request_id']='UNRELATED'
    with pytest.raises(ValueError,match='required source association'):
        validate_parent_links(copied)
    data['permission'].clear()
    with pytest.raises(ValueError,match='required source association'):
        validate_parent_links(data)


def test_parent_source_requires_its_exact_key_and_declared_dependency():
    spec,cfg,_=inputs()
    source=deepcopy(spec['tables'][1])
    source['name']='permission'
    spec['tables'].append(source)
    cfg['parent_has']={'table':'permission','column':'request_id'}
    assert validate_records(spec,{},cfg,'test')
    cfg['needs'].append('permission')
    assert not validate_records(spec,{},cfg,'test')
    cfg['parent_has']['column']='id'
    assert validate_records(spec,{},cfg,'test')
