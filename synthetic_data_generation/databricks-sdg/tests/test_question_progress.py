"""Question-stage metadata does not alter scoring, SQL or holdout evidence."""
import importlib
import json
import pytest
from test_question_triage_severity import loop_fixture


def test_question_progress_preserves_results_and_persisted_evidence(tmp_path):
    plain, _ = loop_fixture(tmp_path/'plain', 'accepted')
    measured, _ = loop_fixture(tmp_path/'measured', 'accepted')
    events=[]
    measured.progress=events.append
    expected=plain.round('1', add_questions=False)
    actual=measured.round('1', add_questions=False)
    assert actual==expected
    for name in ['bank.json','verdicts.jsonl','round_1.json']:
        assert (plain.store/name).read_bytes()==(measured.store/name).read_bytes()
    assert [e['stage'] for e in events]==[
        'question_generation_started','question_generation_complete','sql_writing_started','sql_writing_complete',
        'query_execution_started','query_execution_complete','judging_started','judging_complete','question_round_complete']
    assert all(e['questions']==1 and e['elapsed_seconds']>=0 for e in events)
    assert all(isinstance(value,(str,int,float)) for e in events for value in e.values())
    assert 'measurements' not in json.dumps(events)
    assert 'SELECT' not in json.dumps(events)
    assert events[2]['requested']==0


def test_default_question_progress_does_not_read_the_clock(tmp_path,monkeypatch):
    loop,_=loop_fixture(tmp_path,'accepted')
    def unexpected():raise AssertionError('Clock called without an observer')
    monkeypatch.setattr(importlib.import_module('telco_synthetic_data_framework.evaluate.loop'),'monotonic',unexpected)
    loop.round('1',add_questions=False)


def test_question_progress_callback_failure_is_visible(tmp_path):
    loop,_=loop_fixture(tmp_path,'accepted')
    original=(loop.store/'bank.json').read_bytes()
    def fail(event):raise ValueError('Observer unavailable')
    loop.progress=fail
    with pytest.raises(ValueError,match='Observer unavailable'):loop.round('1',add_questions=False)
    assert (loop.store/'bank.json').read_bytes()==original
    assert not (loop.store/'verdicts.jsonl').exists()
