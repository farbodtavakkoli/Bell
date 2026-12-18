"""Private derived-credit validation and an honest completion marker."""
from datetime import date, datetime
from copy import deepcopy

import pytest

from telco_synthetic_data_framework.controls import compile_checks
from telco_synthetic_data_framework.staged_publication import publish_staged
from test_credit_posting import fixture
from test_financial_timeline import statement


def staged_fixture():
    spec,binding,world,data=fixture()
    # Native opening debt is the frozen credit valuation input. Posting then
    # changes March debt, so re-running this valuation would create a cycle.
    data['money.statement'].append(statement('m',datetime(2026,3,1)))
    for index,row in enumerate(data['money.statement']):row['opening']=100*index
    binding['derived']={'contract.credit': '''
      SELECT 'c' AS key,s.key AS service,q.key AS observation,
      cast(b.opening*0.1 AS DOUBLE) amount,'accrued' state,DATE '2026-01-01' month,
      TIMESTAMP '2026-01-05 00:00:00' ended,cast(NULL AS STRING) adjustment
      FROM {contract.service} s CROSS JOIN {contract.observation} q
      JOIN {money.statement} b ON b.key='m'
    '''}
    return spec,binding,world,data


def test_staged_credit_valuation_is_frozen_and_stored_world_passes_every_hard_check(new_engine):
    spec,binding,world,data=staged_fixture();engine=new_engine()
    engine.prepare(spec)
    result=engine.publish_staged(spec,data,binding,world)
    assert result['status']=='complete' and result['posted_credits']==1
    source=engine.spark.read.format('delta').load(engine.location('contract.credit')).first()
    bills={r.key:r for r in engine.spark.read.format('delta').load(engine.location('money.statement')).collect()}
    assert source.amount==20 and bills['m'].opening==180 and bills['j'].total==100
    marker=engine.spark.read.format('delta').load(result['publication_marker']).first()
    assert marker.status=='complete' and marker.phase=='complete'
    assert result['counts']['money.credit_event']==2
    checks=[c for c in compile_checks(spec,engine.table_ref,binding=binding) if c['severity']=='hard']
    assert all(int(engine.scalar(c['sql']))==0 for c in checks)
    # Public checks detect a financially wrong stored balance.
    frame=engine.spark.read.format('delta').load(engine.location('money.statement'))
    frame.createOrReplaceTempView('credit_corrupt_bill')
    check=next(c for c in compile_checks(spec,engine.table_ref,binding=binding) if c['check_id']=='credit_posting:bill_balance')
    corrupt=check['sql'].replace(engine.table_ref('money.statement'),'(SELECT * EXCEPT(debt), debt+1 AS debt FROM credit_corrupt_bill)')
    assert engine.scalar(corrupt)==3


def test_failed_private_validation_does_not_replace_existing_public_tables(new_engine):
    spec,binding,world,data=staged_fixture();engine=new_engine()
    engine.publish_staged(spec,data,binding,world)
    original=[r.asDict() for r in engine.spark.read.format('delta').load(engine.location('money.statement')).collect()]
    # An unrelated hard constraint fails after posting, before final publication.
    spec=deepcopy(spec)
    spec['rules']=[{'rule_id':'reject_fixture','approved':True,'severity':'hard','description':'Required zero validation count',
                    'sql':'SELECT key FROM {table:money.statement}'}]
    with pytest.raises(ValueError,match='rule:reject_fixture'):
        engine.publish_staged(spec,data,binding,world)
    stored=[r.asDict() for r in engine.spark.read.format('delta').load(engine.location('money.statement')).collect()]
    assert stored==original
    marker=engine.spark.read.format('delta').load(engine.location('money._telco_publication_state')).first()
    assert marker.status=='failed' and marker.phase=='validation'


def test_final_write_failure_keeps_failed_publication_marker(new_engine,monkeypatch):
    from pyspark.sql.readwriter import DataFrameWriter
    spec,binding,world,data=staged_fixture();engine=new_engine();engine.prepare(spec)
    real=DataFrameWriter.save
    target=engine.location('money.adjustment')
    def save(self,path=None,*args,**kwargs):
        if path==target:raise RuntimeError('simulated final table failure')
        return real(self,path,*args,**kwargs)
    monkeypatch.setattr(DataFrameWriter,'save',save)
    with pytest.raises(RuntimeError,match='simulated final table failure'):
        engine.publish_staged(spec,data,binding,world)
    marker=engine.spark.read.format('delta').load(engine.location('money._telco_publication_state')).first()
    assert marker.status=='failed' and marker.phase=='publishing'
