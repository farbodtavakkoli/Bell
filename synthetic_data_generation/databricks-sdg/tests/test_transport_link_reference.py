"""Physical connectivity is counted independently of optional access functions."""
import importlib.util
import json
from pathlib import Path
import sqlite3


ROOT = Path(__file__).resolve().parents[1]


def test_transport_reference_counts_chassis_with_null_access_functions():
    spec = json.loads((ROOT / 'examples/sid_telco_template/schema_spec.json').read_text())
    data = {table['name']: [] for table in spec['tables']}
    data['network.port'] = [
        {'resource_port_id': 'p1', 'equipment_id': 'e1', 'access_node_id': None},
        {'resource_port_id': 'p2', 'equipment_id': 'e2', 'access_node_id': None},
        {'resource_port_id': 'p3', 'equipment_id': 'e1', 'access_node_id': None},
        {'resource_port_id': 'p4', 'equipment_id': 'e3', 'access_node_id': 'a1'},
    ]
    data['network.link'] = [
        {'transport_link_id': 'l1', 'a_resource_port_id': 'p1', 'z_resource_port_id': 'p2'},
        {'transport_link_id': 'l2', 'a_resource_port_id': 'p1', 'z_resource_port_id': 'p3'},
        {'transport_link_id': 'l3', 'a_resource_port_id': 'p1', 'z_resource_port_id': 'p4'},
    ]
    loader = importlib.util.spec_from_file_location(
        'transport_oracle', ROOT / 'examples/sid_telco_template/text2sql/oracle.py')
    oracle = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(oracle)
    answer = oracle.expected_answers(data, '2026-03-31 23:59:59')['answers']['transport_links']
    assert answer == {'columns': ['links'], 'rows': [[2]]}

    suite = json.loads((ROOT / 'examples/sid_telco_template/text2sql/suite.json').read_text())
    query = next(q['reference_sql'] for q in suite['questions'] if q['id'] == 'transport_links')
    for name in ('network.port', 'network.link'):
        query = query.replace('{table:' + name + '}', name.replace('.', '__'))
    with sqlite3.connect(':memory:') as connection:
        connection.execute('CREATE TABLE network__port '
                           '(resource_port_id TEXT, equipment_id TEXT, access_node_id TEXT)')
        connection.execute('CREATE TABLE network__link '
                           '(transport_link_id TEXT, a_resource_port_id TEXT, z_resource_port_id TEXT)')
        for name in ('network.port', 'network.link'):
            connection.executemany('INSERT INTO ' + name.replace('.', '__') + ' VALUES (?,?,?)',
                                   [tuple(row.values()) for row in data[name]])
        assert connection.execute(query).fetchall() == [(2,)]
