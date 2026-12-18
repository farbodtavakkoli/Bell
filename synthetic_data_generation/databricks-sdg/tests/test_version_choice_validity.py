"""Enrollment eligibility retains installed holdings after catalogue sale retirement."""
from copy import deepcopy
from datetime import date,datetime
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.behaviors import Behaviors,validate
from telco_synthetic_data_framework.generate import KeyedRandom,World
from telco_synthetic_data_framework.packs import draft_binding


def fixture():
    key=lambda name:{'name':name,'type':'string','nullable':False,'role':'identifier'}
    ref=lambda name:{'name':name,'type':'string','nullable':False,'role':'foreign_key'}
    fk=lambda col,table:{'columns':[col],'references_table':table,'references_columns':['id']}
    spec={'tables':[
        {'name':'family','primary_key':['id'],'columns':[key('id'),{'name':'kind','type':'string'}]},
        {'name':'offer','primary_key':['id'],'columns':[key('id'),ref('family_id')], 'foreign_keys':[fk('family_id','family')]},
        {'name':'holding','primary_key':['id'],'columns':[key('id'),ref('offer_id')], 'foreign_keys':[fk('offer_id','offer')]},
        {'name':'history','primary_key':['id'],'columns':[key('id'),ref('holding_id'),ref('offer_id'),
            {'name':'start','type':'timestamp'},{'name':'end','type':'timestamp'}],
         'foreign_keys':[fk('holding_id','holding'),fk('offer_id','offer')]}]}
    cfg={'kind':'versions','table':'history','parent':'holding','parent_column':'holding_id','choices':'offer',
         'fields':{'value':'offer_id','start':'start','end':'end'},'needs':['holding','offer','family'],
         'current_column':'offer_id','metadata':'plans','choice_validity':'at_start','require_current':True,
         'choice_matches':{'family_id.kind':'offer_id.family_id.kind'}}
    data={'family':[{'id':'M','kind':'mobile'},{'id':'F','kind':'fixed'}],
          'offer':[{'id':'OLD','family_id':'M','__start':datetime(2023,1,1),'__end':datetime(2024,10,16)},
                   {'id':'NEW','family_id':'M','__start':datetime(2023,1,1),'__end':None},
                   {'id':'FIXED','family_id':'F','__start':datetime(2023,1,1),'__end':None}],
          'holding':[{'id':'H','offer_id':'OLD','__start':datetime(2024,1,21),'__end':datetime(2026,2,20,16,26),'__meta':{'plans':None}}]}
    world=World(seed=7,start=date(2026,1,1),end=date(2026,3,31),customers=1,volumes={})
    return spec,cfg,data,world


def build(spec,cfg,data,world):
    return Behaviors(spec,{'behaviors':[cfg]},None).build('history',data,world,KeyedRandom(7))


def test_retirement_after_enrollment_preserves_stock_family_dates_and_source_rows():
    spec,cfg,data,world=fixture();before=deepcopy(data)
    assert validate(spec,{'behaviors':[cfg]})==[]
    result=build(spec,cfg,data,world)
    assert len(result)==1 and result[0]['__preset']['offer_id']=='OLD'
    assert result[0]['__start']==data['holding'][0]['__start']
    assert result[0]['__end']==data['holding'][0]['__end']
    assert data==before and build(spec,cfg,data,world)==result


def test_default_whole_interval_choice_behavior_remains_unchanged():
    spec,cfg,data,world=fixture()
    for key in ['choice_validity','require_current','choice_matches']:cfg.pop(key)
    result=build(spec,cfg,data,world)
    assert result[0]['__preset']['offer_id']!='OLD'


@pytest.mark.parametrize('current',['MISSING',None])
def test_required_current_never_silently_substitutes_another_available_offer(current):
    spec,cfg,data,world=fixture();data['holding'][0]['offer_id']=current
    with pytest.raises(ValueError,match='final version|explicit version choice'):build(spec,cfg,data,world)


@pytest.mark.parametrize('at',[datetime(2022,12,31),datetime(2024,10,16),datetime(2025,1,1)])
def test_not_yet_sold_or_retired_before_enrollment_fails(at):
    spec,cfg,data,world=fixture();data['holding'][0]['__start']=at
    with pytest.raises(ValueError,match='unavailable or incompatible'):build(spec,cfg,data,world)


def test_plan_changes_keep_each_explicit_historical_offer_and_current_identity():
    spec,cfg,data,world=fixture();holding=data['holding'][0]
    holding.update(offer_id='NEW');holding['__meta']['plans']=[(holding['__start'],'OLD'),(datetime(2024,9,1),'NEW')]
    result=build(spec,cfg,data,world)
    assert [r['__preset']['offer_id'] for r in result]==['OLD','NEW']
    assert result[0]['__end']==result[1]['__start']==datetime(2024,9,1)


@pytest.mark.parametrize('bad',['FIXED','MISSING'])
def test_explicit_metadata_cannot_cross_product_families_or_name_absent_choices(bad):
    spec,cfg,data,world=fixture();holding=data['holding'][0];holding.update(offer_id='NEW')
    holding['__meta']['plans']=[(holding['__start'],bad),(datetime(2024,9,1),'NEW')]
    with pytest.raises(ValueError,match='unavailable or incompatible'):build(spec,cfg,data,world)


def test_explicit_final_metadata_disagreeing_with_stock_fails():
    spec,cfg,data,world=fixture();holding=data['holding'][0]
    holding['__meta']['plans']=[(holding['__start'],'NEW')]
    with pytest.raises(ValueError,match='final version does not match current stock'):build(spec,cfg,data,world)


def test_interval_mode_with_required_current_rejects_ineligible_full_interval():
    spec,cfg,data,world=fixture();cfg['choice_validity']='interval';cfg.pop('choice_matches')
    with pytest.raises(ValueError,match='unavailable or incompatible'):build(spec,cfg,data,world)


@pytest.mark.parametrize('change,message',[
    ({'choice_validity':'other'},'choice_validity'),
    ({'choice_validity':None},'choice_validity'),
    ({'choice_validity':[]},'choice_validity'),
    ({'require_current':'yes'},'boolean'),
    ({'current_column':''},'current_column'),
    ({'current_column':'id'},'choices key'),
    ({'exclusive_choices':True},'nonexclusive'),
    ({'source_intervals':{}},'nonexclusive'),
    ({'kind':'records'},'nonexclusive'),
])
def test_invalid_option_combinations_fail_validation_and_direct_build(change,message):
    spec,cfg,data,world=fixture();cfg.update(change)
    assert any(message in e for e in validate(spec,{'behaviors':[cfg]}))
    if cfg['kind']=='versions':
        with pytest.raises(ValueError):build(spec,cfg,data,world)


def test_sid_recipe_uses_sale_start_eligibility_family_continuity_and_current_identity():
    root=Path(__file__).resolve().parents[1]
    spec=json.loads((root/'examples/sid_telco_template/schema_spec.json').read_text())
    binding=draft_binding(spec)
    cfg=next(c for c in binding['behaviors'] if c['table']=='commercial.product_offering_history')
    assert cfg['choice_validity']=='at_start' and cfg['require_current'] is True
    assert cfg['choice_matches']=={'product_specification_id.product_family':'product_offering_id.product_specification_id.product_family'}
    assert validate(spec,binding)==[]
