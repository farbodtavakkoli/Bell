"""Causal event, order, offer and shared bill schedule tests."""
from copy import deepcopy
from datetime import date,datetime,timedelta
import json
import pytest
from promotion_fixture import fixture,source_data
from telco_synthetic_data_framework.commercial_promotions import CommercialPromotions,money
from telco_synthetic_data_framework.generate import KeyedRandom,generate
from telco_synthetic_data_framework.text2sql import dataset_fingerprint

def planner_fixture(completion_hours=None):
    spec,world,binding,data=source_data()
    if completion_hours is not None:binding['parameters']['commercial_promotions']['completion_hours']=completion_hours
    planner=CommercialPromotions(spec,binding,world,KeyedRandom(world.seed))
    planner.plan_events(data)
    for event in planner.events.values():
        data['sales.purchase'].append({'key':event['order_id'],'owner':'C','created':event['created'],'completed':event['completed'],'status':'completed'})
        data['sales.item'].append({'key':event['item_id'],'purchase_id':event['order_id'],'product_id':'P','plan_id':event['new'],
          'action':'add' if event['kind']=='activation' else 'modify','status':'completed','quantity':1})
    planner.expected=planner.select_benefits(data)
    for key,benefit in planner.expected.items():
        data['sales.alteration'].append({'key':key,'product_id':'P','offer_id':benefit['promotion'],'began':benefit['start'],'ended':benefit['end'],
            'amount':benefit['amount'],'percentage':benefit['percentage'],'kind':'discount','__meta':{'commercial_event':benefit['event']}})
    return spec,world,binding,data,planner

def test_activation_upgrade_and_bounded_effective_benefit_share_event_identity():
    _,_,_,data,planner=planner_fixture()
    assert {event['kind'] for event in planner.events.values()}=={'activation','upgrade'}
    assert {benefit['promotion'] for benefit in planner.expected.values()}=={'FREE','UP'}
    for benefit in planner.expected.values():
        event=planner.events[benefit['event']]
        assert event['created']<=event['time']<=benefit['start']<benefit['end']<=event['end']
        assert data['sales.item'][0]['action']=='add' and data['sales.item'][1]['action']=='modify'
    planner.validate_readback(data)

@pytest.mark.parametrize('change',['same_price','downgrade','family','currency','period','missing_rate','ambiguous_rate','history_gap'])
def test_missing_or_incomparable_price_never_invents_upgrade(change):
    spec,world,binding,data=source_data()
    if change=='same_price':data['catalog.rate'][1]['amount']=10
    elif change=='downgrade':data['catalog.rate'][1]['amount']=5
    elif change=='family':data['catalog.plan'][1]['family']='fixed'
    elif change=='currency':data['catalog.rate'][1]['currency']='EUR'
    elif change=='period':data['catalog.rate'][1]['period']='year'
    elif change=='missing_rate':data['catalog.rate'].pop()
    elif change=='ambiguous_rate':data['catalog.rate'].append({**data['catalog.rate'][1],'key':'OTHER'})
    elif change=='history_gap':data['holdings.version'][0]['ended']-=timedelta(days=1)
    planner=CommercialPromotions(spec,binding,world,KeyedRandom(world.seed))
    assert all(event['kind']!='upgrade' for event in planner.plan_events(data).values())

@pytest.mark.parametrize('change',['failed_order','cancelled_order','failed_item','future_completion','missing_item','wrong_action','wrong_owner','expired','future_offer','wrong_offering'])
def test_incomplete_order_or_unavailable_promotion_cannot_create_benefit(change):
    _,_,_,data,planner=planner_fixture();event=next(event for event in planner.events.values() if event['kind']=='activation')
    order=next(row for row in data['sales.purchase'] if row['key']==event['order_id']);item=next(row for row in data['sales.item'] if row['key']==event['item_id'])
    offer=next(row for row in data['sales.offer'] if row['key']=='FREE')
    if change=='failed_order':order['status']='failed'
    elif change=='cancelled_order':order['status']='cancelled'
    elif change=='failed_item':item['status']='failed'
    elif change=='future_completion':order['completed']=datetime(2030,1,1)
    elif change=='missing_item':data['sales.item'].remove(item)
    elif change=='wrong_action':item['action']='delete'
    elif change=='wrong_owner':order['owner']='OTHER'
    elif change=='expired':offer['withdrawn']=datetime(2025,12,31)
    elif change=='future_offer':offer['available']=datetime(2026,2,1)
    elif change=='wrong_offering':offer['plan_id']='HIGH'
    assert all(benefit['event']!=event['id'] for benefit in planner.select_benefits(data).values())

