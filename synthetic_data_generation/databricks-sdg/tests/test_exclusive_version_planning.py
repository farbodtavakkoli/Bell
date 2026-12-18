"""Mapped exclusive interval planning without Spark or external project data."""
from copy import deepcopy
from datetime import date,datetime,timedelta
import hashlib
from itertools import permutations
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.behaviors import Behaviors,validate
from telco_synthetic_data_framework.generate import KeyedRandom,World
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


def fixture():
    spec=spec_from_ddl('CREATE TABLE fleet.holding (id STRING PRIMARY KEY, region STRING, current STRING); '
        'CREATE TABLE fleet.tool (id STRING PRIMARY KEY, region STRING); '
        'CREATE TABLE fleet.history (id STRING PRIMARY KEY, holding STRING REFERENCES fleet.holding(id), '
        'tool STRING REFERENCES fleet.tool(id), started TIMESTAMP, ended TIMESTAMP);',name='exclusive_interval_requests')
    cfg={'kind':'versions','table':'fleet.history','parent':'fleet.holding','choices':'fleet.tool',
        'fields':{'value':'tool','start':'started','end':'ended'},'include_history':True,'exclusive_choices':True}
    world=World(seed=5,start=date(2026,1,1),end=date(2026,1,10),customers=2,volumes={})
    return spec,cfg,world


def row(identifier,start,end=None,**values):
    return {'id':identifier,'__start':datetime(2026,1,start),'__end':None if end is None else datetime(2026,1,end),**values}


class OriginalChangeDraws:
    def __init__(self):self.keys=[]
    def uniform(self,*keys):
        if keys[-1]=='change':self.keys.append(keys);return 0 if keys[1]==0 else 1
        return 0
    def choice(self,values,*keys):return values[0]


def build(cfg,parents,choices,rng=None):
    spec,_,world=fixture()
    return Behaviors(spec,{'behaviors':[cfg]},None).build(cfg['table'],
        {cfg['parent']:parents,cfg['choices']:choices},world,rng or KeyedRandom(world.seed))


def semantics(rows):
    return sorted((r['__parent']['id'],r['__start'],str(r['__end']),r['__preset']['tool']) for r in rows)


def test_all_requests_are_planned_before_allocating_even_when_parents_already_sorted():
    _,cfg,_=fixture();cfg['change_share']=.5;cfg['require_coverage']=True
    rng=OriginalChangeDraws()
    result=build(cfg,[row('early',1,9),row('middle',3,7)],[row('A',1),row('B',1)],rng)
    assert [(r['__parent']['id'],r['__preset']['tool']) for r in result]==[('early','A'),('early','A'),('middle','B')]
    assert [(r['__start'],r['__end']) for r in result]==[(datetime(2026,1,1),datetime(2026,1,5)),
        (datetime(2026,1,5),datetime(2026,1,9)),(datetime(2026,1,3),datetime(2026,1,7))]
    assert [r['__i'] for r in result]==['behavior.0.0','behavior.0.1','behavior.1.0']
    assert rng.keys==[(cfg['table'],0,'change'),(cfg['table'],1,'change')]


def test_late_initial_request_cannot_take_the_only_asset_available_at_an_earlier_start():
    _,cfg,_=fixture();cfg['require_coverage']=True
    rows=build(cfg,[row('late',5,9),row('early',1,9)],[row('A',1),row('B',5)],OriginalChangeDraws())
    assert {r['__parent']['id']:r['__preset']['tool'] for r in rows}=={'early':'A','late':'B'}


def test_identical_fixed_requests_and_choice_permutations_have_same_assignment_semantics():
    _,cfg,_=fixture();cfg.update(change_share=0,require_coverage=True)
    parents=[row('late',5,9),row('early',1,9),row('tie',5,9)]
    choices=[row('A',1),row('B',5),row('C',5)]
    expected=None
    for parent_order in permutations(parents):
        for choice_order in permutations(choices):
            current=semantics(build(cfg,list(parent_order),list(choice_order)))
            if expected is None:expected=current
            assert current==expected


