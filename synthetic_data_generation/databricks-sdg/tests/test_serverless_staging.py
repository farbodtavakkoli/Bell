"""Managed Delta staging works without cache and with bounded Connect payloads."""
from copy import deepcopy
import re
import uuid

import pytest

from telco_synthetic_data_framework.engines import SparkEngine
from test_staged_credit_publication import staged_fixture


@pytest.fixture
def managed_engine(spark):
    namespace='credit_staging_'+uuid.uuid4().hex
    spark.sql('CREATE SCHEMA `'+namespace+'`')
    engine=SparkEngine(spark,lambda name:'`'+namespace+'`.`'+name.replace('.','__')+'`')
    yield engine,namespace
    assert re.fullmatch(r'credit_staging_[0-9a-f]{32}',namespace)
    spark.sql('DROP SCHEMA `'+namespace+'` CASCADE')


def forbid_cache(monkeypatch,spark):
    def unavailable(self,*args,**kwargs):
        raise AssertionError('serverless publication must not persist/cache DataFrames')
    frame_type=type(spark.range(1))
    monkeypatch.setattr(frame_type,'persist',unavailable)
    monkeypatch.setattr(frame_type,'cache',unavailable)


def test_managed_staging_freezes_each_version_without_cache_or_large_native_unions(managed_engine,monkeypatch):
    from telco_synthetic_data_framework import staged_publication
    engine,namespace=managed_engine;spark=engine.spark
    spec,binding,world,data=staged_fixture()
    forbid_cache(monkeypatch,spark)
    monkeypatch.setattr(staged_publication,'BATCH_ROWS',2)
    real_frame=staged_publication._frame;batch_sizes=[]
    def bounded(session,table,rows):
        batch_sizes.append(len(rows));assert len(rows)<=2
        return real_frame(session,table,rows)
    monkeypatch.setattr(staged_publication,'_frame',bounded)
    real_table=spark.table;stages=[]
    def table(name):
        if '._telco_stage_' in name or '.`_telco_stage_' in name:stages.append(name)
        return real_table(name)
    monkeypatch.setattr(spark,'table',table)
    spark.sql(f'CREATE TABLE `{namespace}`.`_telco_stage_external_v1` USING DELTA AS SELECT 1 AS value')
    result=engine.publish_staged(spec,data,binding,world)
    assert result['status']=='complete' and max(batch_sizes)==2
    source=engine.rows('SELECT * FROM '+engine.table_ref('contract.credit'))[0]
    bills={row['key']:row for row in engine.rows('SELECT * FROM '+engine.table_ref('money.statement'))}
    assert source['amount']==20 and bills['m']['opening']==180 and bills['j']['total']==100
    assert len(stages)>len(spec['tables']) and len(stages)==len(set(stages))
    assert all(re.fullmatch(re.escape('`'+namespace+'`')+r'\.`_telco_stage_'+result['publication_id']+r'_v[0-9]+`',name) for name in stages)
    remaining={table.name for table in spark.catalog.listTables(namespace)}
    assert '_telco_stage_external_v1' in remaining
    assert not any(name.startswith('_telco_stage_'+result['publication_id']) for name in remaining)


@pytest.mark.parametrize('failure',['private_validation','final_write'])
def test_managed_failure_marks_failed_and_drops_only_owned_staging_tables(managed_engine,monkeypatch,failure):
    from pyspark.sql.readwriter import DataFrameWriter
    engine,namespace=managed_engine;spark=engine.spark
    spec,binding,world,data=staged_fixture();forbid_cache(monkeypatch,spark)
    spark.sql(f'CREATE TABLE `{namespace}`.`_telco_stage_external_v1` USING DELTA AS SELECT 1 AS value')
    if failure=='private_validation':
        spec=deepcopy(spec)
        spec['rules']=[{'rule_id':'reject_fixture','approved':True,'severity':'hard','description':'Required zero validation count',
                        'sql':'SELECT key FROM {table:money.statement}'}]
        expected='rule:reject_fixture'
    else:
        real=DataFrameWriter.saveAsTable;target=engine.table_ref('money.adjustment')
        def save(self,name,*args,**kwargs):
            if name==target:raise RuntimeError('simulated final managed write failure')
            return real(self,name,*args,**kwargs)
        monkeypatch.setattr(DataFrameWriter,'saveAsTable',save);expected='simulated final managed write failure'
    with pytest.raises((ValueError,RuntimeError),match=expected):engine.publish_staged(spec,data,binding,world)
    marker=engine.rows(f'SELECT * FROM `{namespace}`.`_telco_publication_state`')[0]
    assert marker['status']=='failed'
    remaining={table.name for table in spark.catalog.listTables(namespace)}
    assert '_telco_stage_external_v1' in remaining
    assert not any(name.startswith('_telco_stage_'+marker['publication_id']) for name in remaining)
    if failure=='private_validation':assert 'money__statement' not in remaining
