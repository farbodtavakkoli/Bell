"""Bounded count coalescing preserves invalid, null and empty-data results."""

import sqlite3

import pytest
import sqlglot

from telco_synthetic_data_framework.count_coalescing import plan_counts
from telco_synthetic_data_framework.engines import SparkEngine
from telco_synthetic_data_framework.controls import compile_checks, run_checks


class Frame:
    def __init__(self, row):
        self.row = row

    def first(self):
        return self.row


class Session:
    def __init__(self, *, reject_combined=False):
        self.db = sqlite3.connect(':memory:')
        self.db.execute('CREATE TABLE records(id INT, amount DOUBLE, category TEXT)')
        self.db.executemany('INSERT INTO records VALUES (?,?,?)', [(1, None, None), (2, -3, 'bad'), (2, 7, 'ok')])
        self.queries = []
        self.reject_combined = reject_combined

    def sql(self, query):
        self.queries.append(query)
        if self.reject_combined and 'CASE WHEN' in query:
            raise RuntimeError('combined compilation failure')
        return Frame(self.db.execute(sqlglot.transpile(query, read='spark', write='sqlite')[0]).fetchone())


QUERIES = [
    'SELECT count(*) FROM records WHERE amount IS NULL',
    'SELECT count(*) FROM records WHERE amount < 0',
    "SELECT count(*) FROM records WHERE category IS NOT NULL AND category NOT IN ('ok')",
    'SELECT count(*) FROM records WHERE category = NULL',
    'SELECT count(*) FROM records',
    'SELECT count(*) FROM (SELECT id FROM records GROUP BY id HAVING count(*) > 1) duplicates',
]


def test_one_scan_returns_original_ordered_counts_with_null_and_invalid_values(monkeypatch):
    session = Session()
    engine = SparkEngine(session, lambda name: name)
    expected = [engine.scalar(query) for query in QUERIES]
    session.queries.clear()
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_SQL_COUNT_COALESCE', '1')
    assert engine.scalars(QUERIES, batch=1) == expected == [1, 1, 1, 0, 3, 1]
    assert len(session.queries) == 2


def test_empty_input_returns_zero_for_every_count(monkeypatch):
    session = Session()
    session.db.execute('DELETE FROM records')
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_SQL_COUNT_COALESCE', '1')
    assert SparkEngine(session, lambda name: name).scalars(QUERIES, batch=1) == [0] * len(QUERIES)


def test_rejected_combined_query_falls_back_to_exact_original_sql(monkeypatch):
    session = Session(reject_combined=True)
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_SQL_COUNT_COALESCE', '1')
    assert SparkEngine(session, lambda name: name).scalars(QUERIES[:3], batch=1) == [1, 1, 1]
    assert session.queries[1:] == QUERIES[:3]


def test_invalid_individual_check_still_reports_original_error(monkeypatch):
    def checks():
        return [{'check_id': str(i), 'kind': 'required', 'table': 'records', 'severity': 'hard',
                 'inferred': False, 'description': 'Required amount', 'sql': query}
                for i, query in enumerate([QUERIES[0], 'SELECT count(*) FROM records WHERE missing IS NULL', QUERIES[1]])]
    engine = SparkEngine(Session(), lambda name: name)
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_SQL_COUNT_COALESCE', '0')
    expected = run_checks(checks(), engine.scalar, lambda sqls: engine.scalars(sqls, batch=1))
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_SQL_COUNT_COALESCE', '1')
    actual = run_checks(checks(), engine.scalar, lambda sqls: engine.scalars(sqls, batch=1))
    assert actual == expected
    assert [row['status'] for row in actual] == ['FAIL', 'ERROR', 'FAIL']


