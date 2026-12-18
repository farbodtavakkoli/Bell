"""Mapped catalog quantities and validity for unfinished commercial proposals."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path

import pytest

from test_commercial_funnel import source_data, fixture as funnel_fixture, published
from promotion_fixture import row
from telco_synthetic_data_framework.commercial_funnel import CommercialFunnel
from telco_synthetic_data_framework.commercial_promotions import CommercialPromotions
from telco_synthetic_data_framework.generate import KeyedRandom, generate

FIELDS = {'offering':'candidate_plan','quantity':'units','unit':'measure',
          'unit_monthly':'unit_monthly','unit_one_time':'unit_install'}


def configure(spec, binding):
    quote = next(t for t in spec['tables'] if t['name']=='outreach.quote')
    quote['columns'].extend([
        {'name':name,'type':kind,'nullable':True,'role':role}
        for name,kind,role in [('candidate_plan','string','foreign_key'),('units','int','other'),
                              ('measure','string','category'),('unit_monthly','decimal(12,2)','amount'),
                              ('unit_install','decimal(12,2)','amount')]])
    quote['foreign_keys'].append({'columns':['candidate_plan'],'references_table':'catalog.plan','references_columns':['key']})
    plan=next(t for t in spec['tables'] if t['name']=='catalog.plan')
    plan['columns'].extend([{'name':'audience','type':'string','nullable':True,'role':'category'},
                            {'name':'saleable','type':'boolean','nullable':True,'role':'category'}])
    binding['parameters']['commercial_funnel']['proposed_deals']={
        'fields':dict(FIELDS),'one_time_value':'one_time',
        'offering_eligibility':{'start':'available','end':'withdrawn','where':{'saleable':[True]},
                                'customer_match':{'segment':'audience'}},
        'segments':{
            'consumer':{'valid_days':[60,120],'deals':[{'families':['mobile'],'quantity':[2,10],'unit':'line','weight':1}]},
            'business':{'valid_days':[90,180],'deals':[{'families':['mobile'],'quantity':[40,100],'unit':'site','weight':1}]}}}
    return binding['parameters']['commercial_funnel']['proposed_deals']


def setup(seed=34, segment='business', count=30):
    spec,world,binding,data=source_data();configure(spec,binding)
    for offer in data['catalog.plan']:
        offer.update(audience=segment,saleable=True)
    data['people.person'][0]['segment']=segment
    early=datetime(2020,1,1)
    data['catalog.rate'].extend(row('OT-'+offer['key'],early,plan_id=offer['key'],
        amount=7.5,kind='one_time',currency='USD',period=None,available=early,withdrawn=None)
        for offer in data['catalog.plan'])
    rng=KeyedRandom(seed);base=CommercialPromotions(spec,binding,world,rng)
    funnel=CommercialFunnel(spec,binding,world,rng,base)
    funnel.count=lambda *args:count
    funnel.plan(data)
    data['outreach.quote']=published(funnel.quote_rows(data))
    return spec,world,binding,data,funnel


def proposals(data):
    return [q for q in data['outreach.quote'] if q['key'].startswith('CF-NQ-')]


def test_alternate_schema_proposals_expose_catalog_quantities_and_exact_totals():
    _,world,_,data,f=setup()
    assert proposals(data)
    for quote in proposals(data):
        assert 40<=quote['units']<=100 and quote['measure']=='site'
        offer=f.base.index(data,'catalog.plan')[quote['candidate_plan']]
        assert offer['audience']=='business' and offer['saleable']
        monthly,one_time=f.deals.prices(data,offer['key'],quote['created'])
        assert quote['unit_monthly']==float(monthly)
        assert quote['unit_install']==7.5
        assert quote['monthly']==float(monthly*quote['units'])
        assert quote['one_time']==7.5*quote['units']
        assert 90<=(quote['expires']-quote['created'].date()).days<=180
        assert quote['state']!='accepted' and quote['created']<=world.end_ts
    assert len({q['units'] for q in proposals(data)})>1
    assert len({q['expires']-q['created'].date() for q in proposals(data)})>1


def test_segment_specific_deal_sizes_and_validity_are_assumptions_not_quotas():
    *_,consumer,_=setup(segment='consumer')
    *_,business,_=setup(segment='business')
    assert max(q['units'] for q in proposals(consumer))<min(q['units'] for q in proposals(business))
    assert any(q['created']<datetime(2026,2,1) and q['state']=='pending' for q in proposals(business))
    assert any(q['state']=='rejected' for q in proposals(business))


@pytest.mark.parametrize('change',['wrong_segment','withdrawn','future_offer','not_saleable','missing_recurring','unknown_period',
                                    'ambiguous_recurring','ambiguous_one_time','wrong_currency','negative_one_time'])
def test_unsupported_catalog_evidence_cannot_produce_a_proposal(change):
    _,_,_,data,f=setup()
    f.events={}
    for offer in data['catalog.plan']:
        if change=='wrong_segment':offer['audience']='consumer'
        elif change=='withdrawn':offer['withdrawn']=datetime(2025,1,1)
        elif change=='future_offer':offer['available']=datetime(2027,1,1)
        elif change=='not_saleable':offer['saleable']=False
    if change=='missing_recurring':data['catalog.rate']=[r for r in data['catalog.rate'] if r['kind']=='one_time']
    elif change=='unknown_period':
        for r in data['catalog.rate']:
            if r['kind']=='recurring':r['period']='week'
    elif change in {'ambiguous_recurring','ambiguous_one_time'}:
        kind='recurring' if change=='ambiguous_recurring' else 'one_time'
        data['catalog.rate'] += [{**r,'key':'DUP-'+r['key']} for r in data['catalog.rate'] if r['kind']==kind]
    elif change in {'wrong_currency','negative_one_time'}:
        for r in data['catalog.rate']:
            if r['kind']=='one_time':r['currency']='EUR' if change=='wrong_currency' else r['currency'];r['amount']=-1 if change=='negative_one_time' else r['amount']
    assert not [q for q in published(f.quote_rows(data)) if q['key'].startswith('CF-NQ-')]


def test_unrestricted_scope_and_absent_one_time_price_are_explicit():
    _,_,_,data,f=setup()
    for offer in data['catalog.plan']:offer['audience']=None
    data['catalog.rate']=[r for r in data['catalog.rate'] if r['kind']=='recurring']
    quotes=[q for q in published(f.quote_rows(data)) if q['key'].startswith('CF-NQ-')]
    assert quotes and all(q['unit_install']==q['one_time']==0 for q in quotes)


def test_future_catalog_prices_do_not_leak_into_earlier_proposals():
    _,_,_,data,f=setup()
    when=datetime(2026,1,15);owner=data['people.person'][0]
    before=f.deals.propose(data,owner,when,'C',0)
    data['catalog.rate'] += [{**r,'key':'FUTURE-'+r['key'],'available':datetime(2026,2,1),'amount':999} for r in data['catalog.rate']]
    assert f.deals.propose(data,owner,when,'C',0)==before


def test_yearly_unit_price_is_normalized_before_quantity_extension():
    _,_,_,data,f=setup()
    for rate in data['catalog.rate']:
        if rate['kind']=='recurring':rate['period']='year'
    for q in published(f.quote_rows(data)):
        if q['key'].startswith('CF-NQ-'):
            assert q['monthly']==round(q['unit_monthly']*q['units'],2)
            assert q['unit_monthly'] in {.83,1.67}


def test_reordering_and_replay_are_deterministic_and_leave_inputs_untouched():
    _,_,_,data,f=setup()
    before=deepcopy(data)
    first=published(f.quote_rows(data))
    assert data==before
    for rows in data.values():rows.reverse()
    second=published(f.quote_rows(data))
    assert sorted(first,key=lambda r:r['key'])==sorted(second,key=lambda r:r['key'])


@pytest.mark.parametrize('change',['quote_quantity','quote_total','offer_segment','offer_family','price','owner_segment'])
def test_public_readback_rejects_changed_proposal_or_catalog_evidence(change):
    _,_,_,data,f=setup()
    proposal=proposals(data)[0]
    if change=='quote_quantity':proposal['units']+=1
    elif change=='quote_total':proposal['monthly']+=1
    elif change=='offer_segment':f.base.index(data,'catalog.plan')[proposal['candidate_plan']]['audience']='consumer'
    elif change=='offer_family':f.base.index(data,'catalog.plan')[proposal['candidate_plan']]['family']='extra'
    elif change=='price':
        for r in data['catalog.rate']:
            if r['plan_id']==proposal['candidate_plan'] and r['kind']=='recurring':r['amount']+=1
    else:data['people.person'][0]['segment']='consumer'
    # Proposal-only source evidence is independently checked. Public output fields
    # are also covered by the funnel's unchanged expected-field validation.
    if change.startswith('quote'):
        with pytest.raises(ValueError,match='commercial_funnel'):f.validate_readback(data)
    else:
        with pytest.raises(ValueError,match='proposed_deals'):f.deals.validate_readback(data)


@pytest.mark.parametrize('change',['unknown','fields','duplicate','nonnull','missing_fk','quantity','days','weight','kind','scope','match_type','unit','segment'])
def test_invalid_mapping_and_assumptions_fail_before_generation(change):
    spec,world,binding,_=source_data();cfg=configure(spec,binding)
    quote=next(t for t in spec['tables'] if t['name']=='outreach.quote')
    deal=cfg['segments']['business']['deals'][0]
    if change=='unknown':cfg['arbitrary']=1
    elif change=='fields':cfg['fields']['quantity']='missing'
    elif change=='duplicate':cfg['fields']['quantity']=cfg['fields']['offering']
    elif change=='nonnull':next(c for c in quote['columns'] if c['name']=='units')['nullable']=False
    elif change=='missing_fk':quote['foreign_keys']=[k for k in quote['foreign_keys'] if k['columns']!=['candidate_plan']]
    elif change=='quantity':deal['quantity']=[0,50]
    elif change=='days':cfg['segments']['business']['valid_days']=[180,60]
    elif change=='weight':deal['weight']=float('nan')
    elif change=='kind':cfg['one_time_value']='recurring'
    elif change=='scope':cfg['offering_eligibility']['start']='family'
    elif change=='match_type':cfg['offering_eligibility']['customer_match']={'segment':'saleable'}
    elif change=='unit':deal['unit']=''
    elif change=='segment':cfg['segments']['unmapped']=cfg['segments']['business']
    rng=KeyedRandom(34);base=CommercialPromotions(spec,binding,world,rng)
    with pytest.raises(ValueError,match='proposed_deals'):CommercialFunnel(spec,binding,world,rng,base)


def test_accepted_quotes_retain_original_values_and_do_not_claim_proposed_quantities():
    spec,world,binding,data,f=setup()
    active=[q for q in data['outreach.quote'] if q['state']=='accepted']
    binding['parameters']['commercial_funnel'].pop('proposed_deals')
    rng=KeyedRandom(34);base=CommercialPromotions(spec,binding,world,rng)
    legacy=CommercialFunnel(spec,binding,world,rng,base);legacy.plan(data)
    baseline=[q for q in published(legacy.quote_rows(data)) if q['state']=='accepted']
    clean=lambda rows:[{k:v for k,v in q.items() if k not in {*FIELDS.values(),'__meta'}} for q in rows]
    assert clean(active)==clean(baseline)
    assert all(all(q[k] is None for k in FIELDS.values()) for q in active)


def test_absent_and_null_option_have_identical_legacy_native_output():
    from telco_synthetic_data_framework.text2sql import dataset_fingerprint
    spec,world,binding=funnel_fixture();world.customers=3;world.volumes['people.person']['rows']=3
    first=generate(spec,world,binding)
    binding['parameters']['commercial_funnel']['proposed_deals']=None
    assert dataset_fingerprint(first)==dataset_fingerprint(generate(spec,world,binding))


def test_small_native_pipeline_preserves_completed_sales_and_marketing():
    spec,world,binding=funnel_fixture();configure(spec,binding)
    world.customers=4;world.volumes['people.person']['rows']=4
    world.volumes['people.person']['age_days']=[0,0]
    scope=binding['parameters']['commercial_funnel']['proposed_deals']['offering_eligibility']
    scope.update(where={},customer_match={})
    binding['parameters']['commercial_funnel']['quotes_per_customer_year']=30
    result=generate(spec,world,binding)
    again=generate(spec,world,binding)
    from telco_synthetic_data_framework.text2sql import dataset_fingerprint
    assert dataset_fingerprint(result)==dataset_fingerprint(again)
    assert proposals(result)
    for q in proposals(result):assert q['monthly']==round(q['unit_monthly']*q['units'],2)
    baseline_binding=deepcopy(binding);baseline_binding['parameters']['commercial_funnel'].pop('proposed_deals')
    baseline=generate(spec,world,baseline_binding)
    for table in result:
        if table not in {'outreach.quote'}:
            assert result[table]==baseline[table],table
    accepted=lambda rows:[{k:v for k,v in q.items() if k not in {*FIELDS.values(),'__meta'}} for q in rows if q['state']=='accepted']
    assert accepted(result['outreach.quote'])==accepted(baseline['outreach.quote'])
