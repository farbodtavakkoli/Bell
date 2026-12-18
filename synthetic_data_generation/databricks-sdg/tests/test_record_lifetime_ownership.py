"""Physical inheritance with explicit descriptive and resident references."""
from copy import deepcopy
from datetime import date, datetime

import pytest

from telco_synthetic_data_framework.behavior_records import validate_records, validate_inherited_lifecycle, build_records
from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.generate import World, KeyedRandom, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec


def fixture():
    spec=complete_spec(spec_from_ddl('''
      CREATE TABLE ref.zone (id STRING PRIMARY KEY, label STRING NOT NULL);
      CREATE TABLE ref.classification (id STRING PRIMARY KEY, kind STRING NOT NULL,
        valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
      CREATE TABLE ref.chassis (id STRING PRIMARY KEY, valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
      CREATE TABLE plant.asset (id STRING PRIMARY KEY, zone STRING NOT NULL REFERENCES ref.zone(id),
        classification STRING NOT NULL REFERENCES ref.classification(id),
        chassis STRING NOT NULL REFERENCES ref.chassis(id), kind STRING NOT NULL,
        commissioned DATE NOT NULL, lifecycle_status STRING NOT NULL);
    ''',name='physical-reference-ownership'))
    for table in spec['tables']:
        for c in table['columns']:
            if c['name'] in {'valid_from','commissioned'}:c['role']='start_time'
            if c['name']=='valid_to':c['role']='end_time'
            if c['name']=='kind':c.update(role='category',allowed_values=['access','sim'])
            if c['name']=='lifecycle_status':c.update(role='status',allowed_values=['active','retired'])
    spec['tables'][1]['end_share']=1.0
    cfg=dict(kind='records',table='plant.asset',parent='ref.zone',needs=['ref.zone','ref.classification','ref.chassis'],
        lifetime='inherit',fields={'start':'commissioned'},preset={'kind':'access','lifecycle_status':'active'},
        lifetime_ownership={'parent':'residency','references':{'classification':'admission','chassis':'residency'}},
        reference_choices={'classification':{'table':'ref.classification','match_record':{'kind':'kind'},'required':True},
                           'chassis':{'table':'ref.chassis','required':True}})
    world=World(seed=5,start=date(2026,1,1),end=date(2026,3,31),customers=1,
        volumes={'ref.zone':{'rows':3},'ref.classification':{'rows':12,'age_days':[2500,2500]},
                 'ref.chassis':{'rows':3,'age_days':[2400,2400]}})
    return spec,cfg,world


def test_complete_renamed_generation_has_no_end_borrowed_from_finite_description():
    spec,cfg,world=fixture();binding={'behaviors':[cfg],'concepts':{}}
    data=generate(spec,world,binding);rows=data['plant.asset'];sources={r['id']:r for r in data['ref.classification']}
    assert len(rows)==3
    assert all(r['__end'] is None and r['lifecycle_status']=='active' for r in rows)
    assert all(sources[r['classification']]['kind']=='access' and sources[r['classification']]['valid_to'] is not None for r in rows)
    assert all(r['commissioned']==r['__start'].date() for r in rows)
    chassis={r['id']:r for r in data['ref.chassis']}
    assert all(r['__start']==max(sources[r['classification']]['__start'],chassis[r['chassis']]['__start']) for r in rows)
    assert any(r['__start'].time()!=datetime.min.time() for r in rows)
    assert not validate_inherited_lifecycle(data)
    assert data==generate(spec,world,binding)


@pytest.mark.parametrize('corruption',['internal_end','internal_start','public_start','public_status','chosen_identity','owner_end','resident_end','admission_end'])
def test_final_public_internal_and_actual_reference_readback_rejects_corruption(corruption):
    spec,cfg,world=fixture();data=generate(spec,world,{'behaviors':[cfg],'concepts':{}});before=deepcopy(data)
    row=data['plant.asset'][0]
    if corruption=='internal_end':row['__end']=datetime(2026,1,10)
    if corruption=='internal_start':row['__start']=datetime(2026,1,10)
    if corruption=='public_start':row['commissioned']=date(2026,1,10)
    if corruption=='public_status':row['lifecycle_status']='retired'
    if corruption=='chosen_identity':row['classification']='missing'
    for key,column,target in [('owner_end','zone','ref.zone'),('resident_end','chassis','ref.chassis'),('admission_end','classification','ref.classification')]:
        if corruption==key:next(r for r in data[target] if r['id']==row[column])['__end']=datetime(2020,1,1)
    mutated=deepcopy(data)
    assert validate_inherited_lifecycle(data)
    assert data==mutated
    assert data!=before