@pytest.mark.parametrize('sql', [
    'SELECT sum(amount) FROM records WHERE amount < 0',
    'SELECT count(amount) FROM records WHERE amount < 0',
    'SELECT count(DISTINCT amount) FROM records',
    'SELECT count(*) FROM records JOIN other USING(id)',
    'SELECT count(*) FROM records WHERE id IN (SELECT id FROM other)',
    'WITH data AS (SELECT * FROM records) SELECT count(*) FROM data',
    'SELECT count(*) FROM records GROUP BY category',
    'SELECT count(*) FROM records HAVING count(*) > 2',
    'SELECT count(*) FROM records LIMIT 1',
    'SELECT count(*) FROM records ORDER BY category',
    'SELECT count(*) FROM records WHERE rand() > 0.5',
    'SELECT count(*) FROM records WHERE current_date() > created',
    'SELECT count(*) FROM records; SELECT count(*) FROM other',
    'SELECT count(*) OVER() FROM records',
    'SELECT count(*) FROM records TABLESAMPLE (10 PERCENT)',
    'not a query',
])
def test_uncertain_query_shapes_remain_unchanged(sql):
    groups, untouched = plan_counts([sql, sql])
    assert groups == [] and untouched == [0, 1]


def test_aliases_quoted_names_and_cast_predicates_keep_source_and_column_resolution():
    queries = ["SELECT count(*) AS violations FROM `schema`.`records` r WHERE CAST(r.created AS DATE) > CAST(r.ended AS DATE)",
               "SELECT count(*) FROM `schema`.`records` r WHERE r.amount IS NULL",
               "SELECT count(*) FROM `schema`.`records` s WHERE s.amount IS NULL"]
    groups, untouched = plan_counts(queries)
    assert groups[0].indices == (0, 1)
    assert untouched == [2]
    assert 'FROM `schema`.`records` AS r' in groups[0].sql
    assert 'CAST(r.created AS DATE)' in groups[0].sql


def test_groups_and_ast_size_are_bounded_and_singletons_are_untouched():
    queries = ['SELECT count(*) FROM records WHERE amount < ' + str(i) for i in range(35)]
    groups, untouched = plan_counts(queries, max_columns=4, max_nodes=64)
    assert groups
    assert sorted([index for group in groups for index in group.indices] + untouched) == list(range(35))
    for group in groups:
        assert 2 <= len(group.indices) <= 4
        assert sum(1 for _ in sqlglot.parse_one(group.sql, read='spark').walk()) <= 64


def test_default_execution_path_is_unchanged(monkeypatch):
    monkeypatch.delenv('TELCO_SYNTHETIC_DATA_SQL_COUNT_COALESCE', raising=False)
    session = Session()
    assert SparkEngine(session, lambda name: name).scalars(QUERIES[:2], batch=1) == [1, 1]
    assert len(session.queries) == 2 and all('CASE WHEN' not in query for query in session.queries)


