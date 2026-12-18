"""Recurring events retain an entity preference without altering event production."""
from collections import defaultdict
from copy import deepcopy
from datetime import date

import pytest

from telco_synthetic_data_framework.category_preferences import CategoryPreferences
from telco_synthetic_data_framework.generate import KeyedRandom, World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import table_index


def fixture(share=.1):
    spec = spec_from_ddl('''CREATE TABLE crm.member (id STRING PRIMARY KEY);
    CREATE TABLE finance.wallet (id STRING PRIMARY KEY, member STRING NOT NULL REFERENCES crm.member(id));
    CREATE TABLE finance.reload (id STRING PRIMARY KEY, wallet STRING NOT NULL REFERENCES finance.wallet(id),
      route STRING NOT NULL, amount DECIMAL(12,2) NOT NULL, requested TIMESTAMP NOT NULL);''', name='preferences')
    table = table_index(spec)['finance.reload']
    for col in table['columns']:
        if col['name'] == 'route':
            col.update(role='category', allowed_values=['automatic', 'online', 'shop'],
                       value_weights={'automatic': .5, 'online': .35, 'shop': .15})
        if col['name'] == 'requested':
            col['role'] = 'created_at'
        if col['name'] == 'amount':
            col.update(role='amount', ranges={'by': 'route', 'values': {v: [15, 60] for v in ['automatic', 'online', 'shop']}})
    cfg = {'table': 'finance.reload', 'column': 'route', 'entity': 'wallet.member', 'independent_share': share}
    binding = {'concepts': {}, 'parameters': {'event_category_preferences': [cfg]}}
    world = World(seed=37, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=40,
        churn_share=0, net_growth_share=0, volumes={'crm.member': {'rows': 40},
        'finance.wallet': {'per': 'crm.member', 'via': ['member'], 'mean': 2},
        'finance.reload': {'per': 'finance.wallet', 'via': ['wallet'], 'mean': 12, 'in_window': True}})
    return spec, binding, world


def test_entity_preference_spans_wallets_without_changing_any_other_generated_field():
    spec, binding, world = fixture(0)
    ordinary = deepcopy(binding);ordinary['parameters'].pop('event_category_preferences')
    before, after = generate(spec, world, ordinary), generate(spec, world, binding)
    assert before['crm.member'] == after['crm.member'] and before['finance.wallet'] == after['finance.wallet']
    wallet = {r['id']: r['member'] for r in after['finance.wallet']}
    routes, wallets = defaultdict(set), defaultdict(set)
    assert len(before['finance.reload']) == len(after['finance.reload']) > 100
    for old, new in zip(before['finance.reload'], after['finance.reload']):
        assert {k: v for k, v in old.items() if k != 'route'} == {k: v for k, v in new.items() if k != 'route'}
        routes[wallet[new['wallet']]].add(new['route'])
        wallets[wallet[new['wallet']]].add(new['wallet'])
    assert all(len(v) == 1 for v in routes.values())
    assert any(len(v) > 1 for v in wallets.values())
    assert len({next(iter(v)) for v in routes.values()}) > 1


@pytest.mark.parametrize('option', [None, []])
def test_absent_null_and_empty_option_preserve_exact_native_world(option):
    spec, binding, world = fixture()
    plain = deepcopy(binding);plain['parameters'].pop('event_category_preferences')
    binding['parameters']['event_category_preferences'] = option
    assert generate(spec, world, plain) == generate(spec, world, binding)


def test_fully_independent_mode_preserves_every_ordinary_event_draw():
    spec, binding, world = fixture(1)
    ordinary = deepcopy(binding);ordinary['parameters'].pop('event_category_preferences')
    assert generate(spec, world, ordinary) == generate(spec, world, binding)


def test_independent_events_retain_existing_values_and_preserve_counts_dates_and_amounts():
    spec, binding, world = fixture(.15)
    ordinary = deepcopy(binding);ordinary['parameters'].pop('event_category_preferences')
    preferred = deepcopy(binding);preferred['parameters']['event_category_preferences'][0]['independent_share'] = 0
    before, after, steady = (generate(spec, world, b) for b in [ordinary, binding, preferred])
    assert any(a['route'] != b['route'] for a, b in zip(after['finance.reload'], steady['finance.reload']))
    assert any(a['route'] != b['route'] for a, b in zip(after['finance.reload'], before['finance.reload']))
    for old, new, stable in zip(before['finance.reload'], after['finance.reload'], steady['finance.reload']):
        assert new['route'] in {old['route'], stable['route']}
        assert {k: v for k, v in old.items() if k != 'route'} == {k: v for k, v in new.items() if k != 'route'}


