"""Independent ownership and as-of knowledge fixtures for payer behavior."""
from copy import deepcopy
from datetime import date,datetime
import pytest
from telco_synthetic_data_framework.generate import KeyedRandom
from telco_synthetic_data_framework.packs import Packs


def table(name,columns=(),foreign_keys=()):
 return {'name':name,'primary_key':['key'],'columns':[{'name':'key','type':'string'},
         *[{'name':name,'type':kind,**extra} for name,kind,extra in columns]],'foreign_keys':list(foreign_keys)}


def fk(column,target):
 return {'columns':[column],'references_table':target,'references_columns':['key']}


def fixture(indirect=False,event_role=True,ledger=True):
 account_fk='portfolio' if indirect else 'buyer'
 spec={'tables':[
  table('people.party'),
  table('buyers.customer',[('party','string',{})],[fk('party','people.party')]),
  table('buyers.portfolio',[('buyer','string',{})],[fk('buyer','buyers.customer')]),
  table('finance.account',[(account_fk,'string',{})],[fk(account_fk,'buyers.portfolio' if indirect else 'buyers.customer')]),
  table('review.assessment',[('party','string',{}),('risk','string',{}),
   ('observed','timestamp',{'role':'event_time'} if event_role else {}),
   ('expires','date',{'role':'end_time'})],[fk('party','people.party')])
 ]}
 binding={'concepts':{'customer':{'table':'buyers.customer','columns':{}},
   'billing_account':{'table':'finance.account','columns':{}}},
  'parameters':{'payer_risk':{'table':'review.assessment','column':'risk','factors':{}}}}
 if ledger:binding['parameters']['financial_timeline']={'history_months':6}
 packs=Packs(binding,spec);packs._rng=KeyedRandom(9)
 start=datetime(2025,1,1)
 data={t['name']:[] for t in spec['tables']}
 data['people.party']=[{'key':'party','__start':start,'__end':None}]
 customer={'key':'buyer','party':'party','__start':start,'__end':None}
 data['buyers.customer']=[customer]
 data['buyers.portfolio']=[{'key':'portfolio','buyer':'buyer','__start':start,'__end':None}]
 account={'key':'account',account_fk:'portfolio' if indirect else 'buyer','__start':start,'__end':None}
 data['finance.account']=[account]
 return packs,data,customer,account


def assessment(key,risk,started,observed,ended=None):
 return {'key':key,'party':'party','risk':risk,'observed':observed,
         'expires':ended.date() if ended else None,'__start':started,'__end':ended}


@pytest.mark.parametrize('indirect',[False,True])
def test_account_resolves_direct_and_indirect_ownership_without_mutation(indirect):
 packs,data,customer,account=fixture(indirect=indirect);before=deepcopy(data)
 assert packs.account_of(data,customer) is account
 assert packs.account_of(data,dict(customer)) is account
 assert packs.account_of(data,{**customer,'key':'missing'}) is None
 assert data==before


def test_direct_account_ownership_keeps_first_account_and_needs_no_customer_index():
 packs,data,customer,account=fixture()
 data['finance.account'].append({**account,'key':'second'})
 data.pop('buyers.customer')
 assert packs.account_of(data,customer) is account


@pytest.mark.parametrize('phase',['absent_accounts','empty_accounts','missing_intermediate'])
def test_early_account_lookup_recovers_after_ownership_inputs_arrive(phase):
 packs,data,customer,account=fixture(indirect=True)
 if phase=='absent_accounts':data.pop('finance.account')
 elif phase=='empty_accounts':data['finance.account']=[]
 else:data['buyers.portfolio']=[]
 assert packs.account_of(data,customer) is None
 data['finance.account']=[account]
 data['buyers.portfolio']=[{'key':'portfolio','buyer':'buyer','__start':datetime(2025,1,1),'__end':None}]
 assert packs.account_of(data,customer) is account


def test_account_index_refreshes_when_another_customer_account_is_generated():
 packs,data,customer,account=fixture()
 assert packs.account_of(data,customer) is account
 other={**customer,'key':'other'};other_account={**account,'key':'other-account','buyer':'other'}
 data['buyers.customer'].append(other);data['finance.account'].append(other_account)
 assert packs.account_of(data,other) is other_account
 assert packs.account_of(data,customer) is account


def test_customer_itself_remains_the_account_when_billing_maps_to_customer():
 packs,data,customer,_=fixture()
 packs.concepts['billing_account']=packs.concepts['customer']
 assert packs.account_of(data,customer) is customer


