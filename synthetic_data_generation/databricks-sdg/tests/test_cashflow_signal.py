"""Public baseline signals affect cashflow without using evaluated outcomes."""
from copy import deepcopy

import pytest

from test_bill_cashflow import fixture
from telco_synthetic_data_framework.bill_cashflow import BillCashflow
from telco_synthetic_data_framework.cashflow_signal import CashflowSignal
from telco_synthetic_data_framework.generate import KeyedRandom, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


def scenario():
    spec, binding, world = fixture()
    spec['tables'] += spec_from_ddl('''
CREATE TABLE fin.signal (id TEXT PRIMARY KEY, score INT);
CREATE TABLE fin.rating (role_id TEXT NOT NULL REFERENCES fin.role(id),
 signal_id TEXT PRIMARY KEY REFERENCES fin.signal(id));
''', name='signals')['tables']
    for name in ('fin.role', 'fin.account', 'fin.billing_account', 'fin.method', 'fin.signal'):
        world.volumes[name] = {'rows': 100, 'age_days': [1000, 1200], 'churn_share': 0}
    world.volumes['fin.bill'] = {'rows': 1200, 'in_window': True}
    world.volumes['fin.signal']['rows'] = 0
    world.volumes['fin.signal']['catalog_entries'] = [{'id': f'signal-{i}', 'score': 400 if i < 50 else 800}
                                    for i in range(100)]
    binding['behaviors'].append({
        'kind': 'records', 'table': 'fin.rating', 'parent': 'fin.role',
        'parent_column': 'role_id', 'fields': {}, 'needs': ['fin.role', 'fin.signal'],
        'lifetime': 'inherit', 'reference_choices': {
            'signal_id': {'table': 'fin.signal', 'required': True, 'unique': True}}})
    binding['bill_cashflow']['payer_signal'] = {
        'context': {'association': 'fin.bill_owner', 'owner': 'account_id', 'identity': 'role_id'},
        'source': {'association': 'fin.rating', 'identity': 'role_id', 'value': 'signal_id.score'},
        'bands': [{'maximum': 600, 'on_time_share': .4, 'late_share': .45},
                  {'maximum': 850, 'on_time_share': .9, 'late_share': .08}]}
    return spec, binding, world


def test_public_signal_changes_probabilities_and_preserves_heterogeneous_payments():
    spec, binding, world = scenario()
    data = generate(spec, world, binding)
    assert data == generate(spec, world, binding)
    scores = {r['id']: r['score'] for r in data['fin.signal']}
    ratings = {r['role_id']: scores[r['signal_id']] for r in data['fin.rating']}
    owners = {r['account_id']: r['role_id'] for r in data['fin.bill_owner']}
    payments = {r['id']: r for r in data['fin.receipt']}
    applications = {r['id']: payments[r['receipt_id']] for r in data['fin.application']}
    allocations = {r['bill_id']: applications[r['application_id']] for r in data['fin.allocation']}
    groups = {400: [], 800: []}
    for bill in data['fin.bill']:
        if bill['due'] > world.end_ts:
            continue
        pay = allocations.get(bill['id'])
        late = bill['remaining'] > 0 or pay is None or pay['paid_at'] > bill['due']
        groups[ratings[owners[bill['account_id']]]].append(late)
    assert all(len(v) > 100 and {False, True} == set(v) for v in groups.values())
    assert sum(groups[400]) / len(groups[400]) > sum(groups[800]) / len(groups[800]) + .15
    assert {r['score'] for r in data['fin.signal']} == {400, 800}


def test_missing_or_null_signal_retains_original_policy_exactly():
    spec, binding, world = scenario()
    original = deepcopy(binding)
    original['bill_cashflow'].pop('payer_signal')
    binding['behaviors'][-1]['share'] = original['behaviors'][-1]['share'] = 0
    assert generate(spec, world, binding) == generate(spec, world, original)
    binding['behaviors'][-1].pop('share')
    original['behaviors'][-1].pop('share')
    for row in world.volumes['fin.signal']['catalog_entries']:
        row['score'] = None
    assert generate(spec, world, binding) == generate(spec, world, original)


