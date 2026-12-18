"""Mapped customer trips share membership, timing and observed care exposure."""
from collections import defaultdict
from copy import deepcopy
from datetime import date, datetime, timedelta
import hashlib
import json

import pytest

from telco_synthetic_data_framework.generate import KeyedRandom, World, generate, public_rows
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.packs import Packs
from telco_synthetic_data_framework.roaming_trips import RoamingTrips
from telco_synthetic_data_framework.spec import complete_spec


def fixture(share=.5):
    spec = complete_spec(spec_from_ddl('''
      CREATE TABLE buyers.person (key STRING PRIMARY KEY, joined TIMESTAMP NOT NULL,
        closed TIMESTAMP, segment STRING NOT NULL);
      CREATE TABLE holdings.product (key STRING PRIMARY KEY,
        owner STRING NOT NULL REFERENCES buyers.person(key), began TIMESTAMP NOT NULL, ended TIMESTAMP);
      CREATE TABLE network.service (key STRING PRIMARY KEY,
        holding STRING NOT NULL REFERENCES holdings.product(key), began TIMESTAMP NOT NULL, ended TIMESTAMP);
      CREATE TABLE activity.abroad (key STRING PRIMARY KEY,
        line STRING NOT NULL REFERENCES network.service(key), occurred TIMESTAMP NOT NULL);
    ''', name='mapped-customer-trips'))
    for table in spec['tables']:
        for col in table['columns']:
            if col['name'] in {'joined', 'began', 'occurred'}: col['role'] = 'start_time'
            if col['name'] in {'closed', 'ended'}: col['role'] = 'end_time'
            if col['name'] == 'segment': col.update(role='category', allowed_values=['home', 'office'])
    cfg = {'table': 'activity.abroad', 'parent': 'network.service', 'customer_path': 'holding.owner',
           'time': 'occurred', 'traveller_share': share, 'duration_days': [3, 12],
           'segment_column': 'segment', 'segment_factors': {'home': 1., 'office': 1.}}
    binding = {'concepts': {'customer': {'table': 'buyers.person',
        'columns': {'id': 'key', 'start': 'joined', 'end': 'closed', 'segment': 'segment'}}},
        'parameters': {'roaming_trips': cfg}}
    world = World(seed=23, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=60,
        churn_share=.2, volumes={'buyers.person': {'rows': 60},
          'holdings.product': {'per': 'buyers.person', 'via': ['owner'], 'mean': 2},
          'network.service': {'per': 'holdings.product', 'via': ['holding'], 'mean': 2},
          'activity.abroad': {'per': 'network.service', 'via': ['line'], 'mean': 8, 'in_window': True}})
    return spec, world, binding


def row(key, start=datetime(2025, 1, 1), end=None, **values):
    return {'key': key, '__start': start, '__end': end, **values}


def test_multiple_services_share_customer_membership_and_bounded_trip():
    spec, world, binding = fixture()
    data = generate(spec, world, binding)
    planner = RoamingTrips(spec, binding, world, KeyedRandom(world.seed))
    services = {s['key']: s for s in data['network.service']}
    observed = defaultdict(list)
    for event in data['activity.abroad']:
        chain = planner.chain(data, services[event['line']])
        customer = chain[-1]
        trip = planner.trip(customer)
        assert trip is not None
        assert trip[0] <= event['occurred'] < trip[1]
        assert world.start_ts <= event['occurred'] < world.end_ts
        assert all(r['__start'] <= event['occurred'] and
                   (r['__end'] is None or event['occurred'] < r['__end']) for r in chain)
        observed[customer['key']].append(event)
    assert len(observed) > 5
    assert any(len({e['line'] for e in events}) > 1 for events in observed.values())
    nontravelers = {c['key'] for c in data['buyers.person'] if planner.trip(c) is None}
    assert nontravelers and nontravelers.isdisjoint(observed)
    assert data == generate(spec, world, binding)
    packs = Packs(binding, spec)
    packs.roaming_trips = planner
    expected = {key: {event['occurred'].date() for event in events} for key, events in observed.items()}
    assert dict(packs._usage_signals(data)[1]) == expected
    partial = {**data, 'activity.abroad': data['activity.abroad'][:1]}
    assert sum(len(days) for days in packs._usage_signals(partial)[1].values()) == 1
    assert not packs._usage_signals({**data, 'activity.abroad': []})[1]


