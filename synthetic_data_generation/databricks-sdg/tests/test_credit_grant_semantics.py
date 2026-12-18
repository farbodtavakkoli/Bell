"""Account credit grants and actual bill debt reductions remain distinct."""
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path

from telco_synthetic_data_framework.credit_posting import CreditPosting
from telco_synthetic_data_framework.evaluate.loop import schema_text
from test_credit_posting import fixture

ROOT = Path(__file__).resolve().parents[1]


def test_outage_account_grant_is_retained_without_bill_origin_or_financial_application():
    spec, binding, world, data = fixture()
    data['contract.credit'] = []
    grant = {'key': 'outage-grant', 'holder': 'a', 'bill': None, 'kind': 'outage_credit',
             'amount': 12, 'created': datetime(2026, 1, 10)}
    data['money.adjustment'] = [grant]
    before = deepcopy(data)
    result = CreditPosting(spec, binding, world).process(data)
    out = result['data']
    assert data == before
    assert out['money.adjustment'] == [grant]
    assert result['posted_credits'] == result['ledger_entries'] == 0
    assert out['money.credit_event'] == []
    assert all(bill['applied'] == 0 and bill['debt'] == bill['total'] for bill in out['money.statement'])
    assert out['money.cash'] == before['money.cash']
    assert out['money.allocation'] == before['money.allocation']


def test_sql_schema_context_distinguishes_grant_origin_funding_and_net_application():
    spec = json.loads((ROOT / 'examples/sid_telco_template/schema_spec.json').read_text())
    tables = {table['name']: table for table in spec['tables']}
    grants = {fk['columns'][0]: fk.get('description', '') for fk in tables['billing.adjustment']['foreign_keys']}
    events = {fk['columns'][0]: fk.get('description', '') for fk in tables['billing.account_credit_event']['foreign_keys']}
    assert 'account-level grants' in grants['billing_account_id']
    assert 'does not prove that a bill was reduced' in grants['billing_account_id']
    assert 'A shared account does not establish a bill origin' in grants['customer_bill_id']
    assert 'Exact causal technical ticket' in grants['trouble_ticket_id']
    assert 'SLA credits only' in events['customer_bill_adjustment_id']
    assert 'Net both event types at the requested snapshot' in events['customer_bill_id']
    text = schema_text(spec, lambda name: 'tenant.' + name)
    for meaning in [*grants.values(), *events.values()]:
        if meaning:
            assert 'Relationship meaning: ' + meaning in text
