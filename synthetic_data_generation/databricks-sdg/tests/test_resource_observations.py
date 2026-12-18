"""Native resource/day production: public input clocks, ownership and source-append stability."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
from math import fsum

import pytest

from telco_synthetic_data_framework.behaviors import Behaviors, validate as validate_behaviors
from telco_synthetic_data_framework.generate import KeyedRandom, World, generate, public_rows
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.resource_observations import build, validate, validate_readback


def fixture():
    spec = spec_from_ddl('''
      CREATE TABLE assets.machine (machine_id STRING NOT NULL PRIMARY KEY,
        active_from TIMESTAMP NOT NULL, active_until TIMESTAMP, asset_known TIMESTAMP NOT NULL);
      CREATE TABLE inputs.capacity_version (capacity_id STRING NOT NULL PRIMARY KEY,
        capacity_resource STRING NOT NULL REFERENCES assets.machine(machine_id),
        capacity_from TIMESTAMP NOT NULL, capacity_until TIMESTAMP, capacity_known TIMESTAMP NOT NULL,
        bandwidth DOUBLE NOT NULL);
      CREATE TABLE inputs.transfer (transfer_id STRING NOT NULL PRIMARY KEY,
        transfer_resource STRING NOT NULL REFERENCES assets.machine(machine_id),
        finished TIMESTAMP NOT NULL, transfer_known TIMESTAMP NOT NULL, transferred DOUBLE NOT NULL);
      CREATE TABLE inputs.fault_revision (revision_id STRING NOT NULL PRIMARY KEY,
        fault_resource STRING NOT NULL REFERENCES assets.machine(machine_id), fault_id STRING NOT NULL,
        fault_opened TIMESTAMP NOT NULL, fault_closed TIMESTAMP, fault_known TIMESTAMP NOT NULL, impact DOUBLE NOT NULL);
      CREATE TABLE facts.resource_daily (
        measured_resource STRING NOT NULL REFERENCES assets.machine(machine_id), measured_day DATE NOT NULL,
        opened TIMESTAMP NOT NULL, closed TIMESTAMP NOT NULL, published TIMESTAMP NOT NULL,
        model_version STRING NOT NULL, capacity_used STRING NOT NULL REFERENCES inputs.capacity_version(capacity_id),
        capacity_mbps DOUBLE NOT NULL, transfer_count BIGINT NOT NULL, transfer_mbit DOUBLE NOT NULL,
        sample_load DOUBLE NOT NULL, background DOUBLE NOT NULL, residual DOUBLE NOT NULL,
        peak DOUBLE NOT NULL, lost_seconds DOUBLE NOT NULL, available_pct DOUBLE NOT NULL,
        PRIMARY KEY (measured_resource, measured_day));
    ''', name='mapped-resource-daily-native')
    for table in spec['tables']:
        for col in table['columns']:
            col['role'] = 'other'
    cfg = dict(kind='resource_observations', table='facts.resource_daily', parent='assets.machine',
        parent_column='measured_resource',
        needs=['assets.machine', 'inputs.capacity_version', 'inputs.transfer', 'inputs.fault_revision'],
        historical_references=['assets.machine', 'inputs.capacity_version'],
        fields=dict(day='measured_day', window_start='opened', window_end='closed', available_at='published',
            producer_version='model_version', capacity_source='capacity_used', capacity_mbps='capacity_mbps',
            usage_count='transfer_count', usage_mbit='transfer_mbit', sample_load_pct='sample_load',
            background_pct='background', residual_pct='residual', peak_utilization_pct='peak',
            incident_lost_seconds='lost_seconds', availability_pct='available_pct'),
        resource=dict(start='active_from', end='active_until', available_at='asset_known'),
        capacity=dict(table='inputs.capacity_version', resource='capacity_resource', start='capacity_from',
            end='capacity_until', available_at='capacity_known', value='bandwidth'),
        usage=[dict(table='inputs.transfer', resource='transfer_resource', completed_at='finished',
            available_at='transfer_known', quantity='transferred', quantity_to_mbit=1.)],
        incidents=[dict(table='inputs.fault_revision', resource='fault_resource', incident='fault_id',
            start='fault_opened', end='fault_closed', available_at='fault_known', impact='impact')],
        producer_version='daily-synthetic-v1', publication_lag_hours=2., background_pct=[20., 30.],
        residual_pct=[-2., 2.], peak_factor=3., output_decimal_places=4)
    early = datetime(2025, 12, 1)
    data = {'assets.machine': [dict(machine_id='resource-a', active_from=early, active_until=None,
            asset_known=early, __start=early, __end=None)],
        'inputs.capacity_version': [dict(capacity_id='capacity-a1', capacity_resource='resource-a',
            capacity_from=early, capacity_until=None, capacity_known=early, bandwidth=10., __start=early, __end=None)],
        'inputs.transfer': [dict(transfer_id='usage-a1', transfer_resource='resource-a',
            finished=datetime(2026, 1, 1, 12), transfer_known=datetime(2026, 1, 1, 13), transferred=86400.)],
        'inputs.fault_revision': []}
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 1, 4), customers=1, volumes={})
    return spec, cfg, data, world


def produce(spec, cfg, data, world):
    assert validate(spec, {'behaviors': [cfg]}, cfg, 'cfg') == []
    builder = Behaviors(spec, {'behaviors': [cfg]}, None)
    rows = build(builder, cfg, data, world, KeyedRandom(world.seed))
    return rows, builder


def public(rows):
    return [row['__preset'] for row in rows]


def incident(key, identity, start, end, available, impact):
    return dict(revision_id=key, fault_id=identity, fault_resource='resource-a', fault_opened=start,
                fault_closed=end, fault_known=available, impact=impact)


def test_exact_public_formula_capacity_ownership_and_ledger_lifetime():
    spec, cfg, data, world = fixture()
    rows, builder = produce(spec, cfg, data, world)
    assert len(rows) == 3
    row = public(rows)[0]
    assert row['measured_resource'] == 'resource-a' and row['capacity_used'] == 'capacity-a1'
    assert row['measured_day'] == date(2026, 1, 1)
    assert row['opened'] == datetime(2026, 1, 1) and row['closed'] == datetime(2026, 1, 2)
    assert row['published'] == datetime(2026, 1, 2, 2)
    assert row['transfer_count'] == 1 and row['transfer_mbit'] == 86400.
    assert row['sample_load'] == 10. and row['capacity_mbps'] == 10.
    rng = KeyedRandom(world.seed)
    background = 20 + 10 * rng.uniform(cfg['table'], 'resource-a', cfg['producer_version'], 'background')
    residual = -2 + 4 * rng.uniform(cfg['table'], 'resource-a', date(2026, 1, 1), cfg['producer_version'], 'residual')
    assert row['peak'] == round(background + 3 * row['sample_load'] + residual, 4)
    assert row['lost_seconds'] == 0 and row['available_pct'] == 100.
    assert all(r['__start'] == r['__preset']['published'] and r['__end'] is None for r in rows)
    assert len({r['background'] for r in public(rows)}) == 1
    assert builder.observation_diagnostics[cfg['table']] == {'candidate_windows': 4, 'generated': 3, 'unpublished': 1}


def test_renamed_schema_columns_and_keyed_randomness_are_generic():
    spec, cfg, data, world = fixture()
    names = {t['name']: f'elsewhere.object_{i}' for i, t in enumerate(spec['tables'])}
    names.update({c['name']: f'attribute_{i}' for i, c in enumerate(c for t in spec['tables'] for c in t['columns'])})
    def rename(value):
        if isinstance(value, str):
            return names.get(value, value)
        if isinstance(value, list):
            return [rename(v) for v in value]
        if isinstance(value, dict):
            return {key: rename(v) for key, v in value.items()}
        return value
    renamed_spec, renamed_cfg = rename(spec), rename(cfg)
    renamed_data = {names[name]: [{names.get(k, k): v for k, v in row.items()} for row in rows] for name, rows in data.items()}
    rows, _ = produce(renamed_spec, renamed_cfg, renamed_data, world)
    row = public(rows)[0]
    assert row[names['transfer_mbit']] == 86400 and row[names['sample_load']] == 10.
    assert row[names['capacity_used']] == 'capacity-a1'


def test_frozen_inputs_future_append_and_input_reorder_leave_published_bytes_unchanged():
    spec, cfg, data, world = fixture()
    data['inputs.capacity_version'][0]['capacity_until'] = datetime(2026, 1, 7)
    data['inputs.fault_revision'] = [incident('early-open', 'early-fault', datetime(2026, 1, 1, 12), None, datetime(2026, 1, 1, 12), .5)]
    original = json.dumps(public(produce(spec, cfg, data, world)[0]), sort_keys=True, default=str)
    extended = deepcopy(data)
    future = datetime(2026, 1, 7)
    extended['assets.machine'].append(dict(machine_id='resource-b', active_from=future, active_until=None,
        asset_known=future, __start=future, __end=None))
    extended['inputs.capacity_version'].extend([
        dict(capacity_id='capacity-b1', capacity_resource='resource-b', capacity_from=future,
             capacity_until=None, capacity_known=future, bandwidth=1000.),
        dict(capacity_id='capacity-a2', capacity_resource='resource-a', capacity_from=future,
             capacity_until=None, capacity_known=future, bandwidth=100.)])
    extended['inputs.transfer'].append(dict(transfer_id='future-usage', transfer_resource='resource-a',
        finished=future, transfer_known=future, transferred=1e12))
    extended['inputs.fault_revision'].append(incident('future-revision', 'future-fault', future, None, future, 1.))
    extended['inputs.fault_revision'].append(incident('late-resolution', 'early-fault', datetime(2026, 1, 1, 12),
        datetime(2026, 1, 1, 18), future, .5))
    for rows in extended.values():
        rows.reverse()
    assert original == json.dumps(public(produce(spec, cfg, extended, world)[0]), sort_keys=True, default=str)
    longer_world = deepcopy(world)
    longer_world.end = date(2026, 1, 10)
    earlier = [r for r in public(produce(spec, cfg, extended, longer_world)[0]) if r['published'] <= world.end_ts]
    assert original == json.dumps(earlier, sort_keys=True, default=str)


def test_deterministic_floating_reductions_and_independent_resource_order():
    spec, cfg, data, world = fixture()
    sample = data['inputs.transfer'][0]
    data['inputs.transfer'] = [{**sample, 'transfer_id': str(i), 'transferred': n}
                               for i, n in enumerate([1e16, 1., 1., 1., 1.])]
    first = public(produce(spec, cfg, data, world)[0])
    data['inputs.transfer'].reverse()
    assert first == public(produce(spec, cfg, data, world)[0])
    assert first[0]['transfer_mbit'] == fsum([1e16, 1., 1., 1., 1.])


@pytest.mark.parametrize('hour,expected', [(0, (1, 0)), (24, (0, 1))])
def test_completion_is_assigned_to_utc_day_with_exclusive_midnight(hour, expected):
    spec, cfg, data, world = fixture()
    at = datetime(2026, 1, 1) + timedelta(hours=hour)
    data['inputs.transfer'][0].update(finished=at, transfer_known=at)
    rows = public(produce(spec, cfg, data, world)[0])
    assert tuple(row['transfer_count'] for row in rows[:2]) == expected


@pytest.mark.parametrize('offset', [-1, 0, 1])
def test_publication_cutoff_is_inclusive_and_late_usage_is_never_carried_to_another_day(offset):
    spec, cfg, data, world = fixture()
    data['inputs.transfer'][0]['transfer_known'] = datetime(2026, 1, 2, 2) + timedelta(microseconds=offset)
    rows = public(produce(spec, cfg, data, world)[0])
    assert rows[0]['transfer_count'] == int(offset <= 0)
    assert all(row['transfer_count'] == 0 for row in rows[1:])


def test_utc_offsets_are_normalized_before_window_assignment():
    spec, cfg, data, world = fixture()
    at = datetime(2026, 1, 1, 20, tzinfo=timezone(timedelta(hours=-5)))
    data['inputs.transfer'][0].update(finished=at, transfer_known=at)
    assert [r['transfer_count'] for r in public(produce(spec, cfg, data, world)[0])] == [0, 1, 0]


@pytest.mark.parametrize('lag,count', [(0, 3), (23, 3), (24, 2), (72, 0)])
def test_lag_and_unclosed_final_day(lag, count):
    spec, cfg, data, world = fixture()
    cfg['publication_lag_hours'] = lag
    assert len(produce(spec, cfg, data, world)[0]) == count


def test_observation_lookback_is_explicit_and_unpublished_windows_remain_absent():
    spec, cfg, data, world = fixture()
    world.volumes[cfg['table']] = {'lookback_days': 2}
    rows = public(produce(spec, cfg, data, world)[0])
    assert [r['measured_day'] for r in rows] == [date(2025, 12, 30), date(2025, 12, 31), date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 3)]


@pytest.mark.parametrize('change,days', [
    ({'active_from': datetime(2026, 1, 1, 0, 0, 1)}, [2, 3]),
    ({'active_until': datetime(2026, 1, 2)}, [1]),
    ({'active_until': datetime(2026, 1, 2, 23, 59, 59)}, [1]),
    ({'asset_known': datetime(2026, 1, 2)}, [2, 3])])
def test_only_whole_effective_published_resource_days(change, days):
    spec, cfg, data, world = fixture()
    data['assets.machine'][0].update(change)
    assert [r['measured_day'].day for r in public(produce(spec, cfg, data, world)[0])] == days


@pytest.mark.parametrize('change,reason', [
    ({'capacity_from': datetime(2026, 1, 1, 0, 0, 1)}, 'capacity_missing'),
    ({'capacity_until': datetime(2026, 1, 1, 23, 59, 59)}, 'capacity_missing'),
    ({'capacity_known': datetime(2026, 1, 1, 0, 0, 1)}, 'capacity_unavailable')])
def test_capacity_must_cover_the_whole_day_and_be_published_at_window_start(change, reason):
    spec, cfg, data, world = fixture()
    data['inputs.capacity_version'][0].update(change)
    rows, builder = produce(spec, cfg, data, world)
    assert not any(r['__preset']['measured_day'] == date(2026, 1, 1) for r in rows)
    assert builder.observation_diagnostics[cfg['table']][reason] >= 1


def test_exact_capacity_versions_and_overlap_fail_closed_without_fallback():
    spec, cfg, data, world = fixture()
    data['inputs.capacity_version'][0]['capacity_until'] = datetime(2026, 1, 2)
    data['inputs.capacity_version'].append({**data['inputs.capacity_version'][0], 'capacity_id': 'capacity-a2',
        'capacity_from': datetime(2026, 1, 2), 'capacity_until': None, 'bandwidth': 20.})
    rows, _ = produce(spec, cfg, data, world)
    assert [r['capacity_used'] for r in public(rows)] == ['capacity-a1', 'capacity-a2', 'capacity-a2']
    data['inputs.capacity_version'][0]['capacity_until'] = None
    rows, builder = produce(spec, cfg, data, world)
    assert [r['measured_day'].day for r in public(rows)] == [1]
    assert builder.observation_diagnostics[cfg['table']]['capacity_ambiguous'] == 2


def test_incidents_are_clipped_and_overlap_uses_maximum_impact():
    spec, cfg, data, world = fixture()
    data['inputs.fault_revision'] = [
        incident('r1', 'one', datetime(2025, 12, 31, 12), datetime(2026, 1, 1, 6), datetime(2026, 1, 1, 7), .5),
        incident('r2', 'two', datetime(2026, 1, 1, 4), datetime(2026, 1, 1, 8), datetime(2026, 1, 1, 9), 1.)]
    rows = public(produce(spec, cfg, data, world)[0])
    assert rows[0]['lost_seconds'] == 21600. and rows[0]['available_pct'] == 75.
    data['inputs.fault_revision'].reverse()
    assert rows == public(produce(spec, cfg, data, world)[0])


def test_open_and_resolution_revisions_use_each_observations_publication_clock():
    spec, cfg, data, world = fixture()
    data['inputs.fault_revision'] = [incident('open', 'one', datetime(2026, 1, 1, 12), None, datetime(2026, 1, 1, 12), .5)]
    before = public(produce(spec, cfg, data, world)[0])
    data['inputs.fault_revision'].append(incident('resolved', 'one', datetime(2026, 1, 1, 12),
        datetime(2026, 1, 1, 18), datetime(2026, 1, 3), .5))
    after = public(produce(spec, cfg, data, world)[0])
    assert before[0] == after[0] and after[0]['lost_seconds'] == 21600.
    assert before[1]['lost_seconds'] == 43200. and after[1]['lost_seconds'] == 0.
    assert before[2]['lost_seconds'] == 43200. and after[2]['lost_seconds'] == 0.


def test_equal_latest_incident_revision_publications_fail_closed():
    spec, cfg, data, world = fixture()
    data['inputs.fault_revision'] = [incident(str(i), 'one', datetime(2026, 1, 1), None, datetime(2026, 1, 1), .5) for i in range(2)]
    rows, builder = produce(spec, cfg, data, world)
    assert rows == [] and builder.observation_diagnostics[cfg['table']]['incident_ambiguous'] == 3


@pytest.mark.parametrize('table,column,value,match', [
    ('inputs.capacity_version', 'bandwidth', v, 'numeric') for v in [0, -1, float('inf'), float('nan'), True, None]
] + [('inputs.transfer', 'transferred', v, 'numeric') for v in [-1, float('inf'), float('nan'), True, None]] + [
    ('inputs.transfer', 'finished', None, 'timestamp'),
    ('inputs.transfer', 'transfer_known', datetime(2025, 12, 31), 'precedes'),
    ('inputs.capacity_version', 'capacity_until', datetime(2025, 11, 1), 'interval'),
    ('assets.machine', 'active_until', datetime(2025, 11, 1), 'interval'),
    ('inputs.transfer', 'transfer_id', None, 'key'),
    ('inputs.transfer', 'transfer_resource', 'unknown', 'resource')])
def test_invalid_public_source_data_is_rejected(table, column, value, match):
    spec, cfg, data, world = fixture()
    data[table][0][column] = value
    with pytest.raises(ValueError, match=match):
        produce(spec, cfg, data, world)


@pytest.mark.parametrize('change,match', [
    ({'impact': -1}, 'numeric'), ({'impact': 1.1}, 'numeric'), ({'impact': float('nan')}, 'numeric'),
    ({'fault_closed': datetime(2026, 1, 3)}, 'future'),
    ({'fault_opened': datetime(2026, 1, 3)}, 'future'),
    ({'fault_closed': datetime(2025, 12, 31)}, 'interval'), ({'fault_id': None}, 'identity')])
def test_invalid_incident_revisions_are_rejected(change, match):
    spec, cfg, data, world = fixture()
    data['inputs.fault_revision'] = [incident('r1', 'one', datetime(2026, 1, 1), None, datetime(2026, 1, 2), .5)]
    data['inputs.fault_revision'][0].update(change)
    with pytest.raises(ValueError, match=match):
        produce(spec, cfg, data, world)


@pytest.mark.parametrize('table', ['assets.machine', 'inputs.capacity_version', 'inputs.transfer'])
def test_duplicate_immutable_source_keys_are_rejected(table):
    spec, cfg, data, world = fixture()
    data[table].append(deepcopy(data[table][0]))
    with pytest.raises(ValueError, match='duplicate immutable'):
        produce(spec, cfg, data, world)


@pytest.mark.parametrize('option,value', [
    ('publication_lag_hours', -1), ('publication_lag_hours', float('nan')), ('publication_lag_hours', True),
    ('peak_factor', -1), ('peak_factor', float('inf')), ('peak_factor', '3'),
    ('background_pct', [-1, 10]), ('background_pct', [0, 101]), ('background_pct', [30, 20]),
    ('residual_pct', [0]), ('residual_pct', [0, float('nan')]), ('residual_pct', [False, 2]),
    ('producer_version', ''), ('needs', []), ('historical_references', []),
    ('output_decimal_places', 3), ('output_decimal_places', True),
    ('resource', {}), ('capacity', []), ('usage', {}), ('incidents', None), ('fields', {})])
def test_invalid_config_options_fail_validation(option, value):
    spec, cfg, _, _ = fixture()
    cfg[option] = value
    assert validate(spec, {'behaviors': [cfg]}, cfg, 'cfg')


@pytest.mark.parametrize('change', ['unmapped', 'duplicate', 'day_type', 'lifecycle_end', 'optional', 'capacity_fk', 'quantity_conversion', 'missing_need'])
def test_complete_output_and_source_contract_validation(change):
    spec, cfg, _, _ = fixture()
    output = next(t for t in spec['tables'] if t['name'] == cfg['table'])
    if change == 'unmapped':
        output['columns'].append(dict(name='invented', type='double', nullable=False))
    elif change == 'duplicate':
        cfg['fields']['usage_mbit'] = cfg['fields']['capacity_mbps']
    elif change in {'day_type', 'lifecycle_end', 'optional'}:
        col = next(c for c in output['columns'] if c['name'] == ('measured_day' if change == 'day_type' else 'closed'))
        col.update({'type': 'timestamp'} if change == 'day_type' else {'role': 'end_time'} if change == 'lifecycle_end' else {'nullable': True})
    elif change == 'capacity_fk':
        output['foreign_keys'].pop()
    elif change == 'quantity_conversion':
        cfg['usage'][0]['quantity_to_mbit'] = 0
    else:
        cfg['needs'].remove('inputs.transfer')
    assert validate(spec, {'behaviors': [cfg]}, cfg, 'cfg')


@pytest.mark.parametrize('mode', ['cycle', 'transitive_cycle', 'derived', 'transitive_derived', 'feedback', 'consumer', 'scale', 'snapshot'])
def test_strict_dependency_validation_rejects_cycles_provisional_feedback_and_mutations(mode):
    spec, cfg, _, _ = fixture()
    binding = {'behaviors': [cfg]}
    source = 'inputs.transfer'
    if mode == 'cycle':
        binding['behaviors'].append(dict(kind='records', table=source, parent=cfg['table'], needs=[cfg['table']]))
    elif mode == 'transitive_cycle':
        binding['behaviors'].extend([dict(kind='records', table=source, parent='inputs.fault_revision', needs=['inputs.fault_revision']),
            dict(kind='records', table='inputs.fault_revision', parent=source, needs=[source])])
    elif mode in {'derived', 'transitive_derived'}:
        binding['derived'] = {source if mode == 'derived' else 'inputs.fault_revision': 'SELECT 1'}
    elif mode in {'feedback', 'consumer'}:
        other = dict(kind='executions' if mode == 'feedback' else 'records', table=source)
        if mode == 'consumer':
            other['latest_available'] = {}
        binding['behaviors'].append(other)
    elif mode == 'scale':
        binding['effects'] = [dict(type='scale', table=source, column='transferred')]
    else:
        binding['snapshot_states'] = [dict(table=source, state='transferred')]
    assert validate(spec, binding, cfg, 'cfg')


def test_final_readback_detects_output_and_source_corruption_without_repair():
    spec, cfg, data, world = fixture()
    rows, builder = produce(spec, cfg, data, world)
    data[cfg['table']] = [{**r['__preset'], '__start': r['__start'], '__end': None} for r in rows]
    validate_readback(builder, data, world, KeyedRandom(world.seed))
    data[cfg['table']][0]['peak'] += 1
    with pytest.raises(ValueError, match='final public ledger'):
        validate_readback(builder, data, world, KeyedRandom(world.seed))
    data[cfg['table']][0]['peak'] -= 1
    data['inputs.transfer'][0]['transferred'] += 1
    with pytest.raises(ValueError, match='source inputs changed'):
        validate_readback(builder, data, world, KeyedRandom(world.seed))


def native_fixture():
    spec, cfg, _, world = fixture()
    root = next(t for t in spec['tables'] if t['name'] == cfg['parent'])
    for col in root['columns']:
        col['role'] = {'active_from': 'start_time', 'active_until': 'end_time', 'asset_known': 'created_at'}.get(col['name'], 'other')
    world.volumes = {cfg['parent']: {'rows': 1, 'age_days': [30, 30]},
                     **{t['name']: {'rows': 1} for t in spec['tables'] if t['name'] != cfg['parent']}}
    capacity = dict(kind='records', table='inputs.capacity_version', parent=cfg['parent'],
        parent_column='capacity_resource', fields={}, needs=[cfg['parent']], lifetime='inherit',
        source_paths={'capacity_from': 'active_from', 'capacity_known': 'asset_known'},
        preset={'capacity_until': None, 'bandwidth': 10.})
    usage = dict(kind='records', table='inputs.transfer', parent=cfg['parent'],
        parent_column='transfer_resource', fields={}, needs=[cfg['parent']],
        preset={'finished': '2026-01-01T12:00:00', 'transfer_known': '2026-01-01T13:00:00', 'transferred': 86400.})
    incidents = dict(kind='records', table='inputs.fault_revision', parent=cfg['parent'],
        parent_column='fault_resource', fields={}, needs=[cfg['parent']],
        preset={'fault_id': 'one', 'fault_opened': '2026-01-01T04:00:00', 'fault_closed': '2026-01-01T08:00:00',
                'fault_known': '2026-01-01T09:00:00', 'impact': .5})
    return spec, {'behaviors': [capacity, usage, incidents, cfg]}, world


def test_native_generate_preserves_public_values_and_reports_coverage():
    spec, binding, world = native_fixture()
    diagnostics = {}
    assert validate_behaviors(spec, binding) == []
    data = generate(spec, world, binding, diagnostics=diagnostics)
    rows = public_rows(data['facts.resource_daily'])
    assert len(rows) == 3 and rows[0]['sample_load'] == 10.
    assert rows[0]['lost_seconds'] == 7200. and rows[0]['available_pct'] == round(100 * (1 - 7200 / 86400), 4)
    assert diagnostics['resource_observations']['facts.resource_daily']['generated'] == 3


def test_native_postprocessing_cannot_silently_transform_producer_fields():
    spec, binding, world = native_fixture()
    table = next(t for t in spec['tables'] if t['name'] == 'facts.resource_daily')
    col = next(c for c in table['columns'] if c['name'] == 'closed')
    col['offset'] = {'from': 'opened', 'hours': [1, 1]}
    with pytest.raises(ValueError, match='final public ledger'):
        generate(spec, world, binding)


def test_native_ledger_survives_resource_retirement_before_publication():
    spec, binding, world = native_fixture()
    resource = next(t for t in spec['tables'] if t['name'] == 'assets.machine')
    next(c for c in resource['columns'] if c['name'] == 'active_until')['offset'] = {'from': 'active_from', 'days': [31, 31]}
    # The root ends on Jan2. The Jan1 ledger is published Jan3, after its resource retired.
    resource['end_share'] = 1.
    binding['behaviors'][-1]['publication_lag_hours'] = 24.
    data = generate(spec, world, binding)
    assert len(data['facts.resource_daily']) == 1
    row = data['facts.resource_daily'][0]
    retired = data['assets.machine'][0]['active_until']
    assert row['measured_day'] == date(2026, 1, 1) and row['published'] > retired
    assert row['__end'] is None


def test_native_producer_public_rows_feed_exact_latest_available_consumer():
    spec, binding, world = native_fixture()
    extra = spec_from_ddl('''
      CREATE TABLE events.report (report_id STRING NOT NULL PRIMARY KEY,
        machine_ref STRING NOT NULL REFERENCES assets.machine(machine_id), raised TIMESTAMP NOT NULL);
      CREATE TABLE analytics.review (review_id STRING NOT NULL PRIMARY KEY,
        report_ref STRING NOT NULL REFERENCES events.report(report_id), reviewed TIMESTAMP NOT NULL,
        observed_resource STRING NOT NULL, observed_day DATE NOT NULL, observed_peak DOUBLE NOT NULL,
        evidence_opened TIMESTAMP NOT NULL, evidence_closed TIMESTAMP NOT NULL, evidence_published TIMESTAMP NOT NULL,
        FOREIGN KEY (observed_resource, observed_day) REFERENCES facts.resource_daily(measured_resource, measured_day));
    ''', name='observation-consumer')
    for table in extra['tables']:
        for col in table['columns']:
            col['role'] = 'created_at' if col['name'] in {'raised', 'reviewed'} else 'other'
    spec['tables'].extend(extra['tables'])
    world.volumes.update({t['name']: {'rows': 1} for t in extra['tables']})
    binding['behaviors'].extend([
        dict(kind='records', table='events.report', parent='assets.machine', parent_column='machine_ref',
             fields={}, needs=['assets.machine'], preset={'raised': '2026-01-03T06:00:00'}),
        dict(kind='records', table='analytics.review', parent='events.report', parent_column='report_ref',
             fields={}, needs=['events.report', 'facts.resource_daily'], latest_available={
                'table': 'facts.resource_daily', 'match': {'measured_resource': 'machine_ref'},
                'window_start': 'opened', 'window_end': 'closed', 'available_at': 'published',
                'value': 'peak', 'max_age_hours': 72,
                'copy': {'observed_resource': 'measured_resource', 'observed_day': 'measured_day',
                         'observed_peak': 'peak', 'evidence_opened': 'opened', 'evidence_closed': 'closed',
                         'evidence_published': 'published'}})])
    data = generate(spec, world, binding)
    assert len(data['analytics.review']) == 1
    review = public_rows(data['analytics.review'])[0]
    selected = next(row for row in public_rows(data['facts.resource_daily']) if
                    (row['measured_resource'], row['measured_day']) == (review['observed_resource'], review['observed_day']))
    assert review['reviewed'] == datetime(2026, 1, 3, 6)
    assert review['observed_day'] == date(2026, 1, 2)
    assert review['observed_peak'] == selected['peak']
    assert review['evidence_closed'] <= review['evidence_published'] <= review['reviewed']


@pytest.mark.parametrize('value', [0.00001, 1.12345])
def test_capacity_value_cannot_be_silently_changed_by_public_quantization(value):
    spec, cfg, data, world = fixture()
    data['inputs.capacity_version'][0]['bandwidth'] = value
    with pytest.raises(ValueError, match='capacity must be exactly representable'):
        produce(spec, cfg, data, world)


@pytest.mark.parametrize('kind', ['int', 'long', 'double', 'decimal(18,2)'])
def test_source_numeric_quantity_types_and_explicit_unit_conversion(kind):
    spec, cfg, data, world = fixture()
    source = next(t for t in spec['tables'] if t['name'] == 'inputs.transfer')
    next(c for c in source['columns'] if c['name'] == 'transferred')['type'] = kind
    if kind in {'int', 'long'}:
        data['inputs.transfer'][0]['transferred'] = 86400
    cfg['usage'][0]['quantity_to_mbit'] = 8.
    row = public(produce(spec, cfg, data, world)[0])[0]
    assert row['transfer_mbit'] == 691200. and row['sample_load'] == 80.
    assert row['peak'] == 100.


@pytest.mark.parametrize('mutation', ['boolean_count', 'expiry', 'missing_row', 'duplicate_row'])
def test_final_ledger_integrity_rejects_type_lifetime_and_cardinality_corruption(mutation):
    spec, cfg, data, world = fixture()
    rows, builder = produce(spec, cfg, data, world)
    data[cfg['table']] = [{**r['__preset'], '__start': r['__start'], '__end': None} for r in rows]
    if mutation == 'boolean_count':
        data[cfg['table']][0]['transfer_count'] = True
    elif mutation == 'expiry':
        data[cfg['table']][0]['__end'] = datetime(2026, 1, 4)
    elif mutation == 'missing_row':
        data[cfg['table']].pop()
    else:
        data[cfg['table']].append(deepcopy(data[cfg['table']][0]))
    with pytest.raises(ValueError, match='final .*ledger'):
        validate_readback(builder, data, world, KeyedRandom(world.seed))


@pytest.mark.parametrize('kind', ['derived', 'outcomes', 'consumer', 'cycle'])
def test_transitive_raw_input_ancestry_is_checked(kind):
    spec, cfg, _, _ = fixture()
    cfg['incidents'] = []
    cfg['needs'].remove('inputs.fault_revision')
    ancestor = 'inputs.fault_revision'
    binding = {'behaviors': [cfg, dict(kind='records', table='inputs.transfer', needs=[ancestor])]}
    if kind == 'derived':
        binding['derived'] = {ancestor: 'SELECT 1'}
    elif kind == 'cycle':
        binding['behaviors'].append(dict(kind='records', table=ancestor, needs=['inputs.transfer']))
    else:
        other = dict(kind='outcomes' if kind == 'outcomes' else 'records', table=ancestor)
        if kind == 'consumer':
            other['latest_available'] = {}
        binding['behaviors'].append(other)
    assert validate(spec, binding, cfg, 'cfg')


@pytest.mark.parametrize('option,value', [('table', []), ('resource', {'start': [], 'end': 'active_until', 'available_at': 'asset_known'}),
    ('needs', [[]]), ('historical_references', [[]]), ('parent_column', []), ('capacity', {'table': []})])
def test_malformed_mapping_types_report_errors_before_building(option, value):
    spec, cfg, _, _ = fixture()
    cfg[option] = value
    assert validate_behaviors(spec, {'behaviors': [cfg]})


def test_incident_identity_cannot_move_between_resources():
    spec, cfg, data, world = fixture()
    data['assets.machine'].append({**data['assets.machine'][0], 'machine_id': 'resource-b'})
    data['inputs.fault_revision'] = [
        incident('r1', 'one', datetime(2026, 1, 1), None, datetime(2026, 1, 1), .5),
        {**incident('r2', 'one', datetime(2026, 1, 1), None, datetime(2026, 1, 2), .5), 'fault_resource': 'resource-b'}]
    with pytest.raises(ValueError, match='cannot move'):
        produce(spec, cfg, data, world)


@pytest.mark.parametrize('kind,value', [('long', 9007199254740993), ('long', 9223372036854775807),
    ('decimal(20,0)', Decimal('9007199254740993')), ('decimal(18,2)', Decimal('0.10'))])
def test_capacity_raw_scalar_must_equal_the_value_represented_by_public_double(kind, value):
    spec, cfg, data, world = fixture()
    source = next(t for t in spec['tables'] if t['name'] == 'inputs.capacity_version')
    next(c for c in source['columns'] if c['name'] == 'bandwidth')['type'] = kind
    data['inputs.capacity_version'][0]['bandwidth'] = value
    with pytest.raises(ValueError, match='raw capacity cannot be copied exactly'):
        produce(spec, cfg, data, world)


@pytest.mark.parametrize('kind,value', [('long', 9007199254740992), ('long', 9007199254740994),
    ('long', 9223372036854774784), ('decimal(20,0)', Decimal('9007199254740992')),
    ('decimal(18,2)', Decimal('1.25')), ('double', 1.1)])
def test_exactly_representable_raw_capacities_keep_exact_value_and_version(kind, value):
    spec, cfg, data, world = fixture()
    source = next(t for t in spec['tables'] if t['name'] == 'inputs.capacity_version')
    next(c for c in source['columns'] if c['name'] == 'bandwidth')['type'] = kind
    data['inputs.capacity_version'][0]['bandwidth'] = value
    row = public(produce(spec, cfg, data, world)[0])[0]
    assert row['capacity_mbps'] == value
    assert row['capacity_used'] == 'capacity-a1'
