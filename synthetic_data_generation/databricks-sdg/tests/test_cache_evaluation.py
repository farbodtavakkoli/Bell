from copy import deepcopy
import json
import pytest
from test_evaluation_phase_progress import pipeline, rounds
from telco_synthetic_data_framework import query_cache as cachemod


def test_cache_preserves_failures_judges_holdouts_and_reasks_questions(tmp_path,monkeypatch):
    operations,options=pipeline(monkeypatch)
    original_scalar=options['scalar']
    options['scalar']=lambda sql:'spark-test' if sql=='SELECT version()' else original_scalar(sql)
    spec={'name':'cache','tables':[{'name':'lab.data','columns':[{'name':'id','type':'int'}]}]}
    sql='SELECT count(*) FROM lab.data'
    original=rounds.compile_checks
    def compile_checks(*args,**kwargs):
        checks=original(*args,**kwargs);checks[0]['sql']=sql;return checks
    monkeypatch.setattr(rounds,'compile_checks',compile_checks)
    monkeypatch.setattr(cachemod,'fingerprint_tables',lambda *a,**k:{'lab.data':'a'*64})
    baseline=rounds.evaluate_round(spec,round_id='1',out_dir=tmp_path/'normal',**options)
    operations.clear()
    first=rounds.evaluate_round(spec,round_id='1',out_dir=tmp_path/'cached',query_cache=tmp_path/'cache',**options)
    operations.clear()
    second=rounds.evaluate_round(spec,round_id='2',out_dir=tmp_path/'cached',query_cache=tmp_path/'cache',**options)
    assert first.pop('query_cache')['snapshot_verified']
    assert first==baseline
    stats=second.pop('query_cache');assert stats['reused_reads']>=1 and stats['snapshot_verified']
    assert second['hard_checks']==baseline['hard_checks']
    assert second['release']==baseline['release'] and second['release']['passed'] is False
    assert ('batch',[sql]) not in operations
    assert operations.count(('questions','2'))==1
    assert all(action in operations for action in [('judge','one'),('judge','two'),('holdout','private_holdout')])


def test_changed_snapshot_cannot_publish_a_report_or_cache_entries(tmp_path,monkeypatch):
    _,options=pipeline(monkeypatch)
    original_scalar=options['scalar']
    options['scalar']=lambda sql:'spark-test' if sql=='SELECT version()' else original_scalar(sql)
    values=iter([{'lab.data':'a'*64},{'lab.data':'b'*64}])
    monkeypatch.setattr(cachemod,'fingerprint_tables',lambda *a,**k:next(values))
    with pytest.raises(ValueError,match='changed during'):
        rounds.evaluate_round({'name':'changed','tables':[{'name':'lab.data','columns':[]}]},round_id='1',
            out_dir=tmp_path,query_cache=tmp_path/'cache',**options)
    assert not (tmp_path/'round_1/report.json').exists()
    assert not list((tmp_path/'cache').iterdir())
