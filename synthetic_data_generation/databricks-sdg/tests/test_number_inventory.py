from copy import deepcopy
from datetime import date,datetime
import importlib.util,json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.behavior_records import build_records,validate_records
from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.effects import apply_matches
from telco_synthetic_data_framework.generate import KeyedRandom,World,finish_row
from telco_synthetic_data_framework.packs import Packs

ROOT=Path(__file__).resolve().parents[1]
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
recipe=load('inventory_recipe',ROOT/'examples/sid_telco_template/source/number_inventory.py')
audit=load('inventory_public_audit',ROOT/'examples/sid_telco_template/text2sql/number_inventory_audit.py')

def fixture():
    spec=json.loads((ROOT/'examples/sid_telco_template/schema_spec.json').read_text())
    start=datetime(2026,1,1);ended=datetime(2026,2,1);old=datetime(2020,1,1)
    def row(**values):return {**values,'__start':values.get('start_date',old),'__end':values.get('termination_date')}
    products=[]
    for key,customer,offering,end,reason in [('P1','C1','OM',None,None),('P2','C2','OM',None,None),('P3','C1','OV',ended,'port_out'),('P4','C1','OF',None,None),('P5','C2','OM',ended,'voluntary'),('ADD','C1','OA',None,None)]:
        products.append(row(product_id=key,customer_id=customer,product_offering_id=offering,start_date=start,
                            termination_date=end,termination_reason=reason,product_status='terminated' if end else 'active'))
    data={'commercial.product':products,
          'commercial.customer':[row(customer_id='C1',home_geographic_area_id='G1'),row(customer_id='C2',home_geographic_area_id='G2')],
          'reference.geographic_area':[row(geographic_area_id='G1'),row(geographic_area_id='G2')],
          'commercial.product_specification':[row(product_specification_id=key,product_family=family) for key,family in [('M','mobile'),('V','voip'),('F','fiber_broadband')]],
          'commercial.product_offering':[row(product_offering_id=key,product_specification_id=ps,offering_type=kind) for key,ps,kind in [('OM','M','plan'),('OV','V','plan'),('OF','F','plan'),('OA','M','add_on')]],
          'service.service_specification':[row(service_specification_id=kind,service_type=kind) for kind in recipe.TELEPHONE_SERVICES+['fiber_broadband']],
          'network.number_portability_request':[]}
    world=World(seed=7,start=date(2026,1,1),end=date(2026,3,31),customers=2,volumes={})
    cfg=deepcopy(recipe.BEHAVIORS[0]);assert not validate_records(spec,{},cfg,'inventory')
    skeletons=build_records(Behaviors(spec,{},None),cfg,data,world,KeyedRandom(7))
    table=next(t for t in spec['tables'] if t['name']=='network.msisdn')
    numbers=[]
    for index,skeleton in enumerate(skeletons):
        numbers.append(finish_row(table,dict(skeleton['__preset']),start=skeleton['__start'],ended=skeleton['__end'],
                                 limit=world.end_ts,key=(table['name'],skeleton['__i']),index=index,rng=KeyedRandom(7)))
    data['network.msisdn']=numbers
    spare=next(n['phone_number_id'] for n in numbers if n['allocation_product_id'] is None)
    services=[]
    for key,product,kind,end in [('S1','P1','mobile_voice',None),('S2','P1','mobile_data',None),('S3','P1','messaging',None),('S4','P2','mobile_data',None),('S5','P3','voip',ended),('S6','P4','fiber_broadband',None),('S7','P5','mobile_voice',ended)]:
        services.append(row(customer_facing_service_id=key,product_id=product,service_specification_id=kind,
                            phone_number_id=None if key=='S1' else spare,start_date=start,end_date=end,
                            service_status='terminated' if end else 'active'))
    data['service.customer_facing_service']=services
    packs=Packs({'concepts':{},'effects':deepcopy(recipe.ADDITIONAL_EFFECTS)},spec)
    apply_matches(packs,data,KeyedRandom(7),table='network.msisdn')
    apply_matches(packs,data,KeyedRandom(7),table='service.customer_facing_service')
    return spec,data

def public(data):return {name:[{k:v for k,v in row.items() if not k.startswith('__')} for row in rows] for name,rows in data.items()}

def test_source_records_allocate_per_telephone_product_and_keep_spares_unallocated():
    _,data=fixture();result=audit.audit_number_inventory(public(data),datetime(2026,3,31,23,59,59))
    assert result['passed'],result['violations']
    assert result['allocated_products']==4 and result['spare_numbers']==6
    assert result['live_telephone_services']==4 and result['same_product_shared_numbers']==1
    assert result['number_status_counts']=={'assigned':2,'ported_out':1,'quarantined':1,'available':6}

def test_same_product_voice_data_and_messaging_share_one_owned_mobile_number():
    _,data=fixture();services=data['service.customer_facing_service']
    assert len({r['phone_number_id'] for r in services[:3]})==1
    assert services[0]['phone_number_id']!=services[3]['phone_number_id']
    numbers={r['phone_number_id']:r for r in data['network.msisdn']}
    assert numbers[services[0]['phone_number_id']]['number_type']=='mobile'
    assert numbers[services[4]['phone_number_id']]['number_type']=='geographic'
    assert services[5]['phone_number_id'] is None

