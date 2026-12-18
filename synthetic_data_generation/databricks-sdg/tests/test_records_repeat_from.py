"""Parent-declared component counts drive mapped record multiplicity."""
from copy import deepcopy
from collections import Counter
import pytest
from test_mapped_records import fixture_records
from telco_synthetic_data_framework.behavior_records import build_records, validate_records
from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.generate import KeyedRandom


def fixture():
    spec,cfg,data,world=fixture_records()
    table=next(t for t in spec['tables'] if t['name']=='source.job')
    table['columns'].append({'name':'component_count','type':'int','nullable':False})
    data['source.job'][0]['component_count']=1
    data['source.job'][1]['component_count']=4
    cfg['repeat_from']='component_count'
    return spec,cfg,data,world


def build(spec,cfg,data,world):
    return build_records(Behaviors(spec,{},None),cfg,data,world,KeyedRandom(world.seed))


def test_actual_parent_counts_keep_each_owner_and_deterministic_identity():
    s,c,d,w=fixture()
    assert not validate_records(s,{},c,'cfg')
    rows=build(s,c,d,w)
    assert rows==build(s,c,d,w)
    assert Counter(r['__preset']['job'] for r in rows)=={'j1':1,'j2':4}
    assert len({r['__i'] for r in rows})==5
    assert all(r['__preset']['evidence']==('ea' if r['__preset']['job']=='j1' else 'eb') for r in rows)


def test_zero_count_generates_no_component():
    s,c,d,w=fixture();d['source.job'][0]['component_count']=0
    assert Counter(r['__preset']['job'] for r in build(s,c,d,w))=={'j2':4}


@pytest.mark.parametrize('value',[None,True,-1,1.5,1001,'2'])
def test_invalid_counts_fail_instead_of_being_rounded_or_capped(value):
    s,c,d,w=fixture();d['source.job'][0]['component_count']=value
    with pytest.raises(ValueError,match='repeat_from must resolve'):
        build(s,c,d,w)


@pytest.mark.parametrize('change',['path','type','repeat','expansion'])
def test_invalid_mapping_is_rejected(change):
    s,c,d,w=fixture()
    if change=='path':c['repeat_from']='unknown'
    elif change=='type':c['repeat_from']='owner.threshold'
    elif change=='repeat':c['repeat']=2
    else:c['expand_choice']='evidence'
    assert any('repeat_from' in error or 'unknown records path' in error for error in validate_records(s,{},c,'cfg'))


def test_declared_reference_path_resolves_the_count():
    s,c,d,w=fixture()
    owner=next(t for t in s['tables'] if t['name']=='source.owner')
    owner['columns'].append({'name':'count','type':'int','nullable':False})
    for row in d['source.owner']:row['count']=3
    c['repeat_from']='owner.count'
    assert not validate_records(s,{},c,'cfg')
    assert len(build(s,c,d,w))==6


def test_omitted_option_retains_default_multiplicity():
    s,c,d,w=fixture_records()
    assert len(build(s,c,d,w))==2
    assert build(s,c,d,w)==build(s,deepcopy(c),d,w)
