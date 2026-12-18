"""Public usage details preserve fractional starts and reject negative intervals."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3

import pytest

from telco_synthetic_data_framework.controls import compile_checks, run_checks
from telco_synthetic_data_framework.writers import render_derived_sql

ROOT = Path(__file__).resolve().parents[1]
SPEC = json.loads((ROOT / 'examples/sid_telco_template/schema_spec.json').read_text())
DERIVED = SPEC['generation']['binding']['derived']
STARTS = [datetime(2026, 1, 1, 10, 20, 30, 123456), datetime(2026, 1, 31, 23, 59, 59, 999999)]
DETAILS = [('usage.data_session', 'data', 'session_start', 'session_end'),
           ('usage.voice_call_detail', 'voice', 'call_start', 'call_end')]
EPOCH = datetime(1970, 1, 1)


def ref(name):
    return '`precision_' + name.replace('.', '__') + '`'


def sql_for(name):
    return render_derived_sql(DERIVED[name], ref, {}, {t['name'] for t in SPEC['tables']})


def ordering(name, start, end):
    identity = f'order:{name}.{start}<={end}'
    check = next(c for c in compile_checks(SPEC, ref) if c['check_id'] == identity)
    assert check['severity'] == 'hard' and check['kind'] == 'ordering'
    return check


def native_connection(start, duration, kind):
    connection = sqlite3.connect(':memory:')
    connection.row_factory = sqlite3.Row
    def micros(value):
        delta = datetime.fromisoformat(value) - EPOCH
        return (delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds
    connection.create_function('unix_micros', 1, micros)
    connection.create_function('timestamp_micros', 1, lambda value: (EPOCH + timedelta(microseconds=value)).isoformat(' '))
    connection.create_function('concat', -1, lambda *values: ''.join(map(str, values)))
    connection.execute(f'CREATE TABLE {ref("usage.usage_record")} (usage_record_id TEXT, event_time TEXT, duration_seconds INTEGER, data_volume_mb REAL, source_kind TEXT, usage_type TEXT, mobile_usage_id TEXT, fixed_voice_usage_id TEXT)')
    connection.execute(f'INSERT INTO {ref("usage.usage_record")} VALUES (?,?,?,?,?,?,?,?)', ('fractional-event', start.isoformat(' '), duration, 2., 'roaming', kind, None, None))
    connection.execute(f'CREATE TABLE {ref("usage.mobile_usage_record")} (usage_id TEXT, radio_cell_id TEXT, sim_card_id TEXT, destination_type TEXT)')
    connection.execute(f'CREATE TABLE {ref("usage.fixed_voice_usage_record")} (usage_id TEXT, call_type TEXT, called_country_code TEXT)')
    return connection


@pytest.mark.parametrize('detail', DETAILS)
@pytest.mark.parametrize('start', STARTS)
@pytest.mark.parametrize('duration', [0, 1, 86400])
def test_native_public_detail_sql_and_unchanged_ordering_reject_corruption(detail, start, duration):
    name, kind, start_column, end_column = detail
    with native_connection(start, duration, kind) as connection:
        connection.execute(f'CREATE TABLE {ref(name)} AS ' + sql_for(name))
        row = dict(connection.execute(f'SELECT * FROM {ref(name)}').fetchone())
        assert datetime.fromisoformat(row[start_column]) == start
        assert datetime.fromisoformat(row[end_column]) == start + timedelta(seconds=duration)
        check = ordering(name, start_column, end_column)
        scalar = lambda query: connection.execute(query).fetchone()[0]
        assert run_checks([check], scalar)[0]['status'] == 'PASS'
        connection.execute(f'UPDATE {ref(name)} SET {end_column}=?', ((start - timedelta(microseconds=1)).isoformat(' '),))
        failed = run_checks([check], scalar)[0]
        assert failed['status'] == 'FAIL' and failed['violations'] == 1


def spark_sources(spark, start, duration):
    from pyspark.sql import types as T
    schema = T.StructType([T.StructField('usage_record_id', T.StringType()), T.StructField('event_time', T.TimestampType()),
                           T.StructField('duration_seconds', T.IntegerType()), T.StructField('data_volume_mb', T.DoubleType()),
                           T.StructField('source_kind', T.StringType()), T.StructField('usage_type', T.StringType()),
                           T.StructField('mobile_usage_id', T.StringType()), T.StructField('fixed_voice_usage_id', T.StringType())])
    rows = [(kind, start, duration, 2., 'roaming', kind, None, None) for kind in ['data', 'voice']]
    spark.createDataFrame(rows, schema).createOrReplaceTempView('precision_usage__usage_record')
    spark.createDataFrame([], 'usage_id STRING, radio_cell_id STRING, sim_card_id STRING, destination_type STRING').createOrReplaceTempView('precision_usage__mobile_usage_record')
    spark.createDataFrame([], 'usage_id STRING, call_type STRING, called_country_code STRING').createOrReplaceTempView('precision_usage__fixed_voice_usage_record')


@pytest.mark.parametrize('start', STARTS)
@pytest.mark.parametrize('duration', [0, 1, 86400])
def test_spark_public_detail_precision_and_unchanged_ordering(spark, start, duration):
    from pyspark.sql import functions as F
    spark_sources(spark, start, duration)
    for name, kind, start_column, end_column in DETAILS:
        frame = spark.sql(sql_for(name))
        rows = frame.collect()
        assert len(rows) == 1 and rows[0][start_column] == start
        assert rows[0][end_column] == start + timedelta(seconds=duration)
        view = 'precision_' + name.replace('.', '__')
        frame.createOrReplaceTempView(view)
        check = ordering(name, start_column, end_column)
        scalar = lambda query: spark.sql(query).first()[0]
        assert run_checks([check], scalar)[0]['status'] == 'PASS'
        frame.withColumn(end_column, F.col(start_column) - F.expr('INTERVAL 1 MICROSECOND')).createOrReplaceTempView(view)
        failed = run_checks([check], scalar)[0]
        assert failed['status'] == 'FAIL' and failed['violations'] == 1
