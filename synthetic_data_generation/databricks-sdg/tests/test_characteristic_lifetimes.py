"""Renamed instance-characteristic interval regressions, without Spark or external data."""
from copy import deepcopy
from datetime import date, datetime, timedelta
import importlib

import pytest

from telco_synthetic_data_framework import characteristic_lifetimes as life
from telco_synthetic_data_framework.generate import World, generate, public_rows
from telco_synthetic_data_framework.spec import validate_spec

GENERATOR = importlib.import_module('telco_synthetic_data_framework.generate')


def column(name, kind='string', role='other', nullable=False):
    return dict(name=name, type=kind, role=role, nullable=nullable)


def fk(name, parent, key):
    return dict(columns=[name], references_table=parent, references_columns=[key])


def table(name, key, columns, parents=(), **settings):
    return dict(name=name, columns=[column(key, role='identifier')] + columns,
                primary_key=[key], foreign_keys=list(parents), **settings)


def fixture():
    spec = dict(spec_version='1.0', name='renamed-characteristic-intervals', tables=[
        table('demo.asset_spec', 'spec_id', [column('started_at', 'timestamp', 'start_time')]),
        table('demo.asset', 'asset_id', [column('spec_id', role='foreign_key'), column('started_at', 'timestamp', 'start_time'),
              column('ended_at', 'timestamp', 'end_time', True)], [fk('spec_id', 'demo.asset_spec', 'spec_id')], end_share=0),
        table('demo.attribute_definition', 'definition_id', [column('spec_id', role='foreign_key'), column('name', role='name'),
              column('value_type'), column('allowed_values')], [fk('spec_id', 'demo.asset_spec', 'spec_id')],
              characteristics={'items': [{'name': 'feature_tier', 'values': ['unlimited']}]}),
        table('demo.attribute', 'attribute_id', [column('asset_id', role='foreign_key'), column('definition_id', role='foreign_key'),
              column('attribute_value'), column('valid_from', 'timestamp', 'start_time'), column('valid_to', 'timestamp', 'end_time', True)],
              [fk('asset_id', 'demo.asset', 'asset_id'), fk('definition_id', 'demo.attribute_definition', 'definition_id')],
              temporal_order=[['valid_from', 'valid_to']]),
        table('other.note', 'note_id', [column('created_at', 'timestamp', 'start_time'), column('label')]),
    ])
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=20,
        history_years=1, churn_share=1, net_growth_share=0, volumes={
            'demo.asset_spec': {'rows': 1}, 'demo.asset': {'per': 'demo.asset_spec', 'via': ['spec_id'], 'total': 50, 'exact': True},
            'demo.attribute_definition': {'per': 'demo.asset_spec', 'via': ['spec_id'], 'mean': 1},
            'demo.attribute': {'per': 'demo.asset', 'via': ['asset_id'], 'mean': 1}, 'other.note': {'rows': 13}})
    assert validate_spec(spec) == []
    return spec, world


def values(spec):
    return next(t for t in spec['tables'] if t['name'] == 'demo.attribute')


def optional_fixture(share):
    spec, world = fixture()
    auxiliary = table('demo.account', 'policy_id', [column('opened_at', 'timestamp', 'start_time'),
        column('closed_at', 'timestamp', 'end_time', True)], end_share=1)
    spec['tables'].insert(1, auxiliary)
    world.volumes[auxiliary['name']] = {'rows': 1, 'age_days': [90, 90]}
    t = values(spec)
    t['columns'].append(dict(column('policy_id', role='foreign_key', nullable=True), null_share=share))
    t['foreign_keys'].append(fk('policy_id', auxiliary['name'], 'policy_id'))
    return spec, world


def legacy(spec, world, monkeypatch):
    with monkeypatch.context() as context:
        context.setattr(life, 'implicit_value_lifecycle', lambda table: None)
        return generate(spec, world)


