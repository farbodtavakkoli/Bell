"""A closing parent preserves point outcomes and closes public child lifecycles."""
from datetime import date, timedelta
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.generate import World, draft_volumes, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.packs import Packs, draft_binding
from telco_synthetic_data_framework.spec import complete_spec

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('boundary', ['none', 'schema', 'pack'])
def test_planned_outcomes_change_only_with_a_public_lifecycle_boundary(monkeypatch, boundary):
    spec = complete_spec(spec_from_ddl('''
        CREATE TABLE model.account (id STRING PRIMARY KEY, opened_at TIMESTAMP NOT NULL, closed_at TIMESTAMP);
        CREATE TABLE model.payment_event (id STRING PRIMARY KEY,
          account_id STRING NOT NULL REFERENCES model.account(id), happened_at TIMESTAMP NOT NULL,
          state STRING NOT NULL);
    ''', name='planned-outcomes'))
    table = spec['tables'][1]
    state = next(c for c in table['columns'] if c['name'] == 'state')
    state.update(role='status', allowed_values=['pending', 'succeeded', 'failed'])
    if boundary != 'none':
        table['columns'].append(dict(name='finished_at', type='timestamp', nullable=True,
            role='end_time' if boundary == 'schema' else 'event_time'))
    original = Packs.skeletons_for
    original_parent = Packs.parent_table

    def skeletons(self, name, data, world, rng):
        if name != table['name']:
            return original(self, name, data, world, rng)
        return [self._skeleton(parent, parent['__start'] + timedelta(days=1), None,
                    f'{i}.{outcome}', {'state': outcome},
                    **({'end_columns': ['finished_at']} if boundary == 'pack' else {}))
                for i, parent in enumerate(data['model.account'])
                for outcome in (['pending'] if boundary != 'none' else ['succeeded', 'failed'])]

    monkeypatch.setattr(Packs, 'skeletons_for', skeletons)
    monkeypatch.setattr(Packs, 'parent_table',
        lambda self, name: 'model.account' if name == table['name'] else original_parent(self, name))
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=50,
        churn_share=1, net_growth_share=0, volumes={'model.account': {'rows': 50}, table['name']: {'rows': 1}})
    binding = {'concepts': {}}
    first = generate(spec, world, binding)
    assert first == generate(spec, world, binding)
    accounts = {r['id']: r for r in first['model.account']}
    rows = first[table['name']]
    eligible = [r for r in accounts.values() if r['__end'] is not None
        and r['__start'] + timedelta(days=1) <= r['__end']]
    assert len(eligible) >= 20
    assert len(rows) == len(eligible) * (2 if boundary == 'none' else 1)
    assert all(accounts[r['account_id']]['closed_at'] is not None for r in rows)
    if boundary == 'none':
        assert {r['state'] for r in rows} == {'succeeded', 'failed'}
        for i in range(0, len(rows), 2):
            assert [r['state'] for r in rows[i:i + 2]] == ['succeeded', 'failed']
    else:
        assert all(r['state'] in {'succeeded', 'failed'} for r in rows)
        assert all(r['finished_at'] == accounts[r['account_id']]['closed_at'] for r in rows)


def test_closed_account_payments_preserve_outcomes_and_allocation_conservation():
    spec = json.loads((ROOT / 'examples/cable_operator/schema_spec.json').read_text())
    binding = draft_binding(spec)
    binding['parameters'].update(
        failed_payment_share={'autopay': 1, 'prompt': 1, 'late': 1, 'non_payer': 1},
        partial_payment_probability=0,
        usage_events_per_day={'data': 0, 'voice': 0, 'sms': 0})
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=80,
        churn_share=1, net_growth_share=0, volumes=draft_volumes(spec, 80))
    first = generate(spec, world, binding)
    assert first == generate(spec, world, binding)
    concepts = binding['concepts']
    pay, alloc, account = [concepts[c] for c in ['payment', 'payment_allocation', 'billing_account']]
    key = lambda name: next(t['primary_key'][0] for t in spec['tables'] if t['name'] == name)
    accounts = {r[key(account['table'])]: r for r in first[account['table']]}
    allocation_amounts = {}
    for row in first[alloc['table']]:
        payment_id = row[alloc['columns']['payment']]
        allocation_amounts[payment_id] = allocation_amounts.get(payment_id, 0) + float(row[alloc['columns']['amount']])
    payments = [r for r in first[pay['table']]
        if accounts[r[pay['columns']['account']]]['__end'] is not None]
    assert payments and any(r.get('__meta', {}).get('failed') for r in payments)
    assert any(not r.get('__meta', {}).get('failed') for r in payments)
    for row in payments:
        amount = float(row[pay['columns']['amount']])
        allocated = allocation_amounts.get(row[key(pay['table'])], 0)
        assert amount > 0
        if row.get('__meta', {}).get('failed'):
            assert row[pay['columns']['status']] == 'FAILED'
            assert allocated == 0
        else:
            assert row[pay['columns']['status']] == 'POSTED'
            assert allocated == pytest.approx(amount, abs=.005)
    for name, field in [('subscription', 'end'), ('ticket', 'resolved')]:
        entry = concepts[name]
        ended = [r for r in first[entry['table']] if r.get(entry['columns'].get(field)) is not None]
        assert ended
        column = entry['columns']['status']
        assert all(str(r[column]).upper() not in {'ACTIVE', 'PENDING', 'OPEN', 'IN_PROGRESS'} for r in ended)
