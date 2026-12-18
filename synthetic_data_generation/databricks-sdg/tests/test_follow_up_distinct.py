"""Canonical physical events retain real provenance and one group-level draw."""
from copy import deepcopy
from datetime import datetime

import pytest

from test_follow_up_values import _fixture, _row, _rows
from telco_synthetic_data_framework.effects import validate_effects
from telco_synthetic_data_framework.generate import KeyedRandom, generate


def configuration():
    spec, binding, world, data = _fixture()
    effect = binding['effects'][0]
    effect.update(distinct_by=['number_id'], order_by=['completed_at'])
    data['asset.line'].append(_row(line_id='L3', owner_id='O1', number_id='N1'))
    def item(key, line, day):
        end = datetime(2026, 1, day)
        return _row(provision_id=key, line_id=line, score=4.5, completed_at=end, __end=end)
    data['work.provision'] = [item('Z-late', 'L1', 18), item('B-first', 'L3', 10),
                              item('A-first', 'L1', 10), item('C-other', 'L2', 11),
                              item('D-repeated-add', 'L3', 20)]
    return spec, binding, world, data


def test_shared_physical_resource_has_one_actual_earliest_completion_with_stable_tie_break():
    spec, binding, world, data = configuration()
    assert validate_effects(spec, binding) == []
    before = deepcopy(data)
    rows = _rows(spec, binding, world, data)
    assert len(rows) == 2
    first = next(row for row in rows if row['__preset']['number_id'] == 'N1')
    assert first['__preset']['provision_id'] == 'A-first'
    assert first['__parent']['line_id'] == 'L1'
    assert first['__preset']['completed_at'] == datetime(2026, 1, 10)
    assert first['__start'] == datetime(2026, 1, 9)
    assert data == before


def test_canonical_event_and_draw_are_independent_of_source_and_parent_row_order():
    spec, binding, world, data = configuration()
    binding['effects'][0]['after_hours'] = [-48, -2]
    rows = _rows(spec, binding, world, data)
    data['work.provision'].reverse()
    data['asset.line'].reverse()
    assert _rows(spec, binding, world, data) == rows


def test_group_share_is_one_draw_and_repeated_later_adds_cannot_increase_it():
    spec, binding, world, data = configuration()
    effect = binding['effects'][0]
    effect['share'] = .25
    all_rows = _rows(spec, binding, world, data)
    expected = {number for number in ['N1', 'N2']
                if KeyedRandom(world.seed).uniform('effect-distinct', 0, (number,)) < .25}
    assert {row['__preset']['number_id'] for row in all_rows} == expected
    data['work.provision'] = [row for row in data['work.provision']
                              if row['provision_id'] in {'A-first', 'C-other'}]
    assert _rows(spec, binding, world, data) == all_rows


def test_lifecycle_ineligible_earliest_source_is_not_used_as_provenance():
    spec, binding, world, data = configuration()
    data['work.provision'].append(_row(provision_id='0-invalid', line_id='L1', score=4.5,
        completed_at=datetime(2026, 1, 1), __end=datetime(2026, 1, 1)))
    rows = _rows(spec, binding, world, data)
    assert next(row for row in rows if row['__preset']['number_id'] == 'N1')['__preset']['provision_id'] == 'A-first'


def test_unconfigured_effect_preserves_distinct_causal_rows_instead_of_global_deduplication():
    spec, binding, world, data = configuration()
    binding['effects'][0].pop('distinct_by')
    binding['effects'][0].pop('order_by')
    rows = _rows(spec, binding, world, data)
    assert len(rows) == 5
    assert len({row['__preset']['provision_id'] for row in rows}) == 5


@pytest.mark.parametrize('patch,message', [
    ({'distinct_by': None}, 'nonempty unique list'),
    ({'distinct_by': []}, 'nonempty unique list'),
    ({'distinct_by': 'number_id'}, 'nonempty unique list'),
    ({'distinct_by': [['number_id']]}, 'nonempty unique list'),
    ({'distinct_by': ['number_id', 'number_id']}, 'nonempty unique list'),
    ({'distinct_by': ['transfer_id']}, 'copied scalar'),
    ({'distinct_by': ['missing']}, 'copied scalar'),
    ({'order_by': None}, 'nonempty unique list'),
    ({'order_by': ['provision_id']}, 'copied scalar'),
])
def test_invalid_group_contract_is_rejected_before_generation(patch, message):
    spec, binding, world, _ = configuration()
    binding['effects'][0].update(patch)
    assert any(message in error for error in validate_effects(spec, binding))
    with pytest.raises(ValueError, match=message):
        generate(spec, world, binding)


def test_order_without_group_and_group_without_route_are_rejected():
    spec, binding, _, _ = configuration()
    binding['effects'][0].pop('distinct_by')
    assert any('order_by requires distinct_by' in error for error in validate_effects(spec, binding))
    binding['effects'][0]['distinct_by'] = ['number_id']
    binding['effects'][0].pop('via')
    assert any('explicit via' in error for error in validate_effects(spec, binding))


@pytest.mark.parametrize('table,column', [('work.provision', 'provision_id'), ('asset.line', 'line_id')])
@pytest.mark.parametrize('bad', ['null', 'duplicate'])
def test_missing_or_ambiguous_causal_identity_fails_before_output(table, column, bad):
    spec, binding, world, data = configuration()
    if bad == 'null':
        data[table][0][column] = None
    else:
        data[table].append(deepcopy(data[table][0]))
    before = deepcopy(data)
    with pytest.raises(ValueError, match='primary keys'):
        _rows(spec, binding, world, data)
    assert data == before


def test_nullable_copied_group_value_is_an_error_instead_of_a_shared_null_group():
    spec, binding, world, data = configuration()
    binding['effects'][0]['distinct_by'] = ['score']
    data['work.provision'][0]['score'] = None
    with pytest.raises(ValueError, match='nonnull finite'):
        _rows(spec, binding, world, data)


def test_both_source_and_parent_need_declared_primary_keys():
    spec, binding, _, _ = configuration()
    for table in spec['tables']:
        if table['name'] in {'work.provision', 'asset.line'}:
            table['primary_key'] = []
    assert sum('source and parent primary keys' in error for error in validate_effects(spec, binding)) == 2