def test_open_owner_values_remain_open_and_unrelated_rows_unchanged(monkeypatch):
    spec, world = fixture()
    before = legacy(spec, world, monkeypatch)
    after = generate(spec, world)
    assert len(before['demo.attribute']) == len(after['demo.attribute']) == 50
    assert sum(r['valid_to'] is not None for r in before['demo.attribute']) == 6
    assert all(r['valid_to'] is None for r in after['demo.attribute'])
    owners = {r['asset_id']: r for r in after['demo.asset']}
    assert all(r['valid_from'] == owners[r['asset_id']]['started_at'] for r in after['demo.attribute'])
    assert all(r['__meta']['characteristic_lifecycle'] for r in after['demo.attribute'])
    for name in after:
        if name != 'demo.attribute':
            assert public_rows(before[name]) == public_rows(after[name])
    assert all(r['attribute_value'] == 'unlimited' for r in after['demo.attribute'])


def test_finite_owner_end_is_inherited_exactly():
    spec, world = fixture()
    spec['tables'][1]['end_share'] = 1
    data = generate(spec, world)
    owners = {r['asset_id']: r for r in data['demo.asset']}
    assert len(data['demo.attribute']) == 50
    assert all(r['ended_at'] is not None for r in owners.values())
    assert all(r['valid_to'] == owners[r['asset_id']]['ended_at'] for r in data['demo.attribute'])


def test_date_interval_inherits_calendar_days():
    spec, world = fixture()
    spec['tables'][1]['end_share'] = 1
    for c in values(spec)['columns']:
        if c['name'] in {'valid_from', 'valid_to'}:
            c['type'] = 'date'
    data = generate(spec, world)
    owners = {r['asset_id']: r for r in data['demo.asset']}
    assert all(r['valid_from'] == owners[r['asset_id']]['started_at'].date()
               and r['valid_to'] == owners[r['asset_id']]['ended_at'].date() for r in data['demo.attribute'])


def test_catalog_withdrawal_is_admission_cutoff_not_value_expiry():
    spec, world = fixture()
    old_name, new_name = 'demo.asset_spec', 'demo.asset_catalog'
    spec['tables'][0]['name'] = new_name
    for t in spec['tables']:
        for reference in t['foreign_keys']:
            if reference['references_table'] == old_name:
                reference['references_table'] = new_name
    world.volumes[new_name] = {**world.volumes.pop(old_name), 'age_days': [90, 90]}
    for volume in world.volumes.values():
        if volume.get('per') == old_name:
            volume['per'] = new_name
    spec['tables'][0]['columns'].append(column('withdrawn_at', 'timestamp', 'end_time', True))
    spec['tables'][0]['end_share'] = 1
    world.volumes['demo.asset'] = {'per': new_name, 'via': ['spec_id'], 'mean': 50}
    data = generate(spec, world)
    catalog = data[new_name][0]
    assert catalog['withdrawn_at'] is not None
    assert data['demo.asset'] and data['demo.attribute']
    assert all(r['started_at'] <= catalog['withdrawn_at'] and r['ended_at'] is None for r in data['demo.asset'])
    assert all(r['valid_to'] is None for r in data['demo.attribute'])


def test_non_catalog_parent_end_bounds_value_interval():
    spec, world = fixture()
    world.volumes['demo.asset_spec']['age_days'] = [90, 90]
    definition = spec['tables'][2]
    definition['columns'] += [column('published_at', 'timestamp', 'start_time'), column('withdrawn_at', 'timestamp', 'end_time', True)]
    definition['end_share'] = 1
    data = generate(spec, world)
    assert data['demo.attribute']
    end = data['demo.attribute_definition'][0]['withdrawn_at']
    assert end is not None
    assert all(r['valid_to'] == end for r in data['demo.attribute'])


@pytest.mark.parametrize('share', [0, 1])
def test_explicit_end_share_preserves_existing_behavior(share, monkeypatch):
    spec, world = fixture()
    values(spec)['end_share'] = share
    before, after = legacy(spec, world, monkeypatch), generate(spec, world)
    assert public_rows(before['demo.attribute']) == public_rows(after['demo.attribute'])
    assert all('__meta' not in r or 'characteristic_lifecycle' not in r['__meta'] for r in after['demo.attribute'])
    assert all((r['valid_to'] is not None) == bool(share) for r in after['demo.attribute'])


