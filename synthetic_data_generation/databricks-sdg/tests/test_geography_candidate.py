"""Coverage expansion and effective geography history for fixed access services."""
from datetime import date, datetime
from copy import deepcopy

import pytest

from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.behaviors import validate
from telco_synthetic_data_framework.behavior_coverage import validate_coverage
from telco_synthetic_data_framework.behavior_records import validate_records
from telco_synthetic_data_framework.generate import KeyedRandom, World
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


def fixture():
    spec = spec_from_ddl('''
        CREATE TABLE source.service (id STRING PRIMARY KEY, kind STRING);
        CREATE TABLE source.node (id STRING PRIMARY KEY, area STRING, technology STRING);
        CREATE TABLE source.location (id STRING PRIMARY KEY, service STRING REFERENCES source.service(id),
            area STRING, valid_from TIMESTAMP, valid_to TIMESTAMP);
        CREATE TABLE result.resource (id STRING PRIMARY KEY, service STRING REFERENCES source.service(id),
            node STRING REFERENCES source.node(id), kind STRING);
        CREATE TABLE result.realization (id STRING PRIMARY KEY, service STRING REFERENCES source.service(id),
            resource STRING REFERENCES result.resource(id), valid_from TIMESTAMP, valid_to TIMESTAMP);
    ''', name='geography-coverage')
    start, move = datetime(2025, 1, 1), datetime(2026, 2, 1)
    def row(identifier, **values):
        return dict(id=identifier, __start=start, __end=None, **values)
    data = {
        'source.service': [row('cfs', kind='fiber')],
        'source.node': [row('a', area='a', technology='gpon'), row('b', area='b', technology='gpon'),
                        row('dsl', area='b', technology='vdsl2')],
        'source.location': [row('l1', service='cfs', area='a', valid_from=start, valid_to=move),
                            row('l2', service='cfs', area='b', valid_from=move, valid_to=None)],
        'result.resource': [row('r1', service='cfs', node='a', kind='fiber'),
                            row('r2', service='cfs', node='b', kind='fiber')],
    }
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1, volumes={})
    return spec, data, world


def interval_config():
    return dict(kind='versions', table='result.realization', parent='source.service',
                choices='result.resource', include_history=True, needs=['source.service','result.resource','source.location'], fields=dict(value='resource', start='valid_from', end='valid_to'),
                choice_matches={'kind': 'kind'}, source_intervals=dict(
                    table='source.location', entity='service', start='valid_from', end='valid_to',
                    value='area', choice='node.area', where={'kind': ['fiber']}))


def test_effective_location_change_selects_local_resources_without_gaps():
    spec, data, world = fixture()
    cfg = interval_config()
    rows = Behaviors(spec, {}, None)._versions(cfg, data, world, KeyedRandom(5))
    assert [row['__preset']['resource'] for row in rows] == ['r1', 'r2']
    assert rows[0]['__end'] == rows[1]['__start'] == datetime(2026, 2, 1)
    assert rows[0]['__start'] == datetime(2025, 1, 1)
    assert rows[1]['__end'] is None


@pytest.mark.parametrize('failure', ['missing_market', 'history_gap', 'history_overlap', 'early_resource_end'])
def test_missing_coverage_fails_instead_of_dropping_customer(failure):
    spec, data, world = fixture()
    if failure == 'missing_market':
        data['result.resource'].pop()
    elif failure == 'history_gap':
        data['source.location'][1]['valid_from'] = datetime(2026, 2, 2)
    elif failure == 'history_overlap':
        data['source.location'][1]['valid_from'] = datetime(2026, 1, 31)
    else:
        data['result.resource'][1]['__end'] = datetime(2026, 3, 1)
    with pytest.raises(ValueError):
        Behaviors(spec, {}, None)._versions(interval_config(), data, world, KeyedRandom(5))