def test_later_explicit_metadata_reservation_is_not_stolen_by_automatic_requests():
    _,cfg,_=fixture();cfg.update(metadata='assigned',require_coverage=True)
    parents=[row('automatic',1,9),row('explicit',5,9,__meta={'assigned':[(datetime(2026,1,5),'A')]})]
    data=deepcopy(parents)
    result=build(cfg,parents,[row('A',1),row('B',1)],OriginalChangeDraws())
    assert {r['__parent']['id']:r['__preset']['tool'] for r in result}=={'automatic':'B','explicit':'A'}
    assert parents==data


def test_overlapping_metadata_assignments_fail_before_emitting_or_mutating_inputs():
    _,cfg,_=fixture();cfg['metadata']='assigned'
    parents=[row('first',1,7,__meta={'assigned':[(datetime(2026,1,1),'A')]}),
             row('second',5,9,__meta={'assigned':[(datetime(2026,1,5),'A')]})]
    frozen=deepcopy(parents)
    with pytest.raises(ValueError,match='overlapping explicit assignments'):
        build(cfg,parents,[row('A',1),row('B',1)])
    assert parents==frozen


def test_half_open_end_boundary_allows_exact_asset_reuse():
    _,cfg,_=fixture();cfg.update(require_coverage=True,metadata='assigned')
    parents=[row('before',1,5,__meta={'assigned':[(datetime(2026,1,1),'A')]}),
             row('after',5,9,__meta={'assigned':[(datetime(2026,1,5),'A')]})]
    result=build(cfg,parents,[row('A',1)])
    assert len(result)==2 and result[0]['__end']==result[1]['__start']==datetime(2026,1,5)


@pytest.mark.parametrize('required',[False,True])
def test_real_capacity_shortage_keeps_sparse_default_and_fails_explicit_required_mode(required):
    _,cfg,_=fixture();cfg['require_coverage']=required
    parents=[row('a',1,9),row('b',2,8)]
    frozen=deepcopy(parents)
    if required:
        with pytest.raises(ValueError,match="required coverage unavailable for parent 'b'.*no compatible free choice"):
            build(cfg,parents,[row('A',1)])
    else:assert len(build(cfg,parents,[row('A',1)]))==1
    assert parents==frozen


def test_no_choices_has_an_explicit_required_coverage_diagnostic():
    _,cfg,_=fixture();cfg['require_coverage']=True
    with pytest.raises(ValueError,match='no choices supplied in fleet.tool'):
        build(cfg,[row('holding',1,9)],[])
    cfg.pop('require_coverage')
    assert build(cfg,[row('holding',1,9)],[])==[]


@pytest.mark.parametrize('terminal',[5,10])
def test_finite_asset_cannot_silently_shorten_required_open_coverage(terminal):
    _,cfg,world=fixture();cfg['require_coverage']=True
    asset=row('A',1,terminal)
    if terminal==10:asset['__end']=world.end_ts
    with pytest.raises(ValueError,match='open through snapshot.*no compatible free choice'):
        build(cfg,[row('ongoing',1)],[asset])
    cfg.pop('require_coverage')
    result=build(cfg,[row('ongoing',1)],[asset])
    assert len(result)==1 and result[0]['__end'] is None


def test_required_open_coverage_stops_at_the_observation_snapshot_not_infinite_future():
    _,cfg,world=fixture();cfg['require_coverage']=True
    asset=row('A',1);asset['__end']=world.end_ts+timedelta(seconds=1)
    result=build(cfg,[row('ongoing',1)],[asset])
    assert len(result)==1 and result[0]['__end'] is None
    assert asset['__end']==world.end_ts+timedelta(seconds=1)


def test_finite_asset_may_end_exactly_at_a_closed_requested_interval_boundary():
    _,cfg,_=fixture();cfg['require_coverage']=True
    assert len(build(cfg,[row('finite',1,5)],[row('A',1,5)]))==1
    with pytest.raises(ValueError,match='required coverage unavailable'):
        build(cfg,[row('too_late',5,9)],[row('A',1,5)])


