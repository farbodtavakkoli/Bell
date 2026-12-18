"""Native service-scoped promises preserve commercial ownership and lifetimes."""
from copy import deepcopy
from datetime import date
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.generate import World,generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.behaviors import validate

ROOT=Path(__file__).resolve().parents[1]

def native_contracts(case=None):
    full=json.loads((ROOT/'examples/sid_telco_template/schema_spec.json').read_text())
    root=spec_from_ddl('''
    CREATE TABLE commercial.customer(customer_id STRING NOT NULL PRIMARY KEY,customer_segment STRING NOT NULL, joined_at TIMESTAMP NOT NULL);
    CREATE TABLE service.service_specification(service_specification_id STRING NOT NULL PRIMARY KEY,specification_type STRING NOT NULL,valid_from TIMESTAMP NOT NULL,valid_to TIMESTAMP);
    CREATE TABLE commercial.agreement(agreement_id STRING NOT NULL PRIMARY KEY,customer_id STRING NOT NULL REFERENCES commercial.customer(customer_id),agreement_type STRING NOT NULL,agreement_status STRING NOT NULL,signed_date DATE,start_date DATE NOT NULL,end_date DATE);
    CREATE TABLE commercial.product(product_id STRING NOT NULL PRIMARY KEY,customer_id STRING NOT NULL REFERENCES commercial.customer(customer_id),start_date TIMESTAMP NOT NULL,termination_date TIMESTAMP);
    CREATE TABLE service.customer_facing_service(customer_facing_service_id STRING NOT NULL PRIMARY KEY,product_id STRING NOT NULL REFERENCES commercial.product(product_id),service_specification_id STRING NOT NULL REFERENCES service.service_specification(service_specification_id),start_date TIMESTAMP NOT NULL,end_date TIMESTAMP);
    ''',name='native-sla-scope')
    for t in root['tables']:
        for c in t['columns']:
            if c['name'] in ['start_date','valid_from','joined_at']:c['role']='start_time'
            elif c['name'] in ['end_date','valid_to','termination_date']:c['role']='end_time'
            elif c['name']=='signed_date':c['role']='created_at'
    root['tables'].append(deepcopy(next(t for t in full['tables'] if t['name']=='commercial.service_level_agreement')))
    cfg=deepcopy(next(c for c in full['generation']['binding']['behaviors'] if c['table']=='commercial.service_level_agreement'))
    agreement={'kind':'records','table':'commercial.agreement','parent':'commercial.customer','needs':['commercial.customer'],'fields':{},'lifetime':'inherit','preset':{'agreement_type':'business_master_agreement','agreement_status':'active'}}
    product={'kind':'records','table':'commercial.product','parent':'commercial.customer','needs':['commercial.customer'],'fields':{},'lifetime':'inherit'}
    service={'kind':'records','table':'service.customer_facing_service','parent':'commercial.product','needs':['commercial.product','service.service_specification'],'fields':{},'lifetime':'inherit','repeat':12,
       'reference_choices':{'service_specification_id':{'table':'service.service_specification','match':{},'where':{'specification_type':['customer_facing']},'required':True}}}
    if case=='draft':agreement['preset']['agreement_status']='draft'
    if case=='wrong_agreement_type':agreement['preset']['agreement_type']='consumer_terms'
    if case=='resource_spec':service['reference_choices']['service_specification_id']['where']['specification_type']=['resource_facing']
    if case=='missing_agreement':agreement['where']={'customer_segment':['consumer']}
    if case=='short_agreement':agreement['preset']['end_date']='2025-12-31'
    if case=='signed_before_effective':agreement['preset']['start_date']='2026-04-01'
    if case=='retired_spec':
        next(t for t in root['tables'] if t['name']=='service.customer_facing_service')['completion_independent_of']=['service.service_specification']
        service.pop('reference_choices')
        service['preset']={'service_specification_id':'CFS'}
        specification=next(t for t in root['tables'] if t['name']=='service.service_specification')
        specification['end_share']=1
        for column in specification['columns']:
            if column['name']=='service_specification_id':column['allowed_values']=['CFS']
            if column['name']=='specification_type':column['allowed_values']=['customer_facing']
    binding={'concepts':{},'behaviors':[agreement,product,service,cfg]}
    volumes={t['name']:{'rows':0} for t in root['tables']}
    volumes['commercial.customer']={'rows':0,'age_days':[200,200],'catalog_entries':[{'customer_id':k,'customer_segment':v} for k,v in [('BUS','enterprise'),('GOV','government'),('CON','consumer')]]}
    volumes['service.service_specification']={'rows':0,'age_days':[4000,4000],'catalog_entries':[{'service_specification_id':'CFS','specification_type':'customer_facing'},{'service_specification_id':'RFS','specification_type':'resource_facing'}]}
    if case=='retired_spec':volumes['service.service_specification']={'rows':1,'age_days':[201,201]}
    world=World(seed=7,start=date(2026,1,1),end=date(2026,3,31),customers=3,volumes=volumes)
    assert not validate(root,binding)
    return root,binding,world,generate(root,world,binding)


def test_native_promises_are_scoped_to_exact_owned_customer_facing_inventory():
    spec,b,w,d=native_contracts();rows=d['commercial.service_level_agreement']
    assert len(rows)==24
    services={r['customer_facing_service_id']:r for r in d['service.customer_facing_service']}
    products={r['product_id']:r for r in d['commercial.product']}
    agreements={r['agreement_id']:r for r in d['commercial.agreement']}
    unique=set()
    for r in rows:
        s=services[r['customer_facing_service_id']];p=products[s['product_id']];a=agreements[r['agreement_id']]
        assert s['service_specification_id']==r['service_specification_id']=='CFS'
        assert a['customer_id']==p['customer_id'] in {'BUS','GOV'}
        assert a['__start']<=r['__start'] and s['__start']==r['__start']
        assert a['__end'] is None or r['__end'] is not None and r['__end']<=a['__end']
        assert (r['customer_facing_service_id'],r['metric']) not in unique
        unique.add((r['customer_facing_service_id'],r['metric']))
    assert 'packet_loss_pct' in {r['metric'] for r in rows}
    assert generate(spec,w,b)==d


@pytest.mark.parametrize('case',['draft','wrong_agreement_type','resource_spec','missing_agreement','short_agreement','signed_before_effective'])
def test_ineligible_or_insufficient_agreement_cannot_generate_promises(case):
    _,_,_,d=native_contracts(case)
    assert not d['commercial.service_level_agreement']


def test_specification_retirement_keeps_existing_service_and_scoped_promise_open():
    _,_,_,data=native_contracts('retired_spec')
    rows=data['commercial.service_level_agreement']
    assert len(rows)==24
    services={r['customer_facing_service_id']:r for r in data['service.customer_facing_service']}
    assert next(r for r in data['service.service_specification'] if r['service_specification_id']=='CFS')['valid_to'] is not None
    for row in rows:
        service=services[row['customer_facing_service_id']]
        assert (row['valid_from'],row['valid_to'])==(service['start_date'],service['end_date'])
        assert row['valid_to'] is None
