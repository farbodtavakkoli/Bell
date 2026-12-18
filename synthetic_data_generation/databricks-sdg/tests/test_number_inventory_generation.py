"""Complete native generation of a small telephone allocation dependency graph."""
from copy import deepcopy
from datetime import date,datetime
import importlib.util,json
from pathlib import Path

from telco_synthetic_data_framework.generate import World,generate

ROOT=Path(__file__).resolve().parents[1]
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module

def configuration():
    original=json.loads((ROOT/'examples/sid_telco_template/schema_spec.json').read_text())
    selected={
        'reference.geographic_area':{'geographic_area_id'},
        'commercial.customer':{'customer_id','home_geographic_area_id'},
        'commercial.product_specification':{'product_specification_id','product_family'},
        'commercial.product_offering':{'product_offering_id','product_specification_id','offering_type','valid_from','valid_to'},
        'commercial.product':{'product_id','customer_id','product_offering_id','product_status','start_date','termination_date','termination_reason'},
        'service.service_specification':{'service_specification_id','service_type'},
        'service.customer_facing_service':{'customer_facing_service_id','product_id','service_specification_id','phone_number_id','service_status','start_date','end_date'},
        'network.msisdn':None,
    }
    tables=[]
    for table in original['tables']:
        if table['name'] not in selected:continue
        table=deepcopy(table);keep=selected[table['name']]
        if keep is not None:
            table['columns']=[c for c in table['columns'] if c['name'] in keep]
            table['foreign_keys']=[fk for fk in table.get('foreign_keys',[]) if set(fk['columns'])<=keep]
        table['end_share']=0
        tables.append(table)
    service_spec=next(t for t in tables if t['name']=='service.service_specification')
    service_spec['columns'].append({'name':'product_family','type':'string','nullable':False,'role':'category'})
    spec={'spec_version':1,'name':'telephone-allocation-integration','tables':tables}
    recipe=load('small_inventory_recipe',ROOT/'examples/sid_telco_template/source/number_inventory.py')
    behaviors=[
        {'kind':'records','table':'commercial.product_offering','parent':'commercial.product_specification','parent_column':'product_specification_id','needs':['commercial.product_specification'],'lifetime':'inherit','fields':{'start':'valid_from','end':'valid_to'},'preset':{'offering_type':'plan'}},
        {'kind':'records','table':'commercial.product','parent':'commercial.customer','parent_column':'customer_id','needs':['commercial.customer','commercial.product_offering'],'repeat':6,'lifetime':'inherit','fields':{'start':'start_date','end':'termination_date'},'preset':{'product_status':'active','termination_reason':None},'reference_choices':{'product_offering_id':{'table':'commercial.product_offering','required':True}}},
        *deepcopy(recipe.BEHAVIORS),
        {'kind':'records','table':'service.customer_facing_service','parent':'commercial.product','parent_column':'product_id','needs':['commercial.product','service.service_specification'],'repeat':2,'lifetime':'inherit','fields':{'start':'start_date','end':'end_date'},'preset':{'service_status':'active','phone_number_id':None},'reference_choices':{'service_specification_id':{'table':'service.service_specification','required':True,'match':{'product_family':'product_offering_id.product_specification_id.product_family'}}}},
    ]
    binding={'concepts':{},'behaviors':behaviors,'effects':deepcopy(recipe.ADDITIONAL_EFFECTS)}
    volumes={
        'reference.geographic_area':{'rows':2,'age_days':[3000,3000]},
        'commercial.customer':{'per':'reference.geographic_area','via':['home_geographic_area_id'],'mean':1,'age_days':[1000,2000]},
        'commercial.product_specification':{'rows':0,'age_days':[3000,3000],'catalog_entries':[{'product_specification_id':'PS-'+f,'product_family':f} for f in ['mobile','voip','fiber_broadband']]},
        'service.service_specification':{'rows':0,'age_days':[3000,3000],'catalog_entries':[{'service_specification_id':'SS-'+k,'service_type':k,'product_family':f} for k,f in [('mobile_voice','mobile'),('mobile_data','mobile'),('voip','voip'),('fiber_broadband','fiber_broadband')]]},
    }
    for table in tables:
        volumes.setdefault(table['name'],{'rows':0})
    world=World(seed=9,start=date(2026,1,1),end=date(2026,3,31),customers=2,volumes=volumes)
    return spec,world,binding

def test_full_native_generation_preserves_owned_numbers_through_final_reconciliation():
    spec,world,binding=configuration()
    data=generate(spec,world,binding)
    audit=load('small_inventory_audit',ROOT/'examples/sid_telco_template/text2sql/number_inventory_audit.py')
    public={name:[{key:value for key,value in row.items() if not key.startswith('__')} for row in rows] for name,rows in data.items()}
    result=audit.audit_number_inventory(public,datetime(2026,3,31,23,59,59))
    assert result['passed'],result['violations']
    assert result['allocated_products']>0 and result['live_telephone_services']>0
    assert result['same_product_shared_numbers']>0 and result['spare_numbers']>0
    assert any(row['phone_number_id'] is None for row in public['service.customer_facing_service'])
    assert data==generate(spec,world,binding)
