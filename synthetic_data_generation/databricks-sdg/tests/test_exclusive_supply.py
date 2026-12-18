"""Demand-backed typed inventory preserves strict exclusive interval coverage."""
from copy import deepcopy
from datetime import date, datetime, timedelta

import pytest

from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.exclusive_supply import ExclusiveSupply
from telco_synthetic_data_framework.generate import KeyedRandom, World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec


def fixture():
    spec = complete_spec(spec_from_ddl('''
    CREATE TABLE inventory.model (key STRING PRIMARY KEY, kind STRING NOT NULL);
    CREATE TABLE service.design (key STRING PRIMARY KEY, family STRING NOT NULL);
    CREATE TABLE service.line (key STRING PRIMARY KEY,
        design STRING NOT NULL REFERENCES service.design(key), began TIMESTAMP NOT NULL, ended TIMESTAMP);
    CREATE TABLE inventory.unit (key STRING PRIMARY KEY,
        model STRING NOT NULL REFERENCES inventory.model(key), kind STRING NOT NULL,
        commissioned TIMESTAMP NOT NULL, state STRING NOT NULL);
    CREATE TABLE service.assignment (key STRING PRIMARY KEY,
        line STRING NOT NULL REFERENCES service.line(key), unit STRING NOT NULL REFERENCES inventory.unit(key),
        began TIMESTAMP NOT NULL, ended TIMESTAMP);
    ''', name='demand-backed-stock'))
    for table in spec['tables']:
        for col in table['columns']:
            if col['name'] in {'began', 'commissioned'}:col['role']='start_time'
            if col['name']=='ended':col['role']='end_time'
            if col['name']=='kind':col['allowed_values']=['gateway', 'router']
            if col['name']=='family':col['allowed_values']=['wireless', 'wired', 'mobile']
            if col['name']=='state':col.update(role='status',allowed_values=['installed'])
    cfg={'table':'inventory.unit', 'kind':'kind', 'start':'commissioned',
        'demand':{'table':'service.line','kind_path':'design.family','start':'began','end':'ended'},
        'catalog':{'table':'inventory.model','kind':'kind','reference':'model'},
        'rules':{'wireless':'gateway','wired':'router'},'preset':{'state':'installed'}}
    binding={'concepts':{},'parameters':{'exclusive_supply':cfg},'behaviors':[],'effects':[]}
    world=World(seed=11,start=date(2026,1,1),end=date(2026,2,28),customers=4,volumes={})
    def row(key,when=datetime(2020,1,1),end=None,**values):
        return {'key':key,'__start':when,'__end':end,**values}
    began=datetime(2024,9,28,14,46,47);ended=datetime(2025,6,14,19,23,23)
    data={'inventory.model':[row('G',kind='gateway'),row('R',kind='router')],
        'service.design':[row('W',family='wireless'),row('F',family='wired'),row('M',family='mobile')],
        'service.line':[row('L0',began,ended,design='W',began=began,ended=ended),
            row('L1',began+timedelta(days=1),design='W',began=began+timedelta(days=1),ended=None),
            row('L2',began,design='F',began=began,ended=None),
            row('L3',began,design='M',began=began,ended=None)],'inventory.unit':[]}
    anchor={'columns':['model'],'references_table':'inventory.model','references_columns':['key']}
    return spec,world,binding,data,anchor


def public_rows(skeletons):
    return [{**s['__preset'],'__start':s['__start'],'__end':s['__end']} for s in skeletons]


def test_typed_commissioning_uses_actual_historical_demand_and_keeps_spares_unchanged():
    spec,world,binding,data,anchor=fixture();before=deepcopy(data)
    spare={'__i':'ordinary-spare','__start':world.start_ts,'__end':None,'__parent':None}
    planner=ExclusiveSupply(spec,binding,world)
    result=planner.prepare('inventory.unit',[spare],data,anchor)
    assert result[0] is spare and len(result)==4
    assert data==before
    additions=public_rows(result[1:]);data['inventory.unit']=additions
    planner.validate_readback(data)
    assert sorted(r['kind'] for r in additions)==['gateway','gateway','router']
    assert all(r['commissioned']==r['__start']<world.start_ts and r['state']=='installed' for r in additions)
    assert all(s['__records_addition'] and s['__fixed_start'] for s in result[1:])


def test_demand_and_catalog_reordering_preserve_ids_and_public_fields():
    spec,world,binding,data,anchor=fixture();planner=ExclusiveSupply(spec,binding,world)
    result=public_rows(planner.prepare('inventory.unit',[],data,anchor))
    for rows in data.values():rows.reverse()
    other=ExclusiveSupply(spec,binding,world)
    assert result==public_rows(other.prepare('inventory.unit',[],data,anchor))


