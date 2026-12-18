"""Embedded example recipes and ordinary generic fixture compatibility."""
from datetime import date
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.generate import World, draft_volumes, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec

from test_generate import _example_binding

ROOT = Path(__file__).resolve().parents[1]


def recipe_case():
    spec = complete_spec(spec_from_ddl('''
        CREATE TABLE demo.owner (
          owner_id STRING NOT NULL PRIMARY KEY, valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
        CREATE TABLE demo.account (
          account_id STRING NOT NULL PRIMARY KEY, owner_id STRING NOT NULL,
          valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP,
          FOREIGN KEY (owner_id) REFERENCES demo.owner(owner_id));
        CREATE TABLE demo.entry (
          entry_id STRING NOT NULL PRIMARY KEY, account_id STRING NOT NULL, event_at TIMESTAMP NOT NULL,
          FOREIGN KEY (account_id) REFERENCES demo.account(account_id));
    ''', name='embedded-recipe'))
    for table in spec['tables']:
        table['end_share'] = 0
        for column in table['columns']:
            if column['name'] == 'valid_from': column['role'] = 'start_time'
            if column['name'] == 'valid_to': column['role'] = 'end_time'
    spec['generation'] = {'volumes': {
        'demo.owner': {'rows': 3, 'age_days': [1800, 1800]},
        'demo.account': {'per': 'demo.owner', 'via': ['owner_id'], 'mean': 0},
        'demo.entry': {'per': 'demo.account', 'via': ['account_id'], 'in_window': True,
                       'exact': True, 'total': 48}},
        'binding': {'behaviors': [
            {'kind': 'records', 'table': 'demo.account', 'parent': 'demo.owner',
             'parent_column': 'owner_id', 'needs': ['demo.owner'], 'lifetime': 'inherit',
             'fields': {'start': 'valid_from', 'end': 'valid_to'}}]}}
    world = World(seed=11, start=date(2026,1,1), end=date(2026,3,31), customers=3,
                  churn_share=0, volumes=draft_volumes(spec,3))
    return spec, world


def test_embedded_records_recipe_supplies_parents_for_unchanged_exact_total():
    spec, world = recipe_case()
    with pytest.raises(ValueError, match='demo.entry: no eligible parents for exact total 48'):
        generate(spec, world)
    binding = _example_binding(spec)
    data = generate(spec, world, binding)
    assert len(data['demo.owner']) == len(data['demo.account']) == 3
    assert len(data['demo.entry']) == world.volumes['demo.entry']['total'] == 48
    assert world.volumes['demo.account']['mean'] == 0
    assert {row['account_id'] for row in data['demo.entry']} == {row['account_id'] for row in data['demo.account']}
    assert data == generate(spec, world, binding)


@pytest.mark.parametrize('example', ['mobile_operator','cable_operator','fibre_operator',
                                   'sid_convergent_operator','satellite_operator'])
def test_examples_without_embedded_binding_keep_generic_generation(example):
    spec = json.loads((ROOT/'examples'/example/'schema_spec.json').read_text())
    assert _example_binding(spec) is None


@pytest.mark.parametrize('generation', [{}, {'binding': {}}, {'volumes': {}}])
def test_empty_embedded_configuration_keeps_generic_generation(generation):
    assert _example_binding({'generation': generation}) is None
