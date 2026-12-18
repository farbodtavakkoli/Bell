"""Current inventory status follows mapped assignment evidence across renamed schemas."""
from copy import deepcopy
from datetime import date, datetime
import sqlite3

import pytest

from telco_synthetic_data_framework.controls import compile_checks
from telco_synthetic_data_framework.generate import KeyedRandom, World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.snapshot_states import apply, validate
from telco_synthetic_data_framework.spec import complete_spec


def fixture():
    spec = complete_spec(spec_from_ddl('''
        CREATE TABLE arbitrary.parts (part_key STRING NOT NULL PRIMARY KEY,
            phase STRING NOT NULL CHECK (phase IN ('warehouse','installed','available','faulty','retired')),
            commissioned_at TIMESTAMP NOT NULL, retired_at TIMESTAMP);
        CREATE TABLE other.allocations (allocation_key STRING NOT NULL PRIMARY KEY,
            part STRING NOT NULL REFERENCES arbitrary.parts(part_key),
            valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
        CREATE TABLE arbitrary.parts_history (entry_key STRING NOT NULL PRIMARY KEY,
            part STRING NOT NULL REFERENCES arbitrary.parts(part_key),
            phase STRING NOT NULL CHECK (phase IN ('warehouse','installed','available','faulty','retired')),
            changed_at TIMESTAMP NOT NULL);
    ''', name='mapped-snapshot-states'))
    for table in spec['tables']:
        for column in table['columns']:
            if column['name'] == 'phase':
                column['role'] = 'status'
    cfg = {'table': 'arbitrary.parts', 'key': 'part_key', 'state': 'phase',
           'history': 'other.allocations', 'reference': 'part',
           'start': 'valid_from', 'end': 'valid_to',
           'assigned': 'installed', 'unassigned': ['warehouse', 'faulty'], 'released': ['available']}
    return spec, cfg


def final_status_checks(spec, rows):
    connection = sqlite3.connect(':memory:')
    connection.execute('CREATE TABLE parts (part_key TEXT, phase TEXT, commissioned_at TEXT, retired_at TEXT)')
    connection.executemany('INSERT INTO parts VALUES (?,?,?,?)', [
        [value.isoformat() if isinstance(value, (date, datetime)) else value
         for value in (r['part_key'], r['phase'], r['commissioned_at'], r['retired_at'])] for r in rows])
    checks = [c for c in compile_checks(spec, lambda _: 'parts')
              if c['table'] == 'arbitrary.parts' and c['kind'] == 'status_end']
    assert checks
    assert all(connection.execute(c['sql']).fetchone()[0] == 0 for c in checks)


def test_snapshot_membership_handles_reuse_boundaries_future_and_retired_assets():
    spec, cfg = fixture()
    snapshot = datetime(2026, 3, 31, 23, 59, 59)
    start = datetime(2025, 1, 1)
    retired = datetime(2026, 3, 1)
    def asset(key, phase='installed', begin=start, end=None):
        return {'part_key': key, 'phase': phase, 'commissioned_at': begin, 'retired_at': end,
                '__start': begin, '__end': end}
    def interval(key, begin, end):
        return {'part': key, 'valid_from': begin, 'valid_to': end}
    data = {'arbitrary.parts': [asset('active'), asset('released'), asset('reused'), asset('stock'),
                                asset('future-history'), asset('future-asset', 'warehouse', datetime(2026, 4, 1)),
                                asset('retired', 'retired', end=retired)],
            'other.allocations': [interval('active', snapshot, None), interval('released', start, snapshot),
                                  interval('reused', start, retired), interval('reused', retired, None),
                                  interval('future-history', datetime(2026, 4, 1), None),
                                  interval('retired', start, retired)]}
    assert validate(spec, {'snapshot_states': [cfg]}) == []
    original = deepcopy(data)
    apply({'snapshot_states': [cfg]}, data, snapshot, KeyedRandom(5))
    states = {r['part_key']: r['phase'] for r in data['arbitrary.parts']}
    assert states['active'] == states['reused'] == 'installed'
    assert states['released'] == 'available'
    assert states['stock'] in cfg['unassigned'] and states['future-history'] in cfg['unassigned']
    assert states['retired'] == 'retired' and states['future-asset'] == 'warehouse'
    assert sum(state == 'installed' for state in states.values()) == 2
    final_status_checks(spec, data['arbitrary.parts'])
    for rows in original.values():
        rows.reverse()
    apply({'snapshot_states': [cfg]}, original, snapshot, KeyedRandom(5))
    assert {r['part_key']: r['phase'] for r in original['arbitrary.parts']} == states
    replay = deepcopy(data)
    apply({'snapshot_states': [cfg]}, replay, snapshot, KeyedRandom(5))
    assert replay == data


