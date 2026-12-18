"""Verify that imperfect deliveries preserve canonical identity and assurance grain."""
from collections import defaultdict
from copy import deepcopy
from datetime import date, datetime, timedelta
import importlib.util
from pathlib import Path

import pytest

from telco_synthetic_data_framework.behaviors import Behaviors, validate
from telco_synthetic_data_framework.generate import KeyedRandom, World
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.writers import render_derived_sql


ROOT = Path(__file__).resolve().parents[1]
LOCATION = ROOT / 'examples/sid_telco_template/source/source_observations.py'
LOADER = importlib.util.spec_from_file_location('observation_contract', LOCATION)
EXT = importlib.util.module_from_spec(LOADER)
LOADER.loader.exec_module(EXT)


def envelope_spec():
    statements = [
        'CREATE TABLE operations.alarm (resource_alarm_id STRING NOT NULL PRIMARY KEY, raised_at TIMESTAMP NOT NULL);',
        'CREATE TABLE operations.trouble_ticket_status_history (trouble_ticket_status_change_id STRING NOT NULL PRIMARY KEY, changed_at TIMESTAMP NOT NULL);',
    ]
    parent_keys = {'operations.alarm': 'resource_alarm_id',
                   'operations.trouble_ticket_status_history': 'trouble_ticket_status_change_id'}
    for name, _, columns in EXT.TABLES:
        if name.endswith('alarm_correlation'):
            continue
        fields = []
        for index, definition in enumerate(columns):
            body = definition.partition('|')[0]
            tokens = body.split()
            column = f'{tokens[0]} {tokens[1]}'
            if 'nn' in tokens:
                column += ' NOT NULL'
            if index == 0:
                column += ' PRIMARY KEY'
            if '->' in tokens:
                parent = tokens[tokens.index('->') + 1]
                column += f' REFERENCES {parent}({parent_keys[parent]})'
            fields.append(column)
        statements.append(f'CREATE TABLE {name} ({", ".join(fields)});')
    return spec_from_ddl('\n'.join(statements), name='source-deliveries')


@pytest.mark.parametrize('table,parent,key,event_column', [
    ('operations.alarm_observation', 'operations.alarm', 'resource_alarm_id', 'raised_at'),
    ('operations.lifecycle_observation', 'operations.trouble_ticket_status_history', 'trouble_ticket_status_change_id', 'changed_at'),
])
def test_duplicate_and_out_of_order_deliveries_preserve_canonical_events(table, parent, key, event_column):
    spec = envelope_spec()
    cfg = deepcopy(next(cfg for cfg in EXT.BEHAVIORS if cfg['table'] == table))
    cfg.update(duplicate_share=1., max_delay_hours=48)
    assert validate(spec, {'behaviors': [cfg]}) == []
    start = datetime(2026, 1, 10)
    canonical = [{key: f'SOURCE-{i}', event_column: start + timedelta(minutes=i),
                  '__start': start + timedelta(minutes=i), '__end': start + timedelta(minutes=i + 1)}
                 for i in range(100)]
    before = deepcopy(canonical)
    data = {parent: canonical}
    world = World(seed=11, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1, volumes={})
    rows = Behaviors(spec, {'behaviors': [cfg]}, None).build(table, data, world, KeyedRandom(11))
    assert canonical == before
    assert len(rows) == 2 * len(canonical)
    deliveries = defaultdict(list)
    for skeleton in rows:
        row = skeleton['__preset']
        deliveries[row[key]].append(row)
        assert row['event_time'] <= row['arrival_time'] < row['processed_time'] <= world.end_ts
        assert row['source_record_key'] == row[key]
        assert skeleton['__start'] == row['event_time']
    assert all({r['delivery_sequence'] for r in pair} == {1, 2} for pair in deliveries.values())
    assert all(sum(r['is_duplicate'] for r in pair) == 1 for pair in deliveries.values())
    assert all(len({r['event_time'] for r in pair}) == 1 for pair in deliveries.values())
    arrivals = sorted((r['__preset']['arrival_time'], r['__preset']['event_time']) for r in rows)
    assert any(left[1] > right[1] for left, right in zip(arrivals, arrivals[1:])), 'Delivery order must allow late lifecycle updates'
    assert rows == Behaviors(spec, {'behaviors': [cfg]}, None).build(table, data, world, KeyedRandom(11))


def test_deliveries_after_snapshot_are_not_published():
    spec = envelope_spec()
    cfg = deepcopy(EXT.BEHAVIORS[0])
    cfg.update(duplicate_share=1., max_delay_hours=8)
    world = World(seed=11, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1, volumes={})
    source = {'resource_alarm_id': 'AT-CUTOFF', 'raised_at': world.end_ts,
              '__start': world.end_ts, '__end': None}
    assert not Behaviors(spec, {'behaviors': [cfg]}, None).build(
        cfg['table'], {cfg['parent']: [source]}, world, KeyedRandom(11))


def test_alarm_correlation_uses_incident_resource_cause_and_time_bucket(spark):
    from pyspark.sql.types import StringType, StructField, StructType, TimestampType
    start = datetime(2026, 1, 10)
    rows = [
        ('A1', 'I1', None, 'NODE1', 'power', start + timedelta(minutes=1)),
        ('A2', 'I1', None, 'NODE1', 'power', start + timedelta(minutes=2)),
        ('A3', 'I1', None, 'NODE1', 'equipment', start + timedelta(minutes=3)),
        ('A4', 'I1', None, 'NODE2', 'power', start + timedelta(minutes=4)),
        ('A5', 'I1', None, 'NODE1', 'power', start + timedelta(minutes=11)),
        ('A6', 'I2', None, 'NODE1', 'power', start + timedelta(minutes=2)),
        ('A7', 'I1', 'CELL1', None, 'power', start + timedelta(minutes=2)),
        ('A8', None, None, 'NODE1', 'power', start + timedelta(minutes=2)),
        ('T1', 'I3', None, 'NODE1', 'power', start + timedelta(minutes=1)),
        ('T0', 'I3', None, 'NODE1', 'power', start + timedelta(minutes=1)),
    ]
    fields = [StructField(name, StringType(), True) for name in
              ['resource_alarm_id', 'network_incident_id', 'radio_cell_id', 'access_node_id', 'probable_cause']]
    fields.append(StructField('raised_at', TimestampType(), False))
    spark.createDataFrame(rows, StructType(fields)).createOrReplaceTempView('observation_test_alarm')
    sql = render_derived_sql(EXT.DERIVED['operations.alarm_correlation'],
                             lambda _: 'observation_test_alarm', {}, {'operations.alarm'})
    result = {r['resource_alarm_id']: r.asDict() for r in spark.sql(sql).collect()}
    assert set(result) == {r[0] for r in rows if r[1] is not None}
    assert result['A1']['correlation_status'] == 'primary'
    assert result['A1']['parent_resource_alarm_id'] is None
    assert result['A2']['correlation_status'] == 'suppressed_duplicate'
    assert result['A2']['correlation_reason'] == 'repeated_resource_cause_window'
    assert result['A2']['is_suppressed']
    for identifier in ['A3', 'A4', 'A5', 'A7']:
        assert result[identifier]['correlation_status'] == 'correlated'
        assert result[identifier]['parent_resource_alarm_id'] == 'A1'
        assert not result[identifier]['is_suppressed']
    assert result['A6']['correlation_status'] == 'primary'
    assert result['T0']['correlation_status'] == 'primary'
    assert result['T1']['parent_resource_alarm_id'] == 'T0'
    assert result['T1']['is_suppressed']
    assert sum(r['is_suppressed'] for r in result.values()) == 2
