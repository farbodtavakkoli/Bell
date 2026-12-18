"""Explicit generic child closure respects actual admission and parent bounds."""
from copy import deepcopy
from datetime import date

import pytest

from telco_synthetic_data_framework.generate import World, generate, public_rows


def inputs(rate=0):
    spec = {'name': 'independent_closures', 'tables': [
        {'name': 'operator.account', 'primary_key': ['id'], 'columns': [
            {'name': 'id', 'type': 'string', 'nullable': False, 'role': 'identifier'},
            {'name': 'created_at', 'type': 'timestamp', 'role': 'created_at'},
            {'name': 'closed_at', 'type': 'timestamp', 'role': 'end_time'}]},
        {'name': 'operator.product', 'primary_key': ['id'], 'columns': [
            {'name': 'id', 'type': 'string', 'nullable': False, 'role': 'identifier'},
            {'name': 'account_id', 'type': 'string', 'nullable': False, 'role': 'foreign_key'},
            {'name': 'started_at', 'type': 'timestamp', 'role': 'created_at'},
            {'name': 'ended_at', 'type': 'timestamp', 'role': 'end_time'},
            {'name': 'status', 'type': 'string', 'role': 'status', 'allowed_values': ['active', 'terminated']}],
         'foreign_keys': [{'columns': ['account_id'], 'references_table': 'operator.account',
                           'references_columns': ['id']}]}]}
    world = World(seed=71, customers=100, start=date(2026, 1, 1), end=date(2026, 3, 31),
                  volumes={'operator.account': {'rows': 100, 'age_days': [400, 500], 'churn_share': 0},
                           'operator.product': {'per': 'operator.account', 'via': ['account_id'],
                                                'total': 1000, 'churn_share': rate}})
    return spec, world


def run(spec, world, binding=None):
    return generate(spec, world, binding or {'concepts': {}})


def test_explicit_closure_changes_real_child_lifecycles_deterministically():
    spec, world = inputs(0)
    opened = run(spec, world)['operator.product']
    assert opened and all(row['ended_at'] is None for row in opened)
    world.volumes['operator.product']['churn_share'] = 1
    closed = run(spec, world)['operator.product']
    assert {r['id'] for r in opened} == {r['id'] for r in closed}
    assert len([r for r in closed if r['ended_at'] is not None]) > .8 * len(closed)
    for row in closed:
        if row['ended_at'] is not None:
            assert max(row['started_at'], world.start_ts) <= row['ended_at'] <= world.end_ts
            assert row['status'] == 'terminated'
    assert public_rows(closed) == public_rows(run(spec, world)['operator.product'])


def test_zero_independent_closure_preserves_inherited_parent_ends():
    spec, world = inputs(0)
    world.volumes['operator.account']['churn_share'] = 1
    data = run(spec, world)
    parents = {row['id']: row for row in data['operator.account']}
    assert data['operator.product']
    for row in data['operator.product']:
        parent = parents[row['account_id']]
        if parent['closed_at'] is not None:
            assert row['ended_at'] is not None
            assert row['started_at'] <= row['ended_at'] <= parent['closed_at']


def test_late_admissions_have_less_exposure_to_independent_closure():
    spec, world = inputs(1)
    world.volumes['operator.product']['in_window'] = True
    rows = run(spec, world)['operator.product']
    early = [r for r in rows if (r['started_at'] - world.start_ts).days < 30]
    late = [r for r in rows if (r['started_at'] - world.start_ts).days > 60]
    assert len(early) > 100 and len(late) > 100
    share = lambda group: sum(r['ended_at'] is not None for r in group) / len(group)
    assert share(early) > share(late) + .3


@pytest.mark.parametrize('value', [-.1, 1.1, True, '0.5', float('nan'), float('inf')])
def test_parented_rate_rejects_invalid_probabilities(value):
    spec, world = inputs(value)
    with pytest.raises(ValueError, match='finite share'):
        run(spec, world)


@pytest.mark.parametrize('policy,value', [('end_share', .5), ('expiry', {}), ('durations', {})])
def test_parented_rate_rejects_a_competing_end_policy(policy, value):
    spec, world = inputs(0)
    spec['tables'][1][policy] = value
    with pytest.raises(ValueError, match='cannot combine'):
        run(spec, world)


def test_parented_rate_requires_optional_public_lifecycle_ends():
    spec, world = inputs(.1)
    for field in spec['tables'][1]['columns']:
        if field['name'] == 'ended_at':
            field['nullable'] = False
    with pytest.raises(ValueError, match='nullable lifecycle end'):
        run(spec, world)


def test_parented_rate_rejects_a_mapped_behavior_that_owns_the_lifecycle():
    spec, world = inputs(.1)
    binding = {'concepts': {}, 'behaviors': [{'kind': 'records', 'table': 'operator.product',
        'parent': 'operator.account', 'parent_column': 'account_id', 'fields': {},
        'needs': ['operator.account'], 'lifetime': 'inherit'}]}
    with pytest.raises(ValueError, match='requires generic generation'):
        run(spec, world, binding)


def test_omitted_override_preserves_existing_default():
    spec, world = inputs()
    world.volumes['operator.product'].pop('churn_share')
    baseline = run(spec, world)
    assert baseline == run(deepcopy(spec), deepcopy(world))
