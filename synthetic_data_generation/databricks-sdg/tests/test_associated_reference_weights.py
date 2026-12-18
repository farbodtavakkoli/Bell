from copy import deepcopy
from datetime import date
import pytest
from telco_synthetic_data_framework.generate import generate,World,KeyedRandom
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.associated_reference_weights import AssociatedReferenceWeights


def fixture():
    s=spec_from_ddl('''
CREATE TABLE x.person (id TEXT PRIMARY KEY);
CREATE TABLE x.consumer (id TEXT PRIMARY KEY REFERENCES x.person(id));
CREATE TABLE x.business (id TEXT PRIMARY KEY REFERENCES x.person(id));
CREATE TABLE x.customer (id TEXT PRIMARY KEY, person_id TEXT REFERENCES x.person(id));
CREATE TABLE x.account (id TEXT PRIMARY KEY);
CREATE TABLE x.ownership (account_id TEXT REFERENCES x.account(id), customer_id TEXT REFERENCES x.customer(id), PRIMARY KEY(account_id,customer_id));
CREATE TABLE x.offer (id TEXT PRIMARY KEY, name TEXT);
CREATE TABLE x.product (id TEXT PRIMARY KEY, account_id TEXT REFERENCES x.account(id), offer_id TEXT REFERENCES x.offer(id));
''',name='profiles')
    b={'concepts':{},'subtype_partitions':[{'parent':'x.person','key':'id','types':[{'table':'x.consumer','column':'id','weight':0.7},{'table':'x.business','column':'id','weight':0.3}]}],
       'behaviors':[{'kind':'records','table':'x.ownership','parent':'x.account','parent_column':'account_id','fields':{},'needs':['x.account','x.customer'],'lifetime':'inherit','reference_choices':{'customer_id':{'table':'x.customer','required':True}}}]}
    b['associated_reference_weights']=[{'table':'x.product','column':'offer_id','value':'name','context':{'column':'account_id','association':'x.ownership','owner':'account_id','identity':'customer_id.person_id'},'groups':{'consumer':'x.consumer','business':'x.business'},'weights':{'consumer':{'Home':1},'business':{'Enterprise':1},'mixed':{'Home':1,'Enterprise':1},'unknown':{'Home':1}}}]
    w=World(seed=44,start=date(2026,8,1),end=date(2026,10,31),customers=50,volumes={n:{'rows':50,'age_days':[2000,2200],'churn_share':0} for n in ['x.person','x.customer','x.account']})
    w.volumes['x.product']={'per':'x.account','via':['account_id'],'total':100,'exact':True}
    w.volumes['x.offer']={'rows':0,'age_days':[3000,3200],'churn_share':0,'catalog_entries':[{'id':'O1','name':'Home'},{'id':'O2','name':'Enterprise'}]}
    return s,b,w


def test_reference_selection_follows_actual_owner_subtype():
    s,b,w=fixture();d=generate(s,w,b);assert d==generate(s,w,b)
    consumer={r['id'] for r in d['x.consumer']};customers={r['id']:r['person_id'] for r in d['x.customer']};owner={r['account_id']:customers[r['customer_id']] for r in d['x.ownership']};offer={r['id']:r['name'] for r in d['x.offer']}
    groups=set()
    for product in d['x.product']:
        expected='Home' if owner[product['account_id']] in consumer else 'Enterprise'
        assert offer[product['offer_id']]==expected;groups.add(expected)
    assert groups=={'Home','Enterprise'}


def test_bad_weights_fail_before_generation():
    s,b,w=fixture();b['associated_reference_weights'][0]['weights']['business']['Enterprise']=float('nan')
    with pytest.raises(ValueError,match='finite'):generate(s,w,b)


def test_wrong_context_identity_is_rejected():
    s,b,w=fixture();b['associated_reference_weights'][0]['context']['owner']='customer_id'
    with pytest.raises(ValueError,match='owner keys differ'):generate(s,w,b)


def test_changed_final_reference_is_rejected():
    s,b,w=fixture();d=generate(s,w,b);p=AssociatedReferenceWeights(s,b,w,KeyedRandom(w.seed));p.capture('x.product',d)
    d['x.product'][0]['offer_id']='unknown'
    with pytest.raises(ValueError,match='reference changed'):p.validate(d)


def test_unrelated_root_volume_is_rejected():
    s,b,w=fixture();w.volumes['x.product']={'rows':100}
    with pytest.raises(ValueError,match='explicitly anchor'):generate(s,w,b)
