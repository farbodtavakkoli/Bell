"""Posted noncash credits retain owned evidence, gross charges and real cash."""
from copy import deepcopy
from datetime import date, datetime

import pytest

from telco_synthetic_data_framework.credit_posting import CreditPosting
from test_collection_timeline import fixture as collection_fixture
from test_financial_timeline import statement, payment


def fixture():
    packs, data = collection_fixture()
    tables = deepcopy(list(packs.tables.values()))
    by = {t['name']: t for t in tables}
    def columns(table, fields):
        by[table]['columns'].extend({'name': name, 'type': kind, 'nullable': True} for name, kind in fields)
    def foreign(table, name, parent):
        by[table].setdefault('foreign_keys', []).append({'columns': [name], 'references_table': parent, 'references_columns': ['key']})
    def table(name, fields):
        by[name] = {'name': name, 'primary_key': ['key'], 'columns': [{'name': 'key', 'type': 'string', 'nullable': False}], 'foreign_keys': []}
        tables.append(by[name]);columns(name, fields);data[name] = []
    columns('money.account', [('opened', 'timestamp'), ('closed', 'timestamp'), ('credit', 'double')])
    columns('money.statement', [('applied', 'double'), ('actual_cash', 'double'), ('debt', 'double')])
    columns('money.allocation', [('available', 'timestamp')])
    columns('money.collection_case', [('closure', 'string')])
    by['money.statement']['columns'][-4]['allowed_values'].append('settled')
    by['money.collection_case']['columns'][5]['nullable'] = True
    table('contract.product', [('holder', 'string')]);foreign('contract.product', 'holder', 'money.account')
    table('contract.service', [('product', 'string')]);foreign('contract.service', 'product', 'contract.product')
    table('contract.observation', [('available', 'timestamp')])
    table('contract.credit', [('service', 'string'), ('observation', 'string'), ('amount', 'double'), ('state', 'string'),
        ('month', 'date'), ('ended', 'timestamp'), ('adjustment', 'string'), ('posted', 'timestamp'), ('posting', 'string')])
    foreign('contract.credit', 'service', 'contract.service');foreign('contract.credit', 'observation', 'contract.observation')
    table('money.adjustment', [('holder', 'string'), ('bill', 'string'), ('kind', 'string'), ('amount', 'double'), ('created', 'timestamp')])
    foreign('money.adjustment', 'holder', 'money.account');foreign('money.adjustment', 'bill', 'money.statement')
    table('money.charge', [('holder', 'string'), ('bill', 'string'), ('product', 'string'), ('kind', 'string'),
        ('amount', 'double'), ('start', 'date'), ('end', 'date'), ('charged', 'timestamp')])
    table('money.credit_event', [('holder', 'string'), ('adjustment', 'string'), ('bill', 'string'), ('kind', 'string'), ('amount', 'double'), ('posted', 'timestamp')])
    foreign('money.credit_event', 'holder', 'money.account');foreign('money.credit_event', 'bill', 'money.statement')
    foreign('money.credit_event', 'adjustment', 'money.adjustment')
    binding = deepcopy(packs.binding)
    config = {
      'source': {'table': 'contract.credit', 'amount': 'amount', 'status': 'state', 'priced_value': 'accrued', 'period': 'month',
        'window_end': 'ended', 'adjustment': 'adjustment', 'posted_at': 'posted', 'posting_status': 'posting',
        'account_path': 'service.product.holder', 'product_path': 'service.product', 'evidence': ['observation.available'], 'finalize_month': True},
      'account': {'opened': 'opened', 'closed': 'closed', 'credit_balance': 'credit'},
      'adjustment': {'table': 'money.adjustment', 'account': 'holder', 'bill': 'bill', 'kind': 'kind', 'credit_value': 'service_credit', 'amount': 'amount', 'created': 'created', 'preset': {}},
      'line': {'table': 'money.charge', 'bill': 'bill', 'account': 'holder', 'product': 'product', 'kind': 'kind', 'recurring_value': 'recurring', 'amount': 'amount', 'start': 'start', 'end': 'end', 'charged': 'charged'},
      'ledger': {'table': 'money.credit_event', 'account': 'holder', 'adjustment': 'adjustment', 'bill': 'bill', 'kind': 'kind', 'amount': 'amount', 'posted': 'posted'},
      'invoice_outputs': {'applied_credit': 'applied', 'cash_received': 'actual_cash', 'outstanding': 'debt'},
      'collection_output': 'closure', 'cash_allocation_time': 'available', 'posting_lag_hours': 24, 'posting_probability': 1,
    }
    binding['parameters']['credit_posting'] = config
    spec = {'name': 'mapped-credit', 'tables': tables}
    data['money.account'][0].update(opened=datetime(2024, 1, 1), closed=None)
    data['money.statement'] = [statement('j', datetime(2026, 1, 1)), statement('f', datetime(2026, 2, 1))]
    data['contract.product'] = [{'key': 'p', 'holder': 'a'}]
    data['contract.service'] = [{'key': 's', 'product': 'p'}]
    data['contract.observation'] = [{'key': 'q', 'available': datetime(2026, 1, 5, 3)}]
    data['contract.credit'] = [{'key': 'c', 'service': 's', 'observation': 'q', 'amount': 20, 'state': 'accrued',
        'month': date(2026, 1, 1), 'ended': datetime(2026, 1, 5)}]
    data['money.charge'] = [{'key': 'charge', 'holder': 'a', 'bill': 'j', 'product': 'p', 'kind': 'recurring',
        'amount': 100, 'start': date(2026, 1, 1), 'end': date(2026, 1, 31), 'charged': datetime(2026, 1, 1)}]
    return spec, binding, packs._world, data