def test_fixed_percent_proration_cap_expiry_and_no_future_bill_changes():
    _,_,_,data,planner=planner_fixture();source=data['holdings.product'][0]
    january={'__start':datetime(2026,2,1)};period=(date(2026,1,1),date(2026,1,31))
    # Two days before activation are ineligible. A 100% benefit cannot exceed its eligible charge.
    assert money(planner.discount(data,source,'LOW',january,period,10))==money(10*29/31)
    before=planner.discount(data,source,'LOW',january,period,10)
    for offer in data['sales.offer']:
        if offer['key']=='UP':offer['amount']=19
    assert planner.discount(data,source,'LOW',january,period,10)==before
    february={'__start':datetime(2026,3,1)};period=(date(2026,2,1),date(2026,2,28))
    assert money(planner.discount(data,source,'HIGH',february,period,20))==money(5*26/28)
    assert planner.discount(data,source,'HIGH',{'__start':datetime(2026,2,1)},period,20)==0

def test_business_concession_has_no_consumer_marketing_promotion():
    spec,world,binding,data=source_data();data['people.person'][0]['segment']='business'
    planner=CommercialPromotions(spec,binding,world,KeyedRandom(world.seed));planner.plan_events(data)
    for event in planner.events.values():
        data['sales.purchase'].append({'key':event['order_id'],'owner':'C','created':event['created'],'completed':event['completed'],'status':'completed'})
        data['sales.item'].append({'key':event['item_id'],'purchase_id':event['order_id'],'product_id':'P','plan_id':event['new'],
            'action':'add' if event['kind']=='activation' else 'modify','status':'completed'})
    benefits=planner.select_benefits(data)
    assert benefits and all(row['promotion'] is None and row['percentage']==15 for row in benefits.values())

def test_event_selection_is_stable_under_row_rule_and_unrelated_catalog_reordering():
    spec,world,binding,data,first=planner_fixture();expected=first.select_benefits(data)
    for rows in data.values():rows.reverse()
    binding['parameters']['commercial_promotions']['rules'].reverse()
    data['sales.offer'].append({'key':'FUTURE','available':datetime(2030,1,1),'withdrawn':None,'plan_id':None,'amount':1,'percentage':None,'months':1})
    second=CommercialPromotions(spec,binding,world,KeyedRandom(world.seed));second.plan_events(data)
    assert set(first.events)==set(second.events)
    assert second.select_benefits(data)==expected

@pytest.mark.parametrize('change',['source_time','order_time','item_action','promotion_value','alteration_value','missing_benefit'])
def test_final_readback_rejects_late_mutation_without_repair(change):
    _,_,_,data,planner=planner_fixture();planner.validate_readback(data)
    if change=='source_time':data['holdings.product'][0]['began']+=timedelta(days=1)
    elif change=='order_time':data['sales.purchase'][0]['completed']+=timedelta(days=1)
    elif change=='item_action':data['sales.item'][0]['action']='delete'
    elif change=='promotion_value':data['sales.offer'][0]['percentage']=99
    elif change=='alteration_value':data['sales.alteration'][0]['percentage']=99
    elif change=='missing_benefit':data['sales.alteration'].pop()
    with pytest.raises(ValueError,match='commercial_promotions'):planner.validate_readback(data)

