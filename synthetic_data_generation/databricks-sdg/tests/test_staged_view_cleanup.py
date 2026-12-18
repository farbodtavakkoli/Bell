"""Managed publication removes its temporary aliases and retains other owners."""
import uuid

from test_serverless_staging import managed_engine, forbid_cache
from test_staged_credit_publication import staged_fixture


def test_managed_cleanup_removes_only_this_runs_views_and_finishes_before_return(managed_engine,monkeypatch):
    engine,namespace=managed_engine;spark=engine.spark
    spec,binding,world,data=staged_fixture();forbid_cache(monkeypatch,spark)
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_WRITE_PARALLELISM','3')
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_DERIVE_PARALLELISM','2')
    external='_telco_stage_'+uuid.uuid4().hex+'_0'
    unrelated='unrelated_'+uuid.uuid4().hex
    aliases=[external,external+'_stored',unrelated]
    for alias in aliases:spark.range(1).createOrReplaceTempView(alias)
    try:
        result=engine.publish_staged(spec,data,binding,world)
        assert result['status']=='complete'
        remaining={row.name for row in spark.catalog.listTables() if row.isTemporary}
        assert set(aliases)<=remaining
        assert not any(name.startswith('_telco_stage_'+result['publication_id']+'_') for name in remaining)
        stages={row.name for row in spark.catalog.listTables(namespace)}
        assert not any(name.startswith('_telco_stage_'+result['publication_id']+'_') for name in stages)
        assert engine.rows('SELECT * FROM '+engine.table_ref('contract.credit'))[0]['amount']==20
    finally:
        for alias in aliases:spark.catalog.dropTempView(alias)