def test_customer_key_plan_survives_parent_and_customer_row_reordering():
    spec, world, binding = fixture()
    data = generate(spec, world, binding)
    first = RoamingTrips(spec, binding, world, KeyedRandom(world.seed))
    before = {s['key']: first.interval(data, s) for s in data['network.service']}
    for rows in data.values(): rows.reverse()
    second = RoamingTrips(spec, binding, world, KeyedRandom(world.seed))
    assert before == {s['key']: second.interval(data, s) for s in data['network.service']}


def test_late_customer_and_finite_path_ancestors_clip_exclusive_event_window():
    spec, world, binding = fixture(1.)
    customer = row('C', datetime(2026, 3, 8), datetime(2026, 3, 27), segment='home')
    data = {'buyers.person': [customer]}
    planner = RoamingTrips(spec, binding, world, KeyedRandom(world.seed))
    trip = planner.trip(customer)
    assert datetime(2026, 3, 8) <= trip[0] < trip[1] <= datetime(2026, 3, 27)
    product = row('P', trip[0] + timedelta(hours=1), trip[1] - timedelta(hours=1), owner='C')
    service = row('S', trip[0] + timedelta(hours=2), trip[1] - timedelta(hours=2), holding='P')
    data['holdings.product'] = [product]
    low, high = planner.interval(data, service)
    assert low == service['__start']
    assert high == service['__end'] - timedelta(microseconds=1)
    assert planner.trip(row('short', datetime(2026, 3, 30), segment='home')) is None
    assert planner.interval(data, {**service, '__start': trip[1]}) is None
    assert planner.interval(data, {**service, 'holding': 'missing'}) is None


def test_zero_share_generates_no_roaming_or_care_exposure():
    spec, world, binding = fixture(0.)
    data = generate(spec, world, binding)
    assert data['network.service'] and data['activity.abroad'] == []
    planner = RoamingTrips(spec, binding, world, KeyedRandom(world.seed))
    assert not planner.exposure(data)


@pytest.mark.parametrize('change', [
    {'traveller_share': -1}, {'traveller_share': 1.1}, {'traveller_share': float('nan')},
    {'traveller_share': True}, {'duration_days': [0, 3]}, {'duration_days': [4, 3]},
    {'duration_days': [1, 2.5]}, {'duration_days': [True, 2]}, {'time': 'key'}, {'time': []},
    {'parent': 'missing'}, {'customer_path': 'holding.key'}, {'customer_path': 'holding'},
    {'customer_path': ''}, {'segment_column': []}, {'segment_column': 'missing'},
    {'segment_factors': {'home': float('inf')}}, {'segment_factors': {'home': -1}},
    {'segment_factors': {'home': 3}}, {'segment_column': None, 'segment_factors': {'home': 1}},
    {'unexpected': 1},
])
def test_invalid_options_fail_before_generation(change):
    spec, world, binding = fixture()
    binding['parameters']['roaming_trips'].update(change)
    with pytest.raises(ValueError, match='roaming_trips'):
        generate(spec, world, binding)


@pytest.mark.parametrize('change', [{'rows': 5}, {'exact': True}, {'total': 10}, {'via': ['key']}, {'per': 'buyers.person'}])
def test_incompatible_volume_shapes_fail(change):
    spec, world, binding = fixture()
    world.volumes['activity.abroad'].update(change)
    with pytest.raises(ValueError, match='roaming_trips'):
        generate(spec, world, binding)


def test_conflicting_builders_and_dependency_cycles_fail():
    spec, world, binding = fixture()
    binding['concepts']['usage_event'] = {'table': 'activity.abroad', 'columns': {'time': 'occurred'}}
    with pytest.raises(ValueError, match='bound pack'):
        RoamingTrips(spec, binding, world, KeyedRandom(1))
    del binding['concepts']['usage_event']
    planner = RoamingTrips(spec, binding, world, KeyedRandom(1))
    with pytest.raises(ValueError, match='cycle'):
        planner.check_order(['activity.abroad', 'network.service', 'holdings.product', 'buyers.person'])