def test_real_spark_counts_match_on_invalid_null_and_empty_data(spark, monkeypatch):
    spark.sql('CREATE OR REPLACE TEMP VIEW coalescing_records AS SELECT * FROM VALUES '
              "(1,CAST(NULL AS DOUBLE),CAST(NULL AS STRING),DATE'2026-01-01',CAST(NULL AS DATE)),"
              "(2,-3D,'bad',DATE'2026-01-02',DATE'2026-01-01'),"
              "(2,7D,'ok',DATE'2026-01-01',DATE'2026-01-02') AS t(id,amount,category,started,ended)")
    queries = [query.replace('records', 'coalescing_records') for query in QUERIES]
    queries.append('SELECT count(*) FROM coalescing_records WHERE CAST(started AS DATE) > CAST(ended AS DATE)')
    calls = []
    class RecordingSession:
        def sql(self, query):
            calls.append(query)
            return spark.sql(query)
    engine = SparkEngine(RecordingSession(), lambda name: name)
    expected = [engine.scalar(query) for query in queries]
    calls.clear()
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_SQL_COUNT_COALESCE', '1')
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_SQL_PARALLELISM', '3')
    assert engine.scalars(queries, batch=1) == expected == [1, 1, 1, 0, 3, 1, 1]
    assert len(calls) == 2
    assert sum('CASE WHEN' in query for query in calls) == 1
    spec = {'tables': [{'name': 'local.records', 'primary_key': ['id'], 'temporal_order': [['started', 'ended']],
                        'columns': [{'name': 'id', 'type': 'int', 'nullable': False, 'role': 'identifier'},
                                    {'name': 'amount', 'type': 'double', 'nullable': False, 'minimum': 0},
                                    {'name': 'category', 'type': 'string', 'nullable': False, 'allowed_values': ['ok']},
                                    {'name': 'started', 'type': 'date', 'nullable': False, 'role': 'start_time'},
                                    {'name': 'ended', 'type': 'date', 'nullable': True, 'role': 'end_time'}]}]}
    checks = compile_checks(spec, lambda name: 'coalescing_records')
    individual = run_checks(checks, engine.scalar)
    assert run_checks(checks, engine.scalar, lambda sqls: engine.scalars(sqls, batch=1)) == individual
    assert {row['kind'] for row in individual if row['status'] == 'FAIL'} == {
        'primary_key', 'required', 'allowed_values', 'range', 'ordering'}
    spark.sql('CREATE OR REPLACE TEMP VIEW coalescing_records AS SELECT CAST(NULL AS INT) id, '
              'CAST(NULL AS DOUBLE) amount, CAST(NULL AS STRING) category, '
              'CAST(NULL AS DATE) started, CAST(NULL AS DATE) ended WHERE false')
    assert engine.scalars(queries, batch=1) == [engine.scalar(query) for query in queries] == [0] * len(queries)


@pytest.mark.parametrize('width', [0, 1, 33, True, 2.5])
def test_invalid_group_width_fails_before_execution(width):
    with pytest.raises(ValueError, match='between 2 and 32'):
        plan_counts(QUERIES, max_columns=width)


def test_empty_input_and_multi_table_output_indices():
    assert plan_counts([]) == ([], [])
    queries = [QUERIES[0], QUERIES[0].replace('records', 'other'), QUERIES[1],
               QUERIES[1].replace('records', 'other')]
    groups, untouched = plan_counts(queries)
    assert [group.indices for group in groups] == [(0, 2), (1, 3)] and untouched == []


def test_real_spark_quoted_aliases_and_ansi_cast_errors_keep_original_results(spark, monkeypatch):
    spark.sql('CREATE OR REPLACE TEMP VIEW coalescing_errors AS SELECT * FROM VALUES '
              "(1,'bad'),(2,'7'),(3,CAST(NULL AS STRING)) AS t(id,raw)")
    previous = spark.conf.get('spark.sql.ansi.enabled')
    spark.conf.set('spark.sql.ansi.enabled', 'true')
    engine = SparkEngine(spark, lambda name: name)
    queries = ['SELECT count(*) FROM `coalescing_errors` AS r WHERE r.`raw` IS NULL',
               'SELECT count(*) FROM `coalescing_errors` AS r WHERE CAST(r.`raw` AS INT) > 0',
               'SELECT count(*) FROM `coalescing_errors` AS r WHERE r.`id` < 0']
    checks = [{'check_id': str(i), 'kind': 'range', 'table': 'coalescing_errors', 'severity': 'hard',
               'inferred': False, 'description': 'Numeric input', 'sql': query} for i, query in enumerate(queries)]
    try:
        expected = run_checks(checks, engine.scalar)
        monkeypatch.setenv('TELCO_SYNTHETIC_DATA_SQL_COUNT_COALESCE', '1')
        actual = run_checks(checks, engine.scalar, lambda sqls: engine.scalars(sqls, batch=1))
        assert actual == expected
        assert [row['status'] for row in actual] == ['FAIL', 'ERROR', 'PASS']
        assert 'CAST_INVALID_INPUT' in actual[1]['error']
    finally:
        spark.conf.set('spark.sql.ansi.enabled', previous)
