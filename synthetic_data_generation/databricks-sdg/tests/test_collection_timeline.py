"""Native collection episodes are closed only by allocated posted cash."""
from copy import deepcopy
from datetime import date, datetime, timedelta

import pytest

from telco_synthetic_data_framework.generate import KeyedRandom
from telco_synthetic_data_framework.packs import Packs, binding_edges
from test_collections_posted_cash import collections_fixture
from test_financial_timeline import payment, statement


def configuration():
    return {'table': 'money.collection_case', 'columns': {'account': 'holder', 'opened': 'opened',
        'closed': 'closed', 'amount': 'overdue', 'stage': 'stage', 'outcome': 'outcome'},
        'states': {'open': 'open', 'paid': 'paid', 'resolved': 'resolved'}, 'reminder_after_days': 30,
        'stages': [{'after_days': 0, 'value': 'reminder'}, {'after_days': 15, 'value': 'soft_suspend'},
                   {'after_days': 45, 'value': 'hard_suspend'}, {'after_days': 75, 'value': 'agency'}]}


def fixture():
    original, data = collections_fixture()
    binding = deepcopy(original.binding)
    binding['parameters']['collection_timeline'] = configuration()
    packs = Packs(binding, {'tables': list(original.tables.values())})
    packs._world = original._world
    data['money.collection_case'] = []
    data['money.statement'] = []
    return packs, data


def bill(identity='bill', due=datetime(2026, 1, 1), amount=100):
    row = statement(identity, datetime(2025, 12, 1), amount)
    row['due'] = due
    return row


def plan(packs, data):
    return packs.collection_timeline.plan(data, packs._world)


def test_paid_late_case_opens_after_lag_and_closes_at_exact_full_payment_time():
    packs, data = fixture()
    data['money.statement'] = [bill()]
    paid_at = datetime(2026, 2, 10, 14, 22, 15)
    data['money.cash'] = [payment('p', 'bill', paid_at, 100)]
    episode, = plan(packs, data)
    assert episode['opened'] == datetime(2026, 1, 31)
    assert episode['closed'] == paid_at
    assert episode['invoice_ids'] == ['bill']
    row = packs.collection_timeline._public(episode)
    assert row['outcome'] == 'paid' and row['stage'] == 'resolved' and row['overdue'] == 100


@pytest.mark.parametrize('paid_at', [datetime(2026, 1, 1), datetime(2026, 1, 20), datetime(2026, 1, 31)])
def test_paid_before_or_at_reminder_threshold_does_not_create_a_case(paid_at):
    packs, data = fixture()
    data['money.statement'] = [bill()]
    data['money.cash'] = [payment('p', 'bill', paid_at, 100)]
    assert plan(packs, data) == []


def test_date_due_is_end_of_day_and_exact_threshold_cash_prevents_a_case():
    packs, data = fixture()
    data['money.statement'] = [bill(due=date(2026, 1, 1))]
    threshold = datetime(2026, 1, 31, 23, 59, 59)
    data['money.cash'] = [payment('p', 'bill', threshold, 100)]
    assert plan(packs, data) == []
    data['money.cash'] = []
    assert plan(packs, data)[0]['opened'] == threshold


def test_partial_receipts_reduce_current_balance_without_closing_the_episode():
    packs, data = fixture()
    data['money.statement'] = [bill()]
    data['money.cash'] = [payment('pre', 'bill', datetime(2026, 1, 5), 20),
                          payment('partial', 'bill', datetime(2026, 2, 5), 35)]
    episode, = plan(packs, data)
    assert episode['closed'] is None and episode['remaining'] == 4500 and episode['peak'] == 8000
    assert packs.collection_timeline._public(episode)['overdue'] == 45


def test_overlapping_aged_debts_merge_until_every_invoice_is_paid():
    packs, data = fixture()
    data['money.statement'] = [bill('a'), bill('b', datetime(2026, 1, 20), 80)]
    data['money.cash'] = [payment('partial', 'a', datetime(2026, 2, 10), 30),
                          payment('settle_a', 'a', datetime(2026, 2, 25), 70),
                          payment('settle_b', 'b', datetime(2026, 3, 3, 9, 12), 80)]
    episode, = plan(packs, data)
    assert episode['opened'] == datetime(2026, 1, 31)
    assert episode['closed'] == datetime(2026, 3, 3, 9, 12)
    assert episode['invoice_ids'] == ['a', 'b'] and episode['peak'] == 15000


