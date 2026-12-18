from __future__ import annotations

import json

from telco_synthetic_data_framework.status import compare, status


def _report(path, rid, *, high, medium, holdout, new=0, passed=False, inputs=None, questions=True):
    q = {"questions": 60, "new_questions": new, "status_counts": {"plausible": 30},
         "release": {"passed": passed, "open_high": high, "open_medium": medium, "regressions": 0,
                     "holdout_red_flag_share": holdout, "holdout_questions": 12},
         "findings": [{"finding_key": f"q{i}", "status": "open", "message": f"finding {i}"} for i in range(high + medium)]}
    report = {"round_id": rid, "inputs": inputs or {"binding": "a", "framework_code": "x"},
              "release": {"hard_checks_passed": True, "profile_passed": True, "benchmarks_passed": True,
                          "questions_passed": passed if questions else None, "passed": passed},
              "profile": {"release": {"open_high": 0, "open_medium": 0}, "findings": []},
              "benchmarks": [{"benchmark_id": "churn", "value": 0.02}], "questions": q if questions else None}
    folder = path / f"round_{rid}"
    folder.mkdir()
    (folder / "report.json").write_text(json.dumps(report))


def test_status_finds_stall_and_warns_about_several_changes(tmp_path):
    _report(tmp_path, "1", high=5, medium=5, holdout=0.5, new=40)
    _report(tmp_path, "2", high=5, medium=5, holdout=0.5, inputs={"binding": "b", "framework_code": "y"})
    _report(tmp_path, "3", high=6, medium=5, holdout=0.5, inputs={"binding": "c", "framework_code": "y"})
    _report(tmp_path, "4", high=5, medium=6, holdout=0.55, inputs={"binding": "c", "framework_code": "z"})
    result = status(tmp_path)
    assert result["should_stop"] and "three rounds" in result["stop_conditions"][0]
    assert any("round 2" in w and "2 inputs changed" in w for w in result["warnings"])
    assert result["rounds"][3]["changed"] == ["framework_code"]


def test_status_continues_while_improving_and_stops_on_release(tmp_path):
    _report(tmp_path, "1", high=5, medium=5, holdout=0.5, new=40)
    _report(tmp_path, "2", high=3, medium=5, holdout=0.4)
    assert not status(tmp_path)["should_stop"]
    _report(tmp_path, "3", high=0, medium=0, holdout=0.1, new=20, passed=True)
    assert "released on a round that added new questions" in status(tmp_path)["stop_conditions"]


def test_compare_reports_closed_findings_and_suggests_keep(tmp_path):
    _report(tmp_path, "1", high=3, medium=2, holdout=0.5)
    _report(tmp_path, "2", high=2, medium=2, holdout=0.5, inputs={"binding": "b", "framework_code": "x"})
    facts = compare(tmp_path, "1", "2")
    assert facts["inputs_changed"] == ["binding"]
    assert facts["closed"] == ["finding 4"] and facts["suggestion"].startswith("keep")


def test_refresh_bank_does_not_hide_findings_closed_in_later_rounds(tmp_path):
    _report(tmp_path,'1',high=0,medium=0,holdout=.4)
    _report(tmp_path,'2',high=1,medium=2,holdout=.4,new=15)
    _report(tmp_path,'3',high=0,medium=2,holdout=.4)
    _report(tmp_path,'4',high=0,medium=1,holdout=.5)
    assert not status(tmp_path)['should_stop']


def test_closed_finding_counts_even_when_another_finding_opens(tmp_path):
    for rid in range(1,5):
        _report(tmp_path,str(rid),high=0,medium=1,holdout=.4)
        path=tmp_path/f'round_{rid}'/'report.json'
        report=json.loads(path.read_text())
        report['questions']['findings'][0]['finding_key']=f'unique-{rid}'
        path.write_text(json.dumps(report))
    assert not status(tmp_path)['should_stop']


def test_holdout_improvement_is_measured_against_the_previous_round(tmp_path):
    for rid,share in enumerate([.2,.5,.45,.4],1):
        _report(tmp_path,str(rid),high=0,medium=1,holdout=share)
    assert not status(tmp_path)['should_stop']


def test_three_stalled_transitions_are_still_required_after_an_improvement(tmp_path):
    for rid,share in enumerate([.5,.4,.4,.4],1):
        _report(tmp_path,str(rid),high=0,medium=1,holdout=share)
    assert not status(tmp_path)['should_stop']
    _report(tmp_path,'5',high=0,medium=1,holdout=.4)
    assert status(tmp_path)['should_stop']


def test_unavailable_holdout_share_does_not_establish_a_stall(tmp_path):
    for rid in range(1,5):_report(tmp_path,str(rid),high=0,medium=1,holdout=None)
    assert not status(tmp_path)['should_stop']


def test_legacy_reports_compare_each_adjacent_open_count(tmp_path):
    for rid,medium in enumerate([0,3,2,1],1):
        _report(tmp_path,str(rid),high=0,medium=medium,holdout=.4)
        path=tmp_path/f'round_{rid}'/'report.json';report=json.loads(path.read_text())
        report['questions'].pop('findings');path.write_text(json.dumps(report))
    assert not status(tmp_path)['should_stop']
