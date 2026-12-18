from copy import deepcopy
from datetime import date
from decimal import Decimal
import pytest
from telco_synthetic_data_framework.generate import generate, World
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.bill_cashflow import BillCashflow


def fixture():
    spec=spec_from_ddl('''
CREATE TABLE fin.role (id TEXT PRIMARY KEY);
CREATE TABLE fin.account (id TEXT PRIMARY KEY);
CREATE TABLE fin.billing_account (id TEXT PRIMARY KEY);
CREATE TABLE fin.method (id TEXT PRIMARY KEY, name TEXT);
CREATE TABLE fin.account_owner (account_id TEXT REFERENCES fin.account(id), role_id TEXT REFERENCES fin.role(id), PRIMARY KEY(account_id,role_id));
CREATE TABLE fin.bill_owner (account_id TEXT REFERENCES fin.billing_account(id), role_id TEXT REFERENCES fin.role(id), PRIMARY KEY(account_id,role_id));
CREATE TABLE fin.bill (id TEXT PRIMARY KEY, account_id TEXT REFERENCES fin.billing_account(id), issued TIMESTAMP, due TIMESTAMP, net DECIMAL(12,2), gross DECIMAL(12,2), remaining DECIMAL(12,2), state TEXT, method_id TEXT REFERENCES fin.method(id));
CREATE TABLE fin.receipt (id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES fin.account(id), paid_at TIMESTAMP, status TEXT, net DECIMAL(12,2), tax DECIMAL(12,2), gross DECIMAL(12,2), method_id TEXT NOT NULL REFERENCES fin.method(id));
CREATE TABLE fin.application (id TEXT PRIMARY KEY, receipt_id TEXT REFERENCES fin.receipt(id), amount DECIMAL(12,2));
CREATE TABLE fin.allocation (bill_id TEXT NOT NULL REFERENCES fin.bill(id), application_id TEXT NOT NULL REFERENCES fin.application(id), PRIMARY KEY(bill_id,application_id));
''',name='cash')
    ts={t['name']:t for t in spec['tables']}
    for n in ['fin.account_owner','fin.bill_owner']:ts[n]['unique_keys']=[['role_id']]
    cs=lambda n:{c['name']:c for c in ts[n]['columns']}
    cs('fin.bill')['issued']['role']='created_at'
    cs('fin.bill')['due'].update(role='planned_end',offset={'from':'issued','days':[14,28]})
    cs('fin.bill')['state'].update(role='status',allowed_values=['paid','partial','sent'])
    cs('fin.receipt')['paid_at']['role']='created_at'
    cs('fin.receipt')['status'].update(role='status',allowed_values=['completed','pending','failed'])
    cs('fin.bill')['net'].update(minimum=10,maximum=200)
    w=World(seed=79,start=date(2026,8,1),end=date(2026,10,31),customers=100,volumes={n:{'rows':10,'age_days':[1000,1200],'churn_share':0} for n in ts})
    w.volumes['fin.bill']={'rows':400,'in_window':True}
    b={'concepts':{},'behaviors':[], 'row_calculations':{'fin.bill':[{'column':'gross','terms':{'net':1.075}}]}}
    for table,account in [('fin.account_owner','fin.account'),('fin.bill_owner','fin.billing_account')]:
        b['behaviors'].append({'kind':'records','table':table,'parent':account,'parent_column':'account_id','fields':{},'needs':['fin.role',account],'lifetime':'inherit','reference_choices':{'role_id':{'table':'fin.role','required':True,'unique':True}}})
    b['bill_cashflow']={'bill':{'table':'fin.bill','account':'account_id','issued':'issued','due':'due','net':'net','total':'gross','remaining':'remaining','state':'state','method':'method_id','paid':'paid','partial':'partial','unpaid':'sent'},
    'payment':{'table':'fin.receipt','time':'paid_at','status':'status','completed':'completed','amount':'net','tax':'tax','total':'gross','method':'method_id'},
    'application':{'table':'fin.application','payment':'receipt_id','amount':'amount'},
    'allocation':{'table':'fin.allocation','bill':'bill_id','application':'application_id'},'method':{'table':'fin.method'},
    'ownership':{'bill_links':'fin.bill_owner','bill_account':'account_id','bill_party':'role_id','account_links':'fin.account_owner','account':'account_id','account_party':'role_id','payment_account':'account_id'},
    'policy':{'on_time_share':0.7,'late_share':0.2,'partial_share':0.12,'partial_balance_share':0.4,'on_time_days':[2,13],'late_days':[1,21]}}
    return spec,b,w