@pytest.mark.parametrize('value', [None, [], {}, {'context': {}}, {'extra': 1}])
def test_invalid_signal_shape_fails_with_configuration_error(value):
    spec, binding, world = scenario()
    binding['bill_cashflow']['payer_signal'] = value
    if value is None:
        generate(spec, world, binding)
    else:
        with pytest.raises(ValueError, match='payer_signal'):
            generate(spec, world, binding)


@pytest.mark.parametrize('bands', [[], [None], [{'maximum': 850}],
    [{'maximum': 850, 'on_time_share': .9, 'late_share': .2}],
    [{'maximum': 850, 'on_time_share': float('nan'), 'late_share': .1}],
    [{'maximum': True, 'on_time_share': .9, 'late_share': .1}],
    [{'maximum': 850, 'on_time_share': -.1, 'late_share': .1}],
    [{'maximum': 850, 'on_time_share': .5, 'late_share': .1},
     {'maximum': 800, 'on_time_share': .5, 'late_share': .1}]])
def test_invalid_bands_are_rejected(bands):
    spec, binding, world = scenario()
    binding['bill_cashflow']['payer_signal']['bands'] = bands
    with pytest.raises(ValueError, match='payer_signal'):
        generate(spec, world, binding)


@pytest.mark.parametrize('side,field,value', [
    ('context', 'owner', 'role_id'), ('context', 'identity', 'missing'),
    ('source', 'value', 'signal_id.id'), ('source', 'association', 'missing'),
    ('source', 'identity', 'signal_id')])
def test_mismatched_keys_and_nonnumeric_values_are_rejected(side, field, value):
    spec, binding, world = scenario()
    binding['bill_cashflow']['payer_signal'][side][field] = value
    with pytest.raises(ValueError, match='payer_signal'):
        generate(spec, world, binding)


def test_derived_and_temporal_sources_cannot_feed_baseline_signal():
    spec, binding, world = scenario()
    binding['derived'] = {'fin.rating': 'SELECT * FROM {fin.rating}'}
    with pytest.raises(ValueError, match='without derived'):
        generate(spec, world, binding)
    binding.pop('derived')
    next(t for t in spec['tables'] if t['name'] == 'fin.signal')['columns'].append(
        {'name': 'recorded', 'type': 'timestamp', 'role': 'created_at'})
    with pytest.raises(ValueError, match='undated baseline'):
        generate(spec, world, binding)


def test_duplicate_signals_and_changed_ownership_are_rejected():
    spec, binding, world = scenario()
    data = generate(spec, world, binding)
    signal = CashflowSignal({t['name']: t for t in spec['tables']}, binding['bill_cashflow'], binding)
    signal.policies(data)
    data['fin.rating'].append(dict(data['fin.rating'][0]))
    with pytest.raises(ValueError, match='multiple signals'):
        signal.values(data)
    data['fin.rating'].pop()
    data['fin.bill_owner'][0]['role_id'] = data['fin.bill_owner'][1]['role_id']
    with pytest.raises(ValueError, match='ownership changed'):
        signal.validate(data)


def test_signal_readback_rejects_changed_value_even_within_same_band():
    spec, binding, world = scenario()
    data = generate(spec, world, binding)
    cashflow = BillCashflow(spec, binding, world, KeyedRandom(world.seed))
    cashflow.prepare('fin.bill', data)
    data['fin.signal'][0]['score'] += 1
    with pytest.raises(ValueError, match='signal value or ownership changed'):
        cashflow.signal.validate(data)


def test_source_values_outside_configured_bands_are_rejected():
    spec, binding, world = scenario()
    for row in world.volumes['fin.signal']['catalog_entries']:
        row['score'] = 900
    with pytest.raises(ValueError, match='exceeds the final'):
        generate(spec, world, binding)