def test_absent_and_null_option_keep_legacy_output():
    spec, world, binding = fixture()
    del binding['parameters']['roaming_trips']
    absent = generate(spec, world, binding)
    binding['parameters']['roaming_trips'] = None
    assert absent == generate(spec, world, binding)
    public = {name: public_rows(rows) for name, rows in absent.items()}
    digest = hashlib.sha256(json.dumps(public, default=str, sort_keys=True).encode()).hexdigest()
    assert digest == 'b0815813ef939c21f2be4958c2aae579e32a81564f5dbfd44ccf7380fb927734'


def test_explicit_anchor_disambiguates_two_references_to_same_parent_table():
    spec, world, binding = fixture(1.)
    table = next(t for t in spec['tables'] if t['name'] == 'activity.abroad')
    table['columns'].append({'name': 'other_line', 'type': 'string', 'role': 'foreign_key', 'nullable': True})
    table['foreign_keys'].insert(0, {'columns': ['other_line'], 'references_table': 'network.service',
                                   'references_columns': ['key']})
    data = generate(spec, world, binding)
    planner = RoamingTrips(spec, binding, world, KeyedRandom(world.seed))
    services = {s['key']: s for s in data['network.service']}
    assert data['activity.abroad']
    for event in data['activity.abroad']:
        interval = planner.interval(data, services[event['line']])
        assert interval[0] <= event['occurred'] <= interval[1]
    del world.volumes['activity.abroad']['via']
    with pytest.raises(ValueError, match='unambiguous'):
        generate(spec, world, binding)


def test_configured_care_dependency_is_explicit_and_self_cycle_fails():
    spec, world, binding = fixture()
    binding['concepts']['ticket'] = {'table': 'holdings.product', 'columns': {}}
    planner = RoamingTrips(spec, binding, world, KeyedRandom(world.seed))
    assert ('holdings.product', 'activity.abroad') in planner.edges
    from telco_synthetic_data_framework.spec import dependency_order
    with pytest.raises(ValueError, match='cycle'):
        planner.check_order(dependency_order(spec, planner.edges))


@pytest.mark.parametrize('config', [False, [], 'bad'])
def test_nonobject_config_fails(config):
    spec, world, binding = fixture()
    binding['parameters']['roaming_trips'] = config
    with pytest.raises(ValueError, match='object'):
        generate(spec, world, binding)


def test_behavior_and_effect_target_conflicts_fail():
    spec, world, binding = fixture()
    binding['behaviors'] = [{'table': 'activity.abroad'}]
    with pytest.raises(ValueError, match='behavior builder'):
        RoamingTrips(spec, binding, world, KeyedRandom(world.seed))
    del binding['behaviors']
    binding['effects'] = [{'to': 'activity.abroad'}]
    with pytest.raises(ValueError, match='effect-generated'):
        RoamingTrips(spec, binding, world, KeyedRandom(world.seed))


def duration_fixture(minimum=0, unit='seconds', value_type='int'):
    spec, world, binding = fixture(1.)
    cfg = binding['parameters']['roaming_trips']
    cfg.update(duration_days=[3, 3], duration_columns={'elapsed': unit})
    table = next(t for t in spec['tables'] if t['name'] == 'activity.abroad')
    table['columns'] += [
        {'name': 'finished', 'type': 'timestamp', 'role': 'end_time', 'nullable': True},
        {'name': 'elapsed', 'type': value_type, 'role': 'duration',
         'minimum': minimum, 'maximum': max(minimum, 86400), 'nullable': False}]
    return spec, world, binding


@pytest.mark.parametrize('unit,seconds', [('seconds', 1), ('minutes', 60), ('hours', 3600), ('days', 86400)])
def test_complete_returned_events_fit_trip_ends_and_mapped_duration_units(unit, seconds):
    spec, world, binding = duration_fixture(unit=unit)
    data = generate(spec, world, binding)
    planner = RoamingTrips(spec, binding, world, KeyedRandom(world.seed))
    services = {s['key']: s for s in data['network.service']}
    assert data['activity.abroad']
    for event in data['activity.abroad']:
        low, limit = planner.window(data, services[event['line']])
        assert low <= event['occurred'] < limit
        if event['finished'] is not None:
            assert event['occurred'] <= event['finished'] <= limit
        assert event['occurred'] + timedelta(seconds=event['elapsed'] * seconds) <= limit
    planner.validate_readback(data)
    assert data == generate(spec, world, binding)


