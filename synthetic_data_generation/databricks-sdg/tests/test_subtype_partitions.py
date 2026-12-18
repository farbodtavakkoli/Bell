from copy import deepcopy
from datetime import date
import sqlite3

import pytest

from telco_synthetic_data_framework.controls import compile_checks
from telco_synthetic_data_framework.generate import World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.subtype_partitions import validate, SubtypePartitions


def fixture():
    spec = spec_from_ddl('''CREATE TABLE party (id TEXT PRIMARY KEY);
        CREATE TABLE person (id TEXT PRIMARY KEY REFERENCES party(id), name TEXT);
        CREATE TABLE organization (id TEXT PRIMARY KEY REFERENCES party(id), name TEXT);''', name='partition')
    binding = {'concepts': {}, 'subtype_partitions': [{'parent': 'party', 'key': 'id', 'types': [
        {'table': 'person', 'column': 'id', 'weight': 3},
        {'table': 'organization', 'column': 'id', 'weight': 1}]}]}
    world = World(29, date(2026, 1, 1), date(2026, 3, 31), 100,
                  {'party': {'rows': 100}, 'person': {'rows': 2}, 'organization': {'rows': 2}})
    return spec, binding, world


def test_partition_covers_every_actual_parent_once_and_preserves_keys():
    spec, binding, world = fixture()
    data = generate(spec, world, binding)
    persons = {r['id'] for r in data['person']}
    organizations = {r['id'] for r in data['organization']}
    assert persons | organizations == {r['id'] for r in data['party']}
    assert not persons & organizations
    assert 55 <= len(persons) <= 90
    assert data == generate(spec, world, binding)


def test_compiled_partition_check_rejects_missing_and_overlapping_subtypes():
    spec, binding, _ = fixture()
    check = next(c for c in compile_checks(spec, lambda n: n, binding=binding) if c['kind'] == 'subtype_partition')
    db = sqlite3.connect(':memory:')
    for name in ['party', 'person', 'organization']:
        db.execute(f'CREATE TABLE {name} (id TEXT)')
    db.executemany('INSERT INTO party VALUES (?)', [('a',), ('b',), ('c',)])
    db.executemany('INSERT INTO person VALUES (?)', [('a',), ('b',)])
    db.execute("INSERT INTO organization VALUES ('b')")
    assert db.execute(check['sql']).fetchone()[0] == 2
    db.execute("DELETE FROM organization WHERE id='b'")
    db.execute("INSERT INTO organization VALUES ('c')")
    assert db.execute(check['sql']).fetchone()[0] == 0


@pytest.mark.parametrize('mutation', ['bad_weight', 'bad_key', 'competing', 'additional_required'])
def test_invalid_partition_fails_before_generation(mutation):
    spec, binding, world = fixture()
    if mutation == 'bad_weight':
        binding['subtype_partitions'][0]['types'][0]['weight'] = 0
    elif mutation == 'bad_key':
        binding['subtype_partitions'][0]['key'] = 'missing'
    elif mutation == 'competing':
        binding['concepts']['customer'] = {'table': 'person', 'columns': {'id': 'id'}}
    else:
        spec['tables'][1]['columns'].append({'name': 'extra_id', 'type': 'string', 'nullable': False})
        spec['tables'][1]['foreign_keys'].append({'columns': ['extra_id'], 'references_table': 'organization',
                                                 'references_columns': ['id']})
    assert validate(spec, binding)
    with pytest.raises(ValueError, match='subtype_partitions'):
        generate(spec, world, binding)


def filtered_fixture():
    spec,binding,world=fixture()
    spec['tables'][0]['columns'].append({'name':'kind','type':'string','nullable':False,
                                       'allowed_values':['person','business'],'role':'category'})
    first,second=binding['subtype_partitions'][0]['types']
    first['where']={'kind':['person']}
    second['where']={'kind':['business']}
    return spec,binding,world


def test_parent_filters_assign_only_compatible_subtypes():
    spec,binding,world=filtered_fixture()
    data=generate(spec,world,binding)
    parents={row['id']:row for row in data['party']}
    assert data['person'] and data['organization']
    assert all(parents[row['id']]['kind']=='person' for row in data['person'])
    assert all(parents[row['id']]['kind']=='business' for row in data['organization'])
    assert data==generate(spec,world,binding)


def test_uncovered_parent_fails_without_random_fallback():
    spec,binding,world=filtered_fixture()
    spec['tables'][0]['columns'][-1]['allowed_values']=['unknown']
    with pytest.raises(ValueError,match='no eligible subtype'):generate(spec,world,binding)


@pytest.mark.parametrize('where',[{'missing':['x']},{'kind':[]},{'kind':[{}]},{'kind':[float('nan')]},[]])
def test_invalid_parent_filters_fail_validation(where):
    spec,binding,world=filtered_fixture()
    binding['subtype_partitions'][0]['types'][0]['where']=where
    assert validate(spec,binding)
    with pytest.raises(ValueError,match='subtype where'):generate(spec,world,binding)


def test_later_parent_change_is_rejected_by_readback():
    spec,binding,world=filtered_fixture();data=generate(spec,world,binding)
    identity=data['person'][0]['id']
    next(row for row in data['party'] if row['id']==identity)['kind']='business'
    with pytest.raises(ValueError,match='parent filter'):SubtypePartitions(spec,binding).validate_readback(data)
