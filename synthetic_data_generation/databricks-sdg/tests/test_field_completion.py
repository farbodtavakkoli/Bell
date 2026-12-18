"""A dispatched repair owns ticket completion; unrelated lifetimes still bound it."""
from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from telco_synthetic_data_framework.behaviors import Behaviors, validate as validate_behaviors
from telco_synthetic_data_framework.field_completion import FieldCompletion
from telco_synthetic_data_framework.generate import KeyedRandom
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import table_index
from test_visit_execution import fixture as visit_fixture


def fixture():
    spec, cfg, world, data = visit_fixture()
    ticket = spec_from_ddl('CREATE TABLE care.case_file (id STRING PRIMARY KEY, '
        'asset STRING REFERENCES ops.service(id), opened TIMESTAMP, solved TIMESTAMP, '
        'archived TIMESTAMP, phase STRING, result STRING);', name='completion')['tables'][0]
    for column in ticket['columns']:
        if column['name'] in {'solved', 'archived'}:
            column['role'] = 'end_time'
        if column['name'] == 'phase':
            column.update(role='status', allowed_values=['waiting', 'cancelled', 'resolved', 'closed'])
        if column['name'] == 'result':
            column['allowed_values'] = ['truck', 'remote']
            column['null_when'] = {'phase': ['waiting']}
    spec['tables'].append(ticket)
    job_table = table_index(spec)[cfg['parent']]
    job_table['columns'].append({'name': 'case_ref', 'type': 'string', 'nullable': True})
    job_table['foreign_keys'].append({'columns': ['case_ref'], 'references_table': ticket['name'], 'references_columns': ['id']})
    job = data[cfg['parent']][0]
    job['case_ref'] = 'ticket'
    cfg.update(repeat_share=1, repeat_after_hours=[24, 24], ticket_completion={
        'table': ticket['name'], 'reference': 'case_ref', 'resolved': 'solved', 'closed': 'archived',
        'state': 'phase', 'resolution': 'result', 'values': ['truck'], 'done': ['resolved', 'closed'],
        'pending': 'waiting', 'cancelled': 'cancelled'})
    start = job['__start'] - timedelta(hours=3)
    end = job['__start'] + timedelta(hours=12)
    data[ticket['name']] = [{'id': 'ticket', 'asset': 'service', 'opened': start,
        'solved': end, 'archived': end + timedelta(hours=1), 'phase': 'closed', 'result': 'truck',
        '__start': start, '__end': end + timedelta(hours=1)}]
    binding = {'behaviors': [cfg]}
    return spec, cfg, binding, world, data


def execute(spec, cfg, binding, world, data):
    planner = FieldCompletion(table_index(spec), binding)
    planner.prepare(cfg['ticket_completion']['table'], data, world, set())
    appointments = Behaviors(spec, binding, None).build(cfg['table'], data, world, KeyedRandom(5))
    planner.finish(cfg['table'], data, world)
    planner.validate_readback(data)
    return planner, appointments


def test_ticket_resolution_waits_for_unchanged_actual_repeat_execution():
    spec, cfg, binding, world, data = fixture()
    original = deepcopy(data)
    baseline = Behaviors(spec, binding, None).build(cfg['table'], original, world, KeyedRandom(5))
    assert len(baseline) == 1 and original[cfg['parent']][0][cfg['order_end']] is None
    planner, appointments = execute(spec, cfg, binding, world, data)
    job, ticket = data[cfg['parent']][0], data['care.case_file'][0]
    assert [row['__preset']['state'] for row in appointments] == ['failed', 'completed']
    assert job[cfg['order_outcome']] == 'repeat_visit_needed'
    assert ticket['solved'] == job[cfg['order_end']] == appointments[-1]['__end']
    assert ticket['archived'] == ticket['solved'] + timedelta(hours=1)
    assert ticket['__end'] == ticket['solved']
    assert ticket['phase'] == 'closed' and ticket['result'] == 'truck'
    # No timing, attendance or immutable key is moved to fit the ticket.
    assert appointments[0]['__preset'] == baseline[0]['__preset']
    assert appointments[1]['__preset']['start'] == appointments[0]['__end'] + timedelta(hours=24)
    ticket['solved'] -= timedelta(hours=1)
    with pytest.raises(ValueError, match='closure differs'):
        planner.validate_readback(data)


