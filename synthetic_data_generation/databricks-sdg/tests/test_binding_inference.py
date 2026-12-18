from copy import deepcopy
import pytest
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl as _ddl
from telco_synthetic_data_framework.spec import complete_spec


def spec_from_ddl(*args, **kwargs):
    return complete_spec(_ddl(*args, **kwargs))
from telco_synthetic_data_framework.packs import draft_binding


def test_header_requires_the_declared_line_relationship_and_payment_is_an_event():
    spec=spec_from_ddl('''
      CREATE TABLE crm.customer(id TEXT PRIMARY KEY,name TEXT);
      CREATE TABLE bill.partner_bill(id TEXT PRIMARY KEY,issued DATE,amount DECIMAL(12,2));
      CREATE TABLE bill.customer_bill(id TEXT PRIMARY KEY,customer_id TEXT REFERENCES crm.customer(id),issued DATE,amount DECIMAL(12,2));
      CREATE TABLE bill.bill_item(id TEXT PRIMARY KEY,bill_id TEXT REFERENCES bill.customer_bill(id),period_start DATE,amount DECIMAL(12,2));
      CREATE TABLE bill.bill_applied_payment(id TEXT PRIMARY KEY,bill_id TEXT REFERENCES bill.customer_bill(id));
      CREATE TABLE bill.payment(id TEXT PRIMARY KEY,customer_id TEXT REFERENCES crm.customer(id),payment_date DATE,amount DECIMAL(12,2));
    ''',name='billing-draft')
    c=draft_binding(spec)['concepts']
    assert c['invoice']['table']=='bill.customer_bill'
    assert c['invoice_line']['table']=='bill.bill_item'
    assert c['payment']['table']=='bill.payment'


def test_explicit_recipe_can_disable_all_guesses_without_losing_other_defaults():
    spec=spec_from_ddl('CREATE TABLE crm.customer(id TEXT PRIMARY KEY,name TEXT);',name='explicit')
    assert 'customer' in draft_binding(spec)['concepts']
    defaults={'infer_concepts':False,'concepts':{},'parameters':{'tax_rate':0.05},'behaviors':[]}
    spec['generation']={'binding':deepcopy(defaults)}
    b=draft_binding(spec)
    assert b['concepts']=={} and b['parameters']=={'tax_rate':0.05}
    b['parameters']['tax_rate']=0
    assert spec['generation']['binding']==defaults


def test_explicit_recipe_can_keep_selected_concepts_without_inference():
    spec=spec_from_ddl('CREATE TABLE crm.customer(id TEXT PRIMARY KEY,name TEXT);',name='explicit')
    exact={'customer':{'table':'crm.customer','columns':{'id':'id'}}}
    spec['generation']={'binding':{'infer_concepts':False,'concepts':exact}}
    assert draft_binding(spec)['concepts']==exact


def test_inference_switch_rejects_silent_typing_errors():
    spec=spec_from_ddl('CREATE TABLE crm.customer(id TEXT PRIMARY KEY,name TEXT);',name='explicit')
    spec['generation']={'binding':{'infer_concepts':'false'}}
    with pytest.raises(ValueError,match='must be boolean'):draft_binding(spec)
