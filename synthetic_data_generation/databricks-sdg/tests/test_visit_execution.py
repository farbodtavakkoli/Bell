"""Planned windows remain independent from actual attendance and work completion."""
from copy import deepcopy
from datetime import date, datetime, timedelta

import pytest

from telco_synthetic_data_framework.behaviors import Behaviors, validate as validate_behaviors
from telco_synthetic_data_framework.generate import KeyedRandom, World, finish_at_last_visit, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import table_index
from telco_synthetic_data_framework.visit_execution import validate as validate_execution
from test_visits_lifecycle import fixture as original_fixture


def policy(**overrides):
    return {'arrival_minutes': [0, 0], 'work_minutes': [150, 150], 'disruption_share': 0,
            'disruption_hours': [36, 36], 'missed_share': 0, **overrides}


def fixture(**overrides):
    spec, cfg, world, data = original_fixture(renamed=True)
    cfg['execution'] = policy(**overrides)
    cfg['lead_hours'] = [4, 4]
    job = data[cfg['parent']][0]
    job.update(__start=datetime(2026, 1, 1, 9), __end=None)
    job[cfg['order_end']] = None
    return spec, cfg, world, data


def build(spec, cfg, world, data):
    return Behaviors(spec, {'behaviors': [cfg]}, None).build(cfg['table'], data, world, KeyedRandom(5))


def test_overrun_and_next_day_arrival_do_not_move_the_promised_window():
    spec, cfg, world, data = fixture(disruption_share=1)
    rows = build(spec, cfg, world, data)
    row, = rows
    values, job = row['__preset'], data[cfg['parent']][0]
    assert values['start'] == datetime(2026, 1, 1, 13)
    assert values['finish'] == datetime(2026, 1, 1, 15)
    assert values['arrival'] == datetime(2026, 1, 3, 1)
    assert job[cfg['order_end']] == datetime(2026, 1, 3, 3, 30)
    assert row['__end'] == job['__end'] == job[cfg['order_end']]
    assert job[cfg['order_state']] == 'completed'


def test_duration_overrun_can_finish_after_slot_without_a_dispatch_disruption():
    spec, cfg, world, data = fixture()
    row, = build(spec, cfg, world, data)
    assert data[cfg['parent']][0][cfg['order_end']] == row['__preset']['arrival'] + timedelta(minutes=150)
    assert data[cfg['parent']][0][cfg['order_end']] > row['__preset']['finish']


def test_missed_due_appointment_has_no_attendance_or_fabricated_completion():
    spec, cfg, world, data = fixture(missed_share=1)
    row, = build(spec, cfg, world, data)
    job = data[cfg['parent']][0]
    assert row['__preset']['state'] == 'failed' and row['__preset']['arrival'] is None
    assert job[cfg['order_state']] == 'pending' and job[cfg['order_outcome']] is None
    assert job[cfg['order_end']] is None and job['__end'] is None


@pytest.mark.parametrize('arrived', [False, True])
def test_due_but_unfinished_work_remains_open_at_snapshot(arrived):
    spec, cfg, world, data = fixture(disruption_share=0 if arrived else 1, work_minutes=[240, 240])
    job = data[cfg['parent']][0]
    job['__start'] = datetime(2026, 3, 31, 17)
    row, = build(spec, cfg, world, data)
    assert row['__preset']['finish'] < world.end_ts
    assert (row['__preset']['arrival'] is not None) == arrived
    assert row['__preset']['state'] == 'confirmed'
    assert job[cfg['order_end']] is None and job['__end'] is None
    assert job[cfg['order_state']] == ('in_progress' if arrived else 'pending')


def test_completion_exactly_at_snapshot_is_complete():
    spec, cfg, world, data = fixture()
    data[cfg['parent']][0]['__start'] = world.end_ts - timedelta(hours=6.5)
    row, = build(spec, cfg, world, data)
    assert data[cfg['parent']][0][cfg['order_end']] == world.end_ts
    assert row['__preset']['state'] == 'completed'


