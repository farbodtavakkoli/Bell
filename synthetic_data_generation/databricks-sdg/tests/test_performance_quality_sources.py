"""Background speed variability and incident-backed quality use separate scenario inputs."""
from copy import deepcopy
from datetime import date, datetime, timedelta
import hashlib
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.behaviors import Behaviors, validate
from telco_synthetic_data_framework.generate import KeyedRandom, World
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec

ROOT = Path(__file__).resolve().parents[1]


def fixture(*, days=3, impaired_share=.5):
    spec = complete_spec(spec_from_ddl('''
        CREATE TABLE inventory.product (id STRING PRIMARY KEY);
        CREATE TABLE inventory.service (id STRING PRIMARY KEY,
          product_id STRING NOT NULL REFERENCES inventory.product(id));
        CREATE TABLE inventory.plan_history (id STRING PRIMARY KEY,
          product_id STRING NOT NULL REFERENCES inventory.product(id), offering STRING NOT NULL);
        CREATE TABLE inventory.tariff (id STRING PRIMARY KEY, offering STRING NOT NULL,
          kind STRING NOT NULL, sold_speed DOUBLE NOT NULL);
        CREATE TABLE operations.impact (id STRING PRIMARY KEY,
          service_id STRING NOT NULL REFERENCES inventory.service(id));
        CREATE TABLE telemetry.daily (id STRING PRIMARY KEY,
          service_id STRING NOT NULL REFERENCES inventory.service(id), day DATE NOT NULL,
          speed DOUBLE NOT NULL, sold DOUBLE NOT NULL, latency DOUBLE NOT NULL,
          availability DOUBLE NOT NULL, drop_rate DOUBLE NOT NULL);
    ''', name='quality-source'))
    cfg = dict(kind='performance', table='telemetry.daily', parent='inventory.service',
        fields=dict(day='day', speed='speed', sold_speed='sold', latency='latency',
                    availability='availability', drop_rate='drop_rate'),
        needs=['inventory.product', 'inventory.plan_history', 'inventory.tariff', 'operations.impact'],
        product_path=['product_id'], product_table='inventory.product', history='inventory.plan_history',
        history_entity='product_id', history_value='offering', tariffs='inventory.tariff',
        tariff_offering='offering', tariff_kind='kind', tariff_speed='sold_speed',
        impacts='operations.impact', impact_service='service_id', impaired_share=impaired_share)
    start = datetime(2025, 1, 1)
    row = lambda **values: dict(__start=start, __end=None, **values)
    data = {'inventory.product': [row(id='P')],
        'inventory.service': [row(id='S', product_id='P'), row(id='OTHER', product_id='P')],
        'inventory.plan_history': [row(id='H', product_id='P', offering='O')],
        'inventory.tariff': [row(id='T', offering='O', kind='broadband', sold_speed=100.)],
        'operations.impact': [], 'telemetry.daily': []}
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 1, days), customers=1, volumes={})
    return spec, cfg, data, world


def build(spec, cfg, data, world):
    binding = {'behaviors': [cfg]}
    assert not validate(spec, binding)
    before = deepcopy(data)
    rows = Behaviors(spec, binding, None).build(cfg['table'], data, world, KeyedRandom(world.seed))
    assert data == before
    return [row['__preset'] for row in rows]


