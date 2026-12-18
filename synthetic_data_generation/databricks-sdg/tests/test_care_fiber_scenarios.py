"""Source assumptions affect event causes and catalogue prices, never KPI targets."""
from collections import Counter
from copy import deepcopy
from datetime import date
import json
from pathlib import Path
import runpy

import pytest

from telco_synthetic_data_framework.generate import World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import table_index, validate_spec
from telco_synthetic_data_framework.effects import validate_effects
from test_fixed_catalog import FULL, catalog_fixture

ROOT = Path(__file__).parents[1]
HELPER = runpy.run_path(str(ROOT / 'examples/sid_telco_template/source/care_fiber_scenarios.py'))


def test_care_activation_changes_only_two_forced_channels():
    before = deepcopy(FULL['generation']['binding'])
    enabled = HELPER['activate_care'](before)
    changed = 0
    for old, new in zip(before['effects'], enabled['effects']):
        if old == new:
            continue
        assert old['preset']['channel'] == 'call_center'
        new['preset']['channel'] = 'call_center'
        assert old == new
        changed += 1
    assert changed == 2 and enabled == before
    assert FULL['generation']['binding'] == before
    assert validate_effects(FULL, HELPER['activate_care'](before)) == []


def test_native_problem_contacts_keep_unresolved_evidence_and_row_timing_with_declared_channels():
    spec = spec_from_ddl("""
      CREATE TABLE commercial.customer(customer_id STRING NOT NULL PRIMARY KEY);
      CREATE TABLE service.service_problem(service_problem_id STRING NOT NULL PRIMARY KEY,
        customer_id STRING NOT NULL REFERENCES commercial.customer(customer_id), started_at TIMESTAMP NOT NULL);
      CREATE TABLE operations.customer_interaction(customer_interaction_id STRING NOT NULL PRIMARY KEY,
        customer_id STRING NOT NULL REFERENCES commercial.customer(customer_id),
        service_problem_id STRING REFERENCES service.service_problem(service_problem_id),
        channel STRING NOT NULL, direction STRING NOT NULL, interaction_reason STRING NOT NULL,
        interaction_outcome STRING NOT NULL, started_at TIMESTAMP NOT NULL, ended_at TIMESTAMP);
    """, name='problem_contact_channels')
    source_table = table_index(FULL)['operations.customer_interaction']
    table = table_index(spec)['operations.customer_interaction']
    for column in table['columns']:
        if column['name'] in {'channel', 'direction', 'interaction_reason', 'interaction_outcome'}:
            column.update(deepcopy(next(c for c in source_table['columns'] if c['name'] == column['name'])))
    ordinary = next(effect for effect in FULL['generation']['binding']['effects']
        if effect.get('from') == 'service.service_problem' and effect.get('to') == table['name'])
    effect = deepcopy(ordinary)
    effect.update(share=1, after_hours=[0, 0], via=['service.service_problem.customer_id'])
    effect.pop('where')
    binding = {'concepts': {}, 'effects': [effect]}
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=10,
        volumes={'commercial.customer': {'rows': 10}, 'service.service_problem': {
            'per': 'commercial.customer', 'via': ['customer_id'], 'mean': 20, 'in_window': True},
            table['name']: {'per': 'commercial.customer', 'via': ['customer_id'], 'mean': 0}})
    before = generate(spec, world, binding)[table['name']]
    del effect['preset']['channel']
    after = generate(spec, world, binding)[table['name']]
    assert len(before) == len(after) and len(after) > 100
    assert {row['channel'] for row in before} == {'call_center'}
    assert 'call_center' in {row['channel'] for row in after}
    assert len({row['channel'] for row in after}) > 1
    assert all(row['interaction_outcome'] == 'ticket_created' for row in after)
    for old, new in zip(before, after):
        old.pop('channel')
        new.pop('channel')
        assert old == new


def test_fiber_activation_changes_only_declared_price_and_period_assumptions():
    before = deepcopy(FULL)
    enabled = HELPER['activate_fiber'](before)
    price = table_index(enabled)['commercial.product_offering_price']
    columns = {column['name']: column for column in price['columns']}
    assert columns['amount'].pop('ranges') == {
        'by': ['price_type', HELPER['FIBER_FAMILY_PATH']],
        'values': {'recurring|fiber_broadband': [50, 200]}}
    assert columns['recurring_period'].pop('weights_by') == {
        'by': HELPER['FIBER_FAMILY_PATH'], 'values': {'fiber_broadband': {'month': 1, 'year': 0}}}
    assert enabled == before == FULL
    assert validate_spec(HELPER['activate_fiber'](FULL)) == []


def catalog(seed, enabled):
    spec, world, binding = catalog_fixture(seed)
    tariff = next(table for table in FULL['tables'] if table['name'] == 'charging.usage_tariff')
    spec['tables'].append(deepcopy(tariff))
    binding['behaviors'].append(deepcopy(next(cfg for cfg in FULL['generation']['binding']['behaviors']
        if cfg['kind'] == 'tariffs')))
    if enabled:
        spec = HELPER['activate_fiber'](spec)
    return generate(spec, world, binding)


@pytest.mark.parametrize('seed', [1, 5, 11, 29])
def test_native_fiber_catalog_preserves_nonfiber_prices_and_links_speed_to_prices(seed):
    baseline, enabled = catalog(seed, False), catalog(seed, True)
    specs = {row['product_specification_id']: row for row in enabled['commercial.product_specification']}
    offers = {row['product_offering_id']: row for row in enabled['commercial.product_offering']}
    def fiber(row):
        return specs[offers[row['product_offering_id']]['product_specification_id']]['product_family'] == 'fiber_broadband'
    before = {row['product_offering_price_id']: row for row in baseline['commercial.product_offering_price']}
    latest = {}
    for row in enabled['commercial.product_offering_price']:
        if not fiber(row):
            assert row == before[row['product_offering_price_id']]
        if row['price_type'] != 'recurring' or not fiber(row):
            continue
        assert row['recurring_period'] == 'month'
        key = row['product_offering_id']
        if key not in latest or row['__start'] >= latest[key]['__start']:
            latest[key] = row
    speeds = {row['product_offering_id']: row['sold_download_mbps']
        for row in enabled['charging.usage_tariff'] if row['usage_kind'] == 'broadband' and fiber(row)}
    prices_and_speeds = sorted((float(row['amount']), str(key), speeds[key]) for key, row in latest.items())
    assert prices_and_speeds
    assert [row[2] for row in prices_and_speeds] == sorted(row[2] for row in prices_and_speeds)
    assert min(row[0] for row in prices_and_speeds) >= 44
    assert max(row[0] for row in prices_and_speeds) <= 181
    assert enabled == catalog(seed, True)


@pytest.mark.parametrize('activate,argument', [('activate_care', FULL['generation']['binding']), ('activate_fiber', FULL)])
def test_activation_rejects_existing_conflicting_or_applied_mapping(activate, argument):
    with pytest.raises(ValueError, match='Review'):
        HELPER[activate](HELPER[activate](argument))