@pytest.mark.parametrize('kind', ['missed', 'cancelled', 'snapshot'])
def test_incomplete_work_cannot_publish_successful_ticket_resolution(kind):
    spec, cfg, binding, world, data = fixture()
    if kind == 'missed':
        cfg['execution']['missed_share'] = 1
    elif kind == 'cancelled':
        cfg['cancel_share'] = 1
    else:
        data[cfg['parent']][0]['__start'] = datetime(2026, 3, 31, 17)
    execute(spec, cfg, binding, world, data)
    ticket = data['care.case_file'][0]
    assert ticket['phase'] == 'waiting'
    assert ticket['solved'] is ticket['archived'] is ticket['result'] is ticket['__end'] is None


@pytest.mark.parametrize('limit_hours', [1, 5, 28])
def test_upstream_service_closure_still_stops_dispatch_or_retry(limit_hours):
    spec, cfg, binding, world, data = fixture()
    limit = data[cfg['parent']][0]['__start'] + timedelta(hours=limit_hours)
    data['ops.service'][0]['__end'] = limit
    _, appointments = execute(spec, cfg, binding, world, data)
    job, ticket = data[cfg['parent']][0], data['care.case_file'][0]
    assert job[cfg['order_end']] is None and job['__end'] == limit
    assert ticket['phase'] == 'cancelled' and ticket['solved'] is ticket['result'] is None
    assert ticket['archived'] == ticket['__end'] == limit
    assert all(row['__end'] is None or row['__end'] <= limit for row in appointments)


def test_no_native_linked_work_restores_the_exact_sampled_ticket_plan():
    spec, cfg, binding, world, data = fixture()
    data[cfg['parent']] = []
    before = deepcopy(data['care.case_file'])
    execute(spec, cfg, binding, world, data)
    assert data['care.case_file'] == before


def test_nonfield_ticket_and_disabled_owner_leave_prior_behavior_unchanged():
    spec, cfg, binding, world, data = fixture()
    data['care.case_file'][0]['result'] = 'remote'
    before = deepcopy(data['care.case_file'])
    _, appointments = execute(spec, cfg, binding, world, data)
    assert data['care.case_file'] == before
    assert data[cfg['parent']][0][cfg['order_end']] is None
    cfg.pop('ticket_completion')
    planner = FieldCompletion(table_index(spec), binding)
    assert planner.edges == []
    planner.prepare('care.case_file', data, world, set())
    planner.finish(cfg['table'], data, world)
    assert data['care.case_file'] == before


def test_earlier_sampled_readiness_and_closure_lag_are_preserved_when_work_finishes_first():
    spec, cfg, binding, world, data = fixture()
    cfg['repeat_share'] = 0
    before = deepcopy(data['care.case_file'][0])
    execute(spec, cfg, binding, world, data)
    after = data['care.case_file'][0]
    assert {key: value for key, value in after.items() if key != '__end'} == {
        key: value for key, value in before.items() if key != '__end'}
    assert after['__end'] == after['solved']


def test_consumer_order_and_reference_ownership_are_guarded():
    spec, cfg, binding, world, data = fixture()
    consumer = spec_from_ddl('CREATE TABLE care.receipt (id STRING PRIMARY KEY, '
        'case_ref STRING REFERENCES care.case_file(id));', name='receipt')['tables'][0]
    spec['tables'].append(consumer)
    planner, _ = execute(spec, cfg, binding, world, data)
    assert ('care.receipt', cfg['table']) in planner.edges
    with pytest.raises(ValueError, match='reader cannot precede'):
        planner.check_order(['care.case_file', cfg['parent'], 'care.receipt', cfg['table']])
    data['ops.service'][0]['__end'] = datetime(2026, 1, 1, 14)
    with pytest.raises(ValueError, match='reference changed'):
        planner.validate_readback(data)


