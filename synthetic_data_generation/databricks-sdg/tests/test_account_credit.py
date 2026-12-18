"""Noncash credit and unchanged cash reconcile through time."""
from copy import deepcopy
from datetime import datetime

import pytest

from telco_synthetic_data_framework.account_credit import plan, settlement_ledger, opening_balances

D=lambda month,day=1:datetime(2026,month,day)


def fixture():
    accounts=[{'id':'A','opened':datetime(2020,1,1),'closed':None}]
    bills=[{'id':'J','account':'A','issued':D(1),'amount':10000},
           {'id':'F','account':'A','issued':D(2),'amount':10000}]
    credits=[{'id':'C','account':'A','time':D(1,15),'available':D(1,14),'amount':2000,'bill':'J'}]
    return accounts,bills,[],credits


def test_partial_credit_reduces_later_opening_debt_without_touching_gross_or_cash():
    accounts,bills,cash,credits=fixture();before=deepcopy((accounts,bills,cash,credits))
    result=plan(accounts,bills,cash,credits,D(3))
    assert result['outstanding']=={'J':8000,'F':10000}
    assert result['applied_credit']=={'J':2000,'F':0}
    assert opening_balances(bills,settlement_ledger(result,cash))=={'J':0,'F':8000}
    assert (accounts,bills,cash,credits)==before


def test_credit_after_issue_cannot_rewrite_an_earlier_statement():
    accounts,bills,cash,credits=fixture();credits[0]['time']=D(2,15)
    result=plan(accounts,bills,cash,credits,D(3))
    assert opening_balances(bills,settlement_ledger(result,cash))['F']==10000
    assert result['outstanding']['J']==8000


def test_paid_bill_keeps_full_credit_in_wallet_until_another_owned_bill_issues():
    accounts,bills,cash,credits=fixture();cash=[{'id':'P','bill':'J','account':'A','amount':10000,'time':D(1,10)}]
    result=plan(accounts,bills,cash,credits,D(1,31))
    assert result['account_credit']=={'A':2000} and result['applied_credit']['J']==0
    result=plan(accounts,bills,cash,credits,D(3))
    assert result['applied_credit']=={'J':0,'F':2000}
    assert result['cash']['J']==10000


def test_later_cash_releases_displaced_credit_and_reuses_it_without_inventing_cash():
    accounts,bills,cash,credits=fixture();cash=[{'id':'P','bill':'J','account':'A','amount':10000,'time':D(1,20)}]
    result=plan(accounts,bills,cash,credits,D(3))
    assert result['cash']['J']==10000 and result['cash'].get('F',0)==0
    assert result['applied_credit']=={'J':0,'F':2000}
    assert sum(e['amount'] for e in result['entries'] if e['kind']=='release')==2000
    assert opening_balances(bills,settlement_ledger(result,cash))['F']==0


def test_excess_stays_unapplied_and_never_crosses_accounts():
    accounts,bills,cash,credits=fixture();credits[0]['amount']=30000
    accounts.append({'id':'B','opened':datetime(2020,1,1),'closed':None})
    bills.append({'id':'BILL-B','account':'B','issued':D(1),'amount':50000})
    result=plan(accounts,bills,cash,credits,D(3))
    assert result['account_credit']=={'A':10000,'B':0}
    assert result['outstanding']['BILL-B']==50000


@pytest.mark.parametrize('amount',[1000,2000])
def test_reversal_reopens_only_the_original_credit_allocation(amount):
    accounts,bills,cash,credits=fixture()
    credits.append({'id':'R','account':'A','time':D(1,20),'available':D(1,20),'amount':amount,'reversal_of':'C'})
    result=plan(accounts,bills,cash,credits,D(3))
    assert result['outstanding']['J']==8000+amount
    assert result['applied_credit']['J']==2000-amount
    assert result['account_credit']['A']==0
    assert sum(e['amount'] for e in result['entries'] if e['kind']=='reversal')==-amount


def test_reversal_can_consume_unapplied_credit_before_releasing_allocations():
    accounts,bills,cash,credits=fixture();credits[0]['amount']=30000
    credits.append({'id':'R','account':'A','time':D(2,10),'available':D(2,10),'amount':15000,'reversal_of':'C'})
    result=plan(accounts,bills,cash,credits,D(3))
    assert result['account_credit']['A']==0
    assert result['outstanding']=={'J':0,'F':5000}


def test_future_posting_and_future_cash_do_not_affect_snapshot():
    accounts,bills,cash,credits=fixture();credits[0]['time']=D(3,15)
    cash=[{'id':'P','bill':'J','account':'A','amount':10000,'time':D(3,20)}]
    result=plan(accounts,bills,cash,credits,D(3))
    assert result['outstanding']=={'J':10000,'F':10000} and not result['entries']


def test_plan_is_deterministic_under_reordered_source_rows():
    args=fixture();first=plan(*args,D(3))
    for rows in args:rows.reverse()
    assert plan(*args,D(3))==first


@pytest.mark.parametrize('change',['account','cash_account','cash_before_bill','availability','closed','reversal_exceeds','reversal_owner'])
def test_invalid_financial_sources_fail(change):
    accounts,bills,cash,credits=fixture()
    if change=='account':credits[0]['account']='MISSING'
    elif change=='cash_account':cash.append({'id':'P','bill':'J','account':'B','amount':10,'time':D(1,20)})
    elif change=='cash_before_bill':cash.append({'id':'P','bill':'F','account':'A','amount':10,'time':D(1,20)})
    elif change=='availability':credits[0]['available']=D(2)
    elif change=='closed':accounts[0]['closed']=D(1,10)
    elif change=='reversal_exceeds':credits.append({'id':'R','account':'A','time':D(1,20),'available':D(1,20),'amount':2001,'reversal_of':'C'})
    else:credits.append({'id':'R','account':'B','time':D(1,20),'available':D(1,20),'amount':100,'reversal_of':'C'})
    with pytest.raises(ValueError,match='account_credit'):plan(accounts,bills,cash,credits,D(3))


def test_multiple_account_timelines_remain_independent_and_replay_in_any_order():
    from copy import deepcopy
    accounts=[{'id':'a','opened':datetime(2025,1,1),'closed':None}, {'id':'b','opened':datetime(2025,1,1),'closed':None}]
    bills=[{'id':'a1','account':'a','issued':datetime(2026,1,1),'amount':10000},
           {'id':'b1','account':'b','issued':datetime(2026,1,1),'amount':5000}]
    cash=[{'id':'pb','bill':'b1','account':'b','amount':2000,'time':datetime(2026,2,1)}]
    credits=[{'id':'ca','account':'a','bill':'a1','amount':12000,'available':datetime(2026,2,1),'time':datetime(2026,2,1)},
             {'id':'cb','account':'b','bill':'b1','amount':1000,'available':datetime(2026,2,1),'time':datetime(2026,2,1)}]
    expected=plan(accounts,bills,cash,credits,datetime(2026,3,1))
    assert expected['account_credit']=={'a':2000,'b':0} and expected['outstanding']=={'a1':0,'b1':2000}
    assert plan(list(reversed(accounts)),list(reversed(bills)),list(reversed(cash)),list(reversed(credits)),datetime(2026,3,1))==expected