def test_coverage_expansion_uses_all_compatible_nodes_and_unique_keys():
    spec, data, world = fixture()
    cfg = dict(kind='records', table='result.resource', parent='source.service', lifetime='inherit',
               source_paths={'kind': 'kind'}, expand_choice='node', reference_choices={'node': dict(
                   table='source.node', when={'kind': ['fiber']},
                   rules=[dict(where={'kind': ['fiber']}, choice_where={'technology': ['gpon']})])})
    rows = Behaviors(spec, {'behaviors': [cfg]}, None).build('result.resource', data, world, KeyedRandom(5))
    assert {r['__preset']['node'] for r in rows} == {'a', 'b'}
    assert len({r['__i'] for r in rows}) == 2
    data['source.node'] = []
    with pytest.raises(ValueError, match='no coverage choices'):
        Behaviors(spec, {'behaviors': [cfg]}, None).build('result.resource', data, world, KeyedRandom(5))


@pytest.mark.parametrize('missing', ['source_area', 'node_area', 'both_areas', 'both_kinds', 'interval_start'])
def test_missing_values_cannot_establish_coverage(missing):
    spec, data, world = fixture()
    if missing in {'source_area', 'both_areas'}:
        for row in data['source.location']:
            row['area'] = None
    if missing in {'node_area', 'both_areas'}:
        for row in data['source.node']:
            row['area'] = None
    if missing == 'both_kinds':
        data['source.service'][0]['kind'] = None
        for row in data['result.resource']:
            row['kind'] = None
    if missing == 'interval_start':
        data['source.location'][0]['valid_from'] = None
    with pytest.raises(ValueError):
        Behaviors(spec, {}, None)._versions(interval_config(), data, world, KeyedRandom(5))


def test_expansion_cannot_match_two_missing_reference_attributes():
    spec, data, world = fixture()
    data['source.service'][0]['kind'] = None
    data['source.node'][0]['technology'] = None
    cfg = dict(kind='records', table='result.resource', parent='source.service', lifetime='inherit',
               expand_choice='node', reference_choices={'node': dict(table='source.node',
                                                                  match={'technology': 'kind'})})
    with pytest.raises(ValueError, match='no coverage choices'):
        Behaviors(spec, {'behaviors': [cfg]}, None).build('result.resource', data, world, KeyedRandom(5))


@pytest.mark.parametrize('option', ['choice_where', 'choice_rules'])
def test_source_intervals_preserve_choice_filters(option):
    spec, data, world = fixture()
    cfg = interval_config()
    filters = {'node.area': ['b']}
    cfg[option] = filters if option == 'choice_where' else [dict(where={'kind': ['fiber']}, choice_where=filters)]
    assert validate(spec, {'behaviors': [cfg]}) == []
    # The first interval is in market a. A filter permitting only b must fail.
    with pytest.raises(ValueError, match='no compatible realization'):
        Behaviors(spec, {}, None)._versions(cfg, data, world, KeyedRandom(5))
    if option == 'choice_where':
        cfg[option] = {'kind': ['fiber']}
    else:
        cfg[option][0]['where'] = {'kind': ['dsl']}
    assert len(Behaviors(spec, {}, None)._versions(cfg, data, world, KeyedRandom(5))) == 2


@pytest.mark.parametrize('option,value', [
    ('current_column', 'id'), ('exclusive_choices', True),
    ('choice_preferences', [{'choice': 'kind', 'parent': 'kind'}]),
    ('metadata', 'locations'), ('change_share', 0), ('interval_hours', 24), ('unrestricted_share', 0),
])
def test_source_intervals_reject_unsupported_options_before_generation(option, value):
    spec, data, world = fixture()
    cfg = interval_config()
    cfg[option] = value
    assert any('does not support' in error for error in validate(spec, {'behaviors': [cfg]}))
    with pytest.raises(ValueError, match='does not support'):
        Behaviors(spec, {}, None)._versions(cfg, data, world, KeyedRandom(5))


