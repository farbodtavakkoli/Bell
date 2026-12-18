"""Mapped lifecycle facts remain native values through generation."""
from datetime import date

import pytest

from telco_synthetic_data_framework.effects import validate_effects
from telco_synthetic_data_framework.generate import World, generate, public_rows


def scenario(kind, mapping, **options):
    spec = {'name': 'typed', 'tables': [{
        'name': 'operations.connection', 'primary_key': ['key'], 'columns': [
            {'name': 'key', 'type': 'string', 'role': 'identifier', 'nullable': False},
            {'name': 'phase', 'type': 'string', 'role': 'category', 'allowed_values': ['live', 'planned']},
            {'name': 'fact', 'type': kind, **options}]}]}
    binding = {'concepts': {}, 'effects': [{
        'type': 'match', 'table': 'operations.connection', 'column': 'fact',
        'by': 'operations.connection.phase', 'map': mapping}]}
    world = World(seed=12, start=date(2026, 1, 1), end=date(2026, 3, 31),
                  customers=20, volumes={'operations.connection': {'rows': 20}})
    return spec, binding, world


@pytest.mark.parametrize('kind,mapping,expected_type', [
    ('boolean', {'live': [True], 'planned': [False]}, bool),
    ('int', {'live': [12], 'planned': [0]}, int),
    ('long', {'live': [12], 'planned': [0]}, int),
    ('double', {'live': [1.25], 'planned': [0]}, float),
    ('decimal(10,2)', {'live': [1.25], 'planned': [0]}, float),
    ('string', {'live': ['enabled'], 'planned': ['waiting']}, str),
])
def test_mapped_facts_have_the_declared_native_type(kind, mapping, expected_type):
    spec, binding, world = scenario(kind, mapping)
    assert not validate_effects(spec, binding)
    data = generate(spec, world, binding)
    rows = public_rows(data['operations.connection'])
    assert {r['phase'] for r in rows} == {'live', 'planned'}
    for row in rows:
        assert type(row['fact']) is expected_type
        assert row['fact'] == mapping[row['phase']][0]
    assert generate(spec, world, binding) == data


@pytest.mark.parametrize('kind,value,options,error', [
    ('boolean', 'enabled', {}, 'true or false'),
    ('int', 1.25, {}, 'integral'),
    ('double', float('inf'), {}, 'finite'),
    ('double', 3, {'maximum': 2}, 'bounds'),
    ('string', 'unknown', {'allowed_values': ['valid']}, 'allowed values'),
])
def test_invalid_mapped_facts_are_rejected_before_generation(kind, value, options, error):
    spec, binding, world = scenario(kind, {'live': [value]}, **options)
    assert any(error in problem for problem in validate_effects(spec, binding))
    with pytest.raises(ValueError, match=error):
        generate(spec, world, binding)


@pytest.mark.parametrize('kind,live,planned', [
    ('int', 2**31 - 1, -(2**31)),
    ('long', 2**63 - 1, -(2**63)),
    ('long', 2**53 + 1, -(2**53 + 1)),
    ('long', '9007199254740993.0', '-9007199254740993'),
    ('long', '9.007199254740993e15', '0e4'),
])
def test_integer_mappings_preserve_every_digit(kind, live, planned):
    from decimal import Decimal
    spec, binding, world = scenario(kind, {'live': [live], 'planned': [planned]})
    assert not validate_effects(spec, binding)
    first = generate(spec, world, binding)
    assert first == generate(spec, world, binding)
    for row in public_rows(first['operations.connection']):
        expected = live if row['phase'] == 'live' else planned
        assert type(row['fact']) is int
        assert row['fact'] == int(Decimal(str(expected)))


@pytest.mark.parametrize('kind,value,options,error', [
    ('int', 2**31, {}, 'physical type bounds'),
    ('int', -(2**31) - 1, {}, 'physical type bounds'),
    ('long', 2**63, {}, 'physical type bounds'),
    ('long', -(2**63) - 1, {}, 'physical type bounds'),
    ('long', '9007199254740993.1', {}, 'integral'),
    ('long', 'NaN', {}, 'finite'),
    ('long', 'Infinity', {}, 'finite'),
    ('long', 'not-a-number', {}, 'numeric'),
    ('long', True, {}, 'numeric'),
    ('long', 2**53 + 1, {'maximum': 2**53}, 'declared bounds'),
    ('long', -(2**53 + 1), {'minimum': -(2**53)}, 'declared bounds'),
])
def test_integer_choices_fail_before_rounding_or_publication(kind, value, options, error):
    spec, binding, world = scenario(kind, {'live': [value]}, **options)
    assert any(error in problem for problem in validate_effects(spec, binding))
    with pytest.raises(ValueError, match=error):
        generate(spec, world, binding)


@pytest.mark.parametrize('kind,live,planned', [
    ('int', 2**31 - 1, -(2**31)),
    ('long', 2**63 - 1, -(2**63)),
])
def test_exact_integer_choices_survive_delta_publication(spark, tmp_path, kind, live, planned):
    from telco_synthetic_data_framework.engines import oss_engine
    spec, binding, world = scenario(kind, {'live': [live], 'planned': [planned]})
    data = generate(spec, world, binding)
    engine = oss_engine(tmp_path / 'warehouse', spark=spark)
    engine.write(spec, data)
    rows = engine.rows('SELECT phase,fact FROM ' + engine.table_ref('operations.connection'))
    assert len(rows) == world.volumes['operations.connection']['rows']
    assert {r['phase'] for r in rows} == {'live', 'planned'}
    for row in rows:
        assert type(row['fact']) is int
        assert row['fact'] == (live if row['phase'] == 'live' else planned)
