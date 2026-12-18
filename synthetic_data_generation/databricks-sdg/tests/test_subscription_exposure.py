"""Native cancellation exposure without telecom names or target tenure slopes."""
from copy import deepcopy
from datetime import date, datetime
from pathlib import Path
import runpy

import pytest

from telco_synthetic_data_framework.generate import World, KeyedRandom, generate
from telco_synthetic_data_framework.packs import Packs
from telco_synthetic_data_framework.spec import complete_spec
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.subscription_exposure import admitted_cancellation


def case(mode=None,count=1000):
    spec=complete_spec(spec_from_ddl("""
      CREATE TABLE people.member (key STRING PRIMARY KEY, began TIMESTAMP NOT NULL,
        ended TIMESTAMP, state STRING NOT NULL);
      CREATE TABLE holdings.connection (key STRING PRIMARY KEY,
        owner STRING NOT NULL REFERENCES people.member(key), began TIMESTAMP NOT NULL,
        ended TIMESTAMP, state STRING NOT NULL);
    """,name='mapped-exposure'))
    for table in spec['tables']:
        for c in table['columns']:
            if c['name']=='began':c['role']='start_time'
            if c['name']=='ended':c['role']='end_time'
            if c['name']=='state':c.update(role='status',allowed_values=['active','closed'])
    binding={'concepts':{
        'customer':{'table':'people.member','columns':{'id':'key','start':'began','end':'ended','status':'state'}},
        'subscription':{'table':'holdings.connection','columns':{'id':'key','customer':'owner','start':'began','end':'ended','status':'state'}}},
        'parameters':{'subscriptions_per_customer':1,'extra_line_cancel_share':.5,
                      'segment_profiles':{'consumer':{'subscriptions':1,'churn':1,'autopay':1,'plan_tier_preference':0}}}}
    if mode is not None:binding['parameters']['subscription_cancellation_exposure']=mode
    world=World(seed=5,start=date(2026,1,1),end=date(2026,3,31),customers=count,
        churn_share=0,net_growth_share=1,volumes={'people.member':{'rows':count},
        'holdings.connection':{'per':'people.member','mean':1}})
    return spec,binding,world


def plans(start,mode,count=10000):
    spec,binding,world=case(mode,count);packs=Packs(binding,spec);rng=KeyedRandom(5)
    packs._rng=rng
    data={'people.member':[{'key':str(i),'__start':start,'__end':None,'__meta':{}} for i in range(count)]}
    packs._data=data
    rows=packs._subscription(data,world,rng)
    if mode:
        for row in rows:row['__end']=admitted_cancellation(packs,row,row['__start'],None,world,rng)
    return rows


def test_same_native_draws_receive_only_their_actual_active_time():
    full=plans(datetime(2025,1,1),None);last=plans(datetime(2026,3,31),None)
    old=lambda rows:{r['__i'] for r in rows if r['__end'] is not None}
    # Reproduce the defect: a one-day line had exactly the same selected set.
    assert old(full)==old(last) and len(old(full))==1919
    corrected_full=plans(datetime(2025,1,1),'admitted_time')
    corrected_last=plans(datetime(2026,3,31),'admitted_time')
    assert old(corrected_full)==old(full)
    assert [r['__end'] for r in corrected_full]==[r['__end'] for r in full]
    assert 0<len(old(corrected_last))<len(old(corrected_full))/30
    assert old(corrected_last)<old(last)
    assert all(r['__end'] is None or r['__start']<=r['__end']<=datetime(2026,3,31,23,59,59) for r in corrected_last)