def test_participant_identity_and_completion_cannot_change_after_joint_planning():
    spec, cfg, binding, world, data = fixture()
    planner, _ = execute(spec, cfg, binding, world, data)
    data[cfg['parent']][0]['case_ref'] = 'different'
    with pytest.raises(ValueError, match='work evidence changed'):
        planner.validate_readback(data)


def test_competing_completion_owners_and_unsettled_references_fail_before_execution():
    spec, cfg, binding, world, data = fixture()
    binding['behaviors'].append(deepcopy(cfg) | {'table': 'other.visits'})
    with pytest.raises(ValueError, match='one completion owner'):
        FieldCompletion(table_index(spec), binding)
    binding['behaviors'].pop()
    planner = FieldCompletion(table_index(spec), binding)
    data['care.case_file'][0]['asset'] = 'missing'
    with pytest.raises(ValueError, match='reference must be settled'):
        planner.prepare('care.case_file', data, world, set())


def test_multiple_jobs_all_finish_before_resolution_and_one_unfinished_job_keeps_ticket_open():
    spec, cfg, binding, world, data = fixture()
    second = deepcopy(data[cfg['parent']][0])
    second['id'] = 'second'
    second['__start'] += timedelta(hours=3)
    data[cfg['parent']].append(second)
    execute(spec, cfg, binding, world, data)
    assert data['care.case_file'][0]['solved'] == max(job[cfg['order_end']] for job in data[cfg['parent']])
    spec, cfg, binding, world, data = fixture()
    second = deepcopy(data[cfg['parent']][0])
    second.update(id='second', __start=world.end_ts - timedelta(hours=1))
    data[cfg['parent']].append(second)
    execute(spec, cfg, binding, world, data)
    assert data['care.case_file'][0]['solved'] is None
    assert data['care.case_file'][0]['phase'] == 'waiting'


def test_closure_delay_must_also_fit_the_snapshot_and_independent_lifetime():
    spec, cfg, binding, world, data = fixture()
    data['care.case_file'][0]['archived'] = world.end_ts
    data['care.case_file'][0]['__end'] = world.end_ts
    execute(spec, cfg, binding, world, data)
    assert data[cfg['parent']][0][cfg['order_end']] is not None
    assert data['care.case_file'][0]['solved'] is None
    assert data['care.case_file'][0]['phase'] == 'waiting'