def test_generator_applies_snapshot_states_before_status_history_and_replays():
    spec, cfg = fixture()
    binding = {'concepts': {}, 'snapshot_states': [cfg], 'behaviors': [{
        'kind': 'records', 'table': 'other.allocations', 'parent': 'arbitrary.parts', 'fields': {},
        'needs': ['arbitrary.parts'], 'lifetime': 'inherit'}]}
    world = World(seed=12, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=25, churn_share=.3,
                  volumes={'arbitrary.parts': {'rows': 25, 'age_days': [365, 365]},
                           'arbitrary.parts_history': {'per': 'arbitrary.parts', 'mean': 3}})
    data = generate(spec, world, binding)
    active = {r['part'] for r in data['other.allocations']
              if r['valid_from'] <= world.end_ts and (r['valid_to'] is None or world.end_ts < r['valid_to'])}
    assert active
    for row in data['arbitrary.parts']:
        assert (row['phase'] == 'installed') == (row['part_key'] in active)
        history = sorted((r for r in data['arbitrary.parts_history'] if r['part'] == row['part_key']),
                         key=lambda r: r['changed_at'])
        assert history and history[-1]['phase'] == row['phase']
    final_status_checks(spec, data['arbitrary.parts'])
    assert generate(spec, world, binding) == data
    original_binding = deepcopy(binding)
    original_binding.pop('snapshot_states')
    original = generate(spec, world, original_binding)
    for result in (original, data):
        for table in ('arbitrary.parts', 'arbitrary.parts_history'):
            for row in result[table]:
                row.pop('phase')
    assert original == data


@pytest.mark.parametrize('change,fragment', [
    ({'table': 'missing.parts'}, 'must exist'),
    ({'key': 'absent'}, 'single-column primary key'),
    ({'state': 'commissioned_at'}, 'string status column'),
    ({'reference': 'allocation_key'}, 'history foreign key'),
    ({'start': 'part'}, 'date or timestamp'),
    ({'end': 'absent'}, 'date or timestamp'),
    ({'start': 'valid_to'}, 'distinct columns'),
    ({'assigned': 'imaginary'}, 'declared allowed values'),
    ({'assigned': 'retired'}, 'terminal lifecycle'),
    ({'unassigned': ['retired']}, 'terminal lifecycle'),
    ({'unassigned': ['installed']}, 'assigned must differ'),
    ({'unassigned': []}, 'nonempty list'),
    ({'released': ['available', 'available']}, 'must be unique'),
    ({'reference': []}, 'nonempty column or table names'),
])
def test_invalid_snapshot_mappings_fail_before_generation(change, fragment):
    spec, cfg = fixture()
    cfg.update(change)
    binding = {'snapshot_states': [cfg]}
    assert any(fragment in error for error in validate(spec, binding))
    world = World(seed=1, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1, volumes={})
    with pytest.raises(ValueError, match='snapshot_states'):
        generate(spec, world, binding)


def test_snapshot_states_require_valid_collection_and_unique_target():
    spec, cfg = fixture()
    assert validate(spec, {'snapshot_states': {}})
    assert validate(spec, {'snapshot_states': [None]})
    assert any('duplicate' in e for e in validate(spec, {'snapshot_states': [cfg, cfg]}))
    next(c for c in spec['tables'][0]['columns'] if c['name'] == 'phase')['role'] = 'category'
    assert any('status column' in e for e in validate(spec, {'snapshot_states': [cfg]}))


@pytest.mark.parametrize('side', ['table', 'history'])
def test_snapshot_states_cannot_read_or_update_post_generation_derived_tables(side):
    spec, cfg = fixture()
    binding = {'snapshot_states': [cfg], 'derived': {cfg[side]: 'SELECT 1'}}
    assert any('not derived tables' in error for error in validate(spec, binding))
    world = World(seed=1, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1, volumes={})
    with pytest.raises(ValueError, match='not derived tables'):
        generate(spec, world, binding)
