"""Monthly billing follows actual products, prices and account identities."""
from copy import deepcopy
from datetime import datetime
import pytest
from test_bill_cashflow import fixture as cash_fixture
from telco_synthetic_data_framework.generate import generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.portfolio_billing import PortfolioBilling


def fixture():
    s,b,w=cash_fixture()
    extra=spec_from_ddl('''
CREATE TABLE fin.product (id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES fin.account(id));
CREATE TABLE fin.price (id TEXT PRIMARY KEY, amount DECIMAL(12,2));
CREATE TABLE fin.product_price (product_id TEXT NOT NULL REFERENCES fin.product(id), price_id TEXT NOT NULL REFERENCES fin.price(id), PRIMARY KEY(product_id,price_id));
CREATE TABLE fin.line (id TEXT PRIMARY KEY, bill_id TEXT NOT NULL REFERENCES fin.bill(id), account_id TEXT NOT NULL REFERENCES fin.billing_account(id), product_id TEXT NOT NULL REFERENCES fin.product(id), issued TIMESTAMP, net DECIMAL(12,2), gross DECIMAL(12,2), billed BOOLEAN, period TEXT);
''',name='portfolio')
    s['tables'].extend(extra['tables'])
    ts={t['name']:t for t in s['tables']}
    ts['fin.bill']['columns'].append({'name':'period','type':'string','nullable':True})
    for c in ts['fin.price']['columns']:
        if c['name']=='amount':c.update(minimum=30,maximum=30)
    w.volumes['fin.price']={'rows':1,'age_days':[1000,1200],'churn_share':0}
    b['row_calculations']={}
    b['behaviors'] += [
        {'kind':'records','table':'fin.product','parent':'fin.account','parent_column':'account_id','fields':{},'needs':['fin.account'],'lifetime':'inherit','repeat':2},
        {'kind':'records','table':'fin.product_price','parent':'fin.product','parent_column':'product_id','fields':{},'needs':['fin.product','fin.price'],'lifetime':'inherit','reference_choices':{'price_id':{'table':'fin.price','required':True}}}]
    b['portfolio_billing']={
        'product':{'table':'fin.product','account':'account_id'},
        'price':{'links':'fin.product_price','product':'product_id','amount_path':'price_id.amount'},
        'line':{'table':'fin.line','bill':'bill_id','account':'account_id','product':'product_id','time':'issued','net':'net','total':'gross','billed':'billed','period':'period'},
        'bill_period':'period','tax_rate':0.075}
    return s,b,w


def test_monthly_bills_follow_prices_and_ownership():
    s,b,w=fixture();d=generate(s,w,b)
    assert d==generate(s,w,b)
    assert len(d['fin.bill'])==30 and len(d['fin.line'])==60
    products={r['id']:r for r in d['fin.product']}
    owners={r['account_id']:r['role_id'] for r in d['fin.account_owner']}
    bill_owners={r['account_id']:r['role_id'] for r in d['fin.bill_owner']}
    bills={r['id']:r for r in d['fin.bill']}
    for bill in bills.values():
        assert bill['net']==60 and bill['gross']==64.5
        assert 1 <= bill['issued'].day <= 28 and bill['issued']<bill['due']
    for line in d['fin.line']:
        bill=bills[line['bill_id']]
        assert owners[products[line['product_id']]['account_id']]==bill_owners[line['account_id']]
        assert line['account_id']==bill['account_id']
        assert line['issued']==bill['issued'] and line['period']==bill['period']
        assert line['net']==30 and line['gross']==32.25 and line['billed'] is True


@pytest.mark.parametrize('tax',[float('nan'),-0.01,True,2])
def test_invalid_tax_rate(tax):
    s,b,w=fixture();b['portfolio_billing']['tax_rate']=tax
    with pytest.raises(ValueError,match='tax_rate'):generate(s,w,b)


