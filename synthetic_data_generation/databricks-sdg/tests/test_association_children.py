"""Owned components retain exact public associations without a direct owner FK."""
from copy import deepcopy
from datetime import date, timedelta

import pytest

from telco_synthetic_data_framework.association_children import AssociationChildren
from telco_synthetic_data_framework.generate import World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


def fixture():
    spec = spec_from_ddl('''
CREATE TABLE ops.purchase (id TEXT PRIMARY KEY, opened TIMESTAMP, state TEXT);
CREATE TABLE ops.offer (id TEXT PRIMARY KEY, kind TEXT);
CREATE TABLE ops.shipment (id TEXT PRIMARY KEY);
CREATE TABLE ops.item (id TEXT PRIMARY KEY, offer_id TEXT NOT NULL REFERENCES ops.offer(id), shipment_id TEXT REFERENCES ops.shipment(id), quantity INTEGER, status TEXT, created TIMESTAMP);
CREATE TABLE ops.purchase_item (purchase_id TEXT NOT NULL REFERENCES ops.purchase(id), item_id TEXT NOT NULL REFERENCES ops.item(id), PRIMARY KEY(purchase_id,item_id));
''', name='components')
    tables = {t['name']: t for t in spec['tables']}
    next(c for c in tables['ops.item']['columns'] if c['name'] == 'created')['role'] = 'created_at'
    next(c for c in tables['ops.purchase']['columns'] if c['name'] == 'opened')['role'] = 'created_at'
    next(c for c in tables['ops.purchase']['columns'] if c['name'] == 'state')['allowed_values'] = ['completed']
    next(c for c in tables['ops.offer']['columns'] if c['name'] == 'kind')['allowed_values'] = ['hardware']
    world = World(seed=31, start=date(2026,8,1), end=date(2026,10,31), customers=10,
                  volumes={n: {'rows':10,'age_days':[1000,1200],'churn_share':0} for n in tables})
    world.volumes['ops.purchase'] = {'rows':5,'in_window':True,'churn_share':0}
    binding = {'concepts':{}, 'association_children':[{
        'parent':'ops.purchase','table':'ops.item','association':'ops.purchase_item',
        'parent_column':'purchase_id','child_column':'item_id','after_hours':[1,3],
        'where':{'state':['completed']},'preset':{'quantity':1,'status':'completed'},
        'references':{
            'offer_id':{'table':'ops.offer','where':{'kind':['hardware']},'distinct':False},
            'shipment_id':{'table':'ops.shipment','where':{},'distinct':True}}}]}
    return spec,binding,world


def test_exact_owned_components_are_deterministic_and_chronological():
    s,b,w = fixture()
    data = generate(s,w,b)
    assert data == generate(s,w,b)
    purchases = {r['id']:r for r in data['ops.purchase']}
    items = {r['id']:r for r in data['ops.item']}
    links = data['ops.purchase_item']
    assert len(items) == len(links) == len(purchases) == 5
    assert {r['purchase_id'] for r in links} == set(purchases)
    assert {r['item_id'] for r in links} == set(items)
    assert len({r['shipment_id'] for r in items.values()}) == len(items)
    for link in links:
        parent,item = purchases[link['purchase_id']],items[link['item_id']]
        assert timedelta(hours=1) <= item['__start'] - parent['__start'] <= timedelta(hours=3)
        assert item['quantity'] == 1 and item['status'] == 'completed'


def test_no_matching_parent_produces_no_unowned_pool():
    s,b,w = fixture()
    b['association_children'][0]['where'] = {'state':['cancelled']}
    data = generate(s,w,b)
    assert not data['ops.item'] and not data['ops.purchase_item']


def test_optional_unmapped_reference_is_explicitly_unknown():
    s,b,w = fixture()
    del b['association_children'][0]['references']['shipment_id']
    data = generate(s,w,b)
    assert data['ops.item'] and all(r['shipment_id'] is None for r in data['ops.item'])


