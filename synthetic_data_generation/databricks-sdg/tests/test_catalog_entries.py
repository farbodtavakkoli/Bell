"""Literal catalogs preserve ordinary rows and enforce SID specification roles."""
from copy import deepcopy
from datetime import date, datetime
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.catalog_entries import validate_catalog_entries
from telco_synthetic_data_framework.generate import World, draft_volumes, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.packs import draft_binding
from telco_synthetic_data_framework.spec import complete_spec


def fixture():
    spec = complete_spec(spec_from_ddl('''
        CREATE TABLE catalog.service_specification (
            id STRING NOT NULL PRIMARY KEY, name STRING NOT NULL, kind STRING NOT NULL,
            lifecycle_status STRING NOT NULL, capacity INT NOT NULL,
            valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
    ''', name='literal-catalog'))
    table = spec['tables'][0]
    for column in table['columns']:
        if column['name'] == 'kind':
            column.update(allowed_values=['customer_facing', 'resource_facing'], role='category')
        if column['name'] == 'lifecycle_status':
            column.update(allowed_values=['active', 'retired'], role='status')
        if column['name'] == 'capacity':
            column.update(minimum=0, maximum=10)
    entry = dict(id='SPEC-RFS', name='Resource Service', kind='resource_facing', lifecycle_status='active', capacity=5)
    volumes = {table['name']: dict(rows=4, age_days=[2500, 3000], catalog_entries=[entry])}
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 1, 3), customers=1, volumes=volumes)
    return spec, world, entry


def test_catalog_entries_append_through_native_generation_and_preserve_all_ordinary_rows():
    spec, world, entry = fixture()
    table = spec['tables'][0]['name']
    ordinary = deepcopy(world)
    ordinary.volumes[table].pop('catalog_entries')
    base = generate(spec, ordinary)[table]
    expanded = generate(spec, world)[table]
    assert expanded[:len(base)] == base
    assert len(expanded) == len(base) + 1
    row = expanded[-1]
    assert all(row[key] == value for key, value in entry.items())
    assert row['valid_from'] == row['__start'] == datetime(2017, 10, 15)
    assert row['valid_to'] is None and row['__end'] is None
    assert expanded == generate(spec, world)[table]


def test_ongoing_literal_entries_do_not_inherit_random_catalog_retirement():
    spec, world, _ = fixture()
    table = spec['tables'][0]
    table['end_share'] = 1.0
    world.end = date(2026, 3, 31)
    ordinary = deepcopy(world)
    ordinary.volumes[table['name']].pop('catalog_entries')
    base = generate(spec, ordinary)[table['name']]
    expanded = generate(spec, world)[table['name']]
    assert all(row['valid_to'] is not None for row in base)
    assert expanded[:len(base)] == base
    assert expanded[-1]['valid_to'] is None and expanded[-1]['__end'] is None


def test_resource_catalog_remains_available_for_the_entire_snapshot():
    root = Path(__file__).resolve().parents[1]
    full = json.loads((root / 'examples/sid_telco_template/schema_spec.json').read_text())
    name = 'service.service_specification'
    spec = dict(full, tables=[table for table in full['tables'] if table['name'] == name])
    world = World(seed=11, start=date(2026, 1, 1), end=date(2026, 2, 28), customers=500,
                  volumes={name: deepcopy(full['generation']['volumes'][name])})
    data = generate(spec, world)[name]
    ids = {row['service_specification_id'] for row in world.volumes[name]['catalog_entries']}
    literal = [row for row in data if row['service_specification_id'] in ids]
    assert len(literal) == len(ids) == 14
    assert all(row['lifecycle_status'] == 'active' and row['valid_to'] is None
               and row['__end'] is None for row in literal)


@pytest.mark.parametrize('change', [
    lambda e: e.pop('id'), lambda e: e.pop('name'), lambda e: e.pop('lifecycle_status'),
    lambda e: e.update(id=None), lambda e: e.update(id=''), lambda e: e.update(name=None),
    lambda e: e.update(lifecycle_status='retired'), lambda e: e.update(lifecycle_status='unknown'),
    lambda e: e.update(capacity=1.5), lambda e: e.update(capacity=True), lambda e: e.update(capacity=11),
    lambda e: e.update(capacity=2**40), lambda e: e.update(kind='unknown'), lambda e: e.update(unknown='value'),
    lambda e: e.update(valid_from='2020-01-01T00:00:00'),
])
def test_invalid_literals_are_rejected_before_generation(change):
    spec, world, entry = fixture()
    change(entry)
    assert validate_catalog_entries(spec, world.volumes)
    with pytest.raises(ValueError, match='catalog'):
        generate(spec, world)