def test_cash_conserves_bill_balances_and_declared_ownership():
    s,b,w=fixture();d=generate(s,w,b)
    assert d==generate(s,w,b)
    bills={r['id']:r for r in d['fin.bill']};apps={r['id']:r for r in d['fin.application']};pays={r['id']:r for r in d['fin.receipt']}
    roles={r['account_id']:r['role_id'] for r in d['fin.account_owner']};bill_roles={r['account_id']:r['role_id'] for r in d['fin.bill_owner']}
    late=on_time=0
    for link in d['fin.allocation']:
        bill=bills[link['bill_id']];app=apps[link['application_id']];pay=pays[app['receipt_id']]
        assert round(app['amount']+bill['remaining'],2)==bill['gross']
        assert pay['gross']==app['amount']==round(pay['net']+pay['tax'],2)
        assert pay['method_id']==bill['method_id']
        assert roles[pay['account_id']]==bill_roles[bill['account_id']]
        assert bill['issued']<=pay['paid_at']<=w.end_ts
        on_time+=pay['paid_at']<=bill['due'];late+=pay['paid_at']>bill['due']
    assert on_time>0 and late>0
    assert {r['state'] for r in bills.values()}=={'paid','partial','sent'}
    allocated={r['bill_id'] for r in d['fin.allocation']}
    assert all(r['remaining']==r['gross'] for k,r in bills.items() if k not in allocated)


def test_omitted_option_has_no_effect():
    s,b,w=fixture();b.pop('bill_cashflow');d=generate(s,w,b);assert d==generate(s,w,deepcopy(b))


@pytest.mark.parametrize('field,value',[('on_time_share',float('nan')),('late_share',2),('partial_balance_share',0),('on_time_days',[-1,3]),('late_days',[0,5])])
def test_invalid_policy_fails_before_generation(field,value):
    s,b,w=fixture();b['bill_cashflow']['policy'][field]=value
    with pytest.raises(ValueError,match='bill_cashflow'):generate(s,w,b)


def test_conflicting_producer_is_rejected():
    s,b,w=fixture();b['behaviors'].append({'table':'fin.receipt','kind':'records'})
    with pytest.raises(ValueError,match='output producer'):BillCashflow(s,b,w,None)


def test_incompatible_owner_key_is_rejected():
    s,b,w=fixture();b['bill_cashflow']['ownership']['bill_party']='account_id'
    with pytest.raises(ValueError,match='party ownership key'):generate(s,w,b)


@pytest.mark.parametrize('owner',[None,[], 'account', {'payment_account':'account_id'}])
def test_invalid_ownership_mapping_fails_with_actionable_configuration_error(owner):
    s,b,w=fixture();b['bill_cashflow']['ownership']=owner
    with pytest.raises(ValueError,match='explicit account ownership bridges'):generate(s,w,b)


def test_readback_rejects_one_cent_change():
    s,b,w=fixture();from telco_synthetic_data_framework.generate import KeyedRandom
    cf=BillCashflow(s,b,w,KeyedRandom(w.seed));d=generate(s,w,b);cf.prepare('fin.bill',d)
    d['fin.bill'][0]['remaining']+=0.01
    with pytest.raises(ValueError,match='planned values changed'):cf.validate(d)


def test_unpaid_bill_does_not_create_cash_after_snapshot():
    s,b,w=fixture();b['bill_cashflow']['policy'].update(on_time_share=0,late_share=1,late_days=[100,100])
    d=generate(s,w,b)
    assert not d['fin.receipt'] and not d['fin.application'] and not d['fin.allocation']
    assert all(r['state']=='sent' and r['remaining']==r['gross'] for r in d['fin.bill'])


@pytest.mark.parametrize('table,column',[
    ('fin.receipt','gross'),('fin.application','amount'),('fin.allocation','bill_id')])
def test_finalization_cannot_replace_planned_cash_amounts_or_bill_ownership(monkeypatch,table,column):
    s,b,w=fixture();original=BillCashflow.skeletons
    def corrupt(self,name,data):
        rows=original(self,name,data)
        if name==table and rows:
            if column=='bill_id':
                rows[0]['__preset'][column]=rows[1]['__preset'][column]
            else:
                rows[0]['__preset'][column]+=0.01
        return rows
    monkeypatch.setattr(BillCashflow,'skeletons',corrupt)
    with pytest.raises(ValueError,match='generated values differ from the cash plan'):generate(s,w,b)
