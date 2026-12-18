"""Unattempted work cannot retain an invented completion or attendance outcome."""
from copy import deepcopy
from datetime import date, datetime, timedelta

import pytest

from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.generate import KeyedRandom, World
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


def fixture(*, renamed=False):
    names = ('job_state', 'attendance_result', 'finished_at') if renamed else ('status', 'outcome', 'finished')
    state, outcome, ended = names
    spec = spec_from_ddl(
        f'CREATE TABLE ops.service (id STRING PRIMARY KEY); '
        f'CREATE TABLE ops.job (id STRING PRIMARY KEY, service STRING REFERENCES ops.service(id), '
        f'{state} STRING, {outcome} STRING, {ended} TIMESTAMP); '
        'CREATE TABLE ops.visit (id STRING PRIMARY KEY, job STRING REFERENCES ops.job(id), '
        'start TIMESTAMP, finish TIMESTAMP, arrival TIMESTAMP, state STRING);', name='visit_lifecycle')
    cfg = {'kind': 'visits', 'table': 'ops.visit', 'parent': 'ops.job',
        'fields': {'start': 'start', 'end': 'finish', 'arrival': 'arrival', 'state': 'state'},
        'order_state': state, 'order_outcome': outcome, 'order_end': ended,
        'lead_hours': [4, 4], 'slot_hours': [2, 2], 'arrival_minutes': [0, 0],
        'repeat_share': 0, 'cancel_share': 0}
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1, volumes={})
    start = datetime(2026, 3, 31, 23, 0)
    job = {'id': 'job', 'service': 'service', '__start': start, '__end': start + timedelta(minutes=5),
           state: 'completed', outcome: 'parts_missing', ended: start + timedelta(minutes=5)}
    service = {'id': 'service', '__start': datetime(2020, 1, 1), '__end': None}
    data = {'ops.service': [service], 'ops.job': [job]}
    return spec, cfg, world, data


@pytest.mark.parametrize('renamed', [False, True])
def test_snapshot_limited_work_remains_pending_without_false_completion(renamed):
    spec, cfg, world, data = fixture(renamed=renamed)
    actual = Behaviors(spec, {'behaviors': [cfg]}, None).build(cfg['table'], data, world, KeyedRandom(5))
    job = data[cfg['parent']][0]
    assert actual == []
    assert job[cfg['order_state']] == 'pending'
    assert job[cfg['order_outcome']] is None
    assert job[cfg['order_end']] is None
    assert job['__end'] is None


@pytest.mark.parametrize('renamed', [False, True])
def test_reference_limited_work_is_cancelled_without_claiming_completed_attendance(renamed):
    spec, cfg, world, data = fixture(renamed=renamed)
    start = datetime(2026, 2, 1, 9)
    job = data[cfg['parent']][0]
    job.update(__start=start, __end=start + timedelta(minutes=5))
    job[cfg['order_end']] = start + timedelta(minutes=5)
    data['ops.service'][0]['__end'] = start + timedelta(hours=1)
    actual = Behaviors(spec, {'behaviors': [cfg]}, None).build(cfg['table'], data, world, KeyedRandom(5))
    assert actual == []
    assert job[cfg['order_state']] == 'cancelled'
    assert job[cfg['order_outcome']] is None
    assert job[cfg['order_end']] is None
    assert job['__end'] == data['ops.service'][0]['__end']


def test_future_reference_end_keeps_work_pending_at_the_snapshot():
    spec, cfg, world, data = fixture()
    data['ops.service'][0]['__end'] = datetime(2026, 4, 10)
    assert not Behaviors(spec, {'behaviors': [cfg]}, None).build(cfg['table'], data, world, KeyedRandom(5))
    job = data[cfg['parent']][0]
    assert job[cfg['order_state']] == 'pending' and job['__end'] is None


def test_reference_closure_at_snapshot_cancels_unattempted_work():
    spec, cfg, world, data = fixture()
    data['ops.service'][0]['__end'] = world.end_ts
    assert not Behaviors(spec, {'behaviors': [cfg]}, None).build(cfg['table'], data, world, KeyedRandom(5))
    job = data[cfg['parent']][0]
    assert job[cfg['order_state']] == 'cancelled'
    assert job[cfg['order_end']] is None and job['__end'] == world.end_ts


def test_slot_ending_exactly_at_snapshot_is_performed():
    spec, cfg, world, data = fixture()
    data[cfg['parent']][0]['__start'] = world.end_ts - timedelta(hours=6)
    built = Behaviors(spec, {'behaviors': [cfg]}, None).build(cfg['table'], data, world, KeyedRandom(5))
    job = data[cfg['parent']][0]
    assert len(built) == 1
    assert built[0]['__preset']['finish'] == world.end_ts
    assert job[cfg['order_state']] == 'completed'
    assert job[cfg['order_end']] == world.end_ts


