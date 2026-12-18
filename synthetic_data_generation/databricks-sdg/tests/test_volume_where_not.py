from datetime import date

import pytest

from telco_synthetic_data_framework.generate import World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


def _fixture(period=None, parents=40):
    key = f'device_id, {period}' if period else 'record_id'
    extra = f'{period} DATE NOT NULL' if period else 'record_id STRING NOT NULL'
    spec = spec_from_ddl(f'''
        CREATE TABLE inventory.site (site_id STRING PRIMARY KEY);
        CREATE TABLE inventory.token (token_id STRING PRIMARY KEY);
        CREATE TABLE inventory.device (device_id STRING PRIMARY KEY, site_id STRING NOT NULL, token_id STRING,
            FOREIGN KEY(site_id) REFERENCES inventory.site(site_id),
            FOREIGN KEY(token_id) REFERENCES inventory.token(token_id));
        CREATE TABLE activity.observation (device_id STRING NOT NULL, {extra},
            PRIMARY KEY ({key}), FOREIGN KEY(device_id) REFERENCES inventory.device(device_id));
    ''', name='parent_exclusions')
    table = next(t for t in spec['tables'] if t['name'] == 'inventory.device')
    next(c for c in table['columns'] if c['name'] == 'token_id')['null_share'] = .5
    world = World(seed=9, start=date(2026, 1, 1), end=date(2026, 1, 31), customers=parents,
                  volumes={'inventory.site': {'rows': 2}, 'inventory.token': {'rows': 4}, 'inventory.device': {'rows': parents},
                           'activity.observation': {'per': 'inventory.device', 'mean': 2, 'in_window': True,
                                                    'where_not': {'token_id': [None]}}})
    return spec, world


@pytest.mark.parametrize('period', [None, 'usage_date', 'billing_month'])
def test_exclusions_apply_to_events_daily_and_monthly_parent_generation(period):
    spec, world = _fixture(period)
    data = generate(spec, world)
    parents = {row['device_id']: row for row in data['inventory.device']}
    assert any(row['token_id'] is None for row in parents.values())
    assert any(row['token_id'] is not None for row in parents.values())
    assert data['activity.observation']
    assert all(parents[row['device_id']]['token_id'] is not None for row in data['activity.observation'])
    assert data == generate(spec, world)


@pytest.mark.parametrize('invalid', [None, False, [], {'missing': [None]}, {'token_id': []},
                                     {'token_id': None}, {'token_id.member': ['x']}])
@pytest.mark.parametrize('parents', [0, 4])
def test_malformed_exclusion_configuration_fails_even_when_no_parents_exist(invalid, parents):
    spec, world = _fixture(parents=parents)
    world.volumes['activity.observation']['where_not'] = invalid
    with pytest.raises(ValueError, match='where_not'):
        generate(spec, world)


def test_empty_exclusions_preserve_unfiltered_generation():
    spec, world = _fixture()
    world.volumes['activity.observation']['where_not'] = {}
    data = generate(spec, world)
    world.volumes['activity.observation'].pop('where_not')
    assert data == generate(spec, world)


def test_exclusions_require_parent_based_volume():
    spec, world = _fixture()
    world.volumes['activity.observation']['rows'] = 4
    with pytest.raises(ValueError, match='parent-based'):
        generate(spec, world)
