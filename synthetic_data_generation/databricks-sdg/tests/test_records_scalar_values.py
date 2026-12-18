from datetime import date, datetime, timezone

import pytest

from telco_synthetic_data_framework.behavior_records import validate_records
from telco_synthetic_data_framework.generate import World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


def fixture():
    spec = spec_from_ddl('''
      CREATE TABLE source.parent (id STRING NOT NULL PRIMARY KEY);
      CREATE TABLE target.record (id STRING NOT NULL PRIMARY KEY,
        parent STRING NOT NULL REFERENCES source.parent(id), amount INT,
        recorded_at TIMESTAMP, measure_date DATE);
    ''', name='record-scalar-values')
    cfg = {'kind': 'records', 'table': 'target.record', 'parent': 'source.parent',
           'fields': {}, 'needs': ['source.parent']}
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1,
                  volumes={'source.parent': {'rows': 1}, 'target.record': {'per': 'source.parent', 'mean': 0}})
    return spec, cfg, world


@pytest.mark.parametrize('bounds', [[1.9, 1.9], [1, 2.5], [-1.9, 2], [-1, -.1]])
def test_fractional_integer_endpoints_fail_before_generation(bounds):
    spec, cfg, world = fixture()
    cfg['numeric_ranges'] = {'amount': bounds}
    assert any('integral endpoints' in error for error in validate_records(spec, {}, cfg, 'cfg'))
    with pytest.raises(ValueError, match='integral endpoints'):
        generate(spec, world, {'concepts': {}, 'behaviors': [cfg]})


def test_integral_float_bounds_still_generate_integer_values_within_the_interval():
    spec, cfg, world = fixture()
    cfg.update(repeat=20, numeric_ranges={'amount': [1.0, 2.0]})
    assert not validate_records(spec, {}, cfg, 'cfg')
    data = generate(spec, world, {'concepts': {}, 'behaviors': [cfg]})
    assert len(data['target.record']) == 20
    assert all(type(row['amount']) is int and 1 <= row['amount'] <= 2 for row in data['target.record'])


@pytest.mark.parametrize('value,expected', [
    ('2026-01-08T08:30:00', datetime(2026, 1, 8, 8, 30)),
    ('2026-01-08T08:30:00Z', datetime(2026, 1, 8, 8, 30)),
    ('2026-01-08T08:30:00+02:00', datetime(2026, 1, 8, 6, 30)),
    ('2026-01-08', datetime(2026, 1, 8)),
    (date(2026, 1, 8), datetime(2026, 1, 8)),
    (datetime(2026, 1, 8, 8, 30, tzinfo=timezone.utc), datetime(2026, 1, 8, 8, 30)),
])
def test_timestamp_presets_decode_json_and_native_values_to_utc(value, expected):
    spec, cfg, world = fixture()
    cfg['preset'] = {'recorded_at': value}
    assert not validate_records(spec, {}, cfg, 'cfg')
    data = generate(spec, world, {'concepts': {}, 'behaviors': [cfg]})
    assert data['target.record'][0]['recorded_at'] == expected
    assert data == generate(spec, world, {'concepts': {}, 'behaviors': [cfg]})


@pytest.mark.parametrize('value', ['2026-01-08', date(2026, 1, 8), datetime(2026, 1, 8, 8, 30)])
def test_date_presets_decode_json_and_native_values(value):
    spec, cfg, world = fixture()
    cfg['preset'] = {'measure_date': value}
    assert not validate_records(spec, {}, cfg, 'cfg')
    data = generate(spec, world, {'concepts': {}, 'behaviors': [cfg]})
    assert data['target.record'][0]['measure_date'] == date(2026, 1, 8)


@pytest.mark.parametrize('value', [True, 12, {}, [], 'invalid', '2026-99-01', '2026-01-01T25:00:00'])
@pytest.mark.parametrize('column', ['recorded_at', 'measure_date'])
def test_invalid_temporal_presets_fail_validation_instead_of_generation_type_errors(column, value):
    spec, cfg, world = fixture()
    cfg['preset'] = {column: value}
    assert any('incompatible records preset type' in error for error in validate_records(spec, {}, cfg, 'cfg'))
    with pytest.raises(ValueError, match='incompatible records preset type'):
        generate(spec, world, {'concepts': {}, 'behaviors': [cfg]})


@pytest.mark.parametrize('option', ['variants', 'rules'])
def test_temporal_values_from_variants_and_rules_are_also_decoded(option):
    spec, cfg, world = fixture()
    value = {'recorded_at': '2026-01-08T08:30:00+02:00', 'measure_date': '2026-01-08'}
    cfg[option] = [value] if option == 'variants' else [{'where': {}, 'preset': value}]
    assert not validate_records(spec, {}, cfg, 'cfg')
    row = generate(spec, world, {'concepts': {}, 'behaviors': [cfg]})['target.record'][0]
    assert row['recorded_at'] == datetime(2026, 1, 8, 6, 30)
    assert row['measure_date'] == date(2026, 1, 8)