def test_snapshot_boundary_ongoing_parent_is_preserved_but_empty_ended_parent_is_omitted():
    _,cfg,world=fixture();cfg['require_coverage']=True
    parents=[{'id':'ongoing','__start':world.end_ts,'__end':None},
             {'id':'empty','__start':world.end_ts,'__end':world.end_ts},
             {'id':'future','__start':world.end_ts+timedelta(seconds=1),'__end':None}]
    result=build(cfg,parents,[row('A',1)])
    assert len(result)==1 and result[0]['__parent']['id']=='ongoing'
    assert result[0]['__start']==world.end_ts and result[0]['__end'] is None


def test_preferences_current_choice_and_rules_keep_their_mapped_meaning():
    _,cfg,_=fixture();cfg.update(require_coverage=True,current_column='current',
        choice_preferences=[{'choice':'region','parent':'region'}],choice_where={'region':['east']})
    parents=[row('a',1,9,current='B',region='east')]
    result=build(cfg,parents,[row('C',1,region='west'),row('A',1,region='east'),row('B',1,region='east')])
    assert result[0]['__preset']['tool']=='B'
    cfg['metadata']='assigned';parents.append(row('b',1,9,current=None,region='east',__meta={'assigned':[(datetime(2026,1,1),'B')]}))
    result=build(cfg,parents,[row('A',1,region='east'),row('B',1,region='east'),row('C',1,region='west')])
    assert {r['__parent']['id']:r['__preset']['tool'] for r in result}=={'a':'A','b':'B'}


def test_required_metadata_must_reference_a_compatible_live_interval():
    _,cfg,_=fixture();cfg.update(require_coverage=True,metadata='assigned')
    parents=[row('fixed',1,9,__meta={'assigned':[(datetime(2026,1,1),'missing')]})]
    with pytest.raises(ValueError,match='preassigned choice.*does not cover'):
        build(cfg,parents,[row('A',1)])
    cfg.pop('require_coverage')
    assert build(cfg,parents,[row('A',1)])[0]['__preset']['tool']=='missing'


@pytest.mark.parametrize('value',['yes',0,1,None,{}])
def test_required_coverage_must_be_boolean_in_validation_and_direct_builder(value):
    spec,cfg,_=fixture();cfg['require_coverage']=value
    assert any('require_coverage must be a boolean' in e for e in validate(spec,{'behaviors':[cfg]}))
    with pytest.raises(ValueError,match='require_coverage'):
        build(cfg,[row('a',1,9)],[row('A',1)])


@pytest.mark.parametrize('change',[{'exclusive_choices':False},{'source_intervals':{}},{'kind':'records'},{'kind':'resource_observations'}])
def test_required_coverage_rejects_unsupported_combinations(change):
    spec,cfg,_=fixture();cfg.update(require_coverage=True,**change)
    assert any('requires ordinary exclusive versions' in e for e in validate(spec,{'behaviors':[cfg]}))
    with pytest.raises(ValueError,match='require_coverage'):
        build(cfg,[row('a',1,9)],[row('A',1)])


def nonexclusive_cases():
    _,cfg,_=fixture();cfg.pop('exclusive_choices')
    parents=[row('first',1,9,region='east',current='B'),row('second',2,7,region='west',current='C')]
    choices=[row('B',1,region='east'),row('A',1,5,region='east'),row('C',1,region='west')]
    yield 'shared_changes',{**cfg,'change_share':1},parents,choices
    yield 'shared_preferences',{**cfg,'interval_hours':36,'choice_preferences':[{'choice':'region','parent':'region'}]},parents,choices
    explicit=deepcopy(parents)
    explicit[0]['__meta']={'assigned':[(datetime(2026,1,1),'B'),(datetime(2026,1,5),'A')]}
    yield 'shared_metadata',{**cfg,'metadata':'assigned','current_column':'current'},explicit,choices


def test_nonexclusive_full_skeletons_match_frozen_legacy_receipts_exactly():
    expected=json.loads((Path(__file__).parent/'fixtures/exclusive_versions/nonexclusive_legacy.json').read_text())
    for name,cfg,parents,choices in nonexclusive_cases():
        result=build(cfg,parents,choices)
        fingerprint=hashlib.sha256(json.dumps(result,sort_keys=True,default=str).encode()).hexdigest()
        assert {'rows':len(result),'sha256':fingerprint}==expected['cases'][name]
