"""Paid holding history uses admitted core exposure and public rate availability."""
from copy import deepcopy
from datetime import datetime,timedelta
import pytest
from test_commercial_funnel import source_data
from telco_synthetic_data_framework.commercial_funnel import CommercialFunnel
from telco_synthetic_data_framework.commercial_promotions import CommercialPromotions
from telco_synthetic_data_framework.generate import KeyedRandom


def fixture(mode='core_activation'):
    spec,world,binding,data=source_data()
    cfg=binding['parameters']['commercial_funnel']['attachments'];cfg['annual_hazard']=1.4
    if mode is not None:cfg['exposure_start']=mode
    rng=KeyedRandom(5);base=CommercialPromotions(spec,binding,world,rng)
    funnel=CommercialFunnel(spec,binding,world,rng,base)
    core={'__parent':data['people.person'][0],'__start':datetime(2020,1,1),'__end':None,
          '__i':'core','__preset':{'plan_id':'LOW'}}
    return spec,world,binding,data,funnel,core


def attach(case):
    return case[4].attach([case[5]],case[3],{'references_table':'people.person'})


def test_historical_exposure_produces_real_paid_holding_before_reporting_window():
    f=fixture();rows=attach(f);assert len(rows)==2
    new=rows[-1];assert f[5]['__start']<new['__start']<f[1].start_ts
    assert new['__preset']['began']==new['__start'] and new['__preset']['plan_id']=='EXTRA'
    assert f[4].base.rate(f[3],'EXTRA',new['__start'])[0]>0
    assert attach(fixture())==rows


def test_historical_purchase_is_stable_when_only_the_reporting_window_moves():
    first=fixture();second=fixture();second[1].start+=timedelta(days=30);second[1].end+=timedelta(days=30)
    assert attach(first)==attach(second)


def test_omitted_mode_is_exactly_the_existing_window_mode():
    assert attach(fixture(None))==attach(fixture('window'))
    assert all(row['__start']>=fixture('window')[1].start_ts for row in attach(fixture('window'))[1:])


def test_exposure_pauses_when_positive_public_recurring_price_is_unavailable():
    f=fixture();f[3]['catalog.rate']=[row for row in f[3]['catalog.rate']if row['plan_id']!='EXTRA']
    assert attach(f)==[f[5]]
    f=fixture();extra=next(row for row in f[3]['catalog.rate']if row['plan_id']=='EXTRA')
    extra['available']=datetime(2025,1,1)
    rows=attach(f);assert len(rows)==2 and rows[-1]['__start']>=extra['available']
    f=fixture();extra=next(row for row in f[3]['catalog.rate']if row['plan_id']=='EXTRA')
    extra['amount']=0
    assert attach(f)==[f[5]]


def test_interval_union_avoids_rate_gaps_ambiguity_and_double_counting():
    f=fixture();rates=f[3]['catalog.rate'];extra=next(row for row in rates if row['plan_id']=='EXTRA')
    extra.update(available=datetime(2020,1,1),withdrawn=datetime(2021,1,1))
    later=deepcopy(extra);later.update(key='LATER',available=datetime(2022,1,1),withdrawn=None);rates.append(later)
    expected=[(datetime(2020,1,1),datetime(2021,1,1)),(datetime(2022,1,1),datetime(2026,1,1))]
    run=lambda:f[4].attachment_intervals(f[3],f[4].base.index(f[3],'catalog.plan'),datetime(2020,1,1),datetime(2026,1,1),['extra'])
    assert run()==expected
    duplicate=deepcopy(later);duplicate['key']='AMBIGUOUS';rates.append(duplicate)
    assert run()==expected[:1]


def test_admitted_relationship_start_and_end_remain_authoritative():
    f=fixture();admit=lambda row:{'start':datetime(2025,1,1),'end':datetime(2025,12,31),'references':{'account':'OWNED'}}
    rows=f[4].attach([f[5]],f[3],{'references_table':'people.person'},admit)
    assert len(rows)==2
    assert datetime(2025,1,1)<=rows[-1]['__start']<datetime(2025,12,31)
    assert rows[-1]['__end']==datetime(2025,12,31) and rows[-1]['__preset']['account']=='OWNED'


@pytest.mark.parametrize('mode',['unknown',False,1,[],None])
def test_invalid_exposure_mode_fails_before_generation(mode):
    spec,world,binding,data=source_data();binding['parameters']['commercial_funnel']['attachments']['exposure_start']=mode
    base=CommercialPromotions(spec,binding,world,KeyedRandom(5))
    with pytest.raises(ValueError,match='exposure_start'):CommercialFunnel(spec,binding,world,KeyedRandom(5),base)
