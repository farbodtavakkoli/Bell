import pytest
from test_unique_record_choices import fixture
from telco_synthetic_data_framework.behavior_records import build_records,validate_records
from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.generate import KeyedRandom


def setup():
    s,cfg,d,w=fixture();s['tables'][-1]['primary_key']=['owner','id']
    cfg['reference_choices']['id'].pop('unique');cfg['reference_choices']['id']['without_replacement']=True
    return s,cfg,d,w


def test_distinct_reference_choices_do_not_require_a_schema_uniqueness_constraint():
    s,cfg,d,w=setup();assert not validate_records(s,{},cfg,'cfg')
    def build():return build_records(Behaviors(s,{},None),cfg,d,w,KeyedRandom(w.seed))
    rows=build();assert rows==build();assert len({r['__preset']['id'] for r in rows})==3


def test_required_distinct_reference_exhaustion_is_explicit():
    s,cfg,d,w=setup();d['p.role'].pop()
    with pytest.raises(ValueError,match='no unused eligible choice'):build_records(Behaviors(s,{},None),cfg,d,w,KeyedRandom(w.seed))


@pytest.mark.parametrize('value',[1,'true',None])
def test_distinct_reference_policy_requires_boolean(value):
    s,cfg,d,w=setup();cfg['reference_choices']['id']['without_replacement']=value
    assert any('boolean' in e for e in validate_records(s,{},cfg,'cfg'))


def test_suppressed_rows_do_not_consume_distinct_choices():
    s,cfg,d,w=setup();d['p.owner'][0]['value']=None;d['p.role'].pop()
    rows=build_records(Behaviors(s,{},None),cfg,d,w,KeyedRandom(w.seed));assert len(rows)==len({r['__preset']['id'] for r in rows})==2


def test_disabled_distinct_policy_preserves_ordinary_reference_sampling():
    from copy import deepcopy
    s,cfg,d,w=setup();cfg['reference_choices']['id']['without_replacement']=False
    plain=deepcopy(cfg);plain['reference_choices']['id'].pop('without_replacement')
    def build(settings):return build_records(Behaviors(s,{},None),settings,d,w,KeyedRandom(w.seed))
    assert build(cfg)==build(plain)


@pytest.mark.parametrize('option',['augment','expand_choice'])
def test_distinct_policy_rejects_producers_without_a_complete_reservation_plan(option):
    s,cfg,d,w=setup();cfg[option]=True
    assert any('without_replacement does not support' in e for e in validate_records(s,{},cfg,'cfg'))
