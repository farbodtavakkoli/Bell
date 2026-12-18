from copy import deepcopy
from datetime import date, datetime

import pytest

from telco_synthetic_data_framework.associated_references import AssociatedReferences
from telco_synthetic_data_framework.generate import World, KeyedRandom, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


def fixture():
    spec = spec_from_ddl('''
CREATE TABLE x.party(id TEXT PRIMARY KEY);
CREATE TABLE x.inventory_account(id TEXT PRIMARY KEY, party_id TEXT REFERENCES x.party(id));
CREATE TABLE x.billing_account(id TEXT PRIMARY KEY, party_id TEXT REFERENCES x.party(id));
CREATE TABLE x.inventory_owner(account_id TEXT REFERENCES x.inventory_account(id), party_id TEXT REFERENCES x.party(id), PRIMARY KEY(account_id,party_id));
CREATE TABLE x.billing_owner(account_id TEXT REFERENCES x.billing_account(id), party_id TEXT REFERENCES x.party(id), PRIMARY KEY(account_id,party_id));
CREATE TABLE x.product(id TEXT PRIMARY KEY, account_id TEXT REFERENCES x.inventory_account(id));
CREATE TABLE x.item(id TEXT PRIMARY KEY, product_id TEXT REFERENCES x.product(id), account_id TEXT REFERENCES x.billing_account(id));
''', name='owner')
    behaviors=[]
    for table in ['inventory_account','billing_account']:
        behaviors.append({'kind':'records','table':'x.'+table,'parent':'x.party','parent_column':'party_id','fields':{},'needs':['x.party'],'lifetime':'inherit'})
    for domain in ['inventory','billing']:
        parent='x.'+domain+'_account'
        behaviors.append({'kind':'records','table':'x.'+domain+'_owner','parent':parent,'parent_column':'account_id','fields':{},'needs':[parent],'lifetime':'inherit','source_paths':{'party_id':'party_id'}})
    behaviors.extend([
        {'kind':'records','table':'x.product','parent':'x.inventory_account','parent_column':'account_id','fields':{},'needs':['x.inventory_account'],'lifetime':'inherit'},
        {'kind':'records','table':'x.item','parent':'x.product','parent_column':'product_id','fields':{},'needs':['x.product'],'lifetime':'inherit','preset':{'account_id':None}},
    ])
    binding={'concepts':{},'behaviors':behaviors,'associated_references':[{
        'table':'x.item','column':'account_id','coverage':'record',
        'context':{'path':'product_id.account_id','association':'x.inventory_owner','owner':'account_id','identity':'party_id'},
        'reference':{'association':'x.billing_owner','owner':'account_id','identity':'party_id'},
    }]}
    world=World(seed=842,start=date(2026,8,1),end=date(2026,10,31),customers=50,volumes={'x.party':{'rows':50}})
    return spec,binding,world


def test_normalized_references_keep_actual_identity_and_distinct_account_keys():
    spec,binding,world=fixture()
    data=generate(spec,world,binding)
    assert data==generate(spec,world,binding)
    inventory={r['id']:r['party_id'] for r in data['x.inventory_account']}
    billing={r['id']:r['party_id'] for r in data['x.billing_account']}
    products={r['id']:r for r in data['x.product']}
    assert len(data['x.item'])==50
    for row in data['x.item']:
        account=products[row['product_id']]['account_id']
        assert inventory[account]==billing[row['account_id']]
        assert account!=row['account_id']
    omitted=deepcopy(binding);omitted.pop('associated_references')
    baseline=generate(spec,world,omitted)
    for name in data:
        if name!='x.item':assert data[name]==baseline[name]
    assert all(r['account_id'] is None for r in baseline['x.item'])


@pytest.mark.parametrize('side,column',[('context','owner'),('context','identity'),('reference','owner'),('reference','identity')])
def test_mismatched_declared_paths_fail_before_generation(side,column):
    spec,binding,world=fixture()
    binding['associated_references'][0][side][column]='missing'
    with pytest.raises(ValueError,match='associated_references'):generate(spec,world,binding)


@pytest.mark.parametrize('coverage',['all',None,True])
def test_invalid_coverage_is_rejected(coverage):
    spec,binding,world=fixture();binding['associated_references'][0]['coverage']=coverage
    with pytest.raises(ValueError,match='coverage'):generate(spec,world,binding)


def test_explicit_other_producer_is_rejected():
    spec,binding,world=fixture();binding['behaviors'][-1]['source_paths']={'account_id':'account_id'}
    with pytest.raises(ValueError,match='producer'):generate(spec,world,binding)


def test_owned_records_require_all_references_before_lifetime_planning():
    spec,binding,world=fixture()
    binding['behaviors'][-1]['lifetime_ownership']={
        'parent':'residency','references':{'account_id':'admission'}}
    with pytest.raises(ValueError,match='undated reference preselection before lifetime planning'):
        AssociatedReferences(spec,binding,KeyedRandom(world.seed))


def test_undated_owned_reference_is_selected_before_strict_lifetime_receipts():
    from telco_synthetic_data_framework.behavior_record_ownership import validate_owned_references
    spec,binding,world=fixture()
    binding['associated_references'][0]['coverage']='undated'
    binding['behaviors'][-1]['lifetime_ownership']={
        'parent':'residency','references':{'account_id':'admission'}}
    data=generate(spec,world,binding)
    assert data==generate(spec,world,binding)
    assert not validate_owned_references(data)
    assert all(any(r.get('column')=='account_id' and r.get('id')==row['account_id']
                   for r in row['__meta']['records_owned_references']) for row in data['x.item'])
    data['x.item'][0]['account_id']=data['x.item'][1]['account_id']
    assert validate_owned_references(data)