def test_full_native_fixture_generates_orders_alterations_and_matching_bill_discounts():
    spec,world,binding=fixture();world.volumes['people.person']['age_days']=[5,10];data=generate(spec,world,binding)
    assert data['sales.purchase'] and data['sales.item'] and data['sales.alteration']
    discounts=[row for row in data['finance.line'] if row.get('__meta',{}).get('commercial_discount_expected') is not None]
    assert discounts
    assert all(money(row['amount'])==money(row['__meta']['commercial_discount_expected']) for row in discounts)
    assert all(row['amount']<=0 for row in discounts)
    assert dataset_fingerprint(data)==dataset_fingerprint(generate(spec,world,binding))

def test_disabled_option_has_exact_frozen_baseline_fingerprint():
    spec,world,binding=fixture();del binding['parameters']['commercial_promotions']
    before=dataset_fingerprint(generate(spec,world,binding))
    assert before=='0c2a9f42b414707b1aed8bf9287583d26cbdf79f5891a9c1b9134459938770d4'
    binding['parameters']['commercial_promotions']=None
    assert dataset_fingerprint(generate(spec,world,binding))==before

def test_required_dependency_cannot_be_silently_omitted():
    spec,world,binding=fixture();planner=CommercialPromotions(spec,binding,world,KeyedRandom(world.seed))
    with pytest.raises(ValueError,match='dependency'):planner.check_order([table['name'] for table in reversed(spec['tables'])])


@pytest.mark.parametrize('change',['family','missing_rate','missing_currency','inactive_offering','inactive_customer'])
def test_activation_requires_explicit_family_rate_and_completed_time_eligibility(change):
    _,_,_,data,planner=planner_fixture()
    event=next(event for event in planner.events.values() if event['kind']=='activation')
    if change=='family':data['catalog.plan'][0]['family']='fixed'
    elif change=='missing_rate':data['catalog.rate'].pop(0)
    elif change=='missing_currency':data['catalog.rate'][0]['currency']=None
    elif change=='inactive_offering':data['catalog.plan'][0]['withdrawn']=event['completed']
    elif change=='inactive_customer':data['people.person'][0]['closed']=event['completed']
    assert all(benefit['event']!=event['id'] for benefit in planner.select_benefits(data).values())

@pytest.mark.parametrize('change',['non_object','table_type','column_type','preset_type','events_type','families_missing','families_type','probability','duration','unknown_mapping','catalog_date'])
def test_malformed_configuration_fails_with_parameter_diagnostic(change):
    spec,world,binding=fixture();cfg=binding['parameters']['commercial_promotions']
    if change=='non_object':binding['parameters']['commercial_promotions']=[]
    elif change=='table_type':cfg['source']['table']=[]
    elif change=='column_type':cfg['source']['start']=[]
    elif change=='preset_type':cfg['item']['preset']=[]
    elif change=='events_type':cfg['rules'][0]['events']=[[]]
    elif change=='families_missing':del cfg['rules'][0]['families']
    elif change=='families_type':cfg['rules'][0]['families']=[[]]
    elif change=='probability':cfg['rules'][0]['acceptance']=float('nan')
    elif change=='duration':cfg['rules'][2]['concession']['months']=0
    elif change=='unknown_mapping':cfg['source']['unexpected']='began'
    elif change=='catalog_date':cfg['catalog_offers'][0]['available']=[]
    with pytest.raises(ValueError,match='commercial_promotions'):
        CommercialPromotions(spec,binding,world,KeyedRandom(world.seed))

