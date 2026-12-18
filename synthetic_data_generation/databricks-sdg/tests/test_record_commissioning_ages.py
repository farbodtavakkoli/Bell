"""Dated assets have their own commissioning history inside undated geography."""
from collections import Counter
from copy import deepcopy
from datetime import date, datetime, timedelta
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.behavior_records import build_records, validate_records
from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.generate import KeyedRandom, World, draft_volumes, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec


def fixture():
    spec = complete_spec(spec_from_ddl('''
      CREATE TABLE ref.market (id STRING PRIMARY KEY, label STRING NOT NULL);
      CREATE TABLE plant.site (id STRING PRIMARY KEY, market STRING NOT NULL REFERENCES ref.market(id),
        commissioned DATE NOT NULL, retired TIMESTAMP);
      CREATE TABLE plant.shelter (id STRING PRIMARY KEY, site STRING NOT NULL REFERENCES plant.site(id),
        valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
    ''', name='asset_commissioning'))
    for table in spec['tables']:
        for column in table['columns']:
            if column['name'] in {'commissioned', 'valid_from'}:
                column['role'] = 'start_time'
            elif column['name'] in {'retired', 'valid_to'}:
                column['role'] = 'end_time'
    site = {'kind': 'records', 'table': 'plant.site', 'parent': 'ref.market',
            'needs': ['ref.market'], 'fields': {'start': 'commissioned'},
            'lifetime': 'event', 'age_days': [2500, 7000], 'repeat': 2}
    shelter = {'kind': 'records', 'table': 'plant.shelter', 'parent': 'plant.site',
               'needs': ['plant.site'], 'fields': {'start': 'valid_from', 'end': 'valid_to'},
               'lifetime': 'inherit'}
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=3,
                  history_years=6, volumes={'ref.market': {'rows': 3}})
    return spec, {'concepts': {}, 'behaviors': [site, shelter]}, world


def test_commissioning_dates_replace_geography_sentinel_and_preserve_record_identity():
    spec, binding, world = fixture()
    original = deepcopy(binding)
    original['behaviors'][0].pop('age_days')
    original['behaviors'][0]['lifetime'] = 'inherit'
    original['behaviors'][0]['fields'] = {}
    baseline = generate(spec, world, original)
    assert {row['commissioned'] for row in baseline['plant.site']} == {date(1970, 1, 1)}
    data = generate(spec, world, binding)
    assert {row['__start'] for row in data['ref.market']} == {datetime(1970, 1, 1)}
    counts = Counter(row['market'] for row in data['plant.site'])
    assert len(counts) == 3 and set(counts.values()) == {2}
    starts = {row['commissioned'] for row in data['plant.site']}
    assert len(starts) > 1
    assert all(world.start - timedelta(days=7000) <= start <= world.start - timedelta(days=2500)
               for start in starts)
    assert all(start < world.start - timedelta(days=365 * world.history_years) for start in starts)
    sites = {row['id']: row for row in data['plant.site']}
    for row in data['plant.shelter']:
        site = sites[row['site']]
        assert row['valid_from'] == row['__start'] == site['__start']
        assert row['valid_from'].date() == site['commissioned']
        assert row['valid_to'] is None
    for name in data:
        assert {row['id'] for row in data[name]} == {row['id'] for row in baseline[name]}
    assert data == generate(spec, world, binding)


@pytest.mark.parametrize('end', [datetime(2020, 1, 5), datetime(2020, 1, 5, 12)])
def test_sampled_start_days_stay_strictly_inside_actual_parent_interval(end):
    spec, binding, world = fixture()
    cfg = binding['behaviors'][0]
    cfg.update(age_days=[0, 7000], repeat=30)
    parent = {'id': 'market', 'label': 'market', '__start': datetime(2020, 1, 2, 12), '__end': end}
    data = {'ref.market': [parent]}
    rows = build_records(Behaviors(spec, {}, None), cfg, data, world, KeyedRandom(5))
    assert len(rows) == 30
    assert all(parent['__start'] <= row['__start'] < end for row in rows)
    assert all(row['__start'].time() == datetime.min.time() for row in rows)
    assert min(row['__start'] for row in rows) >= datetime(2020, 1, 3)


def test_empty_requested_parent_overlap_is_suppressed_without_moving_the_window():
    spec, binding, world = fixture()
    cfg = binding['behaviors'][0]
    parent = {'id': 'market', 'label': 'market', '__start': datetime(2025, 1, 1), '__end': None}
    assert build_records(Behaviors(spec, {}, None), cfg, {'ref.market': [parent]}, world, KeyedRandom(5)) == []


