"""Native regressions for exact observation provenance and causal availability."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from math import isfinite

import pytest

from telco_synthetic_data_framework.behavior_records import build_records, validate_records
from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.effects import validate_effects
from telco_synthetic_data_framework.evidence import select_evidence, validate_dependencies, validate_readback
from telco_synthetic_data_framework.generate import KeyedRandom, World, generate, public_rows
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


def fixture():
    spec = spec_from_ddl('''
      CREATE TABLE inventory.device (device_key STRING NOT NULL PRIMARY KEY, desired_load DOUBLE);
      CREATE TABLE readings.resource_day (
        device_ref STRING NOT NULL REFERENCES inventory.device(device_key), measured_on DATE NOT NULL,
        metric STRING NOT NULL, unit STRING NOT NULL, aggregation STRING NOT NULL,
        load_value DOUBLE NOT NULL, opened TIMESTAMP NOT NULL, closed TIMESTAMP NOT NULL,
        published TIMESTAMP NOT NULL, revision_number INT NOT NULL,
        PRIMARY KEY (device_ref, measured_on, revision_number));
      CREATE TABLE events.case_file (case_key STRING NOT NULL PRIMARY KEY,
        device_ref STRING NOT NULL REFERENCES inventory.device(device_key), occurred TIMESTAMP NOT NULL);
      CREATE TABLE assessment.review (review_key STRING NOT NULL PRIMARY KEY,
        case_ref STRING NOT NULL REFERENCES events.case_file(case_key),
        device_ref STRING REFERENCES inventory.device(device_key),
        evidence_device STRING NOT NULL, evidence_day DATE NOT NULL,
        observed DOUBLE NOT NULL, evidence_start TIMESTAMP NOT NULL, evidence_end TIMESTAMP NOT NULL,
        evidence_available TIMESTAMP NOT NULL, evidence_revision INT NOT NULL,
        evidence_age DOUBLE NOT NULL, freshness_weight DOUBLE NOT NULL, freshness_version STRING NOT NULL,
        estimate DOUBLE, summary STRING, reviewed_at TIMESTAMP NOT NULL,
        FOREIGN KEY (evidence_device, evidence_day, evidence_revision) REFERENCES readings.resource_day(device_ref, measured_on, revision_number));
    ''', name='point-in-time-native-fixture')
    table = next(t for t in spec['tables'] if t['name'] == 'assessment.review')
    next(c for c in table['columns'] if c['name'] == 'reviewed_at')['role'] = 'created_at'
    source = next(t for t in spec['tables'] if t['name'] == 'readings.resource_day')
    next(c for c in source['columns'] if c['name'] == 'load_value').update(minimum=0, maximum=100)
    for name in ('freshness_weight', 'estimate', 'observed'):
        next(c for c in table['columns'] if c['name'] == name).update(minimum=0, maximum=1 if name == 'freshness_weight' else 100)
    cfg = {'kind': 'records', 'table': 'assessment.review', 'parent': 'events.case_file',
           'parent_column': 'case_ref', 'fields': {}, 'needs': ['events.case_file', 'readings.resource_day'],
           'latest_available': {
               'table': 'readings.resource_day', 'match': {'device_ref': 'device_ref'},
               'where': {'metric': ['load_pct'], 'unit': ['percent'], 'aggregation': ['daily_peak']},
               'window_start': 'opened', 'window_end': 'closed', 'available_at': 'published',
               'value': 'load_value', 'revision': 'revision_number', 'max_age_hours': 72,
               'copy': {'evidence_device': 'device_ref', 'evidence_day': 'measured_on',
                        'observed': 'load_value', 'evidence_start': 'opened', 'evidence_end': 'closed',
                        'evidence_available': 'published', 'evidence_revision': 'revision_number'},
               'freshness': {'age_hours': 'evidence_age', 'weight': 'freshness_weight',
                             'version_column': 'freshness_version', 'version': 'linear-age-v1', 'horizon_hours': 120}},
           'numeric_transforms': {'estimate': {'baseline': {'record_path': 'observed'},
               'responses': [{'where': {}, 'factor': [.7, .8]}], 'residual': [-1, 1], 'clip': [0, 100]}},
           'text_templates': {'summary': {'template': 'Evidence {device}/{day}: {value} percent, freshness weight {weight}.',
               'record_paths': {'device': 'evidence_device', 'day': 'evidence_day',
                                'value': 'observed', 'weight': 'freshness_weight'}}}}
    at = datetime(2026, 1, 4, 6)
    context = {'case_key': 'case-a', 'device_ref': 'resource-a', '__start': at, '__end': None}
    data = {'inventory.device': [{'device_key': 'resource-a', 'desired_load': 30.,
                                 '__start': datetime(2026, 1, 1), '__end': None}],
            'events.case_file': [context], 'readings.resource_day': [observation()]}
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 1, 10), customers=1, volumes={})
    return spec, cfg, data, world


def observation(device='resource-a', day=2, value=91., **overrides):
    start = datetime(2026, 1, day)
    return {'device_ref': device, 'measured_on': start.date(), 'metric': 'load_pct', 'unit': 'percent',
            'aggregation': 'daily_peak', 'load_value': value, 'opened': start,
            'closed': start + timedelta(days=1), 'published': start + timedelta(days=1, hours=2),
            'revision_number': 1, '__start': start + timedelta(days=1, hours=2), '__end': None, **overrides}


def build(spec, cfg, data, world):
    assert not validate_records(spec, {}, cfg, 'cfg')
    builder = Behaviors(spec, {}, None)
    rows = build_records(builder, cfg, data, world, KeyedRandom(7))
    return rows, builder.evidence_diagnostics


def test_exact_composite_key_value_timestamps_and_target_independence():
    spec, cfg, data, world = fixture()
    rows, diagnostic = build(spec, cfg, data, world)
    values = rows[0]['__preset']
    assert diagnostic['assessment.review'] == {'selected': 1}
    assert (values['evidence_device'], values['evidence_day'], values['observed']) == ('resource-a', date(2026, 1, 2), 91.)
    assert values['evidence_age'] == 30 and values['freshness_weight'] == .75
    assert values['summary'] == 'Evidence resource-a/2026-01-02: 91.0 percent, freshness weight 0.75.'
    assert 62 <= values['estimate'] <= 74
    data['inventory.device'][0]['desired_load'] = 99.
    assert rows == build(spec, cfg, data, world)[0]


@pytest.mark.parametrize('at,reason', [
    (datetime(2026, 1, 2, 23, 59), 'unavailable'),
    (datetime(2026, 1, 3), 'unavailable'),
    (datetime(2026, 1, 3, 1, 59, 59), 'unavailable'),
    (datetime(2026, 1, 6, 0, 0, 1), 'stale')])
def test_day_close_publication_and_maximum_measurement_age(at, reason):
    spec, cfg, data, world = fixture()
    data['events.case_file'][0]['__start'] = at
    rows, diagnostic = build(spec, cfg, data, world)
    assert rows == [] and diagnostic['assessment.review'] == {reason: 1}


def test_exact_boundaries_utc_late_arrival_and_monotone_freshness():
    _, cfg, data, _ = fixture()
    lookup, source = cfg['latest_available'], data['readings.resource_day']
    scores = []
    for at in (datetime(2026, 1, 3, 2), datetime(2026, 1, 4), datetime(2026, 1, 6)):
        values, reason = select_evidence(lookup, source, at, lambda _: 'resource-a')
        assert reason == 'selected'
        scores.append(values['freshness_weight'])
    assert scores == sorted(scores, reverse=True)
    at = datetime(2026, 1, 4, 1, tzinfo=timezone(timedelta(hours=-5)))
    assert select_evidence(lookup, source, at, lambda _: 'resource-a')[0]['evidence_age'] == 30
    source[0]['published'] = datetime(2026, 1, 4, 5)
    values, _ = select_evidence(lookup, source, datetime(2026, 1, 4, 6), lambda _: 'resource-a')
    assert values['evidence_age'] == 30 and values['freshness_weight'] == .75


def test_future_append_order_and_revision_availability():
    spec, cfg, data, world = fixture()
    original = build(spec, cfg, data, world)[0]
    data['readings.resource_day'] += [observation(day=5, value=20.), observation(device='resource-other', day=3)]
    data['readings.resource_day'].reverse()
    assert original == build(spec, cfg, data, world)[0]
    late_revision = observation(value=87., revision_number=2, published=datetime(2026, 1, 4, 7))
    data['readings.resource_day'].append(late_revision)
    assert original == build(spec, cfg, data, world)[0]
    data['events.case_file'][0]['__start'] = datetime(2026, 1, 4, 7)
    assert build(spec, cfg, data, world)[0][0]['__preset']['observed'] == 87.


@pytest.mark.parametrize('change,reason', [
    ({'load_value': None}, 'invalid_value'), ({'load_value': float('nan')}, 'invalid_value'),
    ({'load_value': float('inf')}, 'invalid_value'), ({'load_value': True}, 'invalid_value'),
    ({'opened': None}, 'invalid_window'), ({'closed': datetime(2026, 1, 1)}, 'invalid_window'),
    ({'published': datetime(2026, 1, 2)}, 'invalid_window'),
    ({'revision_number': None}, 'invalid_revision'), ({'measured_on': None}, 'invalid_evidence')])
def test_invalid_selected_evidence_suppresses_without_fallback(change, reason):
    spec, cfg, data, world = fixture()
    data['readings.resource_day'][0].update(change)
    data['readings.resource_day'].append(observation(day=1))
    rows, diagnostic = build(spec, cfg, data, world)
    assert rows == [] and diagnostic['assessment.review'] == {reason: 1}


def test_wrong_resource_missing_warmup_metric_and_ambiguous_rank_fail_closed():
    spec, cfg, data, world = fixture()
    for change in ({'device_ref': 'different'}, {'metric': 'other'}, {'unit': 'count'}, {'aggregation': 'instant'}):
        changed = deepcopy(data)
        changed['readings.resource_day'][0].update(change)
        rows, diagnostic = build(spec, cfg, changed, world)
        assert not rows and diagnostic['assessment.review'] == {'missing': 1}
    data['readings.resource_day'].append(deepcopy(data['readings.resource_day'][0]))
    rows, diagnostic = build(spec, cfg, data, world)
    assert not rows and diagnostic['assessment.review'] == {'ambiguous': 1}
    del data['readings.resource_day']
    with pytest.raises(ValueError, match='producer.*unavailable'):
        build(spec, cfg, data, world)


@pytest.mark.parametrize('mutation,fragment', [
    (lambda c: c.update(match={}), 'exact match'),
    (lambda c: c['copy'].pop('evidence_day'), 'complete observation key'),
    (lambda c: c['copy'].pop('evidence_end'), 'timestamps'),
    (lambda c: c.update(max_age_hours=-1), 'max_age_hours'),
    (lambda c: c['freshness'].update(horizon_hours=0), 'horizon_hours'),
    (lambda c: c['freshness'].update(weight='case_ref'), 'freshness'),
    (lambda c: c['freshness'].update(version=''), 'scoring version'),
    (lambda c: c.update(window_end='measured_on'), 'timestamp')])
def test_invalid_mapping_is_rejected(mutation, fragment):
    spec, cfg, _, _ = fixture()
    mutation(cfg['latest_available'])
    assert any(fragment in e for e in validate_records(spec, {}, cfg, 'cfg'))


def test_exact_foreign_key_and_conflicting_outputs_are_rejected():
    spec, cfg, _, _ = fixture()
    cfg['preset'] = {'observed': 50.}
    assert any('another record option' in e for e in validate_records(spec, {}, cfg, 'cfg'))
    cfg.pop('preset')
    target = next(t for t in spec['tables'] if t['name'] == cfg['table'])
    target['foreign_keys'][-1]['references_columns'].reverse()
    assert any('exact declared' in e for e in validate_records(spec, {}, cfg, 'cfg'))


@pytest.mark.parametrize('change', [None, [], {'table': []}, {'table': 'readings.resource_day', 'value': []},
    {'table': 'readings.resource_day', 'max_age_hours': None, 'freshness': {}},
    {'table': 'readings.resource_day', 'copy': {'observed': []}},
    {'table': 'readings.resource_day', 'freshness': {'weight': []}}])
def test_malformed_lookup_returns_validation_errors_without_traceback(change):
    spec, cfg, _, _ = fixture()
    cfg['latest_available'] = change
    assert validate_records(spec, {}, cfg, 'cfg')


def test_output_ranges_revision_identity_and_deferred_mutations_are_explicit():
    spec, cfg, _, _ = fixture()
    table = next(t for t in spec['tables'] if t['name'] == 'readings.resource_day')
    table['primary_key'].remove('revision_number')
    assert any('immutable observation primary key' in e for e in validate_records(spec, {}, cfg, 'cfg'))
    table['primary_key'].append('revision_number')
    mutation = {'type': 'scale', 'table': table['name'], 'column': 'load_value', 'by': 'inventory.device.desired_load'}
    assert any('deferred mutations' in e for e in validate_records(spec, {'effects': [mutation]}, cfg, 'cfg'))
    cfg['latest_available']['freshness']['horizon_hours'] = 12
    _, _, data, world = fixture()
    values = build(spec, cfg, data, world)[0][0]['__preset']
    assert values['freshness_weight'] == 0


def test_invalid_public_scalar_type_or_bounds_and_duplicate_immutable_key_are_rejected():
    spec, cfg, data, world = fixture()
    for field, value in [('measured_on', '2026-01-02'), ('load_value', 101.)]:
        altered = deepcopy(data)
        altered['readings.resource_day'][0][field] = value
        rows, counts = build(spec, cfg, altered, world)
        assert not rows and counts['assessment.review'] == {'invalid_evidence': 1}
    data['readings.resource_day'].append(observation(published=datetime(2026, 1, 4, 5)))
    rows, counts = build(spec, cfg, data, world)
    assert not rows and counts['assessment.review'] == {'ambiguous': 1}


@pytest.mark.parametrize('age,weight', [(23.988, .8001), (24., .8), (24.012, .7999)])
def test_published_freshness_weight_preserves_boundary_on_each_side_of_point_eight(age, weight):
    _, cfg, data, _ = fixture()
    at = data['readings.resource_day'][0]['closed'] + timedelta(hours=age)
    values, reason = select_evidence(cfg['latest_available'], data['readings.resource_day'], at, lambda _: 'resource-a')
    assert reason == 'selected' and values['freshness_weight'] == weight


def native_fixture(effect=False):
    spec, cfg, _, world = fixture()
    next(t for t in spec['tables'] if t['name'] == 'inventory.device')['columns'].append(
        {'name': 'created', 'type': 'timestamp', 'nullable': False, 'role': 'start_time'})
    observed = {'kind': 'records', 'table': 'readings.resource_day', 'parent': 'inventory.device',
        'parent_column': 'device_ref', 'fields': {}, 'needs': ['inventory.device'], 'after_hours': [48, 48],
        'preset': {'measured_on': '2026-01-02', 'metric': 'load_pct', 'unit': 'percent',
                   'aggregation': 'daily_peak', 'load_value': 91., 'revision_number': 1,
                   'opened': '2026-01-02T00:00:00Z', 'closed': '2026-01-03T00:00:00Z',
                   'published': '2026-01-03T02:00:00Z'}}
    case = {'kind': 'records', 'table': 'events.case_file', 'parent': 'inventory.device', 'fields': {},
            'parent_column': 'device_ref', 'needs': ['inventory.device'], 'after_hours': [72, 72]}
    binding = {'concepts': {}, 'behaviors': [observed, case]}
    if effect:
        lookup = deepcopy(cfg['latest_available'])
        lookup['match'] = {'device_ref': 'device_key'}
        binding['effects'] = [{'type': 'follow_up', 'from': 'events.case_file', 'to': cfg['table'],
            'via': ['events.case_file.device_ref'], 'share': 1, 'after_hours': [0, 0], 'latest_available': lookup}]
    else:
        binding['behaviors'].append(cfg)
    world.volumes = {'inventory.device': {'rows': 5, 'age_days': [0, 0]},
        'readings.resource_day': {'per': 'inventory.device', 'mean': 0},
        'events.case_file': {'per': 'inventory.device', 'mean': 0},
        'assessment.review': {'per': 'inventory.device' if effect else 'events.case_file', 'mean': 0}}
    return spec, binding, world


def audit_public(data, consumer='assessment.review', clock='reviewed_at'):
    source = {(r['device_ref'], r['measured_on'], r['revision_number']): r for r in data['readings.resource_day']}
    cases = {r['case_key']: r for r in data['events.case_file']}
    assert len(source) == len(data['readings.resource_day'])
    for row in data[consumer]:
        ref = source[(row['evidence_device'], row['evidence_day'], row['evidence_revision'])]
        event = cases[row['case_ref']]
        assert event['device_ref'] == row['evidence_device']
        assert row['observed'] == ref['load_value'] and isfinite(row['observed'])
        assert row['evidence_start'] == ref['opened'] < row['evidence_end'] == ref['closed']
        assert row['evidence_available'] == ref['published'] >= row['evidence_end']
        assert row['evidence_end'] <= row[clock] and row['evidence_available'] <= row[clock]
        age = (row[clock] - ref['closed']).total_seconds() / 3600
        assert row['evidence_age'] == round(age, 4)
        assert row['freshness_weight'] == round(max(0, 1 - age / 120), 4)
        assert row['freshness_version'] == 'linear-age-v1' and row['evidence_revision'] == ref['revision_number']


@pytest.mark.parametrize('effect', [False, True])
def test_native_generation_records_and_routed_followups_expose_exact_evidence(effect):
    spec, binding, world = native_fixture(effect)
    diagnostics = {}
    data = generate(spec, world, binding, diagnostics=diagnostics)
    assert len(data['assessment.review']) == 5
    audit_public({name: public_rows(rows) for name, rows in data.items()})
    label = 'assessment.review:effect[0]' if effect else 'assessment.review'
    assert diagnostics == {'latest_available': {label: {'selected': 5}}}
    assert data == generate(spec, world, binding)


@pytest.mark.parametrize('field,value', [('observed', 12.), ('evidence_day', date(2026, 1, 3)),
    ('evidence_device', 'wrong'), ('evidence_end', datetime(2026, 1, 3, 1)),
    ('evidence_available', datetime(2026, 1, 3, 3)), ('freshness_weight', 1.), ('evidence_revision', 5)])
def test_independent_public_audit_rejects_single_field_corruption(field, value):
    spec, binding, world = native_fixture()
    data = {name: public_rows(rows) for name, rows in generate(spec, world, binding).items()}
    data['assessment.review'][0][field] = value
    with pytest.raises((AssertionError, KeyError)):
        audit_public(data)


def test_derived_provisional_direct_and_transitive_and_cycles_are_rejected():
    spec, binding, world = native_fixture()
    binding['derived'] = {'readings.resource_day': 'SELECT 1'}
    with pytest.raises(ValueError, match='derived/provisional'):
        generate(spec, world, binding)
    binding['derived'] = {'inventory.device': 'SELECT 1'}
    assert any('derived/provisional' in e for e in validate_dependencies(spec, binding))
    binding.pop('derived')
    binding['behaviors'][0]['needs'].append('assessment.review')
    assert any('cyclic evidence' in e for e in validate_dependencies(spec, binding))
    with pytest.raises(ValueError, match='cyclic evidence'):
        generate(spec, world, binding)


def test_followup_lookup_requires_route_and_default_omission_leaves_no_evidence_reads():
    spec, binding, world = native_fixture(True)
    binding['effects'][0].pop('via')
    assert any('explicit via' in e for e in validate_effects(spec, binding))
    binding.pop('effects')
    data = generate(spec, world, binding)
    diagnostics = {}
    assert data == generate(spec, world, binding, diagnostics=diagnostics)
    assert diagnostics == {}


def test_enabled_lookup_with_empty_consumer_population_reports_empty_evidence_section():
    spec, binding, world = native_fixture()
    world.volumes['inventory.device']['rows'] = 0
    diagnostics = {}
    data = generate(spec, world, binding, diagnostics=diagnostics)
    assert data['assessment.review'] == []
    assert diagnostics == {'latest_available': {}}


@pytest.mark.parametrize('change', ['offset', 'consumer_time', 'source_value', 'source_key', 'source_metric', 'copied_value', 'public_context'])
def test_final_readback_rejects_generic_or_later_mutations_without_repair(change):
    spec, binding, world = native_fixture()
    target = next(t for t in spec['tables'] if t['name'] == 'assessment.review')
    if change == 'offset':
        next(c for c in target['columns'] if c['name'] == 'evidence_available')['offset'] = {
            'from': 'evidence_end', 'hours': [3, 3]}
        with pytest.raises(ValueError, match='public evidence changed'):
            generate(spec, world, binding)
        return
    if change == 'consumer_time':
        next(c for c in target['columns'] if c['name'] == 'evidence_start')['role'] = 'created_at'
        with pytest.raises(ValueError, match='public consumer clock'):
            generate(spec, world, binding)
        return
    data = generate(spec, world, binding)
    if change == 'source_value':
        data['readings.resource_day'][0]['load_value'] = 10.
    elif change == 'source_key':
        data['readings.resource_day'][0]['measured_on'] = date(2026, 1, 8)
    elif change == 'source_metric':
        data['readings.resource_day'][0]['metric'] = 'count'
    elif change == 'public_context':
        data['events.case_file'][0]['device_ref'] = data['inventory.device'][1]['device_key']
    else:
        data['assessment.review'][0]['observed'] = 10.
    with pytest.raises(ValueError, match='latest_available'):
        validate_readback(data, {t['name']: t for t in spec['tables']})


@pytest.mark.parametrize('effect', [False, True])
@pytest.mark.parametrize('explicit', [False, True])
@pytest.mark.parametrize('offset', [-1, 0, 1])
def test_public_clock_offset_must_preserve_the_scheduled_time(effect, explicit, offset):
    spec, binding, world = native_fixture(effect)
    target = next(t for t in spec['tables'] if t['name'] == 'assessment.review')
    clock = next(c for c in target['columns'] if c['name'] == 'reviewed_at')
    if explicit:
        clock['role'] = 'event_time'
        consumer = binding['effects'][0] if effect else binding['behaviors'][-1]
        consumer['latest_available']['consumer_time'] = 'reviewed_at'
    clock['offset'] = {'from': 'reviewed_at', 'hours': [offset, offset]}
    if offset:
        with pytest.raises(ValueError, match='public consumer clock changed'):
            generate(spec, world, binding)
    else:
        data = generate(spec, world, binding)
        audit_public({name: public_rows(rows) for name, rows in data.items()})


@pytest.mark.parametrize('effect', [False, True])
def test_observation_relative_offset_cannot_publish_an_earlier_consumer_clock(effect):
    spec, binding, world = native_fixture(effect)
    target = next(t for t in spec['tables'] if t['name'] == 'assessment.review')
    next(c for c in target['columns'] if c['name'] == 'reviewed_at')['offset'] = {
        'from': 'evidence_end', 'hours': [-1, -1]}
    with pytest.raises(ValueError, match='public consumer clock changed'):
        generate(spec, world, binding)


@pytest.mark.parametrize('effect', [False, True])
@pytest.mark.parametrize('explicit', [False, True])
def test_renamed_public_clock_tracks_delayed_record_and_route_without_parent_time_substitution(effect, explicit):
    spec, binding, world = native_fixture(effect)
    target = next(t for t in spec['tables'] if t['name'] == 'assessment.review')
    clock = next(c for c in target['columns'] if c['name'] == 'reviewed_at')
    clock['name'] = 'assessed_on'
    consumer = binding['effects'][0] if effect else binding['behaviors'][-1]
    consumer['after_hours'] = [6, 6]
    if explicit:
        clock['role'] = 'event_time'
        consumer['latest_available']['consumer_time'] = 'assessed_on'
    else:
        clock['role'] = 'start_time'
    data = {name: public_rows(rows) for name, rows in generate(spec, world, binding).items()}
    audit_public(data, clock='assessed_on')
    events = {r['case_key']: r for r in data['events.case_file']}
    assert len(data['assessment.review']) == 5
    for row in data['assessment.review']:
        assert row['assessed_on'] == events[row['case_ref']]['occurred'] + timedelta(hours=6)
    data['assessment.review'][0]['assessed_on'] -= timedelta(days=2)
    with pytest.raises(AssertionError):
        audit_public(data, clock='assessed_on')


@pytest.mark.parametrize('mutation', ['missing', 'event_without_mapping', 'nullable', 'date'])
def test_active_lookup_requires_a_required_public_timestamp(mutation):
    spec, cfg, _, _ = fixture()
    target = next(t for t in spec['tables'] if t['name'] == 'assessment.review')
    clock = next(c for c in target['columns'] if c['name'] == 'reviewed_at')
    if mutation == 'missing':
        target['columns'].remove(clock)
    elif mutation == 'event_without_mapping':
        clock['role'] = 'event_time'
    elif mutation == 'nullable':
        clock['nullable'] = True
    else:
        clock['type'] = 'date'
    assert any('public consumer' in e for e in validate_records(spec, {}, cfg, 'cfg'))


@pytest.mark.parametrize('clock', ['review_key', 'case_ref', 'evidence_end', 'freshness_weight', 'missing', None, []])
def test_explicit_clock_cannot_overlap_keys_evidence_freshness_or_invalid_columns(clock):
    spec, cfg, _, _ = fixture()
    cfg['latest_available']['consumer_time'] = clock
    assert any('consumer' in e for e in validate_records(spec, {}, cfg, 'cfg'))


@pytest.mark.parametrize('producer', ['preset', 'source_paths', 'text_templates'])
def test_clock_cannot_have_a_competing_mapped_producer(producer):
    spec, cfg, _, _ = fixture()
    cfg[producer] = {'reviewed_at': '2026-01-04T06:00:00Z'}
    assert any('another record option' in e for e in validate_records(spec, {}, cfg, 'cfg'))


@pytest.mark.parametrize('drift', ['lifecycle', 'explicit'])
def test_explicit_event_clock_cannot_bypass_the_lifecycle_clock(drift):
    spec, binding, world = native_fixture()
    target = next(t for t in spec['tables'] if t['name'] == 'assessment.review')
    target['columns'].append({'name': 'decision_at', 'type': 'timestamp', 'nullable': False, 'role': 'event_time'})
    binding['behaviors'][-1]['latest_available']['consumer_time'] = 'decision_at'
    data = generate(spec, world, binding)
    assert all(r['reviewed_at'] == r['decision_at'] == r['__start'] for r in data['assessment.review'])
    clock = 'reviewed_at' if drift == 'lifecycle' else 'decision_at'
    next(c for c in target['columns'] if c['name'] == clock)['offset'] = {'from': clock, 'hours': [-1, -1]}
    with pytest.raises(ValueError, match='public consumer clock changed'):
        generate(spec, world, binding)


def test_created_clock_priority_matches_the_generator_even_when_start_column_appears_first():
    spec, binding, world = native_fixture()
    target = next(t for t in spec['tables'] if t['name'] == 'assessment.review')
    target['columns'].insert(1, {'name': 'started_at', 'type': 'timestamp', 'nullable': False, 'role': 'start_time',
                               'offset': {'from': 'reviewed_at', 'hours': [-1, -1]}})
    data = generate(spec, world, binding)
    assert all(r['reviewed_at'] == r['__start'] and r['started_at'] < r['reviewed_at'] for r in data['assessment.review'])
    public = {name: public_rows(rows) for name, rows in data.items()}
    audit_public(public)
