"""Exact optional completed-order provenance in an alternate commercial schema."""
from copy import deepcopy

import pytest

from promotion_fixture import fixture
from test_commercial_promotions import planner_fixture
from telco_synthetic_data_framework.commercial_promotions import CommercialPromotions
from telco_synthetic_data_framework.controls import compile_checks
from telco_synthetic_data_framework.generate import KeyedRandom, generate
from telco_synthetic_data_framework.spec import table_index


def mapped(spec, binding):
    table = table_index(spec)['sales.alteration']
    table['columns'].append({'name': 'evidence_purchase', 'type': 'string', 'nullable': True,
                             'role': 'foreign_key', 'null_share': 1.0})
    table.setdefault('foreign_keys', []).append({'columns': ['evidence_purchase'],
        'references_table': 'sales.purchase', 'references_columns': ['key']})
    table['completion_independent_of'] = ['sales.purchase']
    binding['parameters']['commercial_promotions']['alteration']['order'] = 'evidence_purchase'


def test_additive_reference_preserves_every_existing_native_field_and_benefit_duration():
    spec, world, binding = fixture()
    world.volumes['people.person']['age_days'] = [5, 10]
    before = generate(spec, world, binding)
    mapped(spec, binding)
    after = generate(spec, world, binding)
    stripped = {name: [{k: v for k, v in row.items() if name != 'sales.alteration' or k != 'evidence_purchase'}
                      for row in rows] for name, rows in after.items()}
    assert before == stripped
    orders = {row['key']: row for row in after['sales.purchase']}
    items = after['sales.item']
    assert after['sales.alteration']
    for benefit in after['sales.alteration']:
        order = orders[benefit['evidence_purchase']]
        source = next(row for row in after['holdings.product'] if row['key'] == benefit['product_id'])
        assert order['owner'] == source['owner']
        assert order['status'] == 'completed' and order['completed'] == benefit['began']
        assert benefit['ended'] > order['completed']
        assert any(item['purchase_id'] == order['key'] and item['product_id'] == source['key']
                   and item['status'] == 'completed' for item in items)
    assert after == generate(spec, world, binding)
    old_checks = {row['check_id']: row for row in compile_checks(fixture()[0], lambda name: name)}
    new_checks = {row['check_id']: row for row in compile_checks(spec, lambda name: name)}
    assert all(new_checks[key] == value for key, value in old_checks.items())
    added = set(new_checks) - set(old_checks)
    assert added and all('sales.purchase' in key for key in added)


def test_unproven_ordinary_applications_remain_null_before_reference_selection():
    spec, world, binding = fixture()
    binding['parameters']['commercial_promotions']['rules'] = [
        rule for rule in binding['parameters']['commercial_promotions']['rules']
        if rule['segments'] == ['consumer']]
    world.customers = 80
    world.volumes['people.person']['rows'] = 80
    world.volumes['sales.offer']['mean'] = 3
    world.volumes['sales.alteration']['mean'] = 2
    mapped(spec, binding)
    data = generate(spec, world, binding)
    legacy = [row for row in data['sales.alteration'] if not row.get('__meta', {}).get('commercial_event')]
    assert legacy
    assert all(row['evidence_purchase'] is None for row in legacy)


def configured_planner():
    spec, world, binding, data, _ = planner_fixture()
    mapped(spec, binding)
    planner = CommercialPromotions(spec, binding, world, KeyedRandom(world.seed))
    planner.plan_events(data)
    planner.expected = planner.select_benefits(data)
    for benefit in data['sales.alteration']:
        event = planner.events[planner.expected[benefit['key']]['event']]
        benefit['evidence_purchase'] = event['order_id']
    return planner, data


@pytest.mark.parametrize('corruption', ['missing_reference', 'different_order', 'wrong_owner',
                                     'wrong_status', 'changed_completion', 'forged_legacy', 'duplicate'])
def test_readback_rejects_unproven_or_mutated_source_orders(corruption):
    planner, data = configured_planner()
    planner.validate_readback(data)
    benefit = data['sales.alteration'][0]
    order = next(row for row in data['sales.purchase'] if row['key'] == benefit['evidence_purchase'])
    if corruption == 'missing_reference':
        benefit['evidence_purchase'] = None
    elif corruption == 'different_order':
        benefit['evidence_purchase'] = next(row['key'] for row in data['sales.purchase'] if row is not order)
    elif corruption == 'wrong_owner':
        order['owner'] = 'OTHER'
    elif corruption == 'wrong_status':
        order['status'] = 'failed'
    elif corruption == 'changed_completion':
        order['completed'] = None
    elif corruption == 'forged_legacy':
        data['sales.alteration'].append({**deepcopy(benefit), 'key': 'unproven',
                                       'offer_id': None, '__meta': {}})
    else:
        data['sales.alteration'].append(deepcopy(benefit))
    with pytest.raises(ValueError, match='commercial_promotions'):
        planner.validate_readback(data)


@pytest.mark.parametrize('corruption', ['missing_column', 'required', 'wrong_type', 'missing_fk',
                                     'wrong_fk', 'lifetime', 'preset', 'effect'])
def test_invalid_order_provenance_configuration_fails_before_generation(corruption):
    spec, world, binding = fixture()
    mapped(spec, binding)
    table = table_index(spec)['sales.alteration']
    cfg = binding['parameters']['commercial_promotions']['alteration']
    column = table['columns'][-1]
    if corruption == 'missing_column':
        cfg['order'] = 'missing'
    elif corruption == 'required':
        column['nullable'] = False
    elif corruption == 'wrong_type':
        column['type'] = 'int'
    elif corruption == 'missing_fk':
        table['foreign_keys'].pop()
    elif corruption == 'wrong_fk':
        table['foreign_keys'][-1]['references_table'] = 'people.person'
    elif corruption == 'lifetime':
        table.pop('completion_independent_of')
    elif corruption == 'preset':
        cfg['preset'] = {'evidence_purchase': 'guessed'}
    else:
        binding['effects'].append({'type': 'match', 'table': 'sales.alteration',
                                   'column': 'evidence_purchase'})
    with pytest.raises(ValueError, match='commercial_promotions'):
        CommercialPromotions(spec, binding, world, KeyedRandom(world.seed))


def test_omitted_optional_mapping_preserves_frozen_default_world():
    spec, world, binding = fixture()
    first = generate(spec, world, binding)
    assert first == generate(spec, world, deepcopy(binding))
    assert all('evidence_purchase' not in row for row in first['sales.alteration'])


def test_sid_order_provenance_meaning_reaches_sql_writer_context():
    import json
    from pathlib import Path
    from telco_synthetic_data_framework.evaluate.loop import schema_text
    example = Path(__file__).resolve().parents[1] / 'examples/sid_telco_template'
    spec = json.loads((example / 'schema_spec.json').read_text())
    table = table_index(spec)['commercial.product_price_alteration']
    relationship = next(f for f in table['foreign_keys']
                        if f['columns'] == ['originating_product_order_id'])
    text = schema_text(spec, lambda name: 'tenant.' + name)
    assert 'originating_product_order_id references tenant.commercial.product_order(product_order_id)' in text
    assert 'Relationship meaning: ' + relationship['description'] in text
    assert 'completion_date equals the benefit valid_from' in relationship['description']
    assert 'converted campaign_response through this order' in relationship['description']
    assert 'catalog program and can be null' in relationship['description']
    assert 'null originating order leaves the application provenance unproven' in relationship['description']
