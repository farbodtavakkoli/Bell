"""Person and organization detail rows partition their declared party kinds."""
from copy import deepcopy
from datetime import date
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.generate import World, generate


EXAMPLE = Path(__file__).resolve().parents[1] / 'examples/sid_telco_template/schema_spec.json'


def fixture(seed, renamed=False, single_kind=False):
    saved = json.loads(EXAMPLE.read_text())
    names = ['commercial.party', 'commercial.individual', 'commercial.organization']
    spec = {'name': 'party-kind-partition', 'tables': [
        deepcopy(table) for table in saved['tables'] if table['name'] in names]}
    volumes = {name: deepcopy(value) for name, value in saved['generation']['volumes'].items()
               if name in names}
    volumes[names[0]] = {'rows': 80, 'age_days': [1000, 1200]}
    if single_kind:
        column = next(column for column in spec['tables'][0]['columns'] if column['name'] == 'party_type')
        column['value_weights'] = {'individual': 1, 'organization': 0}
    if renamed:
        mapping = dict(zip(names, ['crm.entity', 'crm.person_detail', 'crm.company_detail']))
        columns = {'party_id': 'entity_key', 'party_type': 'entity_kind'}
        for table in spec['tables']:
            table['name'] = mapping[table['name']]
            for column in table['columns']:
                column['name'] = columns.get(column['name'], column['name'])
            table['primary_key'] = [columns.get(key, key) for key in table['primary_key']]
            for foreign_key in table.get('foreign_keys', []):
                foreign_key['references_table'] = mapping[foreign_key['references_table']]
                for field in ['columns', 'references_columns']:
                    foreign_key[field] = [columns.get(key, key) for key in foreign_key[field]]
        updated = {}
        for name, volume in volumes.items():
            if 'per' in volume:
                volume['per'] = mapping[volume['per']]
            if 'via' in volume:
                volume['via'] = [columns.get(key, key) for key in volume['via']]
            if 'where' in volume:
                volume['where'] = {columns.get(key, key): value for key, value in volume['where'].items()}
            updated[mapping[name]] = volume
        volumes = updated
        names = [mapping[name] for name in names]
    world = World(seed=seed, start=date(2026, 1, 1), end=date(2026, 3, 31),
                  customers=80, volumes=volumes)
    return spec, world, names, ('entity_key', 'entity_kind') if renamed else ('party_id', 'party_type')


@pytest.mark.parametrize('seed', [7, 11, 23])
@pytest.mark.parametrize('renamed', [False, True])
def test_party_details_are_complete_disjoint_and_type_correct(seed, renamed):
    spec, world, names, (key, kind) = fixture(seed, renamed)
    data = generate(spec, world)
    parties = {row[key]: row for row in data[names[0]]}
    people = {row[key] for row in data[names[1]]}
    organizations = {row[key] for row in data[names[2]]}
    assert len(parties) == 80
    assert people and organizations
    assert not people & organizations
    assert people | organizations == set(parties)
    assert all(parties[identifier][kind] == 'individual' for identifier in people)
    assert all(parties[identifier][kind] == 'organization' for identifier in organizations)
    assert len(people) == len(data[names[1]])
    assert len(organizations) == len(data[names[2]])
    assert data == generate(spec, world)


@pytest.mark.parametrize('renamed', [False, True])
def test_absent_party_kind_does_not_create_incompatible_detail_rows(renamed):
    spec, world, names, _ = fixture(7, renamed, single_kind=True)
    data = generate(spec, world)
    assert len(data[names[1]]) == len(data[names[0]]) == 80
    assert data[names[2]] == []
