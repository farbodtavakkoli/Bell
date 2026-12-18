"""Optional promotion context cannot change a sale's product or eligibility."""
from copy import deepcopy
from datetime import date, datetime, timedelta
import importlib
import importlib.util
from pathlib import Path

import pytest

from telco_synthetic_data_framework.catalog_context import compatible_context
from telco_synthetic_data_framework.generate import World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


AT = datetime(2026, 1, 10, 12)


@pytest.mark.parametrize('scope,start,end,source_end,expected', [
    ('A', AT - timedelta(days=1), None, None, True),
    ('B', AT - timedelta(days=1), None, None, False),
    ('A', AT + timedelta(microseconds=1), None, None, False),
    ('A', AT - timedelta(days=1), AT - timedelta(microseconds=1), AT, False),
    ('A', AT - timedelta(days=1), AT + timedelta(days=1), None, False),
    ('A', AT - timedelta(days=1), AT + timedelta(days=1), AT + timedelta(days=2), False),
    ('A', AT - timedelta(days=1), AT + timedelta(days=1), AT + timedelta(days=1), True),
    (None, AT - timedelta(days=1), None, None, True),
])
def test_exact_scope_and_complete_context_lifetime(scope, start, end, source_end, expected):
    owner = {'offer': 'A', 'customer': 'C'}
    context = {'offer': scope, '__start': start, '__end': end}
    sale = {'product': 'P', 'amount': 42, '__start': AT, '__end': source_end}
    original = deepcopy((owner, context, sale))
    assert compatible_context(owner, context, [('offer', 'offer')], sale) is expected
    assert (owner, context, sale) == original


def test_sale_admission_does_not_close_existing_subscription():
    context = {'offer': 'A', '__start': AT - timedelta(days=1), '__end': AT + timedelta(days=1)}
    assert compatible_context({'offer': 'A'}, context, [('offer', 'offer')],
                              {'__start': AT, '__end': None}, admission_only=True)


def test_all_declared_scope_dimensions_must_agree():
    context = {'offer': 'A', 'region': 'south', '__start': AT, '__end': None}
    assert not compatible_context({'offer': 'A', 'region': 'north'}, context,
                                  [('offer', 'offer'), ('region', 'region')],
                                  {'__start': AT, '__end': None})


@pytest.mark.parametrize('at,expected', [
    (datetime(2026, 1, 10, 23, 59, 59, 999999), True),
    (datetime(2026, 1, 11), False),
])
def test_public_offer_window_overrides_open_private_residency(at, expected):
    context = {'offer': 'A', '__start': datetime(1970, 1, 1), '__end': None,
               'valid_from': date(2026, 1, 1), 'valid_to': date(2026, 1, 10)}
    assert compatible_context({'offer': 'A'}, context, [('offer', 'offer')],
                              {'__start': at, '__end': None}, admission_only=True,
                              start_column='valid_from', end_column='valid_to') is expected


def test_missing_application_time_does_not_qualify():
    assert not compatible_context({'offer': 'A'}, {'offer': 'A', '__start': AT, '__end': None},
                                  [('offer', 'offer')], {'__start': None, '__end': None})


def small_world():
    spec = spec_from_ddl('''
        CREATE TABLE commercial.product_offering (offer_id STRING NOT NULL PRIMARY KEY);
        CREATE TABLE commercial.product (product_id STRING NOT NULL PRIMARY KEY,
            offer_id STRING NOT NULL REFERENCES commercial.product_offering(offer_id),
            start_date TIMESTAMP NOT NULL, end_date TIMESTAMP);
        CREATE TABLE commercial.promotion (promotion_id STRING NOT NULL PRIMARY KEY,
            offer_id STRING NOT NULL REFERENCES commercial.product_offering(offer_id),
            valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
        CREATE TABLE commercial.product_price_alteration (alteration_id STRING NOT NULL PRIMARY KEY,
            product_id STRING NOT NULL REFERENCES commercial.product(product_id),
            promotion_id STRING REFERENCES commercial.promotion(promotion_id), amount DECIMAL(12,2),
            valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
    ''', name='optional-catalog-context')
    for table in spec['tables']:
        for column in table['columns']:
            if column['name'] in {'start_date', 'valid_from'}:
                column['role'] = 'start_time'
            if column['name'] in {'end_date', 'valid_to'}:
                column['role'] = 'end_time'
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1,
                  history_years=0, churn_share=0, volumes={
                      'commercial.product_offering': {'rows': 3},
                      'commercial.product': {'per': 'commercial.product_offering', 'mean': 3},
                      'commercial.promotion': {'per': 'commercial.product_offering', 'mean': 2, 'age_days': [300, 301]},
                      'commercial.product_price_alteration': {'per': 'commercial.product', 'mean': 5}})
    return spec, world


def test_native_generation_keeps_only_exact_offer_context_without_new_promotions():
    spec, world = small_world()
    data = generate(spec, world, {'concepts': {}})
    products = {r['product_id']: r for r in data['commercial.product']}
    promotions = {r['promotion_id']: r for r in data['commercial.promotion']}
    alterations = data['commercial.product_price_alteration']
    assert alterations
    assert any(r['promotion_id'] is None for r in alterations)
    assert any(r['promotion_id'] is not None for r in alterations)
    for row in alterations:
        if row['promotion_id'] is not None:
            assert products[row['product_id']]['offer_id'] == promotions[row['promotion_id']]['offer_id']
    assert generate(spec, world, {'concepts': {}}) == data