@pytest.mark.parametrize('setting,value', [('expiry', {}), ('durations', {})])
def test_explicit_noop_lifecycle_settings_are_not_overridden(setting, value, monkeypatch):
    spec, world = fixture()
    values(spec)[setting] = value
    before, after = legacy(spec, world, monkeypatch), generate(spec, world)
    assert public_rows(before['demo.attribute']) == public_rows(after['demo.attribute'])
    assert sum(r['valid_to'] is not None for r in after['demo.attribute']) == 6


def test_explicit_temporal_offset_preserves_existing_path(monkeypatch):
    spec, world = fixture()
    next(c for c in values(spec)['columns'] if c['name'] == 'valid_to')['offset'] = {'from': 'valid_from', 'days': [2, 2]}
    before, after = legacy(spec, world, monkeypatch), generate(spec, world)
    assert public_rows(before['demo.attribute']) == public_rows(after['demo.attribute'])
    ended = [r for r in after['demo.attribute'] if r['valid_to'] is not None]
    assert ended and all(r['valid_to'] <= r['valid_from'] + timedelta(days=2) for r in ended)


def test_explicit_expiry_deadline_preserves_pending_expired_semantics(monkeypatch):
    spec, world = fixture()
    t = values(spec)
    t['columns'] += [dict(column('state', role='status'), allowed_values=['pending', 'expired']),
                     dict(column('deadline', 'timestamp', 'planned_end'), offset={'from': 'valid_from', 'days': [2, 2]})]
    t['expiry'] = {'at': 'deadline', 'status': 'state', 'open_values': ['pending'], 'expired': 'expired'}
    before, after = legacy(spec, world, monkeypatch), generate(spec, world)
    assert public_rows(before['demo.attribute']) == public_rows(after['demo.attribute'])
    assert all(r['state'] == ('expired' if r['deadline'] < world.end_ts else 'pending') for r in after['demo.attribute'])
    assert any(r['state'] == 'expired' for r in after['demo.attribute'])


def test_explicit_duration_policy_is_preserved(monkeypatch):
    spec, world = fixture()
    t = values(spec)
    t['end_share'] = 1
    # A declared category drives the explicit two-hour duration before characteristic values are filled.
    t['columns'].append(dict(column('duration_class', role='category'), allowed_values=['short']))
    t['durations'] = {'by': 'duration_class', 'hours': {'short': [2, 2]}}
    before, after = legacy(spec, world, monkeypatch), generate(spec, world)
    assert public_rows(before['demo.attribute']) == public_rows(after['demo.attribute'])
    assert all(r['valid_to'] == r['valid_from'] + timedelta(hours=2) for r in after['demo.attribute'])


@pytest.mark.parametrize('kind', ['version_column', 'history_name', 'required_end', 'multiple_end_columns', 'planned_end'])
def test_versioned_or_nonimplicit_shapes_remain_outside_rule(kind, monkeypatch):
    spec, world = fixture()
    t = values(spec)
    if kind == 'version_column':
        t['columns'].append(column('version_number', 'int'))
    elif kind == 'history_name':
        t['name'] = 'demo.attribute_history'
        world.volumes[t['name']] = world.volumes.pop('demo.attribute')
    elif kind == 'required_end':
        next(c for c in t['columns'] if c['name'] == 'valid_to')['nullable'] = False
    elif kind == 'multiple_end_columns':
        t['columns'].append(column('retired_at', 'timestamp', 'end_time', True))
    else:
        t['columns'].append(column('expires_at', 'timestamp', 'planned_end'))
    assert life.implicit_value_lifecycle(t) is None
    before, after = legacy(spec, world, monkeypatch), generate(spec, world)
    assert public_rows(before[t['name']]) == public_rows(after[t['name']])


def test_multiple_characteristics_and_alternative_values_are_not_versions():
    spec, world = fixture()
    spec['tables'][2]['characteristics']['items'] = [
        {'name': 'feature_tier', 'values': ['basic', 'premium'], 'per_instance': True},
        {'name': 'retention_policy', 'values': ['30', '90'], 'per_instance': True}]
    data = generate(spec, world)
    assert len(data['demo.attribute']) == 100
    assert len({(r['asset_id'], r['definition_id']) for r in data['demo.attribute']}) == 100
    assert {r['attribute_value'] for r in data['demo.attribute']} == {'basic', 'premium', '30', '90'}
    assert all(r['valid_to'] is None for r in data['demo.attribute'])