@pytest.mark.parametrize('entries', [None, {}, ['invalid']])
def test_catalog_entries_must_be_a_list_of_objects(entries):
    spec, world, _ = fixture()
    world.volumes[spec['tables'][0]['name']]['catalog_entries'] = entries
    assert validate_catalog_entries(spec, world.volumes)


def test_duplicate_keys_and_collision_with_ordinary_rows_are_rejected():
    spec, world, entry = fixture()
    name = spec['tables'][0]['name']
    world.volumes[name]['catalog_entries'].append(deepcopy(entry))
    assert any('duplicate' in error for error in validate_catalog_entries(spec, world.volumes))
    world.volumes[name]['catalog_entries'].pop()
    ordinary = deepcopy(world)
    ordinary.volumes[name].pop('catalog_entries')
    entry['id'] = generate(spec, ordinary)[name][0]['id']
    with pytest.raises(ValueError, match='collides'):
        generate(spec, world)


def test_parent_dependent_catalog_entries_are_explicitly_unsupported():
    spec, world, _ = fixture()
    table = spec['tables'][0]
    table['foreign_keys'] = [dict(columns=['id'], references_table=table['name'], references_columns=['id'])]
    assert any('unreferenced root' in error for error in validate_catalog_entries(spec, world.volumes))


def test_unknown_catalog_table_and_invalid_age_fail_validation():
    spec, world, _ = fixture()
    name = spec['tables'][0]['name']
    world.volumes['unknown.catalog'] = world.volumes.pop(name)
    assert any('absent' in error for error in validate_catalog_entries(spec, world.volumes))
    world.volumes[name] = world.volumes.pop('unknown.catalog')
    world.volumes[name]['age_days'] = [3, 1]
    assert any('age_days' in error for error in validate_catalog_entries(spec, world.volumes))


def test_resource_catalog_coverage_is_present_across_seeds_without_retyping_existing_rows():
    root = Path(__file__).resolve().parents[1]
    full = json.loads((root / 'examples/sid_telco_template/schema_spec.json').read_text())
    name = 'service.service_specification'
    spec = dict(full, tables=[t for t in full['tables'] if t['name'] == name])
    for seed in [1, 5, 17, 31]:
        volumes = {name: deepcopy(full['generation']['volumes'][name])}
        world = World(seed=seed, start=date(2026, 1, 1), end=date(2026, 1, 3), customers=1, volumes=volumes)
        data = generate(spec, world)[name]
        assert len(data) == 59
        assert {r['service_type'] for r in data if r['specification_type'] == 'resource_facing'} == {
            'mobile_voice', 'mobile_data', 'messaging', 'fiber_broadband', 'fixed_wireless',
            'dsl_broadband', 'voip', 'dedicated_internet', 'ethernet'}
        ordinary = deepcopy(world)
        ordinary.volumes[name].pop('catalog_entries')
        assert generate(spec, ordinary)[name] == data[:45]


@pytest.fixture(scope="module")
def sid_catalog_world():
    root = Path(__file__).resolve().parents[1]
    spec = json.loads((root / 'examples/sid_telco_template/schema_spec.json').read_text())
    binding = draft_binding(spec)
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 1, 3), customers=20,
                  history_years=6, churn_share=.035, net_growth_share=.015, volumes=draft_volumes(spec, 20))
    # This 20-customer fixture has 10 concurrent fiber services. Request enough
    # inventory for the declared ONT mix and exclusive equipment coverage.
    world.volumes["network.customer_premises_equipment"]["total"] = 64
    data = generate(spec, world, binding)
    return spec, binding, world, data


def test_sid_consumers_use_their_declared_specification_type(sid_catalog_world):
    spec, binding, world, data = sid_catalog_world
    catalog = {r['service_specification_id']: r for r in data['service.service_specification']}
    for name, expected in [('service.customer_facing_service', 'customer_facing'),
                           ('commercial.product_spec_service_spec', 'customer_facing'),
                           ('service.resource_facing_service', 'resource_facing')]:
        assert data[name]
        assert {catalog[r['service_specification_id']]['specification_type'] for r in data[name]} == {expected}


@pytest.mark.parametrize('kind,value', [('double', float('nan')), ('double', float('inf')),
                                     ('boolean', 1), ('date', '2026-02-30'),
                                     ('timestamp', 'invalid'), ('timestamp', '2026-01-01T00:00:00+00:00')])
def test_optional_literal_types_reject_invalid_values(kind, value):
    spec, world, entry = fixture()
    spec['tables'][0]['columns'].append(dict(name='optional_value', type=kind, nullable=True))
    entry['optional_value'] = value
    assert validate_catalog_entries(spec, world.volumes)