@pytest.mark.parametrize('column', ['offer_id','shipment_id'])
def test_missing_or_exhausted_reference_is_an_error(column):
    s,b,w = fixture()
    table = b['association_children'][0]['references'][column]['table']
    w.volumes[table]['rows'] = 0 if column == 'offer_id' else 1
    with pytest.raises(ValueError,match='no eligible reference'):
        generate(s,w,b)


def test_snapshot_closes_admission_without_moving_dates():
    s,b,w = fixture()
    b['association_children'][0]['after_hours'] = [24*100,24*100]
    data = generate(s,w,b)
    assert not data['ops.item'] and not data['ops.purchase_item']


@pytest.mark.parametrize('mutation', ['wrong_identity','competing','extra_column','non_string','unmapped_required'])
def test_invalid_mapping_is_rejected(mutation):
    s,b,w = fixture();cfg = b['association_children'][0]
    if mutation == 'wrong_identity':
        cfg['references']['offer_id']['table'] = 'ops.shipment'
    elif mutation == 'competing':
        b['concepts']['invoice_line'] = {'table':'ops.item','columns':{}}
    elif mutation == 'extra_column':
        next(t for t in s['tables'] if t['name']=='ops.purchase_item')['columns'].append({'name':'extra','type':'string','nullable':False})
    elif mutation == 'non_string':
        cfg['parent'] = []
    else:
        del cfg['references']['offer_id']
    with pytest.raises(ValueError,match='association_children:'):
        generate(s,w,b)


@pytest.mark.parametrize('mutation', ['association','preset','source','reference','drop'])
def test_final_mutation_is_rejected(monkeypatch,mutation):
    from telco_synthetic_data_framework.packs import Packs
    s,b,w = fixture();original = Packs.post
    def corrupt(self,data,rng):
        original(self,data,rng)
        if mutation=='association':data['ops.purchase_item'][0]['purchase_id']='missing'
        elif mutation=='preset':data['ops.item'][0]['quantity']=2
        elif mutation=='source':data['ops.purchase'][0]['state']='cancelled'
        elif mutation=='reference':data['ops.offer'][0]['kind']='service'
        else:data['ops.item'].pop()
    if mutation=='reference':
        w.volumes['ops.offer']['rows']=1
    monkeypatch.setattr(Packs,'post',corrupt)
    with pytest.raises(ValueError,match='association_children:'):
        generate(s,w,b)


def test_disappearing_component_fails_at_capture(monkeypatch):
    s,b,w = fixture();original = AssociationChildren.skeletons
    def drop(self,name,data):
        rows = original(self,name,data)
        return rows[:-1] if name == 'ops.item' else rows
    monkeypatch.setattr(AssociationChildren,'skeletons',drop)
    with pytest.raises(ValueError,match='exactly one'):
        generate(s,w,b)


def test_omitted_mapping_preserves_existing_generation():
    s,b,w = fixture();b.pop('association_children')
    assert generate(s,w,b) == generate(s,w,deepcopy(b))


def test_undated_components_retain_exact_ownership_without_inventing_public_time():
    s,b,w = fixture()
    table = next(t for t in s['tables'] if t['name']=='ops.item')
    table['columns'] = [c for c in table['columns'] if c['name']!='created']
    data=generate(s,w,b)
    assert len(data['ops.item'])==len(data['ops.purchase_item'])==5



def test_parent_lifetime_prevents_components_after_closure():
    from telco_synthetic_data_framework.generate import KeyedRandom
    s,b,w=fixture()
    component=AssociationChildren(s,b,w,KeyedRandom(w.seed))
    parent={'id':'order-1','state':'completed','__start':w.start_ts,
            '__end':w.start_ts+timedelta(minutes=30)}
    assert component.skeletons('ops.item',{'ops.purchase':[parent]})==[]
    assert not component.plans
