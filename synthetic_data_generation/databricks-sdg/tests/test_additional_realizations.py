"""Optional parallel realizations preserve effective coverage and primary choices."""
from copy import deepcopy
from datetime import datetime

import pytest

from telco_synthetic_data_framework.behavior_coverage import validate_coverage
from telco_synthetic_data_framework.behaviors import Behaviors, validate
from telco_synthetic_data_framework.generate import KeyedRandom
from test_geography_candidate import fixture, interval_config


def parallel_fixture():
    spec, data, world = fixture()
    for identifier, area in [('a2', 'a'), ('b2', 'b')]:
        data['source.node'].append(dict(id=identifier, area=area, technology='gpon',
                                        __start=datetime(2025, 1, 1), __end=None))
        data['result.resource'].append(dict(id='r-' + identifier, service='cfs', node=identifier,
                                            kind='fiber', __start=datetime(2025, 1, 1), __end=None))
    cfg = interval_config()
    cfg['source_intervals']['additional_choice'] = dict(share=1, distinct_by='node', where={'kind': ['fiber']})
    return spec, data, world, cfg


def build(spec, data, world, cfg):
    return Behaviors(spec, {}, None)._versions(cfg, data, world, KeyedRandom(5))


def test_parallel_realizations_cover_each_location_with_distinct_compatible_resources():
    spec, data, world, cfg = parallel_fixture()
    assert validate(spec, {'behaviors': [cfg]}) == []
    original = deepcopy(cfg)
    original['source_intervals'].pop('additional_choice')
    primary = build(spec, data, world, original)
    parallel = build(spec, data, world, cfg)
    assert len(parallel) == 4
    assert [row for row in parallel if not row['__i'].endswith('.additional')] == primary
    assert len({row['__i'] for row in parallel}) == 4
    index = {row['id']: row for row in data['result.resource']}
    node_index = {row['id']: row for row in data['source.node']}
    for start, end, area in [(datetime(2025, 1, 1), datetime(2026, 2, 1), 'a'),
                             (datetime(2026, 2, 1), None, 'b')]:
        interval = [row for row in parallel if row['__start'] == start]
        assert len(interval) == 2
        selected = [index[row['__preset']['resource']] for row in interval]
        assert len({row['id'] for row in selected}) == 2
        assert len({row['node'] for row in selected}) == 2
        assert all(node_index[row['node']]['area'] == area and row['kind'] == 'fiber' for row in selected)
        assert all(row['__end'] == end for row in interval)
    data['result.resource'].reverse()
    data['source.location'].reverse()
    assert build(spec, data, world, cfg) == parallel


@pytest.mark.parametrize('change', ['zero_share', 'unmatched_cohort', 'unconstrained_parent'])
def test_inactive_additional_choice_replays_the_single_choice_mapping(change):
    spec, data, world, cfg = parallel_fixture()
    baseline = deepcopy(cfg)
    baseline['source_intervals'].pop('additional_choice')
    if change == 'zero_share':
        cfg['source_intervals']['additional_choice']['share'] = 0
    elif change == 'unmatched_cohort':
        cfg['source_intervals']['additional_choice']['where'] = {'kind': ['dsl']}
    else:
        cfg['source_intervals']['where'] = {'kind': ['dsl']}
        baseline['source_intervals']['where'] = {'kind': ['dsl']}
    assert build(spec, data, world, cfg) == build(spec, data, world, baseline)


@pytest.mark.parametrize('problem', ['same_anchor', 'wrong_family', 'wrong_area', 'ends_early', 'starts_late', 'missing_anchor'])
def test_additional_realization_cannot_bypass_distinctness_compatibility_or_lifetimes(problem):
    spec, data, world, cfg = parallel_fixture()
    alternate = next(row for row in data['result.resource'] if row['id'] == 'r-a2')
    if problem == 'same_anchor':
        alternate['node'] = 'a'
    elif problem == 'wrong_family':
        alternate['kind'] = 'dsl'
    elif problem == 'wrong_area':
        alternate['node'] = 'b2'
    elif problem == 'ends_early':
        alternate['__end'] = datetime(2026, 1, 31)
    elif problem == 'starts_late':
        alternate['__start'] = datetime(2026, 1, 1)
    else:
        alternate['node'] = None
    with pytest.raises(ValueError, match='no distinct additional realization'):
        build(spec, data, world, cfg)


def test_additional_cohort_is_stable_across_location_intervals():
    spec, data, world, cfg = parallel_fixture()
    cfg['source_intervals']['additional_choice']['share'] = .5
    generated = build(spec, data, world, cfg)
    first = [row for row in generated if row['__start'] == datetime(2025, 1, 1)]
    second = [row for row in generated if row['__start'] == datetime(2026, 2, 1)]
    assert len(first) == len(second)
    assert len(first) in {1, 2}


@pytest.mark.parametrize('mutation', [
    lambda extra: extra.clear(),
    lambda extra: extra.update(share=True),
    lambda extra: extra.update(share=-.1),
    lambda extra: extra.update(share=1.1),
    lambda extra: extra.update(share=float('nan')),
    lambda extra: extra.update(share='1'),
    lambda extra: extra.update(distinct_by=[]),
    lambda extra: extra.update(distinct_by='unknown'),
    lambda extra: extra.update(distinct_by='node.unknown'),
    lambda extra: extra.update(where=[]),
    lambda extra: extra.update(where={'kind': []}),
    lambda extra: extra.update(where={'unknown': ['fiber']}),
    lambda extra: extra.update(count=2),
])
def test_invalid_additional_choice_configuration_fails_before_generation(mutation):
    spec, data, world, cfg = parallel_fixture()
    mutation(cfg['source_intervals']['additional_choice'])
    assert validate_coverage(spec, cfg, 'cfg')
    with pytest.raises(ValueError):
        build(spec, data, world, cfg)


@pytest.mark.parametrize('value', [None, [], True, 'extra'])
def test_additional_choice_requires_a_mapping(value):
    spec, data, world, cfg = parallel_fixture()
    cfg['source_intervals']['additional_choice'] = value
    assert validate_coverage(spec, cfg, 'cfg')
    with pytest.raises(ValueError):
        build(spec, data, world, cfg)
