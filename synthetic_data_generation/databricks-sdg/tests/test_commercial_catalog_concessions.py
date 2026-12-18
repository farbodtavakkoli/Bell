"""Public catalog-backed concessions obey the same historical rules as promotions."""
from copy import deepcopy
from datetime import datetime,timedelta
import pytest
from promotion_fixture import fixture,source_data
from public_history_audit import audit_public
from telco_synthetic_data_framework.commercial_promotions import CommercialPromotions
from telco_synthetic_data_framework.effects import apply_matches,validate_history_match_readback
from telco_synthetic_data_framework.generate import KeyedRandom,generate
from telco_synthetic_data_framework.packs import Packs


def configure(spec,binding):
    cfg=binding['parameters']['commercial_promotions']
    cfg['rules'][2]['concession']['catalog_id']='NEGOTIATED-BUSINESS'
    cfg['catalog_offers'].append({'key':'NEGOTIATED-BUSINESS','plan_id':None,'available':'2020-01-01T00:00:00',
        'withdrawn':None,'amount':None,'percentage':15,'months':6})
    binding['effects'].append({'type':'match','table':'sales.alteration','column':'offer_id',
        'attribute':'plan_id','by':'holdings.version.plan_id','same_value':True,
        'history_match':{'source':'product_id','entity':'product_id','start':'began','end':'ended',
            'time_column':'began','target_interval':{'start':'available','end':'withdrawn'},
            'allow_null_attribute':True,'unmatched':'null'}})


def public_fixture():
    spec,world,binding,data=source_data();configure(spec,binding)
    data['people.person'][0]['segment']='business'
    offer=binding['parameters']['commercial_promotions']['catalog_offers'][-1]
    data['sales.offer'].append({**offer,'available':datetime(2020,1,1)})
    planner=CommercialPromotions(spec,binding,world,KeyedRandom(world.seed));planner.plan_events(data)
    for event in planner.events.values():
        data['sales.purchase'].append({'key':event['order_id'],'owner':'C','created':event['created'],
            'completed':event['completed'],'status':'completed'})
        data['sales.item'].append({'key':event['item_id'],'purchase_id':event['order_id'],'product_id':'P',
            'plan_id':event['new'],'action':'add' if event['kind']=='activation' else 'modify','status':'completed'})
    planner.expected=planner.select_benefits(data)
    for key,benefit in planner.expected.items():
        data['sales.alteration'].append({'key':key,'product_id':'P','offer_id':benefit['promotion'],
            'began':benefit['start'],'ended':benefit['end'],'amount':benefit['amount'],
            'percentage':benefit['percentage'],'kind':'discount','__meta':{'commercial_event':benefit['event']}})
    return spec,world,binding,data,planner


def test_negotiated_reference_passes_actual_public_history_audit():
    spec,_,binding,data,planner=public_fixture()
    assert planner.expected and all(v['promotion']=='NEGOTIATED-BUSINESS' for v in planner.expected.values())
    proof=audit_public(data,spec,binding)
    assert proof['passed'] and proof['historical_matches'][0]['selected']==len(planner.expected)
    planner.validate_readback(data)


@pytest.mark.parametrize('change',['wrong_segment','wrong_time','missing_catalog','terms_mutation','wrong_offering'])
def test_negotiated_reference_requires_segment_catalog_time_and_exact_terms(change):
    spec,world,binding,data,planner=public_fixture();offer=data['sales.offer'][-1]
    if change=='wrong_segment':data['people.person'][0]['segment']='consumer'
    elif change=='wrong_time':offer['available']=datetime(2030,1,1)
    elif change=='missing_catalog':data['sales.offer'].pop()
    elif change=='terms_mutation':offer['percentage']=16
    else:offer['plan_id']='UNDECLARED'
    if change=='terms_mutation':
        with pytest.raises(ValueError,match='negotiated concession terms'):planner.select_benefits(data)
    else:
        assert all(v['promotion']!='NEGOTIATED-BUSINESS' for v in planner.select_benefits(data).values())
    with pytest.raises(ValueError,match='commercial_promotions'):planner.validate_readback(data)
    if change in {'wrong_time','missing_catalog','wrong_offering'}:assert not audit_public(data,spec,binding)['passed']


@pytest.mark.parametrize('change',['missing_literal','wrong_terms','consumer_identity','empty_identity','non_string_identity'])
def test_concession_declaration_requires_distinct_exact_literal_catalog(change):
    spec,world,binding,_=source_data();configure(spec,binding)
    cfg=binding['parameters']['commercial_promotions']
    if change=='missing_literal':cfg['catalog_offers'].pop()
    elif change=='wrong_terms':cfg['catalog_offers'][-1]['months']=5
    elif change=='consumer_identity':cfg['rules'][2]['concession']['catalog_id']='FREE'
    elif change=='empty_identity':cfg['rules'][2]['concession']['catalog_id']=''
    else:cfg['rules'][2]['concession']['catalog_id']=[]
    with pytest.raises(ValueError,match='commercial_promotions'):CommercialPromotions(spec,binding,world,KeyedRandom(world.seed))


@pytest.mark.parametrize('change',['valid','wrong_reference','changed_time','null_reference'])
def test_builtin_history_readback_validates_protected_commercial_rows(change):
    spec,world,binding,data,planner=public_fixture()
    packs=Packs(binding,spec);packs.commercial_promotions=planner
    apply_matches(packs,data,KeyedRandom(world.seed))
    assert len(packs._history_match_event_context[1])==len(data['sales.alteration'])
    validate_history_match_readback(packs,data)
    row=data['sales.alteration'][0]
    if change=='wrong_reference':row['offer_id']='UNDECLARED'
    elif change=='changed_time':row['began']+=timedelta(hours=1)
    elif change=='null_reference':row['offer_id']=None
    if change=='valid':validate_history_match_readback(packs,data)
    else:
        with pytest.raises(ValueError,match='history_match'):validate_history_match_readback(packs,data)


def test_normal_generation_preserves_consumer_and_negotiated_public_history():
    spec,world,binding=fixture();configure(spec,binding)
    world.volumes['people.person']['age_days']=[5,10]
    binding['parameters']['segment_mix']={'consumer':.5,'business':.5,'enterprise':0}
    data=generate(spec,world,binding)
    assert any(row['offer_id']=='NEGOTIATED-BUSINESS' for row in data['sales.alteration'])
    assert any(row['offer_id'] in {'FREE','UP'} for row in data['sales.alteration'])
    assert audit_public(data,spec,binding)['passed']