def test_keyed_determinism_and_seed_variation():
    spec, world = fixture()
    first = generate(spec, world)
    assert first == generate(spec, world)
    changed = deepcopy(world)
    changed.seed = 6
    assert public_rows(first['demo.attribute']) != public_rows(generate(spec, changed)['demo.attribute'])


@pytest.mark.parametrize('change', ['public_end', 'internal_end', 'owner_end', 'owner_identity', 'missing_owner', 'duplicate_owner'])
def test_final_shaping_conflict_is_rejected_without_restoration(change, monkeypatch):
    spec, world = fixture()
    shaped = {}
    def conflict(tables, data, rng):
        row = data['demo.attribute'][0]
        if change == 'public_end':
            row['valid_to'] = row['valid_from'] + timedelta(days=1)
        elif change == 'internal_end':
            row['__end'] = row['__start'] + timedelta(days=1)
        elif change == 'owner_end':
            owner = next(r for r in data['demo.asset'] if r['asset_id'] == row['asset_id'])
            owner['ended_at'] = owner['__end'] = row['valid_from'] + timedelta(days=1)
        elif change == 'owner_identity':
            row['asset_id'] = 'missing-owner'
        elif change == 'missing_owner':
            data['demo.asset'] = [r for r in data['demo.asset'] if r['asset_id'] != row['asset_id']]
        else:
            data['demo.asset'].append(deepcopy(next(r for r in data['demo.asset'] if r['asset_id'] == row['asset_id'])))
        shaped['data'] = data
        shaped['row'] = deepcopy(row)
    monkeypatch.setattr(GENERATOR, 'finish_at_last_visit', conflict)
    with pytest.raises(ValueError, match='characteristic.*lifecycle'):
        generate(spec, world)
    assert shaped['data']['demo.attribute'][0] == shaped['row']


def test_explicit_records_history_producer_retains_its_lifecycle():
    spec, world = fixture()
    binding = {'binding_version': '1.0', 'behaviors': [{'kind': 'records', 'table': 'demo.attribute',
        'parent': 'demo.asset', 'parent_column': 'asset_id', 'lifetime': 'inherit',
        'needs': ['demo.attribute_definition'], 'fields': {'start': 'valid_from', 'end': 'valid_to'},
        'reference_choices': {'definition_id': {'table': 'demo.attribute_definition', 'required': True,
            'match': {'spec_id': 'spec_id'}}}, 'preset': {'attribute_value': 'explicit'}}]}
    data = generate(spec, world, binding)
    assert len(data['demo.attribute']) == 50
    assert all(r['valid_to'] is None for r in data['demo.attribute'])
    assert all('characteristic_lifecycle' not in r.get('__meta', {}) for r in data['demo.attribute'])


@pytest.mark.parametrize('share', [0, .5, 1])
def test_only_final_assigned_optional_parents_bound_implicit_values(share, monkeypatch):
    spec, world = optional_fixture(share)
    old_path = legacy(spec, world, monkeypatch)
    data = generate(spec, world)
    rows = data['demo.attribute']
    assert len(rows) == 50 and all(r['ended_at'] is None for r in data['demo.asset'])
    assert {r['attribute_id']: r['policy_id'] for r in rows} == {
        r['attribute_id']: r['policy_id'] for r in old_path['demo.attribute']}
    policy = data['demo.account'][0]
    for row in rows:
        assert row['valid_to'] == (policy['closed_at'] if row['policy_id'] is not None else None)
        parents = row['__meta']['characteristic_lifecycle']['parents']
        assert any(p['table'] == 'demo.account' for p in parents) == (row['policy_id'] is not None)
    retained = sum(row['policy_id'] is not None for row in rows)
    if share == 1:
        assert retained == 0 and all(row['valid_to'] is None for row in rows)
    elif share == 0:
        assert retained == 13
    else:
        assert 0 < retained < 13
    for name in data:
        if name != 'demo.attribute':
            assert public_rows(data[name]) == public_rows(old_path[name])
    assert data == generate(spec, world)