def test_fixed_age_retains_calendar_day_and_required_reference_eligibility():
    spec, binding, world = fixture()
    cfg = binding['behaviors'][0]
    cfg['age_days'] = [3000, 3000]
    data = generate(spec, world, binding)
    assert {row['commissioned'] for row in data['plant.site']} == {world.start - timedelta(days=3000)}
    # A required mapped reference that begins later cannot be borrowed or backdated.
    spec['tables'][1]['columns'].append({'name': 'other', 'type': 'string', 'nullable': False, 'role': 'foreign_key'})
    spec['tables'][1]['foreign_keys'].append({'columns': ['other'], 'references_table': 'plant.shelter', 'references_columns': ['id']})
    cfg.update(needs=['ref.market', 'plant.shelter'], reference_choices={'other': {'table': 'plant.shelter', 'required': True}})
    parents = {'ref.market': [{'id': 'm', 'label': 'm', '__start': datetime(1970, 1, 1), '__end': None}],
               'plant.shelter': [{'id': 'new', 'valid_from': datetime(2025, 1, 1),
                                 '__start': datetime(2025, 1, 1), '__end': None}]}
    assert build_records(Behaviors(spec, {}, None), cfg, parents, world, KeyedRandom(5)) == []


@pytest.mark.parametrize('ages', [None, [], [1], [1, 2, 3], [-1, 2], [2, 1], [True, 2], [1.5, 2]])
def test_invalid_age_ranges_are_rejected(ages):
    spec, binding, _ = fixture()
    cfg = binding['behaviors'][0]
    cfg['age_days'] = ages
    assert any('ordered nonnegative integer' in error for error in validate_records(spec, binding, cfg, 'cfg'))


@pytest.mark.parametrize('change', [
    lambda cfg: cfg.update(lifetime='inherit'),
    lambda cfg: cfg.update(after_hours=[1, 2]),
    lambda cfg: cfg.update(fields={}),
    lambda cfg: cfg.update(fields={'start': 'market'}),
    lambda cfg: cfg.update(preset={'commissioned': '2015-01-01'}),
    lambda cfg: cfg.update(variants=[{'commissioned': '2015-01-01'}]),
    lambda cfg: cfg.update(rules=[{'where': {}, 'preset': {'commissioned': '2015-01-01'}}]),
])
def test_ambiguous_start_ownership_is_rejected(change):
    spec, binding, _ = fixture()
    cfg = binding['behaviors'][0]
    change(cfg)
    assert validate_records(spec, binding, cfg, 'cfg')


def test_sid_inventory_recipe_has_four_ports_on_its_own_equipment_line_cards():
    path = Path(__file__).resolve().parents[1] / 'examples/sid_telco_template/schema_spec.json'
    spec = json.loads(path.read_text())
    names = {table['name'] for table in spec['tables'] if table['name'].startswith('network.')
             and table['name'] != 'network.ont'
             and any(column['name'] == 'valid_from' for column in table['columns'])}
    names.update({'reference.geographic_area', 'network.site', 'network.radio_cell',
                  'network.access_node', 'network.resource_specification'})
    spec['tables'] = [table for table in spec['tables'] if table['name'] in names]
    defaults = spec['generation']['binding']
    binding = {'concepts': {},
               'behaviors': [cfg for cfg in defaults['behaviors'] if cfg['table'] in names],
               'effects': [effect for effect in defaults.get('effects', []) if effect.get('table') in names]}
    volumes = {name: value for name, value in draft_volumes(spec, 4).items() if name in names}
    volumes['reference.geographic_area'] = {'rows': 4}
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=4, volumes=volumes)
    data = generate(spec, world, binding)
    assert len(data['network.site']) == 8
    counts = Counter(row['equipment_id'] for row in data['network.port'])
    equipment = {row['equipment_id']: row for row in data['network.equipment']}
    assert set(counts) == set(equipment) and set(counts.values()) == {4}
    cards = {row['card_id']: row for row in data['network.card']}
    slots = {row['slot_id']: row for row in data['network.slot']}
    shelves = {row['shelf_id']: row for row in data['network.shelf']}
    access = {row['access_node_id']: row for row in data['network.access_node']}
    for row in data['network.port']:
        card = cards[row['card_id']]
        assert card['card_type'] == 'line_card'
        assert shelves[slots[card['slot_id']]['shelf_id']]['equipment_id'] == row['equipment_id']
        if row['access_node_id'] is not None:
            assert access[row['access_node_id']]['equipment_id'] == row['equipment_id']
        assert row['__start'] == card['__start'] == equipment[row['equipment_id']]['__start']
        assert row['__start'].year > 1970
    assert data == generate(spec, world, binding)