def test_retry_is_scheduled_after_the_failed_attempt_actually_ends():
    spec, cfg, world, data = fixture(disruption_share=1)
    cfg.update(repeat_share=1, repeat_after_hours=[24, 24])
    first, second = build(spec, cfg, world, data)
    assert first['__preset']['state'] == 'failed' and second['__preset']['state'] == 'completed'
    assert second['__preset']['start'] == first['__end'] + timedelta(hours=24)
    assert second['__preset']['start'] > first['__preset']['finish']
    assert data[cfg['parent']][0][cfg['order_outcome']] == 'repeat_visit_needed'
    assert data[cfg['parent']][0][cfg['order_end']] == second['__end']


def test_retry_beyond_snapshot_leaves_real_failed_attendance_and_open_work():
    spec, cfg, world, data = fixture()
    cfg.update(repeat_share=1, repeat_after_hours=[72, 72])
    data[cfg['parent']][0]['__start'] = datetime(2026, 3, 30, 9)
    row, = build(spec, cfg, world, data)
    assert row['__preset']['state'] == 'failed' and row['__preset']['arrival'] is not None
    job = data[cfg['parent']][0]
    assert job[cfg['order_state']] == 'pending' and job[cfg['order_end']] is None


def test_reference_closure_stops_execution_without_claiming_a_success():
    spec, cfg, world, data = fixture(disruption_share=1)
    limit = datetime(2026, 1, 2)
    data['ops.service'][0]['__end'] = limit
    row, = build(spec, cfg, world, data)
    job = data[cfg['parent']][0]
    assert row['__preset']['arrival'] is None and row['__preset']['state'] == 'failed'
    assert job[cfg['order_state']] == 'cancelled'
    assert job[cfg['order_end']] is None and job['__end'] == limit


def test_reference_end_during_attendance_keeps_incomplete_attendance_and_no_work_completion():
    spec, cfg, world, data = fixture()
    data['ops.service'][0]['__end'] = datetime(2026, 1, 1, 14)
    row, = build(spec, cfg, world, data)
    assert row['__preset']['arrival'] == datetime(2026, 1, 1, 13)
    assert row['__end'] == datetime(2026, 1, 1, 14)
    assert data[cfg['parent']][0][cfg['order_end']] is None


def test_planned_work_beyond_snapshot_has_no_future_attendance():
    spec, cfg, world, data = fixture()
    data[cfg['parent']][0]['__start'] = datetime(2026, 3, 31, 23)
    assert build(spec, cfg, world, data) == []
    assert data[cfg['parent']][0][cfg['order_state']] == 'pending'


def test_cancelled_appointment_does_not_claim_attendance():
    spec, cfg, world, data = fixture()
    cfg['cancel_share'] = 1
    row, = build(spec, cfg, world, data)
    assert row['__preset']['state'] == 'cancelled' and row['__preset']['arrival'] is None
    assert data[cfg['parent']][0][cfg['order_end']] is None


def test_parent_ordering_does_not_change_execution_draws_or_immutable_event_keys():
    spec, cfg, world, data = fixture(disruption_share=.5, missed_share=.1)
    first_job = deepcopy(data[cfg['parent']][0])
    data[cfg['parent']] = [deepcopy(first_job) | {'id': str(index)} for index in range(20)]
    original = deepcopy(data)
    first = build(spec, cfg, world, data)
    original[cfg['parent']].reverse()
    second = build(spec, cfg, world, original)
    signature = lambda rows: {row['__i']: row['__preset'] for row in rows}
    assert signature(first) == signature(second)


@pytest.mark.parametrize('key,value', [('missed_share', 2), ('disruption_share', True),
    ('work_minutes', [0, 20]), ('arrival_minutes', [-1, 10]), ('disruption_hours', [3, 1])])
def test_invalid_policy_is_rejected_before_generation(key, value):
    spec, cfg, _, _ = fixture()
    cfg['execution'][key] = value
    errors = validate_behaviors(spec, {'behaviors': [cfg]})
    assert any('execution' in error for error in errors)


