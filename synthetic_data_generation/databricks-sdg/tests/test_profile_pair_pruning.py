"""Skip only pair queries whose counts cannot affect the existing detectors."""

from importlib import import_module
import re
import sqlite3

import pytest
import sqlglot

module = import_module('telco_synthetic_data_framework.evaluate.profile')


class Database:
    def __init__(self):
        self.connection = sqlite3.connect(':memory:')
        self.connection.row_factory = sqlite3.Row
        self.connection.create_function('regexp', 2, lambda pattern, value: bool(re.search(pattern, str(value or ''))))
        self.queries = []

    def rows(self, query):
        self.queries.append(query)
        return [dict(row) for row in self.connection.execute(sqlglot.transpile(query, read='spark', write='sqlite')[0])]


def fixture():
    db = Database()
    tables = []
    for name, rows, names in [
        ('model.large', 240, ['payment_method', 'payment_status', 'zone', 'channel']),
        ('model.small', 12, ['alpha', 'bravo', 'charlie']),
        ('model.directional', 20, ['alpha', 'bravo']),
    ]:
        columns = [{'name': 'id', 'type': 'string', 'nullable': False}] + [
            {'name': name, 'type': 'string', 'nullable': True} for name in names]
        tables.append({'name': name, 'primary_key': ['id'], 'columns': columns})
        db.connection.execute('CREATE TABLE ' + name.replace('.', '_') + '(id TEXT,' + ','.join(n + ' TEXT' for n in names) + ')')
        values = []
        for i in range(rows):
            if name == 'model.large':
                values.append((str(i), 'card' if i % 2 else 'cash', 'settled' if i % 2 else 'pending',
                               'east' if i % 2 else 'west', None if i == 0 else 'app' if i % 2 else 'store'))
            elif name == 'model.small':
                values.append((str(i), str(i % 6), str(i % 4), str(i % 3)))
            else:
                values.append((str(i), str(i % 2), str(i % 10)))
        db.connection.executemany('INSERT INTO ' + name.replace('.', '_') + ' VALUES (' + ','.join('?' for _ in columns) + ')', values)
    return {'tables': tables}, db


def pair_queries(queries):
    return [query for query in queries if 'GROUP BY 1, 2' in query]


@pytest.mark.parametrize('minimum', [1, 3, 10, 11])
def test_complete_profile_findings_evidence_order_and_release_match_unpruned_sql(monkeypatch, minimum):
    spec, db = fixture()
    config = module.config_for(spec, {'detectors': {'minimum_rows_per_group': minimum}})
    original = module.table_stats

    def unpruned(table, rows, ref, dialect, config, **kwargs):
        return original(table, rows, ref, dialect, config, required_pairs_only=False)

    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_PROFILE_PARALLELISM', '1')
    monkeypatch.setattr(module, 'table_stats', unpruned)
    baseline = module.profile(spec, db.rows, lambda name: name.replace('.', '_'), config=config)
    before = list(db.queries)
    db.queries.clear()
    monkeypatch.setattr(module, 'table_stats', original)
    actual = module.profile(spec, db.rows, lambda name: name.replace('.', '_'), config=config)
    assert actual == baseline
    assert len(db.queries) < len(before)
    assert len(pair_queries(db.queries)) < len(pair_queries(before))
    assert all(query in before for query in db.queries)


def test_raw_table_stats_still_returns_all_pairs_by_default():
    spec, db = fixture()
    table = spec['tables'][0]
    stats, pairs = module.table_stats(table, db.rows, 'model_large', 'spark', module.config_for(spec))
    assert len(pair_queries(db.queries)) == 6
    assert ('payment_method', 'payment_status') in pairs
    assert ('payment_status', 'payment_method') in pairs
    before = list(db.queries)
    db.queries.clear()
    optimized, reduced = module.table_stats(table, db.rows, 'model_large', 'spark', module.config_for(spec),
                                           required_pairs_only=True)
    assert optimized == stats
    assert len(pair_queries(db.queries)) == 5
    assert ('payment_method', 'payment_status') not in reduced
    assert all(pairs[pair] == counts for pair, counts in reduced.items())


def test_pair_remains_when_only_one_direction_meets_minimum_group_size():
    spec, db = fixture()
    table = spec['tables'][2]
    stats, pairs = module.table_stats(table, db.rows, 'model_directional', 'spark', module.config_for(spec),
                                     required_pairs_only=True)
    assert stats['row_count'] / stats['columns']['alpha']['distinct'] == 10
    assert stats['row_count'] / stats['columns']['bravo']['distinct'] == 2
    assert ('alpha', 'bravo') in pairs and ('bravo', 'alpha') in pairs
    assert len(pair_queries(db.queries)) == 1


def test_all_underpopulated_directions_skip_pair_queries_without_changing_columns():
    spec, db = fixture()
    table = spec['tables'][1]
    raw, pairs = module.table_stats(table, db.rows, 'model_small', 'spark', module.config_for(spec))
    assert len(pairs) == 6
    db.queries.clear()
    optimized, reduced = module.table_stats(table, db.rows, 'model_small', 'spark', module.config_for(spec),
                                           required_pairs_only=True)
    assert optimized == raw and reduced == {}
    assert len(db.queries) == 1