@pytest.mark.parametrize('damage',['missing','wrong_kind','too_late','too_early_end'])
def test_missing_or_incompatible_catalog_fails_before_emitting_stock(damage):
    spec,world,binding,data,anchor=fixture()
    if damage=='missing':data['inventory.model']=[]
    elif damage=='wrong_kind':data['inventory.model'][0]['kind']='router'
    elif damage=='too_late':data['inventory.model'][0]['__start']=world.start_ts
    else:data['inventory.model'][0]['__end']=datetime(2025,1,1)
    original=deepcopy(data)
    with pytest.raises(ValueError,match='no compatible catalog specification'):
        ExclusiveSupply(spec,binding,world).prepare('inventory.unit',[],data,anchor)
    assert data==original


@pytest.mark.parametrize('damage',['missing','kind','clock','catalog','status','demand_clock','demand_kind','demand_end'])
def test_final_public_stock_and_demand_changes_are_rejected(damage):
    spec,world,binding,data,anchor=fixture();planner=ExclusiveSupply(spec,binding,world)
    data['inventory.unit']=public_rows(planner.prepare('inventory.unit',[],data,anchor))
    planner.validate_readback(data)
    if damage=='missing':data['inventory.unit'].pop(0)
    elif damage=='kind':data['inventory.unit'][0]['kind']='router'
    elif damage=='clock':data['inventory.unit'][0]['commissioned']+=timedelta(seconds=1)
    elif damage=='catalog':data['inventory.unit'][0]['model']='R'
    elif damage=='status':data['inventory.unit'][0]['state']='faulty'
    elif damage=='demand_clock':data['service.line'][0]['began']+=timedelta(seconds=1)
    elif damage=='demand_kind':data['service.design'][0]['family']='mobile'
    else:data['service.line'][0]['ended']=None
    with pytest.raises(ValueError,match='final stock or public demand provenance changed'):planner.validate_readback(data)


def test_real_stock_supports_overlapping_typed_exclusive_history_without_relaxing_checks():
    spec,world,binding,data,anchor=fixture();planner=ExclusiveSupply(spec,binding,world)
    data['inventory.unit']=public_rows(planner.prepare('inventory.unit',[],data,anchor))
    cfg={'kind':'versions','table':'service.assignment','parent':'service.line','choices':'inventory.unit',
        'fields':{'value':'unit','start':'began','end':'ended'},'include_history':True,
        'exclusive_choices':True,'require_coverage':True,'change_share':0,
        'where':{'design.family':['wireless','wired']},'choice_rules':[
            {'where':{'design.family':['wireless']},'choice_where':{'kind':['gateway']}},
            {'where':{'design.family':['wired']},'choice_where':{'kind':['router']}}]}
    behavior=Behaviors(spec,{'behaviors':[cfg]},None)
    assigned=behavior.build(cfg['table'],data,world,KeyedRandom(world.seed))
    assert len(assigned)==3 and len({s['__preset']['unit'] for s in assigned})==3
    assert {s['__parent']['key']:s['__start'] for s in assigned}=={
        r['key']:r['began'] for r in data['service.line'] if r['design']!='M'}
    data['inventory.unit']=[r for r in data['inventory.unit'] if r['kind']!='gateway']
    with pytest.raises(ValueError,match='required coverage unavailable'):behavior.build(cfg['table'],data,world,KeyedRandom(world.seed))


def test_disabled_supply_is_an_exact_noop_and_order_is_checked():
    spec,world,binding,data,anchor=fixture();binding['parameters'].clear()
    planner=ExclusiveSupply(spec,binding,world);rows=[]
    assert not planner.enabled and planner.edges==[] and planner.prepare('inventory.unit',rows,data,anchor) is rows
    planner.validate_readback({});planner.check_order([])
    _,_,binding,_,_=fixture();planner=ExclusiveSupply(spec,binding,world)
    with pytest.raises(ValueError,match='dependency was dropped'):planner.check_order(['inventory.unit','inventory.model','service.line','service.design'])
    planner.check_order(['inventory.model','service.design','service.line','inventory.unit'])


@pytest.mark.parametrize('damage',['unknown','preset_owned','kind_path','catalog_fk','kind_value','timestamp','source_kind'])
def test_invalid_mapping_fails_at_construction(damage):
    spec,world,binding,_,_=fixture();cfg=binding['parameters']['exclusive_supply']
    if damage=='unknown':cfg['unknown']=True
    elif damage=='preset_owned':cfg['preset']['kind']='gateway'
    elif damage=='kind_path':cfg['demand']['kind_path']='unknown.family'
    elif damage=='catalog_fk':cfg['catalog']['reference']='kind'
    elif damage=='kind_value':cfg['rules']['wireless']='missing'
    elif damage=='source_kind':
        next(c for t in spec['tables'] if t['name']=='service.design' for c in t['columns'] if c['name']=='family')['type']='integer'
    else:cfg['start']='state'
    with pytest.raises(ValueError,match='exclusive_supply'):ExclusiveSupply(spec,binding,world)