def run(data=None):
    spec, binding, world, original = fixture()
    return CreditPosting(spec, binding, world).process(original if data is None else data)


def test_exact_owned_posting_has_real_source_bill_and_waits_for_month_close():
    spec, binding, world, data = fixture();before = deepcopy(data)
    result = CreditPosting(spec, binding, world).process(data)
    out = result['data'];source, = out['contract.credit'];adjustment, = out['money.adjustment']
    assert data == before
    assert source['posting'] == 'posted' and source['posted'] == datetime(2026, 2, 2)
    assert source['adjustment'] == adjustment['key'] and source['amount'] == adjustment['amount'] == 20
    assert adjustment['holder'] == 'a' and adjustment['bill'] == 'j' and adjustment['created'] == source['posted']
    assert [r['total'] for r in out['money.statement']] == [100, 100]
    assert out['money.statement'][0]['applied'] == 20 and out['money.statement'][0]['debt'] == 80
    assert out['money.statement'][1]['opening'] == 100  # The credit did not exist at issue.
    assert out['money.charge'] == before['money.charge'] and out['money.cash'] == before['money.cash']


def test_fractional_hour_lag_is_preserved_in_the_public_posting_time():
    spec,binding,world,data=fixture()
    binding['parameters']['credit_posting']['posting_lag_hours']=24.25
    source,=CreditPosting(spec,binding,world).process(data)['data']['contract.credit']
    assert source['posted']==datetime(2026,2,2,0,15)


def test_late_evidence_and_billed_basis_are_both_required_before_posting():
    spec, binding, world, data = fixture()
    data['contract.observation'][0]['available'] = datetime(2026, 2, 8)
    data['money.charge'][0]['charged'] = datetime(2026, 2, 12)
    source, = CreditPosting(spec, binding, world).process(data)['data']['contract.credit']
    assert source['posted'] == datetime(2026, 2, 13)


@pytest.mark.parametrize('change', ['snapshot', 'closed', 'unpriced', 'zero', 'not_selected', 'no_basis'])
def test_ineligible_accruals_stay_unposted_without_inventing_adjustments(change):
    spec, binding, world, data = fixture()
    if change == 'snapshot': data['contract.observation'][0]['available'] = datetime(2026, 4, 1)
    if change == 'closed': data['money.account'][0]['closed'] = datetime(2026, 1, 31)
    if change == 'unpriced': data['contract.credit'][0].update(state='unpriced', amount=None)
    if change == 'zero': data['contract.credit'][0]['amount'] = 0
    if change == 'not_selected': binding['parameters']['credit_posting']['posting_probability'] = 0
    if change == 'no_basis': data['money.charge'] = []
    out = CreditPosting(spec, binding, world).process(data)['data']
    assert out['contract.credit'][0]['posting'] == 'unposted'
    assert out['money.adjustment'] == [] and out['money.credit_event'] == []


def cash(data, amount, when, bill='j', status='posted'):
    data['money.cash'].append(payment('payment', bill, when, amount, status))
    data['money.allocation'].append({'key': 'allocation', 'payment': 'payment', 'bill': bill, 'amount': amount, 'available': when})


def test_later_cash_releases_credit_to_next_bill_without_changing_cash_or_gross():
    spec, binding, world, data = fixture();cash(data, 100, datetime(2026, 2, 10))
    before = deepcopy(data)
    out = CreditPosting(spec, binding, world).process(data)['data']
    assert [(r['actual_cash'], r['applied'], r['debt']) for r in out['money.statement']] == [(100, 0, 0), (0, 20, 80)]
    assert [r['kind'] for r in out['money.credit_event']] == ['credit', 'allocation', 'release', 'allocation']
    assert out['money.cash'] == before['money.cash'] and out['money.allocation'] == before['money.allocation']


def test_paid_bills_keep_excess_credit_in_the_account_wallet():
    spec, binding, world, data = fixture();data['money.statement'] = data['money.statement'][:1]
    cash(data, 100, datetime(2026, 1, 10))
    out = CreditPosting(spec, binding, world).process(data)['data']
    assert out['money.account'][0]['credit'] == 20 and out['money.statement'][0]['applied'] == 0
    assert len(out['money.credit_event']) == 1


