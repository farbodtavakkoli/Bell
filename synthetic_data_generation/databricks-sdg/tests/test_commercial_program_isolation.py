"""Managed program IDs cannot become unrelated generic enrollments."""
from copy import deepcopy
from datetime import datetime,timedelta
import pytest
from promotion_fixture import source_data,fixture
from test_commercial_catalog_concessions import configure,public_fixture
from public_history_audit import audit_public
from telco_synthetic_data_framework.commercial_promotions import CommercialPromotions
from telco_synthetic_data_framework.effects import apply_matches,validate_history_match_readback
from telco_synthetic_data_framework.generate import KeyedRandom,generate
from telco_synthetic_data_framework.packs import Packs


def generic_fixture():
    spec,world,binding,data=source_data();configure(spec,binding)
    for offering in data['catalog.plan']:offering['family']='device'
    row={'key':'GENERIC','product_id':'P','offer_id':'FREE','began':datetime(2026,1,3),
        'ended':datetime(2026,1,31),'amount':None,'percentage':5,'kind':'discount'}
    return spec,world,binding,data,row


@pytest.mark.parametrize('legacy',['valid','missing','future','expired','wrong_offering'])
def test_generic_enrollment_uses_only_unowned_historically_eligible_catalog(legacy):
    spec,world,binding,data,row=generic_fixture()
    if legacy!='missing':
        offer={'key':'LEGACY','plan_id':'LOW','available':datetime(2020,1,1),'withdrawn':None,
            'amount':None,'percentage':5,'months':1}
        if legacy=='future':offer['available']=datetime(2030,1,1)
        elif legacy=='expired':offer['withdrawn']=datetime(2026,1,1)
        elif legacy=='wrong_offering':offer['plan_id']='HIGH'
        data['sales.offer'].append(offer)
    planner=CommercialPromotions(spec,binding,world,KeyedRandom(world.seed));packs=Packs(binding,spec)
    keep=planner.prepare_generated_row('sales.alteration',row,data,packs)
    assert keep==(legacy=='valid')
    if keep:
        assert row['offer_id']=='LEGACY'
        data['sales.alteration']=[row];apply_matches(packs,data,KeyedRandom(world.seed))
        assert row['offer_id']=='LEGACY'
        validate_history_match_readback(packs,data)
        assert audit_public(data,spec,binding)['passed']


@pytest.mark.parametrize('change',['segment','family','unbacked_key'])
def test_final_readback_rejects_every_unbacked_managed_program_reference(change):
    spec,world,binding,data,planner=public_fixture()
    if change=='segment':data['people.person'][0]['segment']='consumer'
    elif change=='family':
        for row in data['catalog.plan']:row['family']='device'
    else:data['sales.alteration'][0]['key']='GENERIC'
    with pytest.raises(ValueError,match='commercial_promotions'):planner.validate_readback(data)


@pytest.mark.parametrize('change',['missing_rate','completion_rate_gap','completion_offering_end','completion_customer_end'])
def test_completed_order_is_not_planned_without_completion_eligibility(change):
    spec,world,binding,data=source_data();binding['parameters']['commercial_promotions']['completion_hours']=[24,24]
    activation=data['holdings.product'][0]['began']
    if change=='missing_rate':data['catalog.rate'].pop(0)
    elif change=='completion_rate_gap':data['catalog.rate'][0]['withdrawn']=activation+timedelta(hours=12)
    elif change=='completion_offering_end':data['catalog.plan'][0]['withdrawn']=activation+timedelta(hours=12)
    else:data['people.person'][0]['closed']=activation+timedelta(hours=12)
    planner=CommercialPromotions(spec,binding,world,KeyedRandom(world.seed))
    assert not any(event['kind']=='activation' for event in planner.plan_events(data).values())


def test_normal_generation_does_not_enroll_unconfigured_products_in_managed_programs():
    spec,world,binding=fixture();configure(spec,binding)
    for rule in binding['parameters']['commercial_promotions']['rules']:rule['families']=['unconfigured']
    world.volumes['sales.alteration']['mean']=1
    data=generate(spec,world,binding)
    assert data['holdings.product'] and data['sales.offer']
    assert not data['sales.alteration']
    assert audit_public(data,spec,binding)['passed']


def test_no_reserved_program_ids_leaves_generic_row_unchanged():
    spec,world,binding,data=source_data();cfg=binding['parameters']['commercial_promotions']
    cfg['catalog_offers']=[];cfg['rules']=[cfg['rules'][2]]
    planner=CommercialPromotions(spec,binding,world,KeyedRandom(world.seed));row={'key':'LEGACY','offer_id':None}
    assert planner.prepare_generated_row('sales.alteration',row,data,Packs(binding,spec))
    assert row=={'key':'LEGACY','offer_id':None}
