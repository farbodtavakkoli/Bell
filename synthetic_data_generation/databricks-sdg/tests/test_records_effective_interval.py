"""Public business effectiveness is distinct from a record's generation time."""
from copy import deepcopy
from datetime import date, datetime

import pytest

from telco_synthetic_data_framework.behavior_records import build_records, validate_records
from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.generate import KeyedRandom
from test_mapped_records import fixture_records


def fixture():
    spec,cfg,data,world=fixture_records()
    evidence=next(t for t in spec['tables'] if t['name']=='source.evidence')
    evidence['columns'] += [
        {'name':'effective_start','type':'date','nullable':True},
        {'name':'effective_end','type':'date','nullable':True},
    ]
    cfg.update(lifetime='inherit',after_hours=[0,0])
    cfg['reference_choices']['evidence']['effective_interval']={'start':'effective_start','end':'effective_end'}
    for row in data['source.evidence']:
        row.update(effective_start=date(2025,12,1),effective_end=None)
    return spec,cfg,data,world


def build(spec,cfg,data,world):
    assert not validate_records(spec,{},cfg,'cfg')
    return build_records(Behaviors(spec,{},None),cfg,data,world,KeyedRandom(7))


def test_signed_record_does_not_establish_effective_coverage():
    spec,cfg,data,world=fixture()
    data['source.evidence'][0]['effective_start']=date(2026,1,2)
    rows=build(spec,cfg,data,world)
    assert [r['__preset']['evidence'] for r in rows]==['eb']
    data['source.evidence'][0]['effective_start']=None
    assert rows==build(spec,cfg,data,world)


def test_public_end_must_cover_whole_parent_even_if_metadata_is_open():
    spec,cfg,data,world=fixture()
    data['source.job'][0]['__end']=datetime(2026,1,3)
    data['source.evidence'][0]['effective_end']=date(2026,1,2)
    assert [r['__preset']['evidence'] for r in build(spec,cfg,data,world)]==['eb']


def test_date_end_includes_its_final_second_but_does_not_cover_open_service():
    spec,cfg,data,world=fixture()
    data['source.job'][0].update(__start=datetime(2026,1,2,23,59,59),__end=datetime(2026,1,2,23,59,59))
    data['source.evidence'][0]['effective_end']=date(2026,1,2)
    assert len(build(spec,cfg,data,world))==2
    data['source.job'][0]['__end']=None
    assert [r['__preset']['evidence'] for r in build(spec,cfg,data,world)]==['eb']


def test_timestamp_endpoint_and_offset_are_exact_and_choices_stay_deterministic():
    spec,cfg,data,world=fixture()
    evidence=next(t for t in spec['tables'] if t['name']=='source.evidence')
    for column in evidence['columns']:
        if column['name'].startswith('effective_'):column['type']='timestamp'
    data['source.evidence'][0].update(effective_start='2026-01-01T01:00:00+02:00',effective_end=datetime(2026,1,2,12))
    data['source.job'][0]['__end']=datetime(2026,1,2,12)
    first=build(spec,cfg,data,world)
    assert len(first)==2
    data['source.evidence'].reverse()
    assert first==build(spec,cfg,data,world)
    data['source.job'][0]['__start']=datetime(2026,1,2,12)
    assert [r['__preset']['evidence'] for r in build(spec,cfg,data,world)]==['eb']


def test_mapped_interval_follows_declared_foreign_key_paths():
    spec,cfg,data,world=fixture()
    owner=next(t for t in spec['tables'] if t['name']=='source.owner')
    owner['columns'] += [{'name':'effective_start','type':'timestamp','nullable':True},{'name':'effective_end','type':'timestamp','nullable':True}]
    for row in data['source.owner']:row.update(effective_start=datetime(2025,12,1),effective_end=None)
    cfg['reference_choices']['evidence']['effective_interval']={'start':'owner.effective_start','end':'owner.effective_end'}
    assert len(build(spec,cfg,data,world))==2
    data['source.owner'][0]['effective_start']=datetime(2026,1,2)
    assert [r['__preset']['evidence'] for r in build(spec,cfg,data,world)]==['eb']


def test_expanded_reference_choices_use_the_same_business_interval():
    spec,cfg,data,world=fixture()
    cfg['expand_choice']='evidence'
    data['source.evidence'].append({**data['source.evidence'][0],'id':'future','effective_start':date(2026,1,2)})
    assert [r['__preset']['evidence'] for r in build(spec,cfg,data,world)]==['ea','eb']
    data['source.job'][0]['__end']=datetime(2026,1,3)
    data['source.evidence'][0]['effective_end']=date(2026,1,2)
    with pytest.raises(ValueError,match='no coverage choices'):
        build(spec,cfg,data,world)


@pytest.mark.parametrize('interval,fragment',[
    (None,'requires start and end'),([], 'requires start and end'),
    ({'start':'effective_start'},'requires start and end'),
    ({'start':'effective_start','end':'effective_end','extra':'kind'},'requires start and end'),
    ({'start':'missing','end':'effective_end'},'unknown records path'),
    ({'start':'kind','end':'effective_end'},'date or timestamp'),
    ({'start':True,'end':'effective_end'},'nonempty string'),
])
def test_invalid_effective_interval_fails_validation(interval,fragment):
    spec,cfg,_,_=fixture()
    cfg['reference_choices']['evidence']['effective_interval']=deepcopy(interval)
    assert any(fragment in error for error in validate_records(spec,{},cfg,'cfg'))