@pytest.mark.parametrize('amount,cash_amount,method', [(100, 0, 'credit'), (60, 40, 'mixed'), (20, 100, 'cash')])
def test_collection_closure_records_cash_credit_or_mixed_honestly(amount, cash_amount, method):
    spec, binding, world, data = fixture()
    data['money.statement'] = data['money.statement'][:1]
    data['money.statement'][0]['due'] = date(2026, 1, 1)
    data['contract.credit'][0]['amount'] = amount
    if cash_amount: cash(data, cash_amount, datetime(2026, 2, 10))
    out = CreditPosting(spec, binding, world).process(data)['data']
    case, = out['money.collection_case']
    assert case['closure'] == method and case['closed'] is not None
    assert case['outcome'] == ('paid' if method == 'cash' else None)


def test_background_adjustments_are_retained_without_claiming_their_value_in_debt():
    spec, binding, world, data = fixture()
    unrelated = {'key': 'native', 'holder': 'a', 'bill': 'j', 'kind': 'goodwill', 'amount': 5, 'created': datetime(2026, 1, 10)}
    data['money.adjustment'] = [unrelated]
    out = CreditPosting(spec, binding, world).process(data)['data']
    assert unrelated in out['money.adjustment'] and out['money.statement'][0]['applied'] == 20
    assert all(e['adjustment'] != 'native' for e in out['money.credit_event'])


def test_replay_is_identical_and_input_order_does_not_change_event_ids():
    spec, binding, world, data = fixture();processor = CreditPosting(spec, binding, world)
    first = processor.process(data)
    assert processor.process(first['data']) == first
    for rows in data.values(): rows.reverse()
    other = processor.process(data)
    assert first['data']['money.credit_event'] == other['data']['money.credit_event']


@pytest.mark.parametrize('change', [
    lambda c: c['invoice_outputs'].update(applied_credit='total'),
    lambda c: c.update(posting_probability=2), lambda c: c.update(posting_lag_hours=True),
    lambda c: c['source'].update(account_path='service.missing'),
])
def test_invalid_mappings_fail_before_processing(change):
    spec, binding, world, data = fixture();change(binding['parameters']['credit_posting'])
    with pytest.raises(ValueError, match='credit_posting'):
        CreditPosting(spec, binding, world)


def test_omitted_or_null_option_retains_legacy_engine_path():
    spec, binding, world, _ = fixture()
    binding['parameters'].pop('credit_posting')
    assert not CreditPosting(spec, binding, world).enabled
    binding['parameters']['credit_posting'] = None
    assert not CreditPosting(spec, binding, world).enabled


def test_sid_capped_evidence_credits_post_exactly_and_leave_gross_bill_and_native_adjustment_intact():
    import json
    from pathlib import Path
    import runpy
    import sys
    from telco_synthetic_data_framework.generate import World
    from test_sla_lineage import fixture as sla_fixture, run_sla
    root=Path(__file__).parents[1]/'examples/sid_telco_template'
    spec=json.loads((root/'schema_spec.json').read_text())
    sys.path.insert(0,str(root/'source'))
    try:binding=runpy.run_path(str(root/'source/credit_posting.py'))['activate'](spec['generation']['binding'])
    finally:sys.path.pop(0)
    binding['parameters']['credit_posting']['posting_probability']=1
    world=World(seed=11,customers=1,start=date(2026,1,1),end=date(2026,3,31),volumes={})
    data=sla_fixture();data['commercial.sla_violation']=run_sla(data)
    data['commercial.billing_account']=[{'billing_account_id':'BA','opened_at':datetime(2020,1,1),'closed_at':None,'account_status':'active'}]
    data['billing.customer_bill'][0].update(amount_due=100,payment_due_date=date(2026,3,1),bill_status='sent',previous_balance=0)
    data['billing.adjustment']=[{'customer_bill_adjustment_id':'native','billing_account_id':'BA','customer_bill_id':'B',
        'trouble_ticket_id':None,'adjustment_type':'goodwill_credit','amount':5,'created_at':datetime(2026,2,1)}]
    result=CreditPosting(spec,binding,world).process(data);out=result['data']
    assert result['posted_credits']==4 and sum(row['credit_amount'] for row in out['commercial.sla_violation'])==25
    posted=[row for row in out['billing.adjustment'] if row['adjustment_type']=='sla_credit']
    assert len(posted)==4 and sum(row['amount'] for row in posted)==25
    assert all(row['created_at']==datetime(2026,2,2) and row['customer_bill_id']=='B' for row in posted)
    bill,=out['billing.customer_bill']
    assert bill['amount_due']==100 and bill['applied_credit_amount']==25 and bill['allocated_cash_amount']==0 and bill['outstanding_amount']==75
    assert out['billing.bill_item']==data['billing.bill_item']
    assert data['billing.adjustment'][0] in out['billing.adjustment']