def test_account_identity_mismatch():
    s,b,w=fixture()
    next(t for t in s['tables'] if t['name']=='fin.product')['foreign_keys'][0]['references_table']='fin.billing_account'
    with pytest.raises(ValueError,match='inventory-account identity'):generate(s,w,b)


def test_competing_calculation():
    s,b,w=fixture();b['row_calculations']={'fin.bill':[{'column':'gross','terms':{'net':1.075}}]}
    with pytest.raises(ValueError,match='calculated output'):generate(s,w,b)


def test_missing_price_is_not_replaced_with_a_random_amount():
    s,b,w=fixture();b['behaviors']=[r for r in b['behaviors'] if r['table']!='fin.product_price']
    w.volumes['fin.product_price']={'rows':0}
    with pytest.raises(ValueError,match='no valid effective price'):generate(s,w,b)


@pytest.mark.parametrize('column',['net','product_id','bill_id'])
def test_line_changes_fail_against_original_plan(monkeypatch,column):
    s,b,w=fixture();original=PortfolioBilling.line_skeletons
    def corrupt(self,data):
        rows=original(self,data)
        rows[0]['__preset'][column] = rows[0]['__preset'][column]+0.01 if column=='net' else rows[-1]['__preset'][column]
        return rows
    monkeypatch.setattr(PortfolioBilling,'line_skeletons',corrupt)
    with pytest.raises(ValueError,match='portfolio_billing:'):generate(s,w,b)


def test_per_line_tax_rounding_conserves_bill_total():
    s,b,w=fixture()
    for c in next(t for t in s['tables'] if t['name']=='fin.price')['columns']:
        if c['name']=='amount':c.update(minimum=0.07,maximum=0.07)
    d=generate(s,w,b)
    assert all(r['net']==0.14 and r['gross']==0.16 for r in d['fin.bill'])
    assert all(r['net']==0.07 and r['gross']==0.08 for r in d['fin.line'])


def test_omitted_option_preserves_generation():
    s,b,w=cash_fixture();assert generate(s,w,b)==generate(s,w,deepcopy(b))


def test_public_activation_and_retirement_bound_monthly_charges():
    s,b,w=fixture()
    product=next(t for t in s['tables'] if t['name']=='fin.product')
    product['columns'].extend([
        {'name':'activation','type':'timestamp','nullable':True,'role':'event_time'},
        {'name':'retirement','type':'timestamp','nullable':True,'role':'event_time'}])
    config=next(v for v in b['behaviors'] if v['table']=='fin.product')
    config['preset']={'activation':'2026-09-01T00:00:00','retirement':'2026-10-01T00:00:00'}
    b['portfolio_billing']['product'].update(start='activation',end='retirement')
    w.start=datetime(2026,8,1).date()
    w.end=datetime(2026,10,31).date()
    d=generate(s,w,b)
    assert d['fin.line']
    assert all(r['issued'].month==9 for r in d['fin.line'])


def test_product_boundary_mapping_rejects_non_temporal_columns():
    s,b,w=fixture();b['portfolio_billing']['product']['start']='account_id'
    with pytest.raises(ValueError,match='lifetime boundaries'):generate(s,w,b)


def test_partial_month_does_not_create_future_bills():
    s,b,w=fixture();w.end=datetime(2026,8,10).date()
    d=generate(s,w,b)
    assert d['fin.bill']
    assert all(r['issued'] <= w.end_ts for r in d['fin.bill'])


@pytest.mark.parametrize('table,column,value',[
    ('fin.price','amount',31),('fin.product','account_id','missing-account')])
def test_final_source_change_is_detected(monkeypatch,table,column,value):
    from telco_synthetic_data_framework.packs import Packs
    s,b,w=fixture();original=Packs.post
    def corrupt(self,data,rng):
        original(self,data,rng)
        data[table][0][column]=value
    monkeypatch.setattr(Packs,'post',corrupt)
    with pytest.raises(ValueError,match='portfolio_billing:'):generate(s,w,b)