@pytest.mark.parametrize('lead_hours', [0, 24])
def test_native_downstream_records_and_history_read_joint_completion(lead_hours):
    from datetime import date
    from telco_synthetic_data_framework.generate import World, generate
    spec, cfg, binding, _, _ = fixture()
    cfg.update(lead_hours=[lead_hours, lead_hours], repeat_share=0)
    tables = table_index(spec)
    columns = {column['name']: column for column in tables['care.case_file']['columns']}
    columns['opened']['role'] = 'created_at'
    columns['phase']['allowed_values'] = ['waiting', 'cancelled', 'closed']
    columns['result']['allowed_values'] = ['truck']
    cfg['ticket_completion']['done'] = ['closed']
    tables['care.case_file']['durations'] = {'by': 'result', 'hours': {'truck': [8, 8]}}
    summary = spec_from_ddl('CREATE TABLE care.receipt (id STRING PRIMARY KEY, '
        'case_ref STRING REFERENCES care.case_file(id), solved TIMESTAMP, archived TIMESTAMP);', name='summary')['tables'][0]
    spec['tables'].append(summary)
    history = spec_from_ddl('CREATE TABLE care.case_file_history (id STRING PRIMARY KEY, '
        'case_ref STRING REFERENCES care.case_file(id), phase STRING NOT NULL, changed TIMESTAMP NOT NULL);',
        name='history')['tables'][0]
    for column in history['columns']:
        if column['name'] == 'phase':
            column.update(role='status', allowed_values=['waiting', 'cancelled', 'closed'])
        if column['name'] == 'changed':
            column['role'] = 'event_time'
    spec['tables'].append(history)
    binding['behaviors'].append({'kind': 'records', 'table': 'care.receipt', 'parent': 'care.case_file',
        'needs': ['care.case_file'], 'fields': {}, 'lifetime': 'inherit',
        'source_paths': {'solved': 'solved', 'archived': 'archived'}})
    binding['concepts'] = {}
    binding['effects'] = [{'type': 'follow_up', 'from': 'care.case_file', 'to': cfg['parent'],
        'via': ['care.case_file.asset'], 'share': 1, 'after_hours': [2, 2],
        'preset': {'case_ref': None}}]
    # The native effect fills the direct case_ref foreign key from its source.
    binding['effects'][0].pop('preset')
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=10,
        churn_share=0, net_growth_share=0, volumes={'ops.service': {'rows': 10},
        'care.case_file': {'per': 'ops.service', 'via': ['asset'], 'mean': 1, 'in_window': True},
        cfg['parent']: {'per': 'ops.service', 'via': ['service'], 'mean': 0, 'in_window': True},
        history['name']: {'per': 'care.case_file', 'via': ['case_ref'], 'mean': 8, 'in_window': True}})
    data = generate(spec, world, binding)
    tickets = {row['id']: row for row in data['care.case_file']}
    repairs = [job for job in data[cfg['parent']] if job.get('case_ref') is not None]
    complete = [job for job in repairs if job.get(cfg['order_end']) is not None]
    assert complete
    assert any((job[cfg['order_end']] < tickets[job['case_ref']]['opened'] + timedelta(hours=8))
               == (lead_hours == 0) for job in complete)
    for job in complete:
        assert tickets[job['case_ref']]['solved'] >= job[cfg['order_end']]
    for record in data['care.receipt']:
        ticket = tickets[record['case_ref']]
        assert record['solved'] == ticket['solved'] and record['archived'] == ticket['archived']
    assert data[history['name']]
    assert all(row['changed'] <= tickets[row['case_ref']]['solved']
               for row in data[history['name']] if tickets[row['case_ref']]['solved'] is not None)
    for ticket in tickets.values():
        events = sorted((row for row in data[history['name']] if row['case_ref'] == ticket['id']),
                        key=lambda row: row['changed'])
        assert all(ticket['opened'] <= row['changed'] <= (ticket['solved'] or ticket['archived'] or world.end_ts)
                   for row in events)
        assert not events or events[-1]['phase'] == ticket['phase']
        if ticket['solved'] is not None:
            assert ticket['__end'] == ticket['solved']
            assert ticket['archived'] >= ticket['solved']


@pytest.mark.parametrize('change', [
    {'reference': 'wrong'}, {'resolved': 'opened'}, {'closed': 'solved'},
    {'pending': 'invented'}, {'done': ['waiting']}, {'values': ['invented']},
])
def test_invalid_mapping_fails_before_planning(change):
    spec, cfg, binding, _, _ = fixture()
    assert validate_behaviors(spec, binding) == []
    cfg['ticket_completion'].update(change)
    assert any('ticket_completion' in error for error in validate_behaviors(spec, binding))


def test_sid_activation_is_explicit_and_preserves_every_timing_and_attendance_setting():
    import json
    from pathlib import Path
    import runpy
    example = Path(__file__).parents[1] / 'examples/sid_telco_template'
    spec = json.loads((example / 'schema_spec.json').read_text())
    binding = runpy.run_path(str(example / 'source/visit_execution.py'))['activate'](spec['generation']['binding'])
    before = deepcopy(binding)
    helper = runpy.run_path(str(example / 'source/field_completion.py'))
    enabled = helper['activate'](binding)
    assert binding == before
    visits = next(cfg for cfg in enabled['behaviors'] if cfg['kind'] == 'visits')
    assert visits.pop('ticket_completion') == helper['TICKET_COMPLETION']
    assert enabled == before
    assert validate_behaviors(spec, helper['activate'](binding)) == []