@pytest.mark.parametrize('mutation', [
    lambda c: c.update(choice_matches=[]),
    lambda c: c.update(choice_matches={'unknown': 'kind'}),
    lambda c: c.update(choice_matches={'kind': 'unknown'}),
    lambda c: c.update(source_intervals=[]),
    lambda c: c['source_intervals'].pop('start'),
    lambda c: c['source_intervals'].update(table='unknown.table'),
    lambda c: c['source_intervals'].update(table=[]),
    lambda c: c['source_intervals'].update(entity='area'),
    lambda c: c['source_intervals'].update(start='area'),
    lambda c: c['source_intervals'].update(end='service.kind'),
    lambda c: c['source_intervals'].update(value='valid_from'),
    lambda c: c['source_intervals'].update(choice='unknown'),
    lambda c: c['source_intervals'].update(where=[]),
    lambda c: c['source_intervals'].update(where={'kind': []}),
    lambda c: c['source_intervals'].update(unsupported=True),
    lambda c: c.update(needs=[]),
    lambda c: c.update(include_history=False),
    lambda c: c['fields'].update(value='valid_to'),
    lambda c: c.update(choice_where={'kind': 'fiber'}),
])
def test_malformed_interval_configurations_return_validation_errors(mutation):
    spec, _, _ = fixture()
    cfg = interval_config()
    mutation(cfg)
    assert validate_coverage(spec, cfg, 'cfg')


def expansion_config():
    return dict(kind='records', table='result.resource', parent='source.service', lifetime='inherit',
                needs=['source.node'], expand_choice='node', reference_choices={'node': dict(
                    table='source.node', when={'kind': ['fiber']}, required=False,
                    rules=[dict(where={'kind': ['fiber']}, choice_where={'technology': ['gpon']})])})


@pytest.mark.parametrize('mutation', [
    lambda c: c.update(expand_choice=[]),
    lambda c: c.update(expand_choice='unknown'),
    lambda c: c.update(lifetime='event'),
    lambda c: c.update(preset={'node': 'a'}),
    lambda c: c.update(source_paths={'node': 'id'}),
    lambda c: c.update(variants=[{'node': 'a'}]),
    lambda c: c.update(rules=[dict(where={}, preset={'node': 'a'})]),
    lambda c: c['reference_choices']['node'].update(when=[]),
    lambda c: c['reference_choices']['node'].update(when={'unknown': ['fiber']}),
    lambda c: c['reference_choices']['node'].update(required=True),
    lambda c: c['reference_choices']['node'].update(rules={}),
    lambda c: c['reference_choices']['node'].update(rules=[{}]),
    lambda c: c['reference_choices']['node'].update(rules=[dict(where=[], choice_where={})]),
    lambda c: c['reference_choices']['node'].update(rules=[dict(where={}, choice_where={'unknown': ['gpon']})]),
    lambda c: c.pop('expand_choice'),
])
def test_malformed_expansion_configurations_return_validation_errors(mutation):
    spec, _, _ = fixture()
    cfg = expansion_config()
    mutation(cfg)
    assert validate_records(spec, {}, cfg, 'cfg')


def test_conditional_expansion_nulls_non_access_services_and_is_order_independent():
    spec, data, world = fixture()
    cfg = expansion_config()
    assert not validate_records(spec, {}, cfg, 'cfg')
    first = Behaviors(spec, {'behaviors': [cfg]}, None).build('result.resource', data, world, KeyedRandom(5))
    data['source.node'].reverse()
    second = Behaviors(spec, {'behaviors': [cfg]}, None).build('result.resource', data, world, KeyedRandom(5))
    assert first == second
    data['source.service'][0]['kind'] = 'voip'
    rows = Behaviors(spec, {'behaviors': [cfg]}, None).build('result.resource', data, world, KeyedRandom(5))
    assert len(rows) == 1 and rows[0]['__preset']['node'] is None


def test_strict_choice_matches_cannot_be_bypassed_by_metadata_assignments():
    spec, data, world = fixture()
    cfg = interval_config()
    cfg.pop('source_intervals')
    cfg['metadata'] = 'assigned'
    assert any('explicit metadata' in e for e in validate_coverage(spec, cfg, 'cfg'))
    with pytest.raises(ValueError, match='explicit metadata'):
        Behaviors(spec, {}, None)._versions(cfg, data, world, KeyedRandom(5))


@pytest.mark.parametrize('kind', ['fiber', 'voip'])
def test_zero_duration_service_requires_no_realization_or_location_history(kind):
    spec, data, world = fixture()
    parent = data['source.service'][0]
    parent['kind'] = kind
    parent['__end'] = parent['__start']
    data['source.location'] = []
    assert Behaviors(spec, {}, None)._versions(interval_config(), data, world, KeyedRandom(5)) == []