def test_optional_iso_literals_are_parsed_to_native_types():
    spec, world, entry = fixture()
    spec['tables'][0]['columns'] += [dict(name='document_date', type='date', nullable=True, role='event_date'),
                                    dict(name='observed_at', type='timestamp', nullable=True, role='event_time')]
    entry.update(document_date='2026-01-01', observed_at='2026-01-01T12:30:00')
    row = generate(spec, world)[spec['tables'][0]['name']][-1]
    assert row['document_date'] == date(2026, 1, 1)
    assert row['observed_at'] == datetime(2026, 1, 1, 12, 30)


def test_pack_bound_catalog_cannot_change_ordinary_catalog_shaping():
    spec, world, _ = fixture()
    name = spec['tables'][0]['name']
    binding = {'concepts': {'customer': {'table': name, 'columns': {'id': 'id'}}}}
    with pytest.raises(ValueError, match='outside pack'):
        generate(spec, world, binding)


def test_literal_readback_rejects_conflicting_column_rules():
    spec, world, _ = fixture()
    column = next(c for c in spec['tables'][0]['columns'] if c['name'] == 'capacity')
    column.update(nullable=True, null_when={'kind': ['resource_facing']})
    with pytest.raises(ValueError, match='changed or disappeared'):
        generate(spec, world)


def _family_violations(data, family_map):
    specifications = {r['service_specification_id']: r for r in data['service.service_specification']}
    product_specs = {r['product_specification_id']: r for r in data['commercial.product_specification']}
    violations = []
    for row in data['commercial.product_spec_service_spec']:
        family = product_specs[row['product_specification_id']]['product_family']
        service = specifications[row['service_specification_id']]
        if family not in family_map or service['service_type'] not in family_map[family] or service['specification_type'] != 'customer_facing':
            violations.append(dict(product_family=family, service_type=service['service_type'], specification_type=service['specification_type']))
    return violations


def test_product_service_specifications_match_service_family_and_exclude_nonservice_products(sid_catalog_world):
    spec, binding, world, data = sid_catalog_world
    family_map = next(e['map'] for e in binding['effects'] if e.get('table') == 'service.customer_facing_service'
                      and e.get('column') == 'service_specification_id')
    assert not _family_violations(data, family_map)
    products = {r['product_id']: r for r in data['commercial.product']}
    offerings = {r['product_offering_id']: r for r in data['commercial.product_offering']}
    product_specs = {r['product_specification_id']: r for r in data['commercial.product_specification']}
    catalog = {r['service_specification_id']: r for r in data['service.service_specification']}
    for row in data['service.customer_facing_service']:
        offering = offerings[products[row['product_id']]['product_offering_id']]
        family = product_specs[offering['product_specification_id']]['product_family']
        assert family in family_map
        assert catalog[row['service_specification_id']]['service_type'] in family_map[family]
    declared_filter = world.volumes['commercial.product_spec_service_spec']['where']['product_family']
    assert set(declared_filter) == set(family_map)
    assert not {'device', 'add_on'} & set(declared_filter)


def test_catalog_role_match_preserves_existing_radio_rows_and_keyed_frequency_choices(sid_catalog_world):
    spec, binding, world, with_match = sid_catalog_world
    matches = [(i, e) for i, e in enumerate(binding['effects'])
               if e.get('table') == 'commercial.product_spec_service_spec' and e.get('column') == 'service_specification_id']
    assert len(matches) == 2
    index, match = matches[0]
    # The 54 original effects precede the catalog extension. Later additions may follow.
    assert index == 54
    family_map = next(e['map'] for e in binding['effects'] if e.get('table') == 'service.customer_facing_service'
                      and e.get('column') == 'service_specification_id')
    assert match['map'] == family_map
    assert match['among'] == {'specification_type': ['customer_facing']}
    _, fixed_match = matches[1]
    assert fixed_match['map'] == {family: [family] for family in
        ['fiber_broadband', 'dsl_broadband', 'fixed_wireless', 'dedicated_internet', 'ethernet']}
    assert fixed_match['among'] == {'specification_type': ['customer_facing'], 'lifecycle_status': ['active']}
    without_binding = deepcopy(binding)
    for remove_index, _ in reversed(matches):
        without_binding['effects'].pop(remove_index)
    without_match = generate(spec, world, without_binding)
    assert with_match['network.radio_cell']
    assert with_match['network.radio_cell'] == without_match['network.radio_cell']
    assert _family_violations(without_match, family_map)
    assert not _family_violations(with_match, family_map)
    evidence = dict(radio_cells_replayed=len(with_match['network.radio_cell']),
                    radio_rows_identical=True,
                    uncorrected_bridge_rows=len(without_match['commercial.product_spec_service_spec']),
                    uncorrected_bridge_family_or_role_violations=len(_family_violations(without_match, family_map)),
                    corrected_bridge_family_or_role_violations=0)
    print('EFFECT_ORDER_REPLAY ' + json.dumps(evidence, sort_keys=True))
