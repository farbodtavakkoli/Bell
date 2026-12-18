"""A planned actual closure cannot be moved after a later reference activation."""
from datetime import date, timedelta

import pytest

from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.generate import World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


@pytest.mark.parametrize('overlap', [False, True])
def test_planned_lifecycle_keeps_its_original_end_or_is_suppressed(monkeypatch, overlap):
    spec = spec_from_ddl('''
      CREATE TABLE demo.owner(id STRING NOT NULL PRIMARY KEY, opened TIMESTAMP NOT NULL, closed TIMESTAMP);
      CREATE TABLE demo.line(id STRING NOT NULL PRIMARY KEY,
        owner STRING NOT NULL REFERENCES demo.owner(id), opened TIMESTAMP NOT NULL,
        closed TIMESTAMP, state STRING NOT NULL);
    ''', name='planned-lifecycle-intersection')
    for table in spec['tables']:
        table['temporal_order'] = [['opened', 'closed']]
        for column in table['columns']:
            if column['name'] == 'opened':column['role'] = 'start_time'
            if column['name'] == 'closed':column['role'] = 'end_time'
            if column['name'] == 'state':column.update(role='status', allowed_values=['active', 'terminated'])
    binding = {'concepts': {}, 'behaviors': [{'kind': 'records', 'table': 'demo.line',
        'parent': 'demo.owner', 'needs': ['demo.owner'], 'fields': {}}]}
    world = World(seed=11, start=date(2026, 1, 1), end=date(2026, 2, 28), customers=1,
        churn_share=0, net_growth_share=0, volumes={'demo.owner': {'rows': 1, 'age_days': [1, 1]}})
    original = Behaviors.build
    expected = []
    def planned(self, name, data, world, rng):
        if name != 'demo.line':return original(self, name, data, world, rng)
        owner = data['demo.owner'][0]
        end = owner['__start'] + timedelta(hours=1) if overlap else owner['__start'] - timedelta(hours=1)
        expected.append(end)
        return [{'__parent': owner, '__start': owner['__start'] - timedelta(days=2),
                 '__end': end, '__i': 'planned', '__preset': {'state': 'terminated'}}]
    monkeypatch.setattr(Behaviors, 'build', planned)
    data = generate(spec, world, binding)
    if overlap:
        line, = data['demo.line']
        assert line['closed'] == line['__end'] == expected[0]
        assert line['opened'] == data['demo.owner'][0]['opened'] < line['closed'] <= world.end_ts
    else:
        assert data['demo.line'] == []
