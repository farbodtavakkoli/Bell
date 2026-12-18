"""Owned wrappers preserve normalized identity without sharing contained keys."""
from copy import deepcopy
from datetime import datetime

import pytest

from telco_synthetic_data_framework.contained_references import ContainedReferences
from telco_synthetic_data_framework.generate import KeyedRandom


def inputs():
    def table(name, columns, refs=(), key='id'):
        return {'name': name, 'primary_key': [key],
                'columns': [{'name': c, 'type': 'string', 'nullable': c != key} for c in columns],
                'foreign_keys': [{'columns': [c], 'references_table': t, 'references_columns': ['id']}
                                 for c, t in refs]}
    spec = {'tables': [table('party', ['id']), table('account', ['id']),
        table('event', ['id', 'account_id'], [('account_id', 'account')]),
        table('owner', ['id', 'account_id', 'party_id'], [('account_id', 'account'), ('party_id', 'party')]),
        table('wrapper', ['id', 'party_id', 'role'], [('party_id', 'party')]),
        table('links', ['event_id', 'wrapper_id'], [('event_id', 'event'), ('wrapper_id', 'wrapper')], key='wrapper_id')]}
    cfg = {'parent': 'event', 'table': 'wrapper', 'links': 'links', 'parent_column': 'event_id',
        'reference_column': 'wrapper_id', 'identity_column': 'party_id', 'preset': {'role': 'recipient'},
        'context': {'path': 'account_id', 'association': 'owner', 'owner': 'account_id', 'identity': 'party_id'}}
    at = datetime(2026, 8, 1)
    row = lambda **v: {**v, '__start': at, '__end': None}
    data = {'party': [row(id='P')], 'account': [row(id='A')],
        'owner': [row(id='O', account_id='A', party_id='P')],
        'event': [row(id='E1', account_id='A'), row(id='E2', account_id='A')],
        'wrapper': [row(id='EXISTING', party_id='P', role='customer')], 'links': []}
    return spec, {'contained_references': [cfg]}, data


def test_distinct_events_get_distinct_wrappers_for_the_same_actual_party():
    spec, binding, data = inputs()
    baseline = deepcopy(data['wrapper'])
    planner = ContainedReferences(spec, binding, KeyedRandom(7))
    planner.append(data)
    planner.validate(data)
    assert data['wrapper'][:1] == baseline
    assert len(data['wrapper']) == 3
    assert len({r['wrapper_id'] for r in data['links']}) == 2
    assert {r['party_id'] for r in data['wrapper']} == {'P'}


def test_keys_are_stable_when_source_rows_are_reordered():
    spec, binding, first = inputs()
    second = deepcopy(first)
    second['event'].reverse()
    for data in (first, second):
        planner = ContainedReferences(spec, binding, KeyedRandom(7))
        planner.append(data)
    assert {r['event_id']: r['wrapper_id'] for r in first['links']} == {
        r['event_id']: r['wrapper_id'] for r in second['links']}


@pytest.mark.parametrize('mutation', ['owner', 'wrapper', 'links', 'time', 'duplicate'])
def test_readback_rejects_changes_to_owned_facts(mutation):
    spec, binding, data = inputs()
    planner = ContainedReferences(spec, binding, KeyedRandom(7))
    planner.append(data)
    if mutation == 'owner':
        data['owner'][0]['party_id'] = 'MISSING'
    elif mutation == 'wrapper':
        data['wrapper'][-1]['party_id'] = 'MISSING'
    elif mutation == 'links':
        data['links'][0]['wrapper_id'] = 'EXISTING'
    elif mutation == 'time':
        data['event'][0]['__start'] = datetime(2026, 8, 2)
    else:
        data['wrapper'].append(deepcopy(data['wrapper'][-1]))
    with pytest.raises(ValueError):
        planner.validate(data)


@pytest.mark.parametrize('failure', ['missing', 'ambiguous', 'expired', 'occupied'])
def test_missing_or_ambiguous_identity_never_substitutes_another_party(failure):
    spec, binding, data = inputs()
    if failure == 'missing':
        data['owner'].clear()
    elif failure == 'ambiguous':
        data['party'].append({**data['party'][0], 'id': 'P2'})
        data['owner'].append({**data['owner'][0], 'id': 'O2', 'party_id': 'P2'})
    elif failure == 'expired':
        data['owner'][0]['__end'] = datetime(2026, 8, 1)
    else:
        data['links'].append({'event_id': 'E1', 'wrapper_id': 'EXISTING'})
    with pytest.raises(ValueError):
        ContainedReferences(spec, binding, KeyedRandom(7)).append(data)


@pytest.mark.parametrize('failure', ['context', 'key', 'preset', 'producer', 'identity'])
def test_invalid_mapping_fails_before_generation(failure):
    spec, binding, _ = inputs()
    cfg = binding['contained_references'][0]
    if failure == 'context':
        cfg['context']['owner'] = 'party_id'
    elif failure == 'key':
        spec['tables'][4]['columns'][0]['type'] = 'int'
    elif failure == 'preset':
        cfg['preset'] = {}
    elif failure == 'producer':
        binding['derived'] = {'links': 'SELECT 1'}
    else:
        cfg['identity_column'] = 'role'
    with pytest.raises(ValueError):
        ContainedReferences(spec, binding, KeyedRandom(7))