def test_native_public_rows_use_routed_activation_and_retain_owned_lifecycles():
    spec,binding,world=case(count=3000)
    before=generate(spec,world,binding)
    binding['parameters']['subscription_cancellation_exposure']='admitted_time'
    after=generate(spec,world,binding)
    assert after==generate(spec,world,binding)
    assert before['people.member']==after['people.member']
    old={r['key']:r for r in before['holdings.connection']}
    new={r['key']:r for r in after['holdings.connection']}
    assert old.keys()==new.keys() and len(new)==3000
    owners={r['key']:r for r in after['people.member']}
    months={m:[] for m in [1,2,3]}
    for key,row in new.items():
        owner=owners[row['owner']]
        assert owner['began']<=row['began'] and row['began']==old[key]['began']
        expected=(datetime(2026,4,1)-row['began']).total_seconds()/86400
        assert row['__meta']['cancellation_exposure_days']==pytest.approx(expected)
        assert row['ended'] is None or row['began']<=row['ended']<=world.end_ts
        assert row['state']==('closed' if row['ended'] is not None else 'active')
        if row['ended'] is not None:assert old[key]['ended'] is not None
        months[row['began'].month].append(row)
    rates={m:sum(row['ended'] is not None for row in rows)/len(rows) for m,rows in months.items()}
    assert rates[1]>rates[2]>rates[3]
    assert sum(r['ended'] is not None for r in new.values())<sum(r['ended'] is not None for r in old.values())


def test_later_relationship_admission_resamples_before_the_planned_end_is_rejected():
    spec,binding,world=case('admitted_time');packs=Packs(binding,spec);rng=KeyedRandom(5)
    rows=plans(datetime(2025,1,1),'admitted_time')
    # Pick a draw that survives even after one day of exposure. Its old planned
    # termination predates the later relationship admission.
    chosen=next(r for r in rows if r['__end'] is not None and rng.uniform('sub-ends',*r['__meta']['cancellation_exposure']['key'])<.2/90)
    low=datetime(2026,3,31)
    ended=admitted_cancellation(packs,chosen,low,None,world,rng)
    assert low<=ended<=world.end_ts
    assert chosen['__meta']['cancellation_exposure_days']==1



def test_owner_closure_after_window_preserves_full_window_dates():
    spec,binding,world=case('admitted_time');packs=Packs(binding,spec);rng=KeyedRandom(5)
    rows=plans(datetime(2025,1,1),'admitted_time',100)
    old=[r['__end'] for r in rows]
    for row in rows:
        ended=admitted_cancellation(packs,row,row['__start'],datetime(2026,6,1),world,rng)
        assert ended==row['__end']
        assert row['__meta']['cancellation_exposure_days']==90
    assert [r['__end'] for r in rows]==old


def test_parent_and_explicit_producer_closures_are_never_erased():
    spec,binding,world=case('admitted_time');packs=Packs(binding,spec);rng=KeyedRandom(5)
    inherited={'__start':datetime(2025,1,1),'__end':datetime(2026,2,1),'__meta':{}}
    assert admitted_cancellation(packs,inherited,inherited['__start'],inherited['__end'],world,rng)==inherited['__end']
    altered=plans(datetime(2025,1,1),'admitted_time',1)[0]
    altered['__end']=datetime(2026,2,12)
    assert admitted_cancellation(packs,altered,altered['__start'],None,world,rng)==datetime(2026,2,12)


def test_null_mode_keeps_every_native_byte_and_recipe_activation_copies_binding():
    spec,binding,world=case(count=100)
    omitted=generate(spec,world,binding)
    binding['parameters']['subscription_cancellation_exposure']=None
    assert generate(spec,world,binding)==omitted
    original=deepcopy(binding)
    path=Path(__file__).parents[1]/'examples/sid_telco_template/source/subscription_exposure.py'
    active=runpy.run_path(str(path))['activate'](binding)
    assert binding==original and active['parameters']['subscription_cancellation_exposure']=='admitted_time'
    assert {k:v for k,v in active['parameters'].items() if k!='subscription_cancellation_exposure'}=={k:v for k,v in original['parameters'].items() if k!='subscription_cancellation_exposure'}


@pytest.mark.parametrize('value',[False,True,0,1,[],{},'window','unknown'])
def test_invalid_exposure_mode_fails_before_generation(value):
    spec,binding,world=case();binding['parameters']['subscription_cancellation_exposure']=value
    with pytest.raises(ValueError,match='subscription_cancellation_exposure'):generate(spec,world,binding)