@pytest.mark.parametrize('share', [0, .5, 1])
def test_explicit_end_share_keeps_legacy_optional_reference_lifecycle(share, monkeypatch):
    spec, world = optional_fixture(share)
    values(spec)['end_share'] = 0
    old_path, data = legacy(spec, world, monkeypatch), generate(spec, world)
    assert public_rows(old_path['demo.attribute']) == public_rows(data['demo.attribute'])
    assert all('characteristic_lifecycle' not in r.get('__meta', {}) for r in data['demo.attribute'])


@pytest.mark.parametrize('seed', [5, 11, 29])
def test_partial_optional_reference_assignment_is_keyed_and_preserved(seed, monkeypatch):
    spec, world = optional_fixture(.5)
    world.seed = seed
    old_path, data = legacy(spec, world, monkeypatch), generate(spec, world)
    assert len(data['demo.attribute']) == len(old_path['demo.attribute']) == 50
    assert {r['attribute_id']: r['policy_id'] for r in data['demo.attribute']} == {
        r['attribute_id']: r['policy_id'] for r in old_path['demo.attribute']}
    assert data == generate(spec, world)
    assert all(r['valid_to'] is None for r in data['demo.attribute'] if r['policy_id'] is None)


def test_one_of_removed_finite_parent_cannot_expire_value(monkeypatch):
    spec, world = optional_fixture(0)
    context = table('demo.context', 'context_id', [column('opened_at', 'timestamp', 'start_time'),
        column('closed_at', 'timestamp', 'end_time', True)], end_share=0)
    spec['tables'].insert(1, context)
    world.volumes[context['name']] = {'rows': 1, 'age_days': [400, 400]}
    t = values(spec)
    t['columns'].append(dict(column('context_id', role='foreign_key', nullable=True), null_share=0))
    t['foreign_keys'].append(fk('context_id', context['name'], 'context_id'))
    t['one_of'] = [{'columns': ['policy_id', 'context_id'], 'weights': [0, 1]}]
    before, data = legacy(spec, world, monkeypatch), generate(spec, world)
    rows = data['demo.attribute']
    assert len(rows) == 50
    assert all(r['policy_id'] is None and r['context_id'] is not None and r['valid_to'] is None for r in rows)
    assert [(r['policy_id'], r['context_id']) for r in rows] == [
        (r['policy_id'], r['context_id']) for r in before['demo.attribute']]


def test_required_owner_ending_still_bounds_value_after_optional_reference_is_cleared():
    spec, world = optional_fixture(1)
    next(t for t in spec['tables'] if t['name'] == 'demo.asset')['end_share'] = 1
    data = generate(spec, world)
    owners = {r['asset_id']: r for r in data['demo.asset']}
    assert len(data['demo.attribute']) == 50
    assert all(r['policy_id'] is None and r['valid_to'] == owners[r['asset_id']]['ended_at'] for r in data['demo.attribute'])


def test_reference_resolution_does_not_reselect_or_move_parent_eligibility():
    from telco_synthetic_data_framework.generate import KeyedRandom
    spec, _ = optional_fixture(1)
    t = values(spec)
    parent = {'policy_id': 'future-parent', '__start': datetime(2030, 1, 1), '__end': datetime(2031, 1, 1)}
    reference = t['foreign_keys'][-1]
    chosen = {0: parent}
    # A created-time preset is carried as ordinary assignment would carry it. Resolution
    # has no data pool or lookup callback, and cannot choose a different eligible parent.
    preset = {'created_at': datetime(2040, 1, 1)}
    assigned, effective = life.assigned_value_references(t, [reference], chosen, preset, None,
        {id(reference): 1}, KeyedRandom(5), ('demo.attribute', 'boundary'))
    assert assigned == {'policy_id': None, 'created_at': preset['created_at']}
    assert effective == {0: None}
    assert chosen[0] is parent and parent['__start'] == datetime(2030, 1, 1)