@pytest.mark.parametrize('mutation',['output','context','ownership','lifetime'])
def test_final_readback_rejects_changed_reference_context_or_ownership(mutation):
    spec,binding,world=fixture();data=generate(spec,world,binding)
    obj=AssociatedReferences(spec,binding,KeyedRandom(world.seed));obj.capture('x.item',data)
    target=data['x.item'][0]
    if mutation=='output':target['account_id']=data['x.item'][1]['account_id']
    elif mutation=='context':target['product_id']=data['x.item'][1]['product_id']
    else:
        row=next(r for r in data['x.billing_owner'] if r['account_id']==target['account_id'])
        if mutation=='ownership':row['party_id']=next(r['id'] for r in data['x.party'] if r['id']!=row['party_id'])
        else:row['__start']=datetime(2099,1,1)
    with pytest.raises(ValueError,match='changed'):obj.validate(data)


def test_record_coverage_does_not_admit_expired_reference():
    row={'__start':datetime(2026,1,1),'__end':datetime(2026,8,2)}
    assert AssociatedReferences.covers(row,datetime(2026,8,1),None,'instant')
    assert not AssociatedReferences.covers(row,datetime(2026,8,1),None,'record')
    assert AssociatedReferences.covers(row,datetime(2026,8,1),datetime(2026,8,2),'record')
    assert not AssociatedReferences.covers(row,datetime(2026,8,2),None,'instant')


@pytest.mark.parametrize('mutation',['missing_supply','ambiguous_context','expired_supply'])
def test_missing_ambiguous_or_expired_ownership_never_borrows_another_account(mutation):
    spec,binding,world=fixture();data=generate(spec,world,binding)
    item=data['x.item'][0]
    product=next(r for r in data['x.product'] if r['id']==item['product_id'])
    left=next(r for r in data['x.inventory_owner'] if r['account_id']==product['account_id'])
    right=next(r for r in data['x.billing_owner'] if r['account_id']==item['account_id'])
    if mutation=='missing_supply':data['x.billing_owner'].remove(right)
    elif mutation=='ambiguous_context':
        extra=deepcopy(left);extra['party_id']=next(r['id'] for r in data['x.party'] if r['id']!=left['party_id'])
        data['x.inventory_owner'].append(extra)
    else:right['__end']=datetime(1969,12,31)
    row={'__preset':{'product_id':item['product_id'],'account_id':None},'__start':datetime(1970,1,1),'__end':None,'__i':'missing'}
    with pytest.raises(ValueError,match='associated_references'):
        AssociatedReferences(spec,binding,KeyedRandom(world.seed)).extend('x.item',[row],data)



def test_undated_identity_selection_ignores_private_scheduling_clocks():
    spec,binding,world=fixture();binding['associated_references'][0]['coverage']='undated'
    data=generate(spec,world,binding)
    obj=AssociatedReferences(spec,binding,KeyedRandom(world.seed));obj.capture('x.item',data)
    for row in data['x.billing_account']:row['__start']=datetime(2099,1,1)
    obj.validate(data)


def test_undated_selection_rejects_an_account_with_a_public_lifecycle():
    spec,binding,world=fixture();binding['associated_references'][0]['coverage']='undated'
    next(t for t in spec['tables'] if t['name']=='x.billing_account')['columns'].append(
        {'name':'activation','type':'timestamp','role':'created_at','nullable':True})
    with pytest.raises(ValueError,match='without lifecycle clocks'):generate(spec,world,binding)


def test_generic_children_resolve_context_from_their_actual_planned_parent():
    spec, binding, world = fixture()
    binding['behaviors'] = [b for b in binding['behaviors'] if b['table'] != 'x.item']
    binding['associated_references'][0]['coverage'] = 'instant'
    world.volumes['x.item'] = {'per':'x.product', 'via':['product_id'], 'total':50, 'in_window':True}
    data = generate(spec, world, binding)
    assert data == generate(spec, world, binding)
    assert len(data['x.item']) == 50
    products = {r['id']:r for r in data['x.product']}
    inventory = {r['id']:r['party_id'] for r in data['x.inventory_account']}
    billing = {r['id']:r['party_id'] for r in data['x.billing_account']}
    for row in data['x.item']:
        assert inventory[products[row['product_id']]['account_id']] == billing[row['account_id']]


@pytest.mark.parametrize('mutation',['different_preset','missing_parent','changed_parent'])
def test_anchor_context_never_replaces_or_invents_a_planned_parent(mutation):
    spec, binding, world = fixture()
    data = generate(spec, world, binding)
    product = data['x.product'][0]
    anchor = next(f for t in spec['tables'] if t['name']=='x.item'
                  for f in t['foreign_keys'] if f['columns']==['product_id'])
    row = {'__parent':deepcopy(product),'__preset':{},'__start':product['__start'],'__end':None,'__i':'anchor'}
    if mutation=='different_preset':row['__preset']['product_id']=data['x.product'][1]['id']
    elif mutation=='missing_parent':row['__parent']['id']='missing'
    else:row['__parent']['account_id']='changed'
    with pytest.raises(ValueError,match='planned parent'):
        AssociatedReferences(spec,binding,KeyedRandom(world.seed)).extend('x.item',[row],data,anchor=anchor)