def test_native_generation_commissions_demand_stock_and_preserves_ordinary_inventory():
    spec,world,binding,_,_=fixture()
    spec['tables']=[t for t in spec['tables'] if t['name']!='service.assignment']
    for table in spec['tables']:
        for col in table['columns']:
            if col['name']=='kind':col['allowed_values']=['gateway']
            if col['name']=='family':col['allowed_values']=['wireless']
    binding['parameters']['exclusive_supply']['rules']={'wireless':'gateway'}
    world.volumes={'inventory.model':{'rows':2},'service.design':{'rows':2},
        'service.line':{'rows':4},'inventory.unit':{'rows':2}}
    ordinary_binding=deepcopy(binding);ordinary_binding['parameters'].clear()
    baseline=generate(spec,world,ordinary_binding)
    data=generate(spec,world,binding)
    assert data==generate(spec,world,binding)
    assert [r for r in data['inventory.unit'] if not r['key'].startswith('ES-')]==baseline['inventory.unit']
    added=[r for r in data['inventory.unit'] if r['key'].startswith('ES-')]
    assert len(added)==len(data['service.line'])==4
    assert sorted(r['commissioned'] for r in added)==sorted(r['began'] for r in data['service.line'])
    assert all(r['kind']=='gateway' and r['state']=='installed' and r['commissioned']==r['__start'] for r in added)
    assert {r['model'] for r in added}<={r['key'] for r in data['inventory.model']}


def test_demand_supply_leaves_current_state_to_actual_assignment_snapshot():
    spec,world,binding,_,_=fixture()
    next(t for t in spec['tables'] if t['name']=='service.line')['end_share']=0
    binding['parameters']['exclusive_supply']['rules']={'wireless':'gateway'}
    binding['parameters']['exclusive_supply']['preset']={}
    for table in spec['tables']:
        for column in table['columns']:
            if column['name']=='kind':column['allowed_values']=['gateway']
            if column['name']=='family':column['allowed_values']=['wireless']
            if column['name']=='state':column['allowed_values']=['installed','in_warehouse']
    cfg={'kind':'versions','table':'service.assignment','parent':'service.line','choices':'inventory.unit',
        'fields':{'value':'unit','start':'began','end':'ended'},'include_history':True,
        'exclusive_choices':True,'require_coverage':True,'change_share':0}
    binding['behaviors']=[cfg]
    binding['snapshot_states']=[{'table':'inventory.unit','key':'key','state':'state',
        'history':'service.assignment','reference':'unit','start':'began','end':'ended',
        'assigned':'installed','unassigned':['in_warehouse'],'released':['in_warehouse']}]
    world.volumes={'inventory.model':{'rows':2},'service.design':{'rows':2},
        'service.line':{'rows':4},'inventory.unit':{'rows':2},'service.assignment':{'rows':0}}
    data=generate(spec,world,binding)
    used={r['unit'] for r in data['service.assignment'] if r['began']<=world.end_ts and
          (r['ended'] is None or r['ended']>world.end_ts)}
    assert used and len(used)<len(data['inventory.unit'])
    assert all(r['state']==('installed' if r['key'] in used else 'in_warehouse') for r in data['inventory.unit'])
    assert any(r['key'].startswith('ES-') and r['state']=='in_warehouse' for r in data['inventory.unit'])


def test_optional_demand_end_preserves_exact_public_and_internal_lifetimes():
    spec, world, binding, data, anchor = fixture()
    unit = next(t for t in spec['tables'] if t['name']=='inventory.unit')
    unit['columns'].append({'name':'retired','type':'timestamp','nullable':True,'role':'end_time'})
    binding['parameters']['exclusive_supply']['end'] = 'retired'
    planner = ExclusiveSupply(spec,binding,world)
    additions = public_rows(planner.prepare('inventory.unit',[],data,anchor))
    demands = {r['key']:r for r in data['service.line']}
    for row in additions:
        owner = demands[planner.expected[row['key']]['demand_id']]
        assert row['retired'] == row['__end'] == owner['ended']
    data['inventory.unit'] = additions
    planner.validate_readback(data)
    ended = next(r for r in additions if r['retired'] is not None)
    ended['retired'] += timedelta(microseconds=1)
    with pytest.raises(ValueError,match='provenance changed'):
        planner.validate_readback(data)
    binding['parameters']['exclusive_supply']['preset']['retired'] = None
    with pytest.raises(ValueError,match='preset cannot override'):
        ExclusiveSupply(spec,binding,world)


@pytest.mark.parametrize('kind,nullable,role', [('string',True,'end_time'),('timestamp',False,'end_time'),('timestamp',True,'other')])
def test_demand_end_requires_nullable_timestamp_lifecycle_column(kind,nullable,role):
    spec,world,binding,_,_ = fixture()
    next(t for t in spec['tables'] if t['name']=='inventory.unit')['columns'].append(
        {'name':'retired','type':kind,'nullable':nullable,'role':role})
    binding['parameters']['exclusive_supply']['end'] = 'retired'
    with pytest.raises(ValueError,match='end|incompatible'):
        ExclusiveSupply(spec,binding,world)
