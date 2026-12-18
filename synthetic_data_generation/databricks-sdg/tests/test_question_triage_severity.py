"""A lower-severity disposition must not hide a later high or its regression."""
from __future__ import annotations

import json

import pytest

from telco_synthetic_data_framework.evaluate.loop import Models, QuestionLoop, default_contract
from telco_synthetic_data_framework.evaluate.questions import verdict_findings


QID = 'BQ-severity-bound-fixture'


def verdict(*, severity='high', status='data_gap', holdout=False):
    return {'question_id': QID, 'question': 'How many measurements were recorded?',
            'persona_id': 'reviewer', 'question_type': 'rate', 'domains': ['lab'],
            'expectation': 'Measurements are available.', 'severity': severity, 'status': status,
            'holdout': holdout, 'sql': 'SELECT COUNT(*) AS observed FROM lab.measurement',
            'red_flag': 'Related measurements are missing.', 'result_preview': {'columns': ['observed'], 'rows': [[0]]},
            'judgements': [], 'regression': False}


def contract_for(disposition, *, ceiling=None):
    row = {'question_id': QID, 'status': disposition, 'reason': 'Reviewed lower-severity interpretation.'}
    if ceiling is not None:
        row['max_severity'] = ceiling
    return {'triage': [row]}


@pytest.mark.parametrize('disposition', ['accepted', 'deferred'])
@pytest.mark.parametrize('status', ['red_flag', 'data_gap', 'unanswerable'])
def test_legacy_medium_disposition_cannot_close_later_high(disposition, status):
    [finding] = verdict_findings([verdict(status=status)], contract_for(disposition))
    assert finding['status'] == 'open'
    assert finding['severity'] == 'high'
    assert finding['triage_reason'] is None


@pytest.mark.parametrize('disposition', ['accepted', 'deferred'])
def test_medium_disposition_remains_applicable(disposition):
    [finding] = verdict_findings([verdict(severity='medium')], contract_for(disposition))
    assert finding['status'] == disposition
    assert finding['triage_reason'] == 'Reviewed lower-severity interpretation.'


@pytest.mark.parametrize('disposition', ['accepted', 'deferred'])
def test_explicit_high_review_can_apply(disposition):
    [finding] = verdict_findings([verdict()], contract_for(disposition, ceiling='high'))
    assert finding['status'] == disposition
    assert finding['severity'] == 'high'


def test_explicit_low_bound_does_not_apply_to_medium():
    [finding] = verdict_findings([verdict(severity='medium')], contract_for('accepted', ceiling='low'))
    assert finding['status'] == 'open'


def test_unknown_severity_bound_is_rejected():
    with pytest.raises(ValueError, match='max_severity'):
        verdict_findings([verdict()], contract_for('accepted', ceiling='urgent'))


def test_holdout_stays_measured_even_with_explicit_high_review():
    [finding] = verdict_findings([verdict(holdout=True)], contract_for('accepted', ceiling='high'))
    assert finding['status'] == 'holdout'


def loop_fixture(tmp_path, disposition, *, holdout=False):
    spec = {'name': 'measurement_fixture', 'tables': [{'name': 'lab.measurement',
            'columns': [{'name': 'measurement_id', 'type': 'long'}]}]}
    contract = default_contract(spec)
    contract['personas'] = [{'persona_id': 'reviewer', 'title': 'Data reviewer', 'cares_about': 'measurements'}]
    contract['triage'] = contract_for(disposition)['triage']
    contract['batch'].update({'initial_questions': 1, 'new_questions_per_iteration': 0, 'parallelism': 1})
    # This tiny deterministic fixture isolates existing release checks without a live engine.
    contract['release_criteria'].update({'min_questions_per_persona': 1, 'min_holdout_questions': 0})
    state = {'severity': 'medium'}

    def unused(*args, **kwargs):
        pytest.fail('A frozen bank must not invoke a writer or generator.')

    def judge(*args, **kwargs):
        severity = state['severity']
        return json.dumps({'severity': severity, 'answerable': True,
                           'red_flag': 'Related measurements are missing.' if severity != 'none' else '',
                           'data_gap': 'Related measurements are missing.' if severity == 'high' else ''})

    models = Models(generator=unused, sql_agent=unused, judges=[('first', judge), ('second', judge)])
    loop = QuestionLoop(spec, contract, rows=lambda sql: (['observed'], [[1]]), table_ref=lambda name: name,
                        dialect='spark', models=models, store=tmp_path)
    question = {key: value for key, value in verdict(holdout=holdout).items()
                if key in {'question_id', 'question', 'persona_id', 'question_type', 'domains', 'expectation', 'holdout', 'sql'}}
    question.update({'sql_status': 'ok', 'sql_round': '0', 'added_round': '0'})
    (tmp_path / 'bank.json').write_text(json.dumps([question]))
    return loop, state


@pytest.mark.parametrize('disposition', ['accepted', 'deferred'])
def test_later_high_restores_regression_and_fails_release(tmp_path, disposition):
    loop, state = loop_fixture(tmp_path, disposition)
    first = loop.round('1', add_questions=False)
    assert first['findings'][0]['status'] == disposition
    state['severity'] = 'none'
    assert loop.round('2', add_questions=False)['release']['passed']
    state['severity'] = 'high'
    third = loop.round('3', add_questions=False)
    [answer] = third['verdicts']
    assert answer['regression'] is True
    assert third['findings'][0]['status'] == 'open'
    assert third['release']['open_high'] == 1
    assert third['release']['regressions'] == 1
    assert not third['release']['passed']
    assert loop.bank()[0]['sql'] == 'SELECT COUNT(*) AS observed FROM lab.measurement'


def test_holdout_triage_does_not_suppress_measured_high_regression(tmp_path):
    loop, state = loop_fixture(tmp_path, 'accepted', holdout=True)
    state['severity'] = 'none'
    loop.round('1', add_questions=False)
    state['severity'] = 'high'
    second = loop.round('2', add_questions=False)
    assert second['verdicts'][0]['regression'] is True
    assert second['findings'][0]['status'] == 'holdout'
    assert second['release']['holdout_red_flag_share'] == 1.0
