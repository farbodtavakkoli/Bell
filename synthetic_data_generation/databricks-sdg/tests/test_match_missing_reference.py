from copy import deepcopy
from datetime import datetime

import pytest

from telco_synthetic_data_framework.effects import apply_matches, validate_effects
from telco_synthetic_data_framework.generate import KeyedRandom
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.packs import Packs


def fixture():
    spec = spec_from_ddl('''
      CREATE TABLE demo.asset (asset_id STRING NOT NULL PRIMARY KEY, owner_id STRING,
                              valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
      CREATE TABLE demo.connection (connection_id STRING NOT NULL PRIMARY KEY, owner_id STRING,
        asset_id STRING REFERENCES demo.asset(asset_id), started_at TIMESTAMP NOT NULL);
    ''', name='owned-reference')
    effect = {'type': 'match', 'table': 'demo.connection', 'column': 'asset_id',
              'attribute': 'owner_id', 'by': 'demo.connection.owner_id', 'same_value': True}
    before, now = datetime(2025, 1, 1), datetime(2026, 1, 1)
    data = {'demo.asset': [dict(asset_id='A', owner_id='ONE', __start=before, __end=None),
                           dict(asset_id='B', owner_id='TWO', __start=before, __end=None),
                           dict(asset_id='SPARE', owner_id=None, __start=before, __end=None)],
            'demo.connection': [dict(connection_id='C1', owner_id='ONE', asset_id=None, __start=now, __end=None),
                                dict(connection_id='C2', owner_id='ONE', asset_id='B', __start=now, __end=None),
                                dict(connection_id='C3', owner_id='TWO', asset_id='A', __start=now, __end=None)]}
    return spec, effect, data


def apply(spec, effect, data):
    packs = Packs({'concepts': {}, 'effects': [effect]}, spec)
    apply_matches(packs, data, KeyedRandom(9), table='demo.connection')


def test_default_preserves_absent_optional_link_and_matches_existing_links():
    spec, effect, data = fixture()
    assert not validate_effects(spec, {'effects': [effect]})
    apply(spec, effect, data)
    assert [r['asset_id'] for r in data['demo.connection']] == [None, 'A', 'B']


def test_fill_absent_reuses_same_owner_and_never_selects_spare_or_another_owner():
    spec, effect, data = fixture()
    effect.update(fill_absent=True, on_missing='null')
    assert not validate_effects(spec, {'effects': [effect]})
    apply(spec, effect, data)
    assert [r['asset_id'] for r in data['demo.connection']] == ['A', 'A', 'B']


@pytest.mark.parametrize('missing', ['no_owner', 'absent_group', 'expired', 'not_started'])
def test_missing_or_unavailable_allocation_clears_link_instead_of_borrowing(missing):
    spec, effect, data = fixture()
    effect.update(fill_absent=True, on_missing='null')
    row = data['demo.connection'][0]
    row['asset_id'] = 'B'
    if missing == 'no_owner': row['owner_id'] = None
    elif missing == 'absent_group': row['owner_id'] = 'MISSING'
    elif missing == 'expired': data['demo.asset'][0]['__end'] = datetime(2025, 2, 1)
    else: data['demo.asset'][0]['__start'] = datetime(2026, 2, 1)
    apply(spec, effect, data)
    assert row['asset_id'] is None


def test_missing_required_allocation_can_fail_explicitly():
    spec, effect, data = fixture()
    effect.update(fill_absent=True, on_missing='error')
    data['demo.connection'][0]['owner_id'] = 'ABSENT'
    with pytest.raises(ValueError, match='no compatible reference'):
        apply(spec, effect, data)


def test_explicit_missing_policy_rechecks_the_current_matching_reference_lifetime():
    spec, effect, data = fixture()
    effect.update(fill_absent=True, on_missing='null')
    data['demo.connection'][0]['asset_id'] = 'A'
    data['demo.asset'][0]['__end'] = datetime(2025, 2, 1)
    apply(spec, effect, data)
    assert data['demo.connection'][0]['asset_id'] is None


@pytest.mark.parametrize('option,value,fragment', [
    ('fill_absent', 1, 'must be boolean'),
    ('fill_absent', 'yes', 'must be boolean'),
    ('on_missing', 'borrow', 'preserve, null or error'),
    ('on_missing', {}, 'preserve, null or error'),
])
def test_malformed_missing_reference_options_are_rejected(option, value, fragment):
    spec, effect, _ = fixture()
    effect[option] = value
    assert any(fragment in error for error in validate_effects(spec, {'effects': [effect]}))


def test_null_outcome_requires_nullable_fk_and_options_require_attribute():
    spec, effect, _ = fixture()
    effect['on_missing'] = 'null'
    spec['tables'][1]['columns'][2]['nullable'] = False
    assert any('nullable' in error for error in validate_effects(spec, {'effects': [effect]}))
    effect.pop('attribute')
    assert any('attribute match' in error for error in validate_effects(spec, {'effects': [effect]}))


def test_ordinary_match_options_cannot_silently_bypass_history_match_policy():
    spec,effect,_=fixture()
    effect.update(fill_absent=True,history_match={})
    assert any('cannot combine with history_match' in error for error in validate_effects(spec,{'effects':[effect]}))


def test_without_new_options_is_identical_to_explicit_legacy_policy():
    spec, effect, data = fixture()
    expected = deepcopy(data)
    apply(spec, effect, expected)
    apply(spec, {**effect, 'fill_absent': False, 'on_missing': 'preserve'}, data)
    assert data == expected