def test_native_finalization_preserves_actual_completion_seen_by_downstream_records():
    spec = spec_from_ddl('''
      CREATE TABLE ref.service (id STRING NOT NULL PRIMARY KEY);
      CREATE TABLE ops.job (id STRING NOT NULL PRIMARY KEY,
        service STRING NOT NULL REFERENCES ref.service(id), created TIMESTAMP NOT NULL,
        finished TIMESTAMP, state STRING NOT NULL, outcome STRING);
      CREATE TABLE ops.visit (id STRING NOT NULL PRIMARY KEY,
        job STRING NOT NULL REFERENCES ops.job(id), promised_start TIMESTAMP NOT NULL,
        promised_end TIMESTAMP NOT NULL, actual_arrival TIMESTAMP, state STRING NOT NULL);
      CREATE TABLE ops.summary (id STRING NOT NULL PRIMARY KEY,
        job STRING NOT NULL REFERENCES ops.job(id), observed_finish TIMESTAMP);
    ''', name='native_visit_execution')
    tables = table_index(spec)
    for table, mapping in {
        'ops.job': {'created': 'start_time', 'finished': 'end_time', 'state': 'status'},
        'ops.visit': {'promised_start': 'start_time', 'promised_end': 'planned_end',
                      'actual_arrival': 'event_time', 'state': 'status'}}.items():
        for column in tables[table]['columns']:
            if column['name'] in mapping:
                column['role'] = mapping[column['name']]
            if column['name'] == 'state':
                column['allowed_values'] = ['pending', 'in_progress', 'completed', 'failed', 'confirmed', 'cancelled']
    visits = {'kind': 'visits', 'table': 'ops.visit', 'parent': 'ops.job',
        'fields': {'start': 'promised_start', 'end': 'promised_end', 'arrival': 'actual_arrival', 'state': 'state'},
        'needs': ['ops.job'], 'order_state': 'state', 'order_outcome': 'outcome', 'order_end': 'finished',
        'lead_hours': [4, 4], 'slot_hours': [2, 2], 'repeat_share': 0, 'cancel_share': 0,
        'execution': policy(disruption_share=1)}
    summary = {'kind': 'records', 'table': 'ops.summary', 'parent': 'ops.job', 'needs': ['ops.job', 'ops.visit'],
               'fields': {}, 'lifetime': 'inherit', 'source_paths': {'observed_finish': 'finished'}}
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1,
        churn_share=0, net_growth_share=0, volumes={'ref.service': {'rows': 1},
        'ops.job': {'per': 'ref.service', 'via': ['service'], 'mean': 1, 'in_window': True}})
    binding = {'concepts': {}, 'behaviors': [visits, summary]}
    data = generate(spec, world, binding)
    job, = data['ops.job']
    visit, = data['ops.visit']
    record, = data['ops.summary']
    assert job['finished'] == job['__end'] > visit['promised_end']
    assert job['finished'] == record['observed_finish']
    assert job['finished'] == visit['actual_arrival'] + timedelta(minutes=150)
    assert visit['promised_start'].date() < job['finished'].date()
    before = deepcopy(job)
    finish_at_last_visit(tables, data, KeyedRandom(5))
    assert job == before
    validate_execution(tables, data, binding)
    job['finished'] = visit['promised_end']
    with pytest.raises(ValueError, match='actual completion differs'):
        validate_execution(tables, data, binding)


def test_sid_activation_is_explicit_and_preserves_every_other_setting():
    import json
    from pathlib import Path
    import runpy
    example = Path(__file__).parents[1] / 'examples/sid_telco_template'
    spec = json.loads((example / 'schema_spec.json').read_text())
    binding = spec['generation']['binding']
    before = deepcopy(binding)
    helper = runpy.run_path(str(example / 'source/visit_execution.py'))
    enabled = helper['activate'](binding)
    assert binding == before
    visits = next(c for c in enabled['behaviors'] if c['kind'] == 'visits')
    assert visits.pop('execution') == helper['EXECUTION']
    assert enabled == before
    enabled = helper['activate'](binding)
    assert validate_behaviors(spec, enabled) == []
