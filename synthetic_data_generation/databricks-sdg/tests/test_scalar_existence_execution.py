"""Correlated counts retain their original semantics during bulk validation."""
import sqlite3

import pytest

from telco_synthetic_data_framework.controls import run_checks
from telco_synthetic_data_framework.engines import SparkEngine


@pytest.mark.parametrize('coalescing', ['0', '1'])
def test_correlated_counts_execute_without_nested_compilation(monkeypatch, coalescing):
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_SQL_COUNT_COALESCE', coalescing)
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_SQL_PARALLELISM', '3')
    with sqlite3.connect(':memory:', check_same_thread=False) as db:
        db.executescript('''CREATE TABLE parent(id INTEGER);
            CREATE TABLE child(id INTEGER, parent_id INTEGER);
            INSERT INTO parent VALUES (1),(2);
            INSERT INTO child VALUES (1,1),(2,3),(3,NULL);''')
        queries = [
            'SELECT count(*) FROM child c WHERE c.parent_id IS NOT NULL AND NOT EXISTS '
            '(SELECT 1 FROM parent p WHERE p.id=c.parent_id)',
            'SELECT count(*) FROM child c WHERE EXISTS (SELECT 1 FROM parent p WHERE p.id=c.parent_id)',
            'SELECT count(*) FROM child WHERE parent_id IS NULL',
            'SELECT count(*) FROM child WHERE parent_id IS NOT NULL',
        ]
        calls = []

        class Frame:
            def __init__(self, query): self.query = query
            def first(self): return db.execute(self.query).fetchone()

        class Session:
            def sql(self, query):
                calls.append(query)
                if query.startswith('SELECT (') and 'EXISTS' in query:
                    raise RuntimeError('PHOTON_EXPR_COMPILATION_FAILED')
                return Frame(query)

        engine = SparkEngine(Session(), lambda name: name)
        expected = [db.execute(query).fetchone()[0] for query in queries]
        assert engine.scalars(queries, batch=2) == expected == [1, 1, 1, 2]
        assert all(not query.startswith('SELECT (') for query in calls if 'EXISTS' in query)


def test_native_single_query_retry_preserves_real_errors(monkeypatch):
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_SQL_COUNT_COALESCE', '0')
    calls = []

    class Frame:
        def __init__(self, query): self.query = query
        def first(self):
            if self.query.startswith('SELECT ('):
                raise RuntimeError('PHOTON_EXPR_COMPILATION_FAILED')
            if self.query == 'SELECT invalid':
                raise RuntimeError('unresolved column')
            return [7]

    class Session:
        def sql(self, query):
            calls.append(query)
            return Frame(query)

    engine = SparkEngine(Session(), lambda name: name)
    assert engine.scalars(['SELECT 7'], batch=1) == [7]
    assert calls == ['SELECT (SELECT 7) AS c0', 'SELECT 7']
    with pytest.raises(RuntimeError, match='unresolved column'):
        engine.scalars(['SELECT invalid'], batch=1)
    checks = [{'check_id': 'bad', 'kind': 'foreign_key', 'table': 'child', 'severity': 'hard',
               'inferred': False, 'description': 'Reference must exist', 'sql': 'SELECT invalid'}]
    results = run_checks(checks, engine.scalar, engine.scalars)
    assert results[0]['status'] == 'ERROR'
    assert results[0]['violations'] is None
