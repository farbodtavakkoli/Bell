"""Collections and statement settlement consume the same cash known at the snapshot."""
from copy import deepcopy
from datetime import date, datetime

import pytest

from telco_synthetic_data_framework.generate import KeyedRandom
from test_financial_timeline import fixture, payment, statement


def collections_fixture():
    packs, data = fixture()
    invoice = statement('old', datetime(2025, 12, 1))
    data['money.statement'] = [invoice]
    packs.tables['money.collection_case'] = {
        'name': 'money.collection_case', 'primary_key': ['key'],
        'columns': [
            {'name': 'key', 'type': 'string'},
            {'name': 'holder', 'type': 'string'},
            {'name': 'overdue', 'type': 'double', 'role': 'amount'},
            {'name': 'stage', 'type': 'string', 'allowed_values': ['reminder', 'soft_suspend', 'hard_suspend', 'agency', 'resolved']},
            {'name': 'outcome', 'type': 'string', 'allowed_values': ['open', 'paid']},
            {'name': 'opened', 'type': 'timestamp', 'role': 'created_at'},
            {'name': 'closed', 'type': 'timestamp', 'role': 'end_time'}],
        'foreign_keys': [{'columns': ['holder'], 'references_table': 'money.account', 'references_columns': ['key']}],
    }
    data['money.collection_case'] = [{'key': 'case', 'holder': 'a', 'overdue': 100.0,
        'stage': 'reminder', 'outcome': 'open', 'opened': datetime(2026, 1, 21),
        'closed': None, '__start': datetime(2026, 1, 21), '__end': None}]
    return packs, data


@pytest.mark.parametrize('state', ['pending', 'scheduled', 'processing', 'initiated',
    'authorized', 'authorised', 'cancelled', 'failed', 'returned', 'reversed'])
def test_nonposted_cash_does_not_reduce_statement_or_collection_debt(state):
    packs, data = collections_fixture()
    data['money.cash'] = [payment('p', 'old', datetime(2026, 1, 25), 100, state)]
    data['money.cash'][0]['__meta'] = {'invoice': data['money.statement'][0]}
    packs._post_body(data, KeyedRandom(11))
    packs._collections_follow_unpaid(data, KeyedRandom(11))
    assert data['money.statement'][0]['paid'] == 0
    assert data['money.statement'][0]['state'] == 'overdue'
    assert data['money.collection_case'][0]['overdue'] == 100
    assert data['money.collection_case'][0]['outcome'] == 'open'
    assert data['money.collection_case'][0]['closed'] is None


@pytest.mark.parametrize('amount,at,paid,unpaid', [
    (100, datetime(2026, 1, 25), 100, 0),
    (35, datetime(2026, 1, 25), 35, 65),
    (100, datetime(2026, 4, 1), 0, 100),
    (100, datetime(2026, 3, 31, 23, 59, 59), 100, 0),
])
def test_paid_partial_future_and_boundary_receipts_drive_snapshot_debt(amount, at, paid, unpaid):
    packs, data = collections_fixture()
    data['money.cash'] = [payment('p', 'old', at, amount)]
    packs._post_body(data, KeyedRandom(11))
    packs._collections_follow_unpaid(data, KeyedRandom(11))
    assert data['money.statement'][0]['paid'] == paid
    assert data['money.statement'][0]['state'] == ('paid' if unpaid == 0 else 'partially_paid' if paid else 'overdue')
    if unpaid:
        case = data['money.collection_case'][0]
        assert case['overdue'] == unpaid and case['outcome'] == 'open' and case['closed'] is None
    # A fully paid invoice creates no current debt. Existing historical-case
    # generation is separate from the cash ledger and is not asserted as causal.
    else:
        assert all(case['outcome'] != 'open' for case in data['money.collection_case'])


def test_paid_in_full_records_first_cumulative_settlement_and_keeps_later_credit_separate():
    packs, data = fixture()
    packs.concepts['invoice']['columns']['paid_in_full'] = 'settled_at'
    packs.tables['money.statement']['columns'].append({'name': 'settled_at', 'type': 'timestamp'})
    data['money.statement'] = [statement('j', datetime(2026, 1, 1)), statement('f', datetime(2026, 2, 1))]
    data['money.cash'] = [payment('p1', 'j', datetime(2026, 1, 15), 30),
                          payment('p2', 'j', datetime(2026, 1, 25), 70),
                          payment('p3', 'j', datetime(2026, 2, 15), 20)]
    packs._post_body(data, KeyedRandom(11))
    assert data['money.statement'][0]['paid'] == 120
    assert data['money.statement'][0]['settled_at'] == datetime(2026, 1, 25)
    assert data['money.statement'][1]['opening'] == 0
    assert data['money.statement'][1]['paid'] == 0
    assert data['money.statement'][1]['settled_at'] is None
    reference = deepcopy(data['money.statement'])
    data['money.cash'].reverse()
    packs._post_body(data, KeyedRandom(11))
    assert data['money.statement'] == reference


def test_allocated_receipts_apply_only_to_their_invoice_and_pending_credit_stays_out():
    packs, data = fixture()
    data['money.statement'] = [statement('j', datetime(2026, 1, 1)), statement('f', datetime(2026, 2, 1))]
    data['money.cash'] = [payment('posted', None, datetime(2026, 1, 15), 40),
                          payment('pending', None, datetime(2026, 1, 15), 60, 'pending')]
    data['money.allocation'] = [{'payment': 'posted', 'bill': 'j', 'amount': 40},
                               {'payment': 'pending', 'bill': 'j', 'amount': 60}]
    packs._post_body(data, KeyedRandom(11))
    assert [row['paid'] for row in data['money.statement']] == [40, 0]
    assert data['money.statement'][1]['opening'] == 60


def test_omitted_timeline_retains_existing_metadata_payment_behavior():
    packs, data = fixture(enabled=False)
    bill = statement('j', datetime(2026, 1, 1))
    data['money.statement'] = [bill]
    receipt = payment('p', 'j', datetime(2026, 4, 1), 100, 'pending')
    receipt['__meta'] = {'invoice': bill}
    data['money.cash'] = [receipt]
    packs._post_body(data, KeyedRandom(11))
    assert bill['paid'] == 100 and bill['state'] == 'paid'
