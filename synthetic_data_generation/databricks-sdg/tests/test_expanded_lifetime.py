"""Explicit admission and residency intervals under unrelated schema names."""
from copy import deepcopy
from datetime import date, datetime

import pytest

from telco_synthetic_data_framework.behavior_records import build_records, validate_records, validate_inherited_lifecycle
from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.generate import KeyedRandom, World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec


def fixture():
    spec = complete_spec(spec_from_ddl('''
      CREATE TABLE registry.design (id STRING PRIMARY KEY, valid_from TIMESTAMP, valid_to TIMESTAMP);
      CREATE TABLE plant.unit (id STRING PRIMARY KEY, valid_from TIMESTAMP, valid_to TIMESTAMP,
        effective_start DATE, effective_end DATE);
      CREATE TABLE projection.realization (id STRING PRIMARY KEY,
        design STRING NOT NULL REFERENCES registry.design(id),
        unit STRING REFERENCES plant.unit(id), valid_from TIMESTAMP, valid_to TIMESTAMP,
        lifecycle_status STRING);
    ''', name='explicit-interval-ownership'))
    for table in spec['tables']:
        for c in table['columns']:
            if c['name'] == 'valid_from': c['role'] = 'start_time'
            if c['name'] == 'valid_to': c['role'] = 'end_time'
            if c['name'] == 'lifecycle_status': c.update(role='status',allowed_values=['active','retired'])
    cfg = dict(kind='records',table='projection.realization',parent='registry.design',
        needs=['registry.design','plant.unit'],lifetime='inherit',expand_choice='unit',
        fields={'start':'valid_from','end':'valid_to'},preset={'lifecycle_status':'active'},
        reference_choices={'unit':{'table':'plant.unit'}},
        expanded_lifetime={'parent':'admission','choice':'residency'})
    data={'registry.design':[dict(id='design',__start=datetime(2020,1,1),__end=None)],
          'plant.unit':[dict(id='unit',__start=datetime(2021,1,1),__end=datetime(2025,1,1),
                            effective_start=date(2021,1,1),effective_end=date(2024,12,31))]}
    world=World(seed=5,start=date(2026,1,1),end=date(2026,3,31),customers=1,volumes={})
    return spec,cfg,data,world


def build(spec,cfg,data,world):
    assert not validate_records(spec,{},cfg,'cfg')
    return build_records(Behaviors(spec,{},None),cfg,data,world,KeyedRandom(5))


def test_finite_physical_choice_gets_its_real_interval_under_open_catalog():
    spec,cfg,data,world=fixture();before=deepcopy(data)
    rows=build(spec,cfg,data,world)
    assert len(rows)==1
    row=rows[0]
    assert (row['__start'],row['__end'])==(datetime(2021,1,1),datetime(2025,1,1))
    assert row['__preset']['valid_from']==row['__start'] and row['__preset']['valid_to']==row['__end']
    assert data==before
    cfg.pop('expanded_lifetime')
    with pytest.raises(ValueError,match='no coverage choices'):build(spec,cfg,data,world)


@pytest.mark.parametrize('mode,end',[('admission',datetime(2025,1,1)),('residency',datetime(2023,1,1))])
def test_explicit_parent_policy_controls_withdrawal_residency(mode,end):
    spec,cfg,data,world=fixture();data['registry.design'][0]['__end']=datetime(2023,1,1)
    cfg['expanded_lifetime']['parent']=mode
    assert build(spec,cfg,data,world)[0]['__end']==end


@pytest.mark.parametrize('which',['node_ends_at_admission','node_born_at_withdrawal','node_ends_before_birth','missing_effective_start'])
def test_empty_or_unknown_intervals_do_not_create_realizations(which):
    spec,cfg,data,world=fixture()
    if which=='node_ends_at_admission':data['plant.unit'][0]['__end']=datetime(2020,1,1)
    if which=='node_born_at_withdrawal':
        data['plant.unit'][0]['__start']=datetime(2023,1,1);data['registry.design'][0]['__end']=datetime(2023,1,1)
    if which=='node_ends_before_birth':data['plant.unit'][0]['__end']=datetime(2021,1,1)
    if which=='missing_effective_start':
        cfg['reference_choices']['unit']['effective_interval']={'start':'effective_start','end':'effective_end'}
        data['plant.unit'][0]['effective_start']=None
    with pytest.raises(ValueError,match='no coverage choices'):build(spec,cfg,data,world)


@pytest.mark.parametrize('string_dates',[False,True])
def test_effective_date_end_is_inclusive_and_internal_endpoint_is_next_midnight(string_dates):
    spec,cfg,data,world=fixture();cfg['reference_choices']['unit']['effective_interval']={'start':'effective_start','end':'effective_end'}
    if string_dates:data['plant.unit'][0].update(effective_start='2021-01-01',effective_end='2024-12-31')
    row=build(spec,cfg,data,world)[0]
    assert row['__end']==datetime(2025,1,1)
    assert row['__preset']['valid_to']==datetime(2025,1,1)
    for c in spec['tables'][-1]['columns']:
        if c['name'] in {'valid_from','valid_to'}:c['type']='date'
    row=build(spec,cfg,data,world)[0]
    assert row['__preset']['valid_to']==date(2024,12,31)
    assert row['__meta']['records_lifecycle']['__end']==datetime(2025,1,1)