def test_separated_debt_episodes_get_stable_distinct_keys_and_no_cross_invoice_credit():
    packs, data = fixture()
    data['money.statement'] = [bill('a'), bill('b', datetime(2026, 2, 1))]
    data['money.cash'] = [payment('p', 'a', datetime(2026, 2, 2), 150)]
    episodes = plan(packs, data)
    assert len(episodes) == 2 and episodes[0]['id'] != episodes[1]['id']
    assert episodes[0]['closed'] == datetime(2026, 2, 2)
    assert episodes[1]['closed'] is None and episodes[1]['remaining'] == 10000
    keys = [row['id'] for row in episodes]
    data['money.statement'].reverse()
    data['money.cash'].reverse()
    assert [row['id'] for row in plan(packs, data)] == keys


@pytest.mark.parametrize('state', ['pending', 'processing', 'authorized', 'returned', 'reversed', 'failed'])
def test_nonposted_or_reversed_receipt_never_closes_a_case(state):
    packs, data = fixture()
    data['money.statement'] = [bill()]
    data['money.cash'] = [payment('p', 'bill', datetime(2026, 2, 10), 100, state)]
    episode, = plan(packs, data)
    assert episode['closed'] is None and episode['remaining'] == 10000


def test_future_cash_is_excluded_and_cash_exactly_at_snapshot_is_known():
    packs, data = fixture()
    data['money.statement'] = [bill()]
    data['money.cash'] = [payment('p', 'bill', packs._world.end_ts + timedelta(microseconds=1), 100)]
    assert plan(packs, data)[0]['closed'] is None
    data['money.cash'][0]['at'] = packs._world.end_ts
    assert plan(packs, data)[0]['closed'] == packs._world.end_ts


def test_due_threshold_beyond_snapshot_does_not_create_a_premature_case():
    packs, data = fixture()
    data['money.statement'] = [bill(due=datetime(2026, 3, 10))]
    assert plan(packs, data) == []


def test_same_timestamp_payment_and_new_debt_keep_one_continuous_episode():
    packs, data = fixture()
    data['money.statement'] = [bill('a'), bill('b', datetime(2026, 1, 20))]
    data['money.cash'] = [payment('p', 'a', datetime(2026, 2, 19), 100)]
    episode, = plan(packs, data)
    assert episode['invoice_ids'] == ['a', 'b'] and episode['opened'] == datetime(2026, 1, 31)
    assert episode['closed'] is None and episode['remaining'] == 10000


def test_closed_owner_is_not_an_invented_settlement_and_real_prior_settlement_is_retained():
    packs, data = fixture()
    data['money.account'][0]['__end'] = datetime(2026, 2, 20)
    data['money.statement'] = [bill()]
    assert plan(packs, data) == []
    assert packs.collection_timeline.diagnostics['unresolved_closed_accounts_suppressed'] == 1
    data['money.cash'] = [payment('p', 'bill', datetime(2026, 2, 10), 100)]
    assert plan(packs, data)[0]['closed'] == datetime(2026, 2, 10)


def test_shadow_financial_post_does_not_mutate_source_rows_or_use_random_row_budget():
    packs, data = fixture()
    data['money.statement'] = [bill()]
    cash = payment('p', 'bill', datetime(2026, 2, 10), 100)
    cash['__meta'] = {'invoice': data['money.statement'][0]}
    data['money.cash'] = [cash]
    packs._world.volumes['money.collection_case'] = {'rows': 0}
    original = deepcopy(data)
    skeleton, = packs.collection_timeline.skeletons(data, packs._world, KeyedRandom(11))
    assert data == original
    assert skeleton['__start'] == datetime(2026, 1, 31) and skeleton['__end'] == datetime(2026, 2, 10)
    assert skeleton['__preset']['outcome'] == 'paid'
    assert skeleton['__parent']['key'] == 'a'
    assert ('money.collection_case', 'money.cash') in binding_edges(packs.binding)


def test_public_rows_are_revalidated_against_final_ledger_without_repairs():
    packs, data = fixture()
    data['money.statement'] = [bill()]
    episode, = plan(packs, data)
    row = packs.collection_timeline._public(episode) | {'__start': episode['opened'], '__end': episode['closed']}
    data['money.collection_case'] = [row]
    packs.collection_timeline.validate(data, packs._world)
    row['closed'] = datetime(2026, 3, 1)
    with pytest.raises(ValueError, match='cash-backed dates'):
        packs.collection_timeline.validate(data, packs._world)
    assert row['closed'] == datetime(2026, 3, 1)


def test_actual_allocated_cash_cannot_settle_a_different_owners_debt():
    packs, data = fixture()
    data['money.statement'] = [bill()]
    cash = payment('p', 'bill', datetime(2026, 2, 10), 100)
    cash['holder'] = 'b'
    data['money.cash'] = [cash]
    with pytest.raises(ValueError, match='crosses billing-account ownership'):
        plan(packs, data)


