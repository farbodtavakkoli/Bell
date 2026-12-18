from copy import deepcopy
from datetime import date, datetime, timedelta

import pytest

from telco_synthetic_data_framework.behavior_records import build_records, validate_records
from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.generate import KeyedRandom, World
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


def configuration():
    spec = spec_from_ddl('''
        CREATE TABLE org.unit (unit_key STRING NOT NULL PRIMARY KEY, group_key STRING);
        CREATE TABLE org.edge (edge_key STRING NOT NULL PRIMARY KEY,
            descendant STRING NOT NULL REFERENCES org.unit(unit_key),
            ancestor STRING NOT NULL REFERENCES org.unit(unit_key));
    ''', name='mapped-forest')
    cfg = {'kind': 'records', 'table': 'org.edge', 'parent': 'org.unit',
           'parent_column': 'descendant', 'fields': {}, 'needs': ['org.unit'],
           'lifetime': 'inherit', 'reference_choices': {
               'ancestor': {'table': 'org.unit', 'match': {'group_key': 'group_key'},
                            'earlier_only': True, 'required': True}}}
    start = datetime(2020, 1, 1)
    data = {'org.unit': [
        {'unit_key': f'{group}{i}', 'group_key': group,
         '__start': start + timedelta(days=i if group == 'b' else 0), '__end': None}
        for group, count in [('a', 5), ('b', 4), ('single', 1)] for i in range(count)]}
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1, volumes={})
    return spec, cfg, data, world


def test_mapped_hierarchy_has_no_self_links_cycles_or_cross_group_edges():
    spec, cfg, data, world = configuration()
    assert not validate_records(spec, {}, cfg, 'cfg')
    nodes = {row['unit_key']: row for row in data['org.unit']}
    reference = None
    for seed in [1, 7, 23]:
        rows = build_records(Behaviors(spec, {}, None), cfg, data, world, KeyedRandom(seed))
        pairs = {row['__preset']['descendant']: row['__preset']['ancestor'] for row in rows}
        assert len(pairs) == 7
        for child, parent in pairs.items():
            assert nodes[parent]['group_key'] == nodes[child]['group_key']
            assert (nodes[parent]['__start'], parent) < (nodes[child]['__start'], child)
            seen, node = set(), child
            while node in pairs:
                assert node not in seen
                seen.add(node)
                node = pairs[node]
        if seed == 7:
            reference = pairs
    data['org.unit'].reverse()
    repeated = build_records(Behaviors(spec, {}, None), cfg, data, world, KeyedRandom(7))
    assert {row['__preset']['descendant']: row['__preset']['ancestor'] for row in repeated} == reference


def test_preceding_reference_must_cover_the_child_lifetime():
    spec, cfg, data, world = configuration()
    data['org.unit'] = [row for row in data['org.unit'] if row['group_key'] == 'b']
    data['org.unit'][0]['__end'] = datetime(2020, 1, 2)
    rows = build_records(Behaviors(spec, {}, None), cfg, data, world, KeyedRandom(7))
    pairs = {row['__preset']['descendant']: row['__preset']['ancestor'] for row in rows}
    assert 'b0' not in pairs and 'b1' not in pairs
    assert set(pairs) == {'b2', 'b3'}
    assert set(pairs.values()) <= {'b1', 'b2'}


@pytest.mark.parametrize('value', [1, 'true', None, []])
def test_earlier_only_requires_a_boolean(value):
    spec, cfg, _, _ = configuration()
    cfg['reference_choices']['ancestor']['earlier_only'] = value
    assert any('earlier_only must be boolean' in error for error in validate_records(spec, {}, cfg, 'cfg'))


def test_earlier_only_requires_the_same_parent_table():
    spec, cfg, _, _ = configuration()
    other = deepcopy(spec['tables'][0])
    other['name'] = 'org.other'
    spec['tables'].append(other)
    cfg['needs'].append('org.other')
    cfg['reference_choices']['ancestor']['table'] = 'org.other'
    edge = next(t for t in spec['tables'] if t['name'] == 'org.edge')
    next(f for f in edge['foreign_keys'] if f['columns'] == ['ancestor'])['references_table'] = 'org.other'
    assert any('earlier_only requires the parent table' in error for error in validate_records(spec, {}, cfg, 'cfg'))


def test_expanded_hierarchy_rejects_unsupported_earlier_only_selection():
    spec, cfg, _, _ = configuration()
    cfg['expand_choice'] = 'ancestor'
    assert any('expand_choice cannot select an earlier_only reference' in error
               for error in validate_records(spec, {}, cfg, 'cfg'))
    cfg['reference_choices']['ancestor']['earlier_only'] = False
    assert not validate_records(spec, {}, cfg, 'cfg')