def test_effective_timestamp_offsets_and_subsecond_boundaries_are_exact():
    spec,cfg,data,world=fixture();cfg['reference_choices']['unit']['effective_interval']={'start':'effective_start','end':'effective_end'}
    for c in spec['tables'][1]['columns']:
        if c['name'].startswith('effective_'):c['type']='timestamp'
    data['plant.unit'][0].update(effective_start='2021-01-01T02:00:00+02:00',effective_end='2024-12-31T02:00:00.123456+02:00')
    row=build(spec,cfg,data,world)[0]
    assert row['__start']==datetime(2021,1,1)
    assert row['__end']==datetime(2024,12,31,0,0,0,123456)


def test_multiple_choices_are_stable_under_input_order_and_do_not_borrow_endpoints():
    spec,cfg,data,world=fixture();data['plant.unit'].append({**data['plant.unit'][0],'id':'other','__end':None})
    first=build(spec,cfg,data,world);data['plant.unit'].reverse()
    assert first==build(spec,cfg,data,world)
    assert len({r['__i'] for r in first})==2
    assert {r['__preset']['unit']:r['__end'] for r in first}=={'unit':datetime(2025,1,1),'other':None}


@pytest.mark.parametrize('change',[
    lambda c:c.update(expanded_lifetime=None),lambda c:c.update(expanded_lifetime={}),
    lambda c:c.update(expanded_lifetime={'parent':[],'choice':'residency'}),
    lambda c:c.update(expanded_lifetime={'parent':'admission','choice':'admission'}),
    lambda c:c['expanded_lifetime'].update(extra=True),lambda c:c.update(lifetime='event'),
    lambda c:c.pop('expand_choice'),lambda c:c.update(augment=False),
    lambda c:c.update(additional_inputs=[]),lambda c:c.update(historical_references=[]),
    lambda c:c['fields'].pop('start'),lambda c:c['fields'].update(end='unit')])
def test_invalid_ownership_contracts_are_rejected(change):
    spec,cfg,_,_=fixture();change(cfg)
    assert validate_records(spec,{},cfg,'cfg')


def test_complete_renamed_generation_preserves_explicit_lifetimes_and_rejects_conflicting_effect():
    spec,cfg,_,world=fixture()
    for table in spec['tables'][:2]:
        table['columns']=[c for c in table['columns'] if not c['name'].startswith('effective_')]
        table['end_share']=1.0
    world.volumes={'registry.design':{'rows':2,'age_days':[2500,2500]},
                   'plant.unit':{'rows':8,'age_days':[2400,2400]}}
    binding={'behaviors':[cfg],'concepts':{}}
    data=generate(spec,world,binding)
    rows=data['projection.realization'];designs={r['id']:r for r in data['registry.design']};units={r['id']:r for r in data['plant.unit']}
    assert len(rows)==16
    assert any(r['valid_to']>designs[r['design']]['valid_to'] for r in rows)
    for row in rows:
        assert row['valid_from']==max(designs[row['design']]['valid_from'],units[row['unit']]['valid_from'])
        assert row['valid_to']==units[row['unit']]['valid_to']==row['__end']
    assert not validate_inherited_lifecycle(data)
    assert data==generate(spec,world,binding)
    binding['effects']=[{'type':'match','table':'projection.realization','column':'lifecycle_status',
        'by':'projection.realization.lifecycle_status','map':{'active':['retired']}}]
    with pytest.raises(ValueError,match='inherited records lifecycle changed'):generate(spec,world,binding)


def test_complete_generation_preserves_date_end_and_exact_half_open_metadata():
    spec,cfg,_,world=fixture()
    for table in spec['tables'][:2]:
        table['columns']=[c for c in table['columns'] if not c['name'].startswith('effective_')]
    for c in spec['tables'][-1]['columns']:
        if c['name'] in {'valid_from','valid_to'}:c['type']='date'
    spec['tables'][1]['end_share']=1.0
    world.volumes={'registry.design':{'rows':1,'age_days':[2500,2500]},'plant.unit':{'rows':3,'age_days':[2400,2400]}}
    data=generate(spec,world,{'behaviors':[cfg],'concepts':{}})
    for row in data['projection.realization']:
        assert row['valid_to']==(row['__end']-__import__('datetime').timedelta(microseconds=1)).date()
    assert not validate_inherited_lifecycle(data)


@pytest.mark.parametrize('boundary',['end_at_snapshot','born_at_snapshot'])
def test_snapshot_boundaries_keep_exact_nonempty_intervals(boundary):
    spec,cfg,data,world=fixture()
    if boundary=='end_at_snapshot':data['plant.unit'][0]['__end']=world.end_ts
    else:data['plant.unit'][0].update(__start=world.end_ts,__end=None)
    row=build(spec,cfg,data,world)[0]
    assert row['__end']==world.end_ts if boundary=='end_at_snapshot' else row['__start']==world.end_ts