@pytest.mark.parametrize('change',['missing_discount','duplicate_discount','amount','missing_charge','charge_amount','period','issue'])
def test_final_public_bill_readback_reconstructs_schedule_and_membership(change):
    _,_,_,data,planner=planner_fixture();source=data['holdings.product'][0]
    invoice={'key':'B','issued':datetime(2026,2,1),'period_start':date(2026,1,1),'period_end':date(2026,1,31),'__start':datetime(2026,2,1)}
    data['finance.invoice']=[invoice]
    charge={'key':'L','invoice_id':'B','product_id':'P','kind':'recurring','amount':10}
    discount={'key':'D','invoice_id':'B','product_id':'P','kind':'discount','amount':-float(money(10*29/31))}
    data['finance.line']=[charge,discount]
    planner.register_bill(data,source,'LOW',invoice,{'__preset':charge},'discount')
    planner.validate_readback(data)
    if change=='missing_discount':data['finance.line'].remove(discount)
    elif change=='duplicate_discount':data['finance.line'].append({**discount,'key':'D2'})
    elif change=='amount':discount['amount']=-1
    elif change=='missing_charge':data['finance.line'].remove(charge)
    elif change=='charge_amount':charge['amount']=11
    elif change=='period':invoice['period_start']=date(2026,1,2)
    elif change=='issue':invoice['issued']+=timedelta(days=1)
    with pytest.raises(ValueError,match='commercial_promotions'):
        planner.validate_readback(data)


def test_native_fixed_and_percentage_benefits_reconcile_public_bill_tax_and_total():
    spec,world,binding=fixture();world.volumes['people.person']['age_days']=[5,10]
    cfg=binding['parameters']['commercial_promotions']
    binding['parameters']['segment_mix']={'consumer':.5,'business':.5,'enterprise':0}
    cfg['catalog_offers'][0].update({'amount':5,'percentage':None,'months':3})
    data=generate(spec,world,binding)
    assert any(row['amount'] is not None for row in data['sales.alteration'])
    assert any(row['percentage'] is not None for row in data['sales.alteration'])
    invoices={row['key']:row for row in data['finance.invoice']}
    for key,invoice in invoices.items():
        lines=[row for row in data['finance.line'] if row['invoice_id']==key]
        net=sum((money(row['amount']) for row in lines if row['kind']!='tax'),money(0))
        tax=sum((money(row['amount']) for row in lines if row['kind']=='tax'),money(0))
        assert money(invoice['tax'])==tax
        assert money(invoice['total'])==money(net+tax)
        assert abs(tax-money(max(0,net)*money(.1)))<=money(.01)  # Existing float tax rounding.


@pytest.mark.parametrize('change',['offering_end','customer_end','rate_end','rate_currency','rate_downgrade'])
def test_completion_rechecks_eligibility_after_the_activation_or_upgrade(change):
    _,_,_,data,planner=planner_fixture([24,24])
    event=next(event for event in planner.events.values() if event['kind']=='upgrade')
    between=event['time']+timedelta(hours=12)
    if change=='offering_end':data['catalog.plan'][1]['withdrawn']=between
    elif change=='customer_end':data['people.person'][0]['closed']=between
    elif change=='rate_end':data['catalog.rate'][1]['withdrawn']=between
    else:
        data['catalog.rate'][1]['withdrawn']=between
        rate={**data['catalog.rate'][1],'key':'R-LATER','available':between,'withdrawn':None}
        if change=='rate_currency':rate['currency']='EUR'
        elif change=='rate_downgrade':rate['amount']=5
        data['catalog.rate'].append(rate)
    assert all(benefit['event']!=event['id'] for benefit in planner.select_benefits(data).values())


def test_unconfigured_family_retains_legacy_scope_and_no_causal_events():
    spec,world,binding,data=source_data()
    for offering in data['catalog.plan']:offering['family']='device'
    planner=CommercialPromotions(spec,binding,world,KeyedRandom(world.seed))
    assert not planner.scoped(data,data['holdings.product'][0])
    assert not planner.plan_events(data)
    assert planner.discount(data,data['holdings.product'][0],'HIGH',{},None,20) is None

@pytest.mark.parametrize('name',['catalog.plan','sales.purchase','sales.offer'])
def test_ambiguous_public_identity_is_rejected(name):
    _,_,_,data,planner=planner_fixture()
    data[name].append(deepcopy(data[name][0]))
    with pytest.raises(ValueError,match='commercial_promotions'):
        planner.validate_readback(data)
