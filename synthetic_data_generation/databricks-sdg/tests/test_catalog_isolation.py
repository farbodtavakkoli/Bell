"""Mapped catalog-only additions preserve the complete standalone world."""
from copy import deepcopy

import pytest

from test_bundle_mapping_options import fixture as base_fixture
from telco_synthetic_data_framework.generate import generate, public_rows
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec


def fixture(add=False, seed=7):
    spec, world, binding, effect = base_fixture(add)
    extra = complete_spec(spec_from_ddl('''
      CREATE TABLE market.option_price (key STRING PRIMARY KEY,
        option_key STRING NOT NULL REFERENCES market.option(key), amount DOUBLE NOT NULL,
        price_type STRING NOT NULL, valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
      CREATE TABLE ledger.agreement (key STRING PRIMARY KEY,
        buyer STRING NOT NULL REFERENCES buyers.party(key),
        option_key STRING NOT NULL REFERENCES market.option(key), created_at TIMESTAMP NOT NULL);
      CREATE TABLE ledger.line_price (key STRING PRIMARY KEY,
        holding_key STRING NOT NULL REFERENCES ledger.holding(key),
        price_key STRING NOT NULL REFERENCES market.option_price(key),
        amount DOUBLE NOT NULL, valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
      CREATE TABLE registry.attribute (key STRING PRIMARY KEY,
        kind_key STRING NOT NULL REFERENCES registry.kind(key), name STRING NOT NULL);
      CREATE TABLE ledger.attribute (key STRING PRIMARY KEY,
        holding_key STRING NOT NULL REFERENCES ledger.holding(key),
        definition_key STRING NOT NULL REFERENCES registry.attribute(key),
        attribute_value STRING NOT NULL, valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
      CREATE TABLE meter.tariff (key STRING PRIMARY KEY,
        option_key STRING NOT NULL REFERENCES market.option(key), usage_kind STRING NOT NULL,
        allowance DOUBLE NOT NULL, unit_rate DOUBLE NOT NULL,
        sold_speed DOUBLE NOT NULL, valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
    ''', name='standalone-catalog-isolation'))
    for table in extra['tables']:
        for column in table['columns']:
            if column['name'] in {'valid_from', 'created_at'}: column['role'] = 'start_time'
            if column['name'] == 'valid_to': column['role'] = 'end_time'
            if column['name'] == 'amount': column.update(role='amount', minimum=0, maximum=10000)
            if column['name'] == 'price_type': column.update(role='category', allowed_values=['recurring'])
            if column['name'] == 'usage_kind': column.update(role='category', allowed_values=['broadband'])
        if table['name'] == 'registry.attribute':
            table['characteristics'] = {'items': [{'name': 'speed', 'values': ['50', '100', '1000', '5000'], 'ordered': True}]}
    spec['tables'].extend(extra['tables'])
    binding['concepts']['offering_rate'] = {'table': 'market.option_price',
        'columns': {'id': 'key', 'offering': 'option_key', 'amount': 'amount', 'start': 'valid_from', 'end': 'valid_to'}}
    binding['behaviors'].append({'kind': 'tariffs', 'table': 'meter.tariff', 'parent': 'market.option',
        'needs': ['market.option', 'market.option_price'],
        'fields': {'kind': 'usage_kind', 'allowance': 'allowance', 'rate': 'unit_rate', 'speed': 'sold_speed',
                   'start': 'valid_from', 'end': 'valid_to'},
        'rates': {'broadband': {'allowance': 10, 'rate': 2, 'speed': 50}},
        'tiering': {'prices': 'market.option_price', 'price_parent': 'option_key', 'price_amount': 'amount',
                    'group_by': 'kind_key',
                    'terms': {'broadband': {'speed': [50, 100, 1000, 5000], 'allowance': [10, 100, 500, 0]}}}})
    world.volumes.update({
        'market.option_price': {'per': 'market.option', 'via': ['option_key'], 'mean': 1.2},
        'ledger.agreement': {'per': 'buyers.party', 'via': ['buyer'], 'mean': 2.4, 'in_window': True},
        'ledger.line_price': {'per': 'ledger.holding', 'via': ['holding_key'], 'mean': 1.4},
        'registry.attribute': {'per': 'registry.kind', 'via': ['kind_key'], 'mean': 1},
        'ledger.attribute': {'per': 'ledger.holding', 'via': ['holding_key'], 'mean': 1},
    })
    world.seed = seed
    return spec, world, binding


@pytest.mark.parametrize('seed', [1, 5, 7, 11])
def test_unsold_catalog_packages_preserve_all_non_catalog_public_values(seed):
    spec, world, binding = fixture(seed=seed)
    before = generate(spec, world, binding)
    new_spec, new_world, new_binding = fixture(add=True, seed=seed)
    after = generate(new_spec, new_world, new_binding)
    catalog = {'market.option', 'market.option_price'}
    assert set(before) == set(after)
    for name in before.keys() - catalog:
        assert public_rows(before[name]) == public_rows(after[name]), name
    for name in catalog:
        old = {row['key']: row for row in public_rows(before[name])}
        new = {row['key']: row for row in public_rows(after[name])}
        assert all(new.get(key) == row for key, row in old.items()), name
    assert after == generate(new_spec, new_world, new_binding)


def test_implicit_catalog_scope_does_not_hide_explicit_package_price_records():
    spec, world, binding = fixture(add=True)
    binding['behaviors'].append({'kind': 'records', 'table': 'market.option_price', 'parent': 'market.option',
        'parent_column': 'option_key', 'needs': ['market.option'], 'augment': True, 'lifetime': 'inherit',
        'fields': {'start': 'valid_from', 'end': 'valid_to'}, 'where': {'saleable': [False]},
        'preset': {'amount': 150, 'price_type': 'recurring'}})
    data = generate(spec, world, binding)
    excluded = {row['key'] for row in data['market.option'] if not row['saleable']}
    prices = [row for row in data['market.option_price'] if row['option_key'] in excluded]
    assert prices and {row['option_key'] for row in prices} == excluded
    price_keys = {row['key'] for row in prices}
    assert not any(row['price_key'] in price_keys for row in data['ledger.line_price'])
    assert not any(row['option_key'] in excluded for row in data['meter.tariff'])


def test_scope_absence_preserves_exact_default_candidate_lists_and_source_settings():
    spec, world, binding = fixture()
    from telco_synthetic_data_framework.packs import Packs
    packs = Packs(binding, spec)
    source = deepcopy(binding)
    data = generate(spec, world, binding)
    for table, rows in data.items():
        assert packs.single_line_reference_rows(table, rows, data) is rows
    assert binding == source