@pytest.mark.parametrize('change', [
    lambda c: c.update(reminder_after_days=0), lambda c: c.update(reminder_after_days=True),
    lambda c: c['columns'].update(closed='opened'), lambda c: c['states'].update(paid='imaginary'),
    lambda c: c.update(stages=[{'after_days': 1, 'value': 'reminder'}]),
    lambda c: c.update(stages=[{'after_days': 0, 'value': 'imaginary'}]),
])
def test_invalid_configuration_fails_before_generation(change):
    packs, _ = fixture()
    binding = deepcopy(packs.binding)
    change(binding['parameters']['collection_timeline'])
    with pytest.raises(ValueError, match='collection_timeline'):
        Packs(binding, {'tables': list(packs.tables.values())})


def test_conflicting_amount_scale_is_rejected_and_omission_keeps_legacy_builder():
    packs, _ = fixture()
    binding = deepcopy(packs.binding)
    binding['effects'] = [{'type': 'scale', 'table': 'money.collection_case', 'column': 'overdue',
                          'by': 'money.collection_case.stage', 'factors': {'agency': 2}}]
    with pytest.raises(ValueError, match='remove effects'):
        Packs(binding, {'tables': list(packs.tables.values())})
    binding['parameters'].pop('collection_timeline')
    legacy = Packs(binding, {'tables': list(packs.tables.values())})
    assert legacy.collection_timeline.table is None and legacy.parent_table('money.collection_case') is None


def test_native_generator_finalizes_cash_backed_skeletons_and_ignores_zero_slot_budget(monkeypatch):
    from telco_synthetic_data_framework.generate import generate
    packs, _ = fixture()
    spec = {'name': 'native-collection-episode', 'tables': deepcopy(list(packs.tables.values()))}
    binding = deepcopy(packs.binding)
    binding['concepts'].pop('payment_allocation')
    cash_table = next(table for table in spec['tables'] if table['name'] == 'money.cash')
    cash_table['foreign_keys'].append({'columns': ['bill'], 'references_table': 'money.statement',
                                       'references_columns': ['key']})
    world = deepcopy(packs._world)
    world.volumes = {table['name']: {'rows': 0} for table in spec['tables']}
    world.volumes['money.account'] = {'rows': 1}

    def invoices(self, data, world, rng):
        self._world = world
        owner = data['money.account'][0]
        return [self._skeleton(owner, datetime(2025, 12, 1), None, 'bill', {
            'key': 'bill', 'holder': owner['key'], 'issued': datetime(2025, 12, 1),
            'due': datetime(2026, 1, 1), 'total': 100, 'paid': 0, 'opening': 0, 'state': 'open'})]

    def receipts(self, data, world, rng):
        invoice = data['money.statement'][0]
        at = datetime(2026, 2, 10, 14, 22, 15)
        return [self._skeleton(invoice, at, None, 'cash', {'key': 'cash', 'holder': invoice['holder'],
            'bill': invoice['key'], 'cash': 100, 'at': at, 'state': 'posted'}, invoice=invoice)]

    monkeypatch.setattr(Packs, '_invoice', invoices)
    monkeypatch.setattr(Packs, '_payment', receipts)
    diagnostics = {}
    data = generate(spec, world, binding, diagnostics=diagnostics)
    case, = data['money.collection_case']
    assert case['opened'] == case['__start'] == datetime(2026, 1, 31, 23, 59, 59)
    assert case['closed'] == case['__end'] == datetime(2026, 2, 10, 14, 22, 15)
    assert case['holder'] == data['money.account'][0]['key']
    assert case['outcome'] == 'paid' and case['stage'] == 'resolved'
    assert diagnostics['collection_timeline']['paid'] == 1


def test_sid_activation_is_explicit_and_removes_only_the_declared_amount_scale():
    import json
    from pathlib import Path
    import runpy
    example = Path(__file__).parents[1] / 'examples/sid_telco_template'
    spec = json.loads((example / 'schema_spec.json').read_text())
    original = spec['generation']['binding']
    before = deepcopy(original)
    helper = runpy.run_path(str(example / 'source/collection_timeline.py'))
    enabled = helper['activate'](original)
    assert original == before and original['parameters'].get('collection_timeline') is None
    assert len(enabled['effects']) == len(original['effects']) - 1
    assert enabled['parameters']['collection_timeline'] == helper['CONFIGURATION']
    assert Packs(enabled, spec).collection_timeline.table == 'billing.collection_case'