def test_preference_is_invariant_to_event_parent_and_mapping_order():
    spec, binding, world = fixture(.15)
    plain = deepcopy(binding);plain['parameters'].pop('event_category_preferences')
    data = generate(spec, world, plain)
    def select(reverse):
        current = deepcopy(data)
        if reverse:
            for rows in current.values():rows.reverse()
        wallets = {r['id']: r for r in current['finance.wallet']}
        policy = CategoryPreferences(table_index(spec), binding)
        for row in current['finance.reload']:
            policy.apply('finance.reload', row, KeyedRandom(world.seed),
                         lambda path, row=row: wallets[row['wallet']]['member'], set())
        policy.validate_readback(current)
        return {r['id']: r['route'] for r in current['finance.reload']}
    assert select(False) == select(True)


def test_presets_remain_authoritative_and_final_rewrites_fail_readback():
    spec, binding, world = fixture(0)
    tables = table_index(spec)
    policy = CategoryPreferences(tables, binding)
    row = {'id': 'event', 'wallet': 'wallet', 'route': 'shop'}
    policy.apply('finance.reload', row, KeyedRandom(7), lambda path: 'member', {'route'})
    assert row['route'] == 'shop' and not policy.expected
    policy.apply('finance.reload', row, KeyedRandom(7), lambda path: 'member', set())
    data = {'finance.reload': [row], 'finance.wallet': [{'id': 'wallet', 'member': 'member'}]}
    policy.validate_readback(data)
    row['route'] = next(v for v in ['automatic', 'online', 'shop'] if v != row['route'])
    with pytest.raises(ValueError, match='selected category changed'):
        policy.validate_readback(data)


@pytest.mark.parametrize('change', [
    {'table': 'missing'}, {'column': 'amount'}, {'column': 'id'}, {'entity': 'wallet.missing'},
    {'entity': 'missing.id'}, {'independent_share': True}, {'independent_share': -.1},
    {'independent_share': 1.1}, {'independent_share': float('nan')}, {'extra': 1},
])
def test_invalid_mapping_fails_before_generation(change):
    spec, binding, world = fixture()
    binding['parameters']['event_category_preferences'][0].update(change)
    with pytest.raises(ValueError, match='event_category_preferences'):
        generate(spec, world, binding)


def test_duplicate_output_conditional_weights_and_deferred_entity_paths_are_rejected():
    spec, binding, world = fixture()
    binding['parameters']['event_category_preferences'] *= 2
    with pytest.raises(ValueError, match='only one preference'):
        generate(spec, world, binding)
    spec, binding, _ = fixture()
    table_index(spec)['finance.reload']['columns'][2]['weights_by'] = {'by': 'wallet', 'values': {}}
    with pytest.raises(ValueError, match='static declared values'):
        CategoryPreferences(table_index(spec), binding)
    spec, binding, _ = fixture()
    table_index(spec)['finance.reload']['columns'][1]['nullable'] = True
    with pytest.raises(ValueError, match='required single-column'):
        CategoryPreferences(table_index(spec), binding)
    spec, binding, _ = fixture()
    policy = CategoryPreferences(table_index(spec), binding)
    with pytest.raises(ValueError, match='settled before'):
        policy.check_order(['finance.reload', 'finance.wallet', 'crm.member'])


def test_preferred_category_is_selected_before_disjoint_conditional_amount_ranges():
    spec, binding, world = fixture(0)
    ranges = {'automatic': [1, 2], 'online': [100, 200], 'shop': [500, 900]}
    amount = next(c for c in table_index(spec)['finance.reload']['columns'] if c['name'] == 'amount')
    amount['ranges']['values'] = ranges
    data = generate(spec, world, binding)
    assert data['finance.reload']
    for row in data['finance.reload']:
        low, high = ranges[row['route']]
        assert low <= row['amount'] <= high


@pytest.mark.parametrize('corruption', ['replacement', 'missing', 'duplicate', 'entity'])
def test_readback_uses_final_event_rows_and_rejects_missing_or_duplicate_identities(corruption):
    spec, binding, _ = fixture(0)
    policy = CategoryPreferences(table_index(spec), binding)
    original = {'id': 'event', 'wallet': 'wallet', 'route': 'shop'}
    policy.apply('finance.reload', original, KeyedRandom(7), lambda path: 'member', set())
    final = deepcopy(original)
    data = {'finance.reload': [final], 'finance.wallet': [{'id': 'wallet', 'member': 'member'}]}
    policy.validate_readback(data)
    if corruption == 'replacement':
        final['route'] = next(v for v in ['automatic', 'online', 'shop'] if v != original['route'])
    elif corruption == 'entity':
        data['finance.wallet'][0]['member'] = 'other_member'
    elif corruption == 'missing':
        data['finance.reload'] = []
    else:
        data['finance.reload'].append(deepcopy(final))
    with pytest.raises(ValueError, match='event_category_preferences'):
        policy.validate_readback(data)
