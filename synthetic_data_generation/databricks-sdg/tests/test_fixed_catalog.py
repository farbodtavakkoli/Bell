"""Public fixed catalog paths and normal price shaping across small native worlds."""
from copy import deepcopy
from datetime import date
import importlib.util
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.generate import World, draft_volumes, generate
from telco_synthetic_data_framework.packs import _nice_price, draft_binding

ROOT = Path(__file__).resolve().parents[1]
FULL = json.loads((ROOT / 'examples/sid_telco_template/schema_spec.json').read_text())
NAMES = {'commercial.product_specification', 'commercial.product_offering',
         'commercial.product_spec_service_spec', 'commercial.product_offering_price',
         'commercial.market_segment', 'service.service_specification'}
loader = importlib.util.spec_from_file_location('public_fixed_catalog', ROOT /
    'examples/sid_telco_template/text2sql/fixed_catalog_audit.py')
audit = importlib.util.module_from_spec(loader)
loader.loader.exec_module(audit)


def catalog_fixture(seed=5, start=date(2026, 1, 1), end=date(2026, 3, 31)):
    spec = deepcopy(FULL)
    spec['tables'] = [table for table in spec['tables'] if table['name'] in NAMES]
    binding = draft_binding(FULL)
    binding['concepts'] = {name: item for name, item in binding['concepts'].items() if item['table'] in NAMES}
    binding['behaviors'] = [item for item in binding['behaviors'] if item['table'] in NAMES]
    binding['effects'] = [item for item in binding['effects'] if item.get('table') in NAMES]
    binding['derived'] = {}
    feedback = binding.pop('repair_feedback', None)
    assert feedback is not None and all(feedback[section]['table'] not in NAMES
                                        for section in ['response', 'ticket', 'work', 'attendance', 'customer'])
    binding['parameters'].pop('financial_timeline', None)
    assert not any(item.get('kind') == 'network_load' for item in binding['behaviors'])
    # Catalog fixtures exclude optional journeys whose mapped tables are absent.
    for option, section in [('roaming_trips', None), ('exclusive_supply', None), ('commercial_funnel', 'quote'), ('commercial_promotions', 'source'),
                            ('subscriber_resources', 'resource')]:
        unrelated = binding['parameters'].pop(option, None)
        if unrelated is not None:
            mapped_table = unrelated['table'] if section is None else unrelated[section]['table']
            assert mapped_table not in NAMES
    assert not {'roaming_trips', 'commercial_promotions', 'commercial_funnel', 'exclusive_supply', 'subscriber_resources'} & binding['parameters'].keys()
    binding['snapshot_states'] = []
    binding['identity_relationships'] = []
    binding['identity_profiles'] = []
    binding['reference_eligibility'] = []
    binding['temporal_references'] = []
    spec['generation']['binding'] = binding
    spec['generation']['volumes'] = {name: item for name, item in spec['generation']['volumes'].items() if name in NAMES}
    world = World(seed=seed, start=start, end=end, customers=20,
                  history_years=6, volumes=draft_volumes(spec, 20))
    return spec, world, binding


@pytest.mark.parametrize('seed', [1, 5, 11, 29])
@pytest.mark.parametrize('window', [(date(2026, 1, 1), date(2026, 3, 31)),
                                   (date(2027, 10, 1), date(2027, 12, 31))])
def test_all_five_public_paths_cover_both_reporting_boundaries(seed, window):
    spec, world, binding = catalog_fixture(seed, *window)
    data = generate(spec, world, binding)
    public = {name: [{k: v for k, v in row.items() if not k.startswith('__')} for row in rows]
              for name, rows in data.items()}
    result = audit.audit_fixed_catalog(public, world.start_ts, world.end_ts)
    assert result['passed'] and len(result['paths']) == 5
    products = {row['product_specification_id']: row for row in public['commercial.product_specification']}
    reference_ids = {row['product_specification_id'] for row in world.volumes['commercial.product_specification']['catalog_entries']}
    assert len(products) == 35 and len(reference_ids) == 5
    assert all(any(path['product_specification_id'] in reference_ids for path in paths)
               for paths in result['paths'].values())
    assert all(row['valid_to'] is None and row['lifecycle_status'] == 'active'
               for key, row in products.items() if key in reference_ids)
    assert result['recording_clocks_used'] is False
    assert data == generate(spec, world, binding)


def test_reference_prices_use_existing_line_factors_once(monkeypatch):
    from telco_synthetic_data_framework import effects
    spec, world, binding = catalog_fixture()
    effect = next(item for item in binding['effects'] if item['type'] == 'scale'
                  and item['table'] == 'commercial.product_offering_price')
    assert effect['factors']['home_internet'] == .9 and effect['factors']['business_connectivity'] == 24.
    captures = []
    original = effects.apply_factor_scales
    def capture(packs, data, name):
        before = ({row['product_offering_price_id']: row['amount'] for row in data[name]}
                  if name == 'commercial.product_offering_price' else None)
        result = original(packs, data, name)
        if before is not None:
            captures.append((before, {row['product_offering_price_id']: row['amount'] for row in data[name]}))
        return result
    monkeypatch.setattr(effects, 'apply_factor_scales', capture)
    scaled = generate(spec, world, binding)
    assert len(captures) == 1
    products = {row['product_specification_id']: row for row in scaled['commercial.product_specification']}
    plans = {row['product_offering_id']: row for row in scaled['commercial.product_offering']}
    amounts, after_scale = captures[0]
    assert len(amounts) == len(scaled['commercial.product_offering_price'])
    for price in scaled['commercial.product_offering_price']:
        plan = plans[price['product_offering_id']]
        line = products[plan['product_specification_id']]['product_line']
        expected = _nice_price(min(100000., float(amounts[price['product_offering_price_id']]) * effect['factors'][line]))
        # The declared prepaid discount follows the product-line scale exactly once.
        if plan['payment_type'] == 'prepaid':
            expected = _nice_price(expected * .45)
        assert float(after_scale[price['product_offering_price_id']]) == pytest.approx(expected)


@pytest.mark.parametrize('change', ['product_end', 'plan_end', 'service_end', 'no_monthly_price', 'wrong_bridge'])
def test_public_audit_rejects_incomplete_family_path(change):
    spec, world, binding = catalog_fixture()
    data = generate(spec, world, binding)
    product_ids = {row['product_specification_id'] for row in data['commercial.product_specification']
                   if row['product_family'] == 'ethernet'}
    plan_ids = {row['product_offering_id'] for row in data['commercial.product_offering']
                if row['product_specification_id'] in product_ids}
    for row in data['commercial.product_specification']:
        if change == 'product_end' and row['product_specification_id'] in product_ids: row['valid_to'] = world.start_ts
    for row in data['commercial.product_offering']:
        if change == 'plan_end' and row['product_offering_id'] in plan_ids: row['valid_to'] = world.end_ts
    for row in data['service.service_specification']:
        if change == 'service_end' and row['service_type'] == 'ethernet': row['valid_to'] = world.start_ts
    for row in data['commercial.product_offering_price']:
        if change == 'no_monthly_price' and row['product_offering_id'] in plan_ids: row['recurring_period'] = 'year'
    if change == 'wrong_bridge':
        data['commercial.product_spec_service_spec'] = [row for row in data['commercial.product_spec_service_spec']
                                                       if row['product_specification_id'] not in product_ids]
    with pytest.raises(AssertionError, match='missing_full_window_fixed_catalog_path'):
        audit.audit_fixed_catalog(data, world.start_ts, world.end_ts)
