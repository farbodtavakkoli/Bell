"""Optional routed endpoint exclusions preserve unconfigured causal behavior."""
from copy import deepcopy

import pytest

from test_follow_up_values import _fixture, _rows
from telco_synthetic_data_framework.effects import validate_effects
from telco_synthetic_data_framework.generate import generate


def test_routed_endpoint_exclusion_uses_the_declared_parent_path():
    spec, binding, world, data = _fixture()
    before = deepcopy(data)
    assert len(_rows(spec, binding, world, data)) == 1
    binding['effects'][0]['parent_where_not'] = {'owner_id.party_id': ['O1']}
    assert validate_effects(spec, binding) == []
    assert _rows(spec, binding, world, data) == []
    binding['effects'][0]['parent_where_not'] = {'owner_id.party_id': ['O2']}
    assert len(_rows(spec, binding, world, data)) == 1
    assert data == before


def test_null_public_parent_evidence_is_excluded_before_generation():
    spec, binding, world, data = _fixture()
    line = next(table for table in spec['tables'] if table['name'] == 'asset.line')
    line['columns'].append({'name': 'released_at', 'type': 'timestamp', 'nullable': True, 'role': 'other'})
    binding['effects'][0]['parent_where_not'] = {'released_at': [None]}
    assert validate_effects(spec, binding) == []
    assert _rows(spec, binding, world, data) == []
    data['asset.line'][0]['released_at'] = data['work.provision'][0]['completed_at']
    assert len(_rows(spec, binding, world, data)) == 1


@pytest.mark.parametrize('bad', [None, [], True, 1, {}, {'owner_id': []}, {'owner_id': None},
                                      {'owner_id': 'O1'}, {'unknown': ['O1']}, {'owner_id.unknown': ['O1']}])
def test_invalid_endpoint_exclusion_contract_fails_even_when_the_source_has_no_rows(bad):
    spec, binding, world, _ = _fixture()
    binding['effects'][0]['parent_where_not'] = bad
    assert any('parent_where_not' in error for error in validate_effects(spec, binding))
    with pytest.raises(ValueError, match='parent_where_not'):
        generate(spec, world, binding)


def test_parent_exclusions_require_a_declared_explicit_route():
    spec, binding, _, _ = _fixture()
    binding['effects'][0]['parent_where_not'] = {'owner_id': ['O1']}
    binding['effects'][0].pop('via')
    assert any('explicit valid via' in error for error in validate_effects(spec, binding))