@pytest.mark.parametrize('unit,seconds', [('seconds', 1), ('minutes', 60), ('hours', 3600), ('days', 86400)])
def test_integer_duration_clips_to_zero_when_less_than_one_unit_remains(unit, seconds):
    spec, world, binding = duration_fixture(unit=unit)
    planner = RoamingTrips(spec, binding, world, KeyedRandom(world.seed))
    start = datetime(2026, 1, 1)
    event = {'occurred': start, 'elapsed': 25}
    limit = start + timedelta(seconds=seconds / 2)
    planner.finalize_event(event, limit)
    assert event['elapsed'] == 0 and type(event['elapsed']) is int
    assert start + timedelta(seconds=event['elapsed'] * seconds) <= limit


def test_minimum_duration_reserves_room_instead_of_violating_column_minimum():
    spec, world, binding = duration_fixture(minimum=86400)
    data = generate(spec, world, binding)
    planner = RoamingTrips(spec, binding, world, KeyedRandom(world.seed))
    services = {s['key']: s for s in data['network.service']}
    assert data['activity.abroad']
    for event in data['activity.abroad']:
        end = planner.window(data, services[event['line']])[1]
        assert event['elapsed'] == 86400
        assert event['occurred'] + timedelta(days=1) <= end
    binding['parameters']['roaming_trips']['duration_days'] = [1, 1]
    assert generate(spec, world, binding)['activity.abroad'] == []


@pytest.mark.parametrize('value_type', ['double', 'decimal'])
def test_fractional_duration_clipping_retains_numeric_type(value_type):
    from decimal import Decimal
    spec, world, binding = duration_fixture(value_type=value_type)
    planner = RoamingTrips(spec, binding, world, KeyedRandom(world.seed))
    stamp = datetime(2026, 1, 1)
    value = Decimal('123.456') if value_type == 'decimal' else 123.456
    event = {'occurred': stamp, 'elapsed': value}
    planner.finalize_event(event, stamp + timedelta(seconds=.123456))
    assert type(event['elapsed']) is type(value)
    assert float(event['elapsed']) <= .123456


@pytest.mark.parametrize('field', ['finished', 'elapsed', 'occurred', 'line', '__start', '__end'])
def test_post_reconciliation_cannot_escape_trip_dates_durations_or_ownership(monkeypatch, field):
    spec, world, binding = duration_fixture()
    original = Packs.post
    def changed_post(self, data, rng):
        original(self, data, rng)
        event = data['activity.abroad'][0]
        if field == 'finished': event[field] = datetime(2030, 1, 1)
        if field == 'elapsed': event[field] = 86400 * 365
        if field == 'occurred': event[field] = datetime(2030, 1, 1)
        if field == 'line': event[field] = 'missing'
        if field in {'__start', '__end'}: event[field] = datetime(2030, 1, 1)
    monkeypatch.setattr(Packs, 'post', changed_post)
    with pytest.raises(ValueError, match='roaming_trips: final event'):
        generate(spec, world, binding)


@pytest.mark.parametrize('mapping', [None, [], {}, {'elapsed': 'fortnights'}, {'missing': 'seconds'}, {'elapsed': True}])
def test_every_duration_column_requires_valid_explicit_units(mapping):
    spec, world, binding = duration_fixture()
    binding['parameters']['roaming_trips']['duration_columns'] = mapping
    with pytest.raises(ValueError, match='duration_columns'):
        generate(spec, world, binding)


def test_date_only_event_ends_fail_early_with_precision_error():
    spec, world, binding = duration_fixture()
    table = next(t for t in spec['tables'] if t['name'] == 'activity.abroad')
    next(c for c in table['columns'] if c['name'] == 'finished')['type'] = 'date'
    with pytest.raises(ValueError, match='timestamp precision'):
        generate(spec, world, binding)