def test_parent_residency_and_later_admission_define_creation_and_real_resident_end():
    spec,cfg,world=fixture()
    data={'ref.zone':[{'id':'z','label':'zone','__start':datetime(2020,1,1),'__end':datetime(2025,1,1)}],
      'ref.classification':[{'id':'c','kind':'access','valid_from':datetime(2021,1,1),'valid_to':datetime(2023,1,1),'__start':datetime(2021,1,1),'__end':datetime(2023,1,1)}],
      'ref.chassis':[{'id':'h','valid_from':datetime(2022,1,1),'valid_to':datetime(2024,1,1),'__start':datetime(2022,1,1),'__end':datetime(2024,1,1)}]}
    rows=build_records(Behaviors(spec,{},None),cfg,data,world,KeyedRandom(5))
    assert len(rows)==1
    assert (rows[0]['__start'],rows[0]['__end'])==(datetime(2022,1,1),datetime(2024,1,1))
    data['ref.classification'][0]['__end']=datetime(2022,1,1)
    with pytest.raises(ValueError,match='do not overlap'):build_records(Behaviors(spec,{},None),cfg,data,world,KeyedRandom(5))


@pytest.mark.parametrize('seed', range(8))
def test_secondary_references_share_one_admission_instant(seed):
    spec, cfg, world = fixture()
    data = {
        'ref.zone': [{'id': 'z', 'label': 'zone', '__start': datetime(2020, 1, 1), '__end': datetime(2025, 1, 1)}],
        'ref.classification': [{'id': 'c', 'kind': 'access', 'valid_from': datetime(2021, 1, 1),
            'valid_to': datetime(2022, 1, 1), '__start': datetime(2021, 1, 1), '__end': datetime(2022, 1, 1)}],
        'ref.chassis': [
            {'id': 'late', 'valid_from': datetime(2023, 1, 1), 'valid_to': datetime(2024, 1, 1),
             '__start': datetime(2023, 1, 1), '__end': datetime(2024, 1, 1)},
            {'id': 'valid', 'valid_from': datetime(2021, 6, 1), 'valid_to': datetime(2024, 1, 1),
             '__start': datetime(2021, 6, 1), '__end': datetime(2024, 1, 1)}]}
    rows = build_records(Behaviors(spec, {}, None), cfg, data, world, KeyedRandom(seed))
    assert len(rows) == 1
    assert rows[0]['__preset']['chassis'] == 'valid'
    assert rows[0]['__start'] == datetime(2021, 6, 1)
    assert rows[0]['__end'] == datetime(2024, 1, 1)


@pytest.mark.parametrize('change',[
    lambda c:c.update(lifetime_ownership=None),lambda c:c.update(lifetime_ownership={}),
    lambda c:c['lifetime_ownership'].update(parent='admission'),lambda c:c['lifetime_ownership']['references'].pop('chassis'),
    lambda c:c['lifetime_ownership']['references'].update(zone='residency'),
    lambda c:c['lifetime_ownership']['references'].update(chassis=[]),
    lambda c:c['reference_choices'].pop('classification'),lambda c:c.update(lifetime='event'),
    lambda c:c.update(augment=False),lambda c:c.update(expanded_lifetime={}),
    lambda c:c['reference_choices']['classification'].update(match_record=[]),
    lambda c:c['reference_choices']['classification'].update(match_record={'missing':'kind'}),
    lambda c:c['reference_choices']['classification'].update(match_record={'kind':'missing'})])
def test_incomplete_or_ambiguous_ownership_and_record_matches_are_rejected(change):
    spec,cfg,_=fixture();change(cfg)
    assert validate_records(spec,{},cfg,'cfg')


def test_optional_owned_null_stays_explicit_and_final_refill_is_rejected():
    spec,cfg,world=fixture()
    column=next(c for c in spec['tables'][-1]['columns'] if c['name']=='chassis');column['nullable']=True
    cfg['reference_choices'].pop('chassis');cfg['preset']['chassis']=None
    data=generate(spec,world,{'behaviors':[cfg],'concepts':{}})
    assert all(r['chassis'] is None for r in data['plant.asset'])
    assert not validate_inherited_lifecycle(data)
    data['plant.asset'][0]['chassis']=data['ref.chassis'][0]['id']
    assert any('absent owned reference changed' in error for error in validate_inherited_lifecycle(data))
