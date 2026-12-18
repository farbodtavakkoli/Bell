"""The ONT's optical path follows its current service, including access migration."""
from datetime import datetime
import importlib.util
from pathlib import Path

from telco_synthetic_data_framework.writers import render_derived_sql
from telco_synthetic_data_framework.controls import compile_checks
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec


SOURCE = Path(__file__).resolve().parents[1] / 'examples/sid_telco_template/source/network_inventory.py'
loader = importlib.util.spec_from_file_location('ont_network_projection', SOURCE)
NETWORK = importlib.util.module_from_spec(loader)
loader.loader.exec_module(NETWORK)


def test_ont_projection_uses_current_service_access_and_preserves_spare_inventory(spark):
    acquired = datetime(2024, 1, 1)
    initial = datetime(2025, 1, 1)
    migrated = datetime(2026, 3, 1)
    splitter_created = datetime(2026, 3, 15)
    future = datetime(2026, 4, 1)
    rows = {
        'network.customer_premises_equipment': (
            'customer_premises_equipment_id STRING, serial_number STRING, equipment_type STRING, installed_at TIMESTAMP, geographic_address_id STRING',
            [('ONT-active', 'SERIAL-active', 'ont', acquired, 'unrelated-stock-address'),
             ('ONT-released', 'SERIAL-released', 'ont', acquired, None),
             ('ONT-spare', 'SERIAL-spare', 'ont', acquired, None),
             ('ONT-future', 'SERIAL-future', 'ont', acquired, None),
             ('router', 'SERIAL-router', 'router', acquired, None)]),
        'service.service_equipment_history': (
            'customer_premises_equipment_id STRING, customer_facing_service_id STRING, valid_from TIMESTAMP, valid_to TIMESTAMP',
            [('ONT-active', 'service', migrated, None), ('ONT-released', 'service', initial, migrated),
             ('ONT-future', 'future-service', future, None)]),
        'service.cfs_rfs_relationship': (
            'customer_facing_service_id STRING, resource_facing_service_id STRING, valid_from TIMESTAMP, valid_to TIMESTAMP',
            [('service', 'actual-rfs', initial, None), ('service', 'obsolete-rfs', initial, migrated),
             ('service', 'future-rfs', future, None), ('future-service', 'future-rfs', future, None)]),
        'service.resource_access_history': (
            'resource_facing_service_id STRING, access_node_id STRING, valid_from TIMESTAMP, valid_to TIMESTAMP',
            [('actual-rfs', 'old-olt', initial, migrated), ('actual-rfs', 'current-olt', migrated, None),
             ('actual-rfs', 'future-olt', future, None), ('obsolete-rfs', 'old-olt', initial, None),
             ('future-rfs', 'future-olt', initial, None)]),
        'network.splitter': (
            'splitter_id STRING, access_node_id STRING, splitter_number INT, valid_from TIMESTAMP, valid_to TIMESTAMP',
            [('current-1', 'current-olt', 1, splitter_created, None), ('current-2', 'current-olt', 2, splitter_created, None),
             ('old-1', 'old-olt', 1, acquired, None), ('future-1', 'future-olt', 1, acquired, None),
             ('expired-current', 'current-olt', 3, acquired, migrated),
             ('future-current', 'current-olt', 4, future, None)]),
    }
    ref = lambda name: 'ont_projection_' + name.replace('.', '_')
    for name, (schema, values) in rows.items():
        spark.createDataFrame(values, schema).createOrReplaceTempView(ref(name))
    sql = render_derived_sql(NETWORK.DERIVED['network.ont'], ref,
                             {'start': '2026-01-01', 'end': '2026-03-31'}, set(rows))
    result = {r['customer_premises_equipment_id']: r.asDict() for r in spark.sql(sql).collect()}
    assert set(result) == {'ONT-active', 'ONT-released', 'ONT-spare', 'ONT-future'}
    assert result['ONT-active']['splitter_id'] in {'current-1', 'current-2'}
    assert all(result[key]['splitter_id'] is None for key in ('ONT-released', 'ONT-spare', 'ONT-future'))
    assert result['ONT-active']['connected_at'] == splitter_created
    assert all(result[key]['connected_at'] is None for key in ('ONT-released', 'ONT-spare', 'ONT-future'))
    for key, row in result.items():
        assert row['pon_serial_number'] == 'SERIAL-' + key.removeprefix('ONT-')
        assert row['valid_from'] == acquired and row['valid_to'] is None
        assert row['ethernet_port_count'] == 4
    for name, (schema, values) in rows.items():
        spark.createDataFrame(list(reversed(values)), schema).createOrReplaceTempView(ref(name))
    replay = {r['customer_premises_equipment_id']: r.asDict() for r in spark.sql(sql).collect()}
    assert replay == result
    spark.sql(sql).createOrReplaceTempView(ref('network.ont'))
    spec = complete_spec(spec_from_ddl('''
        CREATE TABLE network.customer_premises_equipment (
            customer_premises_equipment_id STRING PRIMARY KEY, installed_at TIMESTAMP NOT NULL);
        CREATE TABLE network.splitter (splitter_id STRING PRIMARY KEY,
            valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
        CREATE TABLE network.ont (
            customer_premises_equipment_id STRING PRIMARY KEY
                REFERENCES network.customer_premises_equipment(customer_premises_equipment_id),
            splitter_id STRING REFERENCES network.splitter(splitter_id),
            connected_at TIMESTAMP, valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
    ''', name='ont-attachment-time'))
    target = next(t for t in spec['tables'] if t['name'] == 'network.ont')
    target['temporal_order'] = NETWORK.SETTINGS['network.ont']['table']['temporal_order']
    next(c for c in target['columns'] if c['name'] == 'connected_at').update(
        NETWORK.SETTINGS['network.ont']['columns']['connected_at'])
    checks = [c for c in compile_checks(spec, ref)
              if c['table'] == 'network.ont' and c['kind'] in {'lifecycle', 'ordering'}]
    splitter_checks = [c for c in checks if 'network.splitter' in c['check_id']]
    assert splitter_checks and all('connected_at' in c['check_id'] for c in splitter_checks)
    assert all(spark.sql(c['sql']).first()['violations'] == 0 for c in checks)
