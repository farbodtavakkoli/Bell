from datetime import date, datetime
from decimal import Decimal
import json
from pathlib import Path
import pytest

from telco_synthetic_data_framework import query_cache as m

def fixture(path, *, snapshot=None, engine='spark-test'):
    spec={'tables':[{'name':'a','columns':[{'name':'id','type':'int'}]}, {'name':'b','columns':[{'name':'id','type':'int'}]}]}
    calls=[]
    def scalar(sql):
        calls.append(sql)
        if sql=='SELECT version()':return engine
        return 2
    def rows(sql):calls.append(sql);return [{'n':2,'x':Decimal('1.01')}]
    def many(sqls):calls.extend(sqls);return [2 for _ in sqls]
    c=m.CachedReads(spec,lambda n:'cat.'+n,scalar,rows,many,path,
                    fingerprints=snapshot or {'a':'a'*64,'b':'b'*64})
    calls.clear();return c,calls


def test_cache_round_trip_keeps_types_and_reuses_only_after_verified_finish(tmp_path):
    c,calls=fixture(tmp_path)
    assert c.scalar('SELECT count(*) FROM cat.a')==2
    expected=c.rows('SELECT sum(id) AS n FROM cat.a')
    assert len(calls)==2 and not list(tmp_path.glob('*.json'))
    result=c.finish(fingerprints=c.snapshot)
    assert result['executed_reads']==2 and result['snapshot_verified']
    other,calls=fixture(tmp_path)
    assert other.scalar('SELECT count(*) FROM cat.a')==2
    assert other.rows('SELECT sum(id) AS n FROM cat.a')==expected
    assert not calls


def test_changed_dependency_invalidates_join_and_preserves_independent_reads(tmp_path):
    q='SELECT count(*) FROM cat.a a WHERE NOT EXISTS (SELECT 1 FROM cat.b b WHERE a.id=b.id)'
    c,_=fixture(tmp_path);c.scalars([q,'SELECT count(*) FROM cat.a']);c.finish(fingerprints=c.snapshot)
    other,calls=fixture(tmp_path,snapshot={'a':'a'*64,'b':'c'*64})
    assert other.scalars([q,'SELECT count(*) FROM cat.a'])==[2,2]
    assert calls==[q]


def test_failed_snapshot_verification_writes_nothing(tmp_path):
    c,_=fixture(tmp_path);c.scalar('SELECT count(*) FROM cat.a')
    with pytest.raises(ValueError,match='changed during'):
        c.finish(fingerprints={'a':'z'*64,'b':'b'*64})
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('query',[
    'SELECT current_timestamp() FROM cat.a','SELECT rand() FROM cat.a',
    'SELECT current_user() FROM cat.a','SELECT uuid() FROM cat.a',
    'SELECT custom_udf(id) FROM cat.a','SELECT count(*) FROM unknown.a',
    'SELECT count(*) FROM cat.a VERSION AS OF 1','SELECT @parameter FROM cat.a',
    'DELETE FROM cat.a','SELECT 1','SELECT * FROM cat.a; SELECT * FROM cat.b',
])
def test_unknown_or_session_dependent_reads_are_never_cached(tmp_path,query):
    c,_=fixture(tmp_path);assert c.key(query,'rows') is None


def test_over_limit_tables_are_not_reusable(tmp_path):
    c,_=fixture(tmp_path,snapshot={'a':None,'b':'b'*64})
    assert c.key('SELECT count(*) FROM cat.a','scalar') is None
    assert c.key('SELECT count(*) FROM cat.b','scalar')


def test_exact_sql_and_engine_changes_invalidate_cache(tmp_path):
    c,_=fixture(tmp_path);query='SELECT count(*) FROM cat.a';c.scalar(query);c.finish(fingerprints=c.snapshot)
    changed,calls=fixture(tmp_path,engine='new-runtime');changed.scalar(query);assert calls==[query]
    changed,calls=fixture(tmp_path);changed.scalar(query+' ');assert calls==[query+' ']


def test_corrupt_entries_are_ignored(tmp_path):
    c,_=fixture(tmp_path);query='SELECT count(*) FROM cat.a';c.scalar(query);c.finish(fingerprints=c.snapshot)
    path=next(tmp_path.glob('*.json'));record=json.loads(path.read_text());record['value']=['literal',999];path.write_text(json.dumps(record))
    other,calls=fixture(tmp_path);assert other.scalar(query)==2 and calls==[query]


def test_errors_are_not_cached_and_incomplete_bulk_results_are_rejected(tmp_path):
    c,_=fixture(tmp_path)
    def fail(sql):raise RuntimeError('real engine failure')
    c.raw_scalar=fail
    with pytest.raises(RuntimeError):c.scalar('SELECT count(*) FROM cat.a')
    assert not c.pending
    c.raw_many=lambda sqls:[]
    with pytest.raises(ValueError,match='Incomplete'):c.scalars(['SELECT count(*) FROM cat.a'])


def test_all_supported_value_types_round_trip_exactly():
    value=[None,True,5,'x',1.25,-0.0,Decimal('123.4500'),date(2026,1,1),
           datetime(2026,1,1,0,0,0,123456),b'\x00\xff',(3,4),{'key':['value']}]
    assert m._decode(m._encode(value))==value


def test_fingerprint_query_captures_schema_nulls_multiplicity_full_time_and_limit():
    sql=m.fingerprint_sql('cat.a',max_rows=3000)
    assert 'typeof(first(struct(*)))' in sql
    assert 'sort_array(collect_list(' in sql
    assert "'ignoreNullFields','false'" in sql and 'SSSSSS' in sql
    assert 'count(*) > 3000 THEN NULL' in sql and 'LIMIT 3001' in sql
    import sqlglot
    assert sqlglot.parse_one(sql,read='spark')