def test_earliest_reference_closure_cancels_unattempted_work():
    spec, cfg, world, data = fixture()
    table = spec['tables'][1]
    table['columns'].append({'name': 'ticket', 'type': 'STRING', 'nullable': True})
    table['foreign_keys'].append({'columns': ['ticket'], 'references_table': 'ops.service',
                                  'references_columns': ['id']})
    job = data[cfg['parent']][0]
    job['ticket'] = 'ticket'
    closure = job['__start'] + timedelta(minutes=15)
    data['ops.service'][0]['__end'] = world.end_ts + timedelta(days=10)
    data['ops.service'].append({'id': 'ticket', '__start': datetime(2020, 1, 1), '__end': closure})
    assert not Behaviors(spec, {'behaviors': [cfg]}, None).build(cfg['table'], data, world, KeyedRandom(5))
    assert job[cfg['order_state']] == 'cancelled'
    assert job['__end'] == closure
    assert job[cfg['order_outcome']] is None and job[cfg['order_end']] is None


@pytest.mark.parametrize('expired,allowed,expected', [
    (False, ['held', 'completed'], 'held'),
    (False, ['queued', 'completed'], 'queued'),
    (True, ['rejected', 'completed'], 'rejected'),
])
def test_unattempted_work_uses_a_declared_equivalent_state(expired, allowed, expected):
    spec, cfg, world, data = fixture()
    column = next(column for column in spec['tables'][1]['columns'] if column['name'] == cfg['order_state'])
    column['allowed_values'] = allowed
    if expired:
        data['ops.service'][0]['__end'] = data[cfg['parent']][0]['__start'] + timedelta(minutes=15)
    assert not Behaviors(spec, {'behaviors': [cfg]}, None).build(cfg['table'], data, world, KeyedRandom(5))
    assert data[cfg['parent']][0][cfg['order_state']] == expected


@pytest.mark.parametrize('expired', [False, True])
def test_missing_causal_state_fails_before_changing_the_work(expired):
    spec, cfg, world, data = fixture()
    column = next(column for column in spec['tables'][1]['columns'] if column['name'] == cfg['order_state'])
    column['allowed_values'] = ['completed']
    if expired:
        data['ops.service'][0]['__end'] = data[cfg['parent']][0]['__start'] + timedelta(minutes=15)
    before = deepcopy(data[cfg['parent']][0])
    with pytest.raises(ValueError, match='mapped work state has no'):
        Behaviors(spec, {'behaviors': [cfg]}, None).build(cfg['table'], data, world, KeyedRandom(5))
    assert data[cfg['parent']][0] == before


@pytest.mark.parametrize('mapped', ['order_outcome', 'order_end'])
def test_required_completion_or_attendance_cannot_be_fabricated(mapped):
    spec, cfg, world, data = fixture()
    column = next(column for column in spec['tables'][1]['columns'] if column['name'] == cfg[mapped])
    column['nullable'] = False
    before = deepcopy(data[cfg['parent']][0])
    with pytest.raises(ValueError, match='unattempted work requires nullable'):
        Behaviors(spec, {'behaviors': [cfg]}, None).build(cfg['table'], data, world, KeyedRandom(5))
    assert data[cfg['parent']][0] == before


def test_reference_that_ended_before_creation_fails_without_backdating():
    spec, cfg, world, data = fixture()
    data['ops.service'][0]['__end'] = data[cfg['parent']][0]['__start'] - timedelta(hours=1)
    before = deepcopy(data[cfg['parent']][0])
    with pytest.raises(ValueError, match='work starts after a referenced lifetime ends'):
        Behaviors(spec, {'behaviors': [cfg]}, None).build(cfg['table'], data, world, KeyedRandom(5))
    assert data[cfg['parent']][0] == before


@pytest.mark.parametrize('expired', [False, True])
def test_unattempted_work_replay_is_stable(expired):
    spec, cfg, world, data = fixture()
    if expired:
        data['ops.service'][0]['__end'] = data[cfg['parent']][0]['__start'] + timedelta(minutes=15)
    builder = Behaviors(spec, {'behaviors': [cfg]}, None)
    first = builder.build(cfg['table'], data, world, KeyedRandom(5))
    after = deepcopy(data)
    assert builder.build(cfg['table'], data, world, KeyedRandom(5)) == first == []
    assert data == after


@pytest.mark.parametrize('cancel_share,repeat_share,states', [
    (0, 0, ['completed']), (1, 0, ['cancelled']), (0, 1, ['failed', 'completed']),
])
def test_schedulable_work_retains_actual_visit_outcomes(cancel_share, repeat_share, states):
    spec, cfg, world, data = fixture()
    start = datetime(2026, 1, 1, 9)
    data[cfg['parent']][0].update(__start=start, __end=None)
    cfg.update(cancel_share=cancel_share, repeat_share=repeat_share, repeat_after_hours=[24, 24])
    built = Behaviors(spec, {'behaviors': [cfg]}, None).build(cfg['table'], data, world, KeyedRandom(5))
    assert [row['__preset']['state'] for row in built] == states
    job = data[cfg['parent']][0]
    assert job[cfg['order_state']] == ('cancelled' if cancel_share else 'completed')
    assert job[cfg['order_outcome']] == ('customer_not_home' if cancel_share else 'repeat_visit_needed' if repeat_share else 'completed_first_visit')
    assert all(row['__preset']['arrival'] is None for row in built) if cancel_share else all(row['__preset']['arrival'] is not None for row in built)