def test_future_public_assessment_is_unavailable_despite_earlier_internal_start():
 packs,data,customer,_=fixture()
 data['review.assessment']=[assessment('early','low',datetime(2025,1,1),datetime(2026,1,2)),
  assessment('future','high',datetime(2025,2,1),datetime(2026,2,2))]
 assert packs.risk_of(data,customer,datetime(2026,1,1)) is None
 assert packs.risk_of(data,customer,datetime(2026,1,15))=='low'
 assert packs.risk_of(data,customer,datetime(2026,2,2))=='high'


def test_latest_assessment_uses_public_knowledge_order_not_internal_row_order():
 packs,data,customer,_=fixture()
 data['review.assessment']=[assessment('older-known','high',datetime(2025,6,1),datetime(2026,1,2)),
  assessment('newer-known','low',datetime(2025,1,1),datetime(2026,2,2))]
 assert packs.risk_of(data,customer,datetime(2026,2,15))=='low'


def test_effective_expiry_still_blocks_a_publicly_known_assessment():
 packs,data,customer,_=fixture()
 ended=datetime(2026,1,31,23,59,59)
 data['review.assessment']=[assessment('expired','low',datetime(2025,1,1),datetime(2026,1,2),ended)]
 assert packs.risk_of(data,customer,datetime(2026,1,31,12))=='low'
 assert packs.risk_of(data,customer,ended)=='low'
 assert packs.risk_of(data,customer,datetime(2026,2,1)) is None


def test_public_knowledge_does_not_bypass_internal_effective_start():
 packs,data,customer,_=fixture()
 data['review.assessment']=[assessment('not-effective','high',datetime(2026,2,1),datetime(2026,1,1))]
 assert packs.risk_of(data,customer,datetime(2026,1,15)) is None
 assert packs.risk_of(data,customer,datetime(2026,2,1))=='high'


@pytest.mark.parametrize('fallback',['no_role','null_value'])
def test_unmapped_or_missing_public_assessment_time_keeps_internal_time_fallback(fallback):
 packs,data,customer,_=fixture(event_role=fallback!='no_role')
 data['review.assessment']=[assessment('first','low',datetime(2026,1,1),None if fallback=='null_value' else datetime(2026,3,1)),
  assessment('last','high',datetime(2026,2,1),None if fallback=='null_value' else datetime(2026,4,1))]
 assert packs.risk_of(data,customer,datetime(2026,1,15))=='low'
 assert packs.risk_of(data,customer,datetime(2026,2,15))=='high'


def test_public_time_ties_have_a_stable_primary_key_tiebreak():
 outputs=[]
 for reverse in (False,True):
  packs,data,customer,_=fixture()
  rows=[assessment('a','low',datetime(2025,1,1),datetime(2026,1,1)),
        assessment('z','high',datetime(2025,2,1),datetime(2026,1,1))]
  data['review.assessment']=rows[::-1] if reverse else rows
  outputs.append(packs.risk_of(data,customer,datetime(2026,1,15)))
 assert outputs==['high','high']


def test_legacy_and_unspecified_asof_queries_keep_opening_assessment():
 for ledger,at in [(False,datetime(2026,1,15)),(True,None)]:
  packs,data,customer,_=fixture(ledger=ledger)
  data['review.assessment']=[assessment('first','low',datetime(2025,1,1),datetime(2026,3,1)),
   assessment('last','high',datetime(2025,2,1),datetime(2026,1,1))]
  assert packs.risk_of(data,customer,at)=='low'


def test_payment_propensity_reads_only_the_risk_known_at_its_decision_time():
 packs,data,_,account=fixture(indirect=True)
 data['review.assessment']=[assessment('first','low',datetime(2025,1,1),datetime(2026,1,1)),
  assessment('last','high',datetime(2025,2,1),datetime(2026,2,1))]
 packs.params['payer_mix']={'autopay':[1,1,1,1,2,2],'non_payer':[1,1,1,1,2,2]}
 packs.params['payer_risk']['factors']={'low':{'autopay':1,'non_payer':0},'high':{'autopay':0,'non_payer':1}}
 assert packs.payer_profile(data,account,datetime(2026,1,15))=='autopay'
 assert packs.payer_profile(data,account,datetime(2026,2,15))=='non_payer'
 assert packs.payer_profile(data,account,datetime(2026,1,15))=='autopay'