def test_allocated_geography_follows_the_actual_customer_and_spares_retain_stock_area():
    _,data=fixture();products={r['product_id']:r for r in data['commercial.product']}
    customers={r['customer_id']:r for r in data['commercial.customer']}
    for number in data['network.msisdn']:
        if number['allocation_product_id']:
            assert number['geographic_area_id']==customers[products[number['allocation_product_id']]['customer_id']]['home_geographic_area_id']
        else:
            assert number['geographic_area_id'] in {'G1','G2'} and number['assigned_at'] is None

@pytest.mark.parametrize('fault,expected', [
    ('different_customer','service_allocation_product'),('same_customer_different_product','number_reused_across_products'),
    ('broadband_number','nontelephone_service_number'),('missing_mobile','telephone_service_without_number'),
    ('mobile_wrong_type','service_number_type'),('voip_wrong_type','service_number_type'),
    ('live_ported_out','live_service_number_not_assigned'),('spare_assignment','unallocated_assignment_date'),
    ('spare_custody','unallocated_custody_state'),('late_assignment','service_before_number_assignment'),
    ('nontelephone_allocation','nontelephone_product_allocation'),('number_string_reuse','duplicate_telephone_string'),
    ('duplicate_product_allocation','telephone_product_allocation_count'),
])
def test_independent_public_audit_detects_identity_type_inventory_and_lifecycle_defects(fault,expected):
    _,data=fixture();data=public(data);services=data['service.customer_facing_service'];numbers={r['phone_number_id']:r for r in data['network.msisdn']}
    live=numbers[services[0]['phone_number_id']];spare=next(r for r in numbers.values() if r['allocation_product_id'] is None)
    if fault=='different_customer':services[3]['phone_number_id']=services[0]['phone_number_id']
    elif fault=='same_customer_different_product':services[4]['phone_number_id']=services[0]['phone_number_id']
    elif fault=='broadband_number':services[5]['phone_number_id']=live['phone_number_id']
    elif fault=='missing_mobile':services[0]['phone_number_id']=None
    elif fault=='mobile_wrong_type':live['number_type']='toll_free'
    elif fault=='voip_wrong_type':numbers[services[4]['phone_number_id']]['number_type']='mobile'
    elif fault=='live_ported_out':live['number_status']='ported_out'
    elif fault=='spare_assignment':spare['assigned_at']=datetime(2026,1,1)
    elif fault=='spare_custody':spare['number_status']='assigned'
    elif fault=='late_assignment':live['assigned_at']=datetime(2026,1,2)
    elif fault=='nontelephone_allocation':spare['allocation_product_id']='P4'
    elif fault=='number_string_reuse':spare['phone_number']=live['phone_number']
    elif fault=='duplicate_product_allocation':spare['allocation_product_id']='P1'
    result=audit.audit_number_inventory(data,datetime(2026,3,31,23,59,59))
    assert not result['passed'] and expected in {r['kind'] for r in result['violations']}

def test_completed_ports_retain_the_actual_owned_number_and_outgoing_custody():
    _,data=fixture();data=public(data);services=data['service.customer_facing_service']
    data['network.number_portability_request']=[dict(number_portability_request_id='OUT',request_status='completed',direction='port_out',customer_id='C1',customer_facing_service_id='S5',phone_number_id=services[4]['phone_number_id'],completed_at=datetime(2026,2,1)),dict(number_portability_request_id='IN',request_status='completed',direction='port_in',customer_id='C2',customer_facing_service_id='S4',phone_number_id=services[3]['phone_number_id'],completed_at=datetime(2026,1,1))]
    assert audit.audit_number_inventory(data,datetime(2026,3,31,23,59,59))['passed']
    data['network.number_portability_request'][0]['phone_number_id']=services[0]['phone_number_id']
    result=audit.audit_number_inventory(data,datetime(2026,3,31,23,59,59))
    assert not result['passed'] and 'completed_port_allocation' in {r['kind'] for r in result['violations']}

def test_source_allocation_is_deterministic_and_contains_no_hidden_audit_metadata():
    _,first=fixture();_,second=fixture()
    assert first==second
    assert audit.audit_number_inventory(public(first),datetime(2026,3,31,23,59,59))['passed']


def test_number_inventory_extension_preserves_all_prior_effect_positions(monkeypatch):
    import sys
    source=ROOT/'examples/sid_telco_template/source'
    sys.path.insert(0,str(source))
    assembly=load('inventory_source_assembly',source/'full_schema.py')
    saved=json.loads((source/'generation.json').read_text())
    modules=assembly.contributions()
    actual=assembly.generation(saved)['binding']['effects']
    monkeypatch.setattr(assembly,'contributions',lambda:[m for m in modules if m.__name__!='number_inventory'])
    before=assembly.generation(saved)['binding']['effects']
    index=next(i for i,module in enumerate(modules) if module.__name__=='number_inventory')
    later=[effect for module in modules[index+1:] for effect in getattr(module,'ADDITIONAL_EFFECTS',[])]
    insertion=len(before)-len(later)
    assert before[insertion:]==later
    assert len(recipe.ADDITIONAL_EFFECTS)==2 and len(actual)==len(before)+2
    assert actual[:insertion]==before[:insertion]
    assert actual[insertion:insertion+2]==recipe.ADDITIONAL_EFFECTS
    assert actual[insertion+2:]==before[insertion:]
