from copy import deepcopy
from datetime import date, datetime

import pytest

from telco_synthetic_data_framework.behavior_records import build_records, validate_records
from telco_synthetic_data_framework.behaviors import Behaviors, validate
from telco_synthetic_data_framework.generate import KeyedRandom, World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


def configuration():
    spec = spec_from_ddl('''
      CREATE TABLE inventory.fixed (id STRING NOT NULL PRIMARY KEY, valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
      CREATE TABLE inventory.mobile (id STRING NOT NULL PRIMARY KEY, valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
      CREATE TABLE intent.objective (id STRING NOT NULL PRIMARY KEY,
        fixed_id STRING REFERENCES inventory.fixed(id), mobile_id STRING REFERENCES inventory.mobile(id),
        target DOUBLE, valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
    ''', name='heterogeneous-record-parents')
    for table in spec['tables']:
        table['temporal_order'] = [['valid_from', 'valid_to']]
        for column in table['columns']:
            if column['name'] in {'valid_from', 'valid_to'}:
                column['role'] = 'start_time' if column['name'] == 'valid_from' else 'end_time'
    cfg = {'kind': 'records', 'table': 'intent.objective', 'parent': 'inventory.fixed',
           'parent_column': 'fixed_id', 'fields': {}, 'needs': ['inventory.fixed', 'inventory.mobile'],
           'lifetime': 'inherit', 'preset': {'mobile_id': None}, 'numeric_ranges': {'target': [30, 80]},
           'additional_inputs': [{'parent': 'inventory.mobile', 'parent_column': 'mobile_id',
                                  'preset': {'fixed_id': None}}]}
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1,
                  volumes={'inventory.fixed': {'rows': 5}, 'inventory.mobile': {'rows': 7},
                           'intent.objective': {'per': 'inventory.fixed', 'mean': 0}})
    return spec, cfg, world


def test_generate_preserves_exact_parent_identity_xor_and_lifetime_for_each_input():
    spec, cfg, world = configuration()
    assert not validate_records(spec, {}, cfg, 'cfg')
    assert not validate(spec, {'behaviors': [cfg]})
    data = generate(spec, world, {'concepts': {}, 'behaviors': [cfg]})
    assert len(data['intent.objective']) == 12
    assert len({r['id'] for r in data['intent.objective']}) == 12
    for row in data['intent.objective']:
        assert (row['fixed_id'] is None) != (row['mobile_id'] is None)
        name, key = ('inventory.fixed', 'fixed_id') if row['fixed_id'] else ('inventory.mobile', 'mobile_id')
        parent = next(p for p in data[name] if p['id'] == row[key])
        assert (row['__start'], row['__end'], row['valid_from'], row['valid_to']) == (
            parent['__start'], parent['__end'], parent['valid_from'], parent['valid_to'])
    assert data == generate(spec, world, {'concepts': {}, 'behaviors': [cfg]})


def test_same_identifier_across_different_input_tables_has_independent_keyed_values():
    spec, cfg, world = configuration()
    data = {name: [{'id': 'same', '__start': datetime(2020, 1, 1), '__end': None}]
            for name in ['inventory.fixed', 'inventory.mobile']}
    records = build_records(Behaviors(spec, {}, None), cfg, data, world, KeyedRandom(7))
    assert len({r['__i'] for r in records}) == 2
    assert records[0]['__preset']['target'] != records[1]['__preset']['target']
    assert records[1]['__parent'] is None


def test_alternative_inputs_keep_choice_indexes_separate_and_require_valid_evidence():
    spec, cfg, world = configuration()
    evidence = spec_from_ddl('''CREATE TABLE inventory.evidence (
        id STRING NOT NULL PRIMARY KEY, owner STRING, kind STRING);''', name='evidence')['tables'][0]
    spec['tables'].append(evidence)
    target = next(t for t in spec['tables'] if t['name'] == 'intent.objective')
    target['columns'].append({'name': 'evidence_id', 'type': 'string', 'nullable': True})
    target.setdefault('foreign_keys', []).append({'columns': ['evidence_id'], 'references_table': 'inventory.evidence',
                                                'references_columns': ['id']})
    cfg['needs'].append('inventory.evidence')
    def choice(kind):
        return {'evidence_id': {'table': 'inventory.evidence', 'match': {'owner': 'id'},
                                'where': {'kind': [kind]}, 'required': True}}
    cfg['reference_choices'] = choice('fixed')
    cfg['additional_inputs'][0]['reference_choices'] = choice('mobile')
    start = datetime(2020, 1, 1)
    data = {name: [{'id': 'same', '__start': start, '__end': None}]
            for name in ['inventory.fixed', 'inventory.mobile']}
    data['inventory.evidence'] = [{'id': kind, 'owner': 'same', 'kind': kind, '__start': start, '__end': None}
                                  for kind in ['fixed', 'mobile']]
    assert not validate_records(spec, {}, cfg, 'cfg')
    records = build_records(Behaviors(spec, {}, None), cfg, data, world, KeyedRandom(7))
    assert [r['__preset']['evidence_id'] for r in records] == ['fixed', 'mobile']
    data['inventory.evidence'][1]['__end'] = start
    records = build_records(Behaviors(spec, {}, None), cfg, data, world, KeyedRandom(7))
    assert len(records) == 1 and records[0]['__preset']['mobile_id'] is None


@pytest.mark.parametrize('change,fragment', [
    ({'additional_inputs': {}}, 'must be a list'),
    ({'parent_column': None}, 'explicit primary parent_column'),
    ({'additional_inputs': [{}]}, 'requires parent and parent_column'),
    ({'additional_inputs': [{'parent': 'inventory.fixed', 'parent_column': 'fixed_id'}]}, 'duplicate'),
    ({'additional_inputs': [{'parent': 'inventory.mobile', 'parent_column': 'mobile_id', 'table': 'x'}]}, 'cannot change'),
    ({'needs': ['inventory.fixed']}, 'declared in needs'),
    ({'additional_inputs': [{'parent': 'inventory.mobile', 'parent_column': 'mobile_id'}]}, 'clear inactive'),
    ({'preset': {}}, 'clear inactive'),
    ({'variants': [{'mobile_id': 'borrowed'}]}, 'cannot assign inactive'),
    ({'rules': [{'where': {}, 'preset': {'mobile_id': 'borrowed'}}]}, 'cannot assign inactive'),
])
def test_invalid_inputs_fail_before_generation(change, fragment):
    spec, cfg, _ = configuration()
    cfg.update(deepcopy(change))
    assert any(fragment in e for e in validate_records(spec, {}, cfg, 'cfg'))
