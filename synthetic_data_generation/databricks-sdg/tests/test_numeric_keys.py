from datetime import date

import pytest

from telco_synthetic_data_framework.generate import World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import infer_role


def test_role_inference_respects_declared_temporal_and_numeric_types():
    assert infer_role('status_change_reason', 'timestamp') == 'event_time'
    assert infer_role('risk_category', 'int') == 'other'
    assert infer_role('status_change_reason', 'string') == 'category'


@pytest.mark.parametrize('kind', ['DOUBLE PRECISION', 'DECIMAL(38,10)', 'DECIMAL(3,2)', 'DECIMAL(2,2)'])
def test_numeric_primary_key_components_remain_numeric_and_deterministic(kind):
    spec = spec_from_ddl(f'CREATE TABLE characteristic (id TEXT, value {kind}, PRIMARY KEY(id,value));',
                         name='numeric_keys', dialect='postgres')
    world = World(31, date(2026, 1, 1), date(2026, 3, 31), 20, {'characteristic': {'rows': 20}})
    rows = generate(spec, world)['characteristic']
    assert len(rows) == 20
    assert all(isinstance(row['value'], (int, float)) for row in rows)
    assert len({(row['id'], row['value']) for row in rows}) == 20
    if kind == 'DECIMAL(3,2)':
        assert all(0 <= row['value'] < 10 for row in rows)
    if kind == 'DECIMAL(2,2)':
        assert all(0 <= row['value'] < 1 for row in rows)
    assert rows == generate(spec, world)['characteristic']


@pytest.mark.parametrize('kind', ['int', 'long', 'double'])
@pytest.mark.parametrize('bounds', [
    {'maximum': 10}, {'maximum': -10}, {'minimum': 10**15},
    {'minimum': 1.2, 'maximum': 3.8},
])
def test_numeric_keys_respect_one_sided_and_fractional_bounds(kind, bounds):
    from telco_synthetic_data_framework.generate import _key_value, KeyedRandom
    column = {'name': 'id', 'type': kind, **bounds}
    rng = KeyedRandom(31)
    first = [_key_value(column, rng, i) for i in range(30)]
    assert all(bounds.get('minimum', float('-inf')) <= value <=
               bounds.get('maximum', float('inf')) for value in first)
    assert first == [_key_value(column, rng, i) for i in range(30)]


def test_integer_key_bounds_without_a_representable_value_fail_explicitly():
    from telco_synthetic_data_framework.generate import _key_value, KeyedRandom
    with pytest.raises(ValueError, match='no integer value'):
        _key_value({'name': 'id', 'type': 'int', 'minimum': 1.2, 'maximum': 1.8}, KeyedRandom(31), 0)