def test_reference_order_cannot_move_required_product_to_fit_optional_promotion():
    spec, world = small_world()
    first = generate(spec, world, {'concepts': {}})
    target = next(t for t in spec['tables'] if t['name'] == 'commercial.product_price_alteration')
    target['foreign_keys'].reverse()
    second = generate(spec, world, {'concepts': {}})
    a = {r['alteration_id']: r for r in first['commercial.product_price_alteration']}
    b = {r['alteration_id']: r for r in second['commercial.product_price_alteration']}
    assert set(a) == set(b)
    for key in a:
        assert {c: a[key][c] for c in ('product_id', 'amount', 'valid_from', 'valid_to')} == {
            c: b[key][c] for c in ('product_id', 'amount', 'valid_from', 'valid_to')}


def test_shared_geography_is_not_reinterpreted_as_an_exact_catalog_identity():
    spec, world = small_world()
    original = 'commercial.product_offering'
    geography = 'reference.geographic_area'
    for table in spec['tables']:
        if table['name'] == original:
            table['name'] = geography
        for fk in table.get('foreign_keys', []):
            if fk['references_table'] == original:
                fk['references_table'] = geography
    world.volumes[geography] = world.volumes.pop(original)
    for value in world.volumes.values():
        if value.get('per') == original:
            value['per'] = geography
    data = generate(spec, world, {'concepts': {}})
    products = {r['product_id']: r for r in data['commercial.product']}
    contexts = {r['promotion_id']: r for r in data['commercial.promotion']}
    alterations = data['commercial.product_price_alteration']
    assert all(r['promotion_id'] is not None for r in alterations)
    assert any(products[r['product_id']]['offer_id'] != contexts[r['promotion_id']]['offer_id'] for r in alterations)


@pytest.mark.parametrize('reverse_references', [False, True])
def test_same_customer_context_never_reassigns_product_or_financial_facts(monkeypatch, reverse_references):
    spec, world = small_world()
    spec['tables'].append({'name': 'crm.customer', 'primary_key': ['customer_id'], 'columns': [
        {'name': 'customer_id', 'type': 'string', 'nullable': False, 'role': 'identifier'}]})
    product = next(t for t in spec['tables'] if t['name'] == 'commercial.product')
    product['columns'].append({'name': 'customer_id', 'type': 'string', 'nullable': False, 'role': 'foreign_key'})
    product['foreign_keys'].append({'columns': ['customer_id'], 'references_table': 'crm.customer',
                                    'references_columns': ['customer_id']})
    world.volumes['crm.customer'] = {'rows': 1}
    target = next(t for t in spec['tables'] if t['name'] == 'commercial.product_price_alteration')
    if reverse_references:
        target['foreign_keys'].reverse()
    module = importlib.import_module('telco_synthetic_data_framework.generate')
    finalize = module.finalize_row
    original = {}
    facts = ('product_id', 'amount', 'valid_from', 'valid_to')

    def capture(table, row, **kwargs):
        result = finalize(table, row, **kwargs)
        if table['name'] == 'commercial.product_price_alteration':
            original[row['alteration_id']] = {c: row[c] for c in facts}
        return result

    monkeypatch.setattr(module, 'finalize_row', capture)
    binding = {'concepts': {'customer': {'table': 'crm.customer', 'columns': {'id': 'customer_id'}}}}
    data = generate(spec, world, binding)
    assert original
    for row in data['commercial.product_price_alteration']:
        assert {c: row[c] for c in facts} == original[row['alteration_id']]


@pytest.mark.parametrize('change,expected', [
    ({}, None),
    ({'product_offering_id': 'OTHER-OFFER-SAME-FAMILY'}, 'offer_scope_mismatch'),
    ({'valid_from': date(2026, 1, 11)}, 'promotion_not_yet_available'),
    ({'valid_to': date(2026, 1, 9)}, 'promotion_expired'),
])
def test_public_audit_uses_exact_offer_and_enrollment_dates_without_mutation(change, expected):
    path = Path(__file__).resolve().parents[1] / 'examples/sid_telco_template/text2sql/promotion_scope_audit.py'
    module_spec = importlib.util.spec_from_file_location('promotion_public_audit', path)
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    data = {'commercial.product': [{'product_id': 'PRODUCT', 'product_offering_id': 'OFFER', 'customer_id': 'CUSTOMER'}],
            'commercial.product_offering_history': [{'product_id': 'PRODUCT', 'product_offering_id': 'OFFER',
                                                      'valid_from': datetime(2026, 1, 1), 'valid_to': None}],
            'commercial.promotion': [{'promotion_id': 'PROMOTION', 'product_offering_id': 'OFFER',
                                      'valid_from': date(2026, 1, 1), 'valid_to': date(2026, 1, 10), **change}],
            'commercial.product_price_alteration': [{'product_price_alteration_id': 'BENEFIT', 'product_id': 'PRODUCT',
                'promotion_id': 'PROMOTION', 'amount': 42, 'valid_from': AT, 'valid_to': datetime(2026, 3, 31)}]}
    original = deepcopy(data)
    result = module.audit_promotion_scope(data)
    assert result['passed'] is (expected is None)
    assert [v['kind'] for v in result['violations']] == ([] if expected is None else [expected])
    assert data == original
