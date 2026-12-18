from collections import Counter
from copy import deepcopy
from threading import Event
import pytest
from test_evaluation_phase_progress import pipeline, rounds


def test_parallel_questions_preserve_all_results_and_run_once(tmp_path,monkeypatch):
    operations,options=pipeline(monkeypatch)
    spec={'name':'parallel','tables':[]}
    baseline=rounds.evaluate_round(spec,round_id='1',out_dir=tmp_path/'serial',**options)
    before=deepcopy(operations);operations.clear();events=[]
    actual=rounds.evaluate_round(spec,round_id='1',out_dir=tmp_path/'parallel',parallel_questions=True,
        phase_progress=events.append,**options)
    assert actual==baseline
    assert Counter(map(repr,operations))==Counter(map(repr,before))
    assert operations.count(('questions','1'))==1
    assert Counter(e.get('phase') for e in events if e['event']=='phase_complete')==Counter(
        ['schema_checks','concept_checks','benchmarks','profile','business_questions'])
    assert (tmp_path/'serial/round_1/report.json').read_bytes()==(tmp_path/'parallel/round_1/report.json').read_bytes()


def test_models_and_checks_actually_overlap_before_profiling(tmp_path,monkeypatch):
    operations,options=pipeline(monkeypatch)
    check_started=Event();question_done=Event()
    original_compile=rounds.compile_checks;original_question=options['question_loop'].round;original_profile=rounds.profile
    def compile_checks(*args,**kwargs):
        check_started.set();return original_compile(*args,**kwargs)
    def ask(round_id):
        assert check_started.wait(2),'Question task did not overlap check execution'
        try:return original_question(round_id)
        finally:question_done.set()
    def profile(*args,**kwargs):
        assert question_done.wait(2),'Question work was deferred until after profiling'
        return original_profile(*args,**kwargs)
    monkeypatch.setattr(rounds,'compile_checks',compile_checks)
    monkeypatch.setattr(rounds,'profile',profile)
    options['question_loop'].round=ask
    report=rounds.evaluate_round({'name':'overlap','tables':[]},round_id='2',out_dir=tmp_path,
        parallel_questions=True,**options)
    assert report['release']['hard_checks_passed'] is False
    assert report['release']['questions_passed'] is True
    assert report['release']['passed'] is False


@pytest.mark.parametrize('failure',['schema_checks','business_questions'])
def test_parallel_failures_propagate_without_publishing_a_release(tmp_path,monkeypatch,failure):
    _,options=pipeline(monkeypatch,failure=failure)
    with pytest.raises(ValueError,match='phase operation failed'):
        rounds.evaluate_round({'name':'failure','tables':[]},round_id='1',out_dir=tmp_path,
            parallel_questions=True,**options)
    assert not (tmp_path/'round_1/report.json').exists()


def test_parallel_flag_without_questions_still_cannot_release(tmp_path,monkeypatch):
    _,options=pipeline(monkeypatch);options['question_loop']=None
    result=rounds.evaluate_round({'name':'no-questions','tables':[]},round_id='1',out_dir=tmp_path,
        parallel_questions=True,**options)
    assert result['release']['questions_passed'] is None and result['release']['passed'] is False