def digest(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest()


def test_legacy_measurements_are_exact_with_omitted_or_explicit_defaults():
    spec, cfg, data, world = fixture(days=31)
    data['operations.impact'] = [
        dict(id='I', service_id='S', __start=datetime(2026, 1, 2, 8), __end=datetime(2026, 1, 2, 12)),
        dict(id='EMPTY', service_id='S', __start=datetime(2026, 1, 3, 12), __end=datetime(2026, 1, 3, 12)),
        dict(id='REVERSED', service_id='S', __start=datetime(2026, 1, 4, 12), __end=datetime(2026, 1, 4, 11))]
    rows = build(spec, cfg, data, world)
    assert digest(rows) == '2338d7539c1d33324c5f1f6b16e73c55fe7b3f79fe7a39fae55216def1c1a5d2'
    cfg.update(quality_impairment_source='throughput', healthy_latency_ms=12.)
    assert build(spec, cfg, data, world) == rows


def test_background_speed_impairment_does_not_create_incident_quality():
    spec, cfg, data, world = fixture(impaired_share=1)
    legacy = build(spec, cfg, data, world)
    cfg.update(quality_impairment_source='impacts', healthy_latency_ms=8.)
    rows = build(spec, cfg, data, world)
    assert rows == build(spec, cfg, data, world)
    assert all(25 <= r['speed'] <= 60 for r in rows)
    assert [r['speed'] for r in rows] == [r['speed'] for r in legacy]
    assert all((r['latency'], r['availability'], r['drop_rate']) == (8., 99.99, .001) for r in rows)
    assert all((r['latency'], r['availability'], r['drop_rate']) == (60., 98., .02) for r in legacy)


@pytest.mark.parametrize('service,start,end,expected_days', [
    ('S', datetime(2026, 1, 2, 8), datetime(2026, 1, 2, 12), {2}),
    ('S', datetime(2026, 1, 1, 23), datetime(2026, 1, 2), {1}),
    ('S', datetime(2026, 1, 3), datetime(2026, 1, 4), {3}),
    ('S', datetime(2026, 1, 2), None, {2, 3}),
    ('S', datetime(2025, 12, 31), datetime(2026, 1, 1), set()),
    ('S', datetime(2026, 1, 4), None, set()),
    ('OTHER', datetime(2026, 1, 2, 8), datetime(2026, 1, 2, 12), set()),
])
def test_only_same_service_impacts_overlapping_the_day_degrade_quality(service, start, end, expected_days):
    spec, cfg, data, world = fixture(impaired_share=0)
    cfg.update(quality_impairment_source='impacts', healthy_latency_ms=8.)
    data['operations.impact'] = [dict(id='I', service_id=service, __start=start, __end=end)]
    rows = [r for r in build(spec, cfg, data, world) if r['service_id'] == 'S']
    assert {r['day'].day for r in rows if r['latency'] == 60.} == expected_days
    assert {r['day'].day for r in rows if r['availability'] == 98.} == expected_days
    assert {r['day'].day for r in rows if r['drop_rate'] == .02} == expected_days
    assert {r['day'].day for r in rows if r['speed'] <= 60} == expected_days


@pytest.mark.parametrize('start,end', [
    (datetime(2026, 1, 2, 12), datetime(2026, 1, 2, 12)),
    (datetime(2026, 1, 2), datetime(2026, 1, 2)),
    (datetime(2026, 1, 2, 12), datetime(2026, 1, 2, 11)),
])
def test_empty_or_reversed_impacts_supply_no_quality_loss_and_preserve_legacy_speed(start, end):
    spec, cfg, data, world = fixture(impaired_share=0)
    data['operations.impact'] = [dict(id='I', service_id='S', __start=start, __end=end)]
    legacy = build(spec, cfg, data, world)
    cfg.update(quality_impairment_source='impacts', healthy_latency_ms=8.)
    rows = build(spec, cfg, data, world)
    assert all((r['latency'], r['availability'], r['drop_rate']) == (8., 99.99, .001) for r in rows)
    assert [r['speed'] for r in rows] == [r['speed'] for r in legacy]


@pytest.mark.parametrize('change,match', [
    ({'quality_impairment_source': 'unknown'}, 'quality_impairment_source'),
    ({'quality_impairment_source': True}, 'quality_impairment_source'),
    ({'quality_impairment_source': 'impacts', 'impacts': None}, 'requires impacts'),
    ({'quality_impairment_source': 'impacts', 'impact_service': None}, 'requires impacts'),
    ({'quality_impairment_source': 'impacts', 'impacts': 'missing'}, 'unknown mapped column'),
    ({'quality_impairment_source': 'impacts', 'impact_service': 'missing'}, 'unknown mapped column'),
    ({'quality_impairment_source': 'impacts', 'needs': ['inventory.product', 'inventory.plan_history', 'inventory.tariff']}, 'declared in needs'),
    ({'healthy_latency_ms': -1}, 'healthy_latency_ms'),
    ({'healthy_latency_ms': float('nan')}, 'healthy_latency_ms'),
    ({'healthy_latency_ms': float('inf')}, 'healthy_latency_ms'),
    ({'healthy_latency_ms': True}, 'healthy_latency_ms'),
    ({'healthy_latency_ms': '8'}, 'healthy_latency_ms'),
])
def test_invalid_quality_settings_fail_before_generation(change, match):
    spec, cfg, _, _ = fixture()
    cfg.update(change)
    assert any(match in error for error in validate(spec, {'behaviors': [cfg]}))


def test_incident_quality_rejects_an_impact_key_for_another_entity():
    spec, cfg, _, _ = fixture()
    cfg['quality_impairment_source'] = 'impacts'
    table = next(t for t in spec['tables'] if t['name'] == 'operations.impact')
    table['foreign_keys'][0]['references_table'] = 'inventory.product'
    assert any('must reference the performance parent' in error
        for error in validate(spec, {'behaviors': [cfg]}))


@pytest.mark.parametrize('key_shape', ['alternate_unique', 'composite_primary'])
def test_incident_quality_requires_the_exact_single_parent_primary_key(key_shape):
    spec, cfg, _, _ = fixture()
    cfg['quality_impairment_source'] = 'impacts'
    parent = next(t for t in spec['tables'] if t['name'] == 'inventory.service')
    impact = next(t for t in spec['tables'] if t['name'] == 'operations.impact')
    if key_shape == 'alternate_unique':
        parent['columns'].append(dict(name='external_id', type='string', nullable=False, role='identifier'))
        parent['unique_keys'] = [['external_id']]
        impact['foreign_keys'][0]['references_columns'] = ['external_id']
    else:
        parent['primary_key'] = ['id', 'product_id']
    assert any('quality impact_service must reference the performance parent single-column primary key' in error
        for error in validate(spec, {'behaviors': [cfg]}))


def test_incident_quality_keeps_observed_sla_values_sources_and_credit_calculation():
    from test_sla_lineage import fixture as sla_fixture, run_sla
    spec, cfg, data, world = fixture(impaired_share=1)
    cfg.update(quality_impairment_source='impacts', healthy_latency_ms=8.)
    impact = dict(id='I', service_id='S', __start=datetime(2026, 1, 2, 8), __end=datetime(2026, 1, 2, 12))
    data['operations.impact'] = [impact]
    performance = [r for r in build(spec, cfg, data, world) if r['service_id'] == 'S']
    observations = sla_fixture()
    observations['commercial.service_level_agreement'][0].update(metric='latency_ms', target_value=10.)
    observations['service.service_quality_measurement'] = []
    for row in performance:
        day = row['day']
        observations['service.service_quality_measurement'].append(dict(
            service_quality_measurement_id='Q'+str(day.day), customer_facing_service_id='S', metric_name='latency',
            measurement_scope='service', unit_of_measure='millisecond', metric_value=row['latency'],
            measure_date=day, window_start=datetime.combine(day, datetime.min.time()),
            window_end=datetime.combine(day+timedelta(days=1), datetime.min.time()),
            processed_at=datetime.combine(day+timedelta(days=1), datetime.min.time())+timedelta(minutes=10)))
    before = deepcopy(observations)
    breaches = run_sla(observations)
    assert observations == before
    assert len(breaches) == 1
    breach = breaches[0]
    assert breach['service_quality_measurement_id'] == 'Q2'
    assert breach['measured_value'] == 60. and breach['credit_basis_amount'] == 100.
    assert breach['credit_amount'] == 10. and breach['credit_status'] == 'accrued'
    assert impact['__start'].date() == date.fromisoformat(breach['period_start'])


def test_sid_recipe_opts_in_without_changing_promises_or_sla_derivation():
    spec = json.loads((ROOT/'examples/sid_telco_template/schema_spec.json').read_text())
    cfg = next(c for c in spec['generation']['binding']['behaviors'] if c['kind'] == 'performance')
    assert (cfg['impaired_share'], cfg['quality_impairment_source'], cfg['healthy_latency_ms']) == (.08, 'impacts', 8.)
    sla = next(t for t in spec['tables'] if t['name'] == 'commercial.service_level_agreement')
    target = next(c for c in sla['columns'] if c['name'] == 'target_value')
    assert target['ranges']['values']['latency_ms'] == [10, 50]
