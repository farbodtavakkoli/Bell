"""Service entities must occupy a positive part of their parent's lifetime."""
from datetime import date, timedelta
import importlib

import pytest

from telco_synthetic_data_framework.generate import World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec


def case(hours, *, seed=5, mean=1):
    spec = complete_spec(spec_from_ddl('''
      CREATE TABLE demo.account (id STRING PRIMARY KEY, kind STRING NOT NULL,
        started TIMESTAMP NOT NULL, ended TIMESTAMP);
      CREATE TABLE demo.service (id STRING PRIMARY KEY,
        account_id STRING NOT NULL REFERENCES demo.account(id),
        started TIMESTAMP NOT NULL, ended TIMESTAMP);
      CREATE TABLE demo.realization (id STRING PRIMARY KEY,
        account_id STRING NOT NULL REFERENCES demo.account(id),
        started TIMESTAMP NOT NULL, ended TIMESTAMP);
    ''', name='short-parent-lifetimes'))
    for table in spec['tables']:
        for column in table['columns']:
            if column['name'] == 'started': column['role'] = 'start_time'
            if column['name'] == 'ended': column['role'] = 'end_time'
            if column['name'] == 'kind': column.update(role='category', allowed_values=['brief'])
    spec['tables'][0].update(end_share=1, durations={'by':'kind', 'hours':{'brief':[hours,hours]}})
    world = World(seed=seed, start=date(2026,1,1), end=date(2026,3,31), customers=1,
        volumes={'demo.account':{'rows':5,'age_days':[2,2]},
                 'demo.service':{'per':'demo.account','via':['account_id'],'mean':mean},
                 'demo.realization':{'per':'demo.account','via':['account_id'],'mean':0}})
    binding = {'concepts':{}, 'behaviors':[dict(kind='records',table='demo.realization',
        parent='demo.account', needs=['demo.account'],lifetime='inherit',
        fields={'start':'started','end':'ended'},preset={})]}
    return spec, world, binding


@pytest.mark.parametrize('hours', [1/60, 1, 6, 36, 540])
@pytest.mark.parametrize('seed', [5, 17, 29])
def test_short_lived_parent_has_positive_bounded_services(hours, seed):
    spec, world, binding = case(hours, seed=seed, mean=1.2)
    data = generate(spec, world, binding)
    parents = {r['id']:r for r in data['demo.account']}
    assert len(data['demo.service']) >= len(parents) == 5
    for service in data['demo.service']:
        parent = parents[service['account_id']]
        assert parent['started'] <= service['started'] < service['ended'] <= parent['ended']
        assert service['started'] == service['__start']
        assert service['ended'] == service['__end']
    assert data == generate(spec, world, binding)


def test_explicit_inherited_timestamps_are_not_retimed():
    spec, world, binding = case(1/60)
    data = generate(spec, world, binding)
    parents = {r['id']:r for r in data['demo.account']}
    assert len(data['demo.realization']) == len(parents) == 5
    for row in data['demo.realization']:
        parent = parents[row['account_id']]
        assert row['started'] == parent['started']
        assert row['ended'] == parent['ended']
        assert row['__start'] == parent['__start']
        assert row['__end'] == parent['__end']


def test_business_hour_adjustment_cannot_push_an_interior_start_past_parent(monkeypatch):
    module = importlib.import_module('telco_synthetic_data_framework.generate')
    normal = module._business_time
    sampled = set()

    def too_late(value, rng, *parts):
        if parts[0] == 'demo.service':
            sampled.add(value)
            return value + timedelta(days=365)
        return normal(value, rng, *parts)

    monkeypatch.setattr(module, '_business_time', too_late)
    spec, world, binding = case(36, mean=3)
    data = generate(spec, world, binding)
    assert sampled
    assert sampled <= {row['started'] for row in data['demo.service']}
    assert all(row['started'] < row['ended'] for row in data['demo.service'])
