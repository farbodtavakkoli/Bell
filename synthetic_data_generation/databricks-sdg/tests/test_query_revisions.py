"""Explicit SQL corrections preserve measurements and isolate comparison attribution."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.evaluate.loop import Models, QuestionLoop, default_contract
from telco_synthetic_data_framework.evaluate.query_revisions import query_hash, request_sql_revision
from telco_synthetic_data_framework.status import compare

OLD = 'SELECT COUNT(*) AS observed FROM lab.agreement WHERE closed_at IS NOT NULL'
NEW = 'SELECT COUNT(*) AS observed FROM lab.agreement WHERE planned_expiry IS NOT NULL'
REASON = 'Upcoming expiry uses the planned contractual expiry. Actual closure is a separate event.'


def fixture(path, *, holdout=False, queries=None):
    spec = {'name': 'agreements', 'tables': [{'name': 'lab.agreement', 'columns': [
        {'name': 'id', 'type': 'string'}, {'name': 'closed_at', 'type': 'timestamp'},
        {'name': 'planned_expiry', 'type': 'timestamp'}]}]}
    contract = default_contract(spec)
    contract['personas'] = [{'persona_id': 'reviewer', 'title': 'Reviewer', 'cares_about': 'agreements'}]
    contract['batch'].update(initial_questions=1, new_questions_per_iteration=0, parallelism=1)
    contract['release_criteria'].update(min_questions_per_persona=1, min_holdout_questions=0)
    state = {'sql': NEW, 'severity': 'none', 'writer_calls': [], 'judge_calls': [], 'executed': [], 'invalid_reply': False}
    def unused(*args, **kwargs):
        pytest.fail('Frozen questions must not invoke the question generator')
    def writer(messages, **kwargs):
        state['writer_calls'].append(deepcopy(messages))
        return 'not json' if state['invalid_reply'] else json.dumps({'queries': [state['sql']], 'approach': 'Use planned expiry'})
    def judge(name):
        def run(messages, **kwargs):
            state['judge_calls'].append((name, deepcopy(messages)))
            return json.dumps({'severity': state['severity'], 'answerable': True,
                               'red_flag': 'Review measured expiry' if state['severity'] != 'none' else ''})
        return run
    def rows(sql):
        state['executed'].append(sql)
        return ['observed'], [[1]]
    models = Models(generator=unused, sql_agent=writer, judges=[('original-a', judge('original-a')), ('original-b', judge('original-b'))])
    loop = QuestionLoop(spec, contract, rows=rows, table_ref=lambda name: name, dialect='spark', models=models, store=path)
    question = {'question_id': 'BQ-expiry', 'question': 'How many agreements expire soon?',
        'persona_id': 'reviewer', 'question_type': 'rate', 'domains': ['lab'], 'expectation': 'Use planned contractual expiry',
        'holdout': holdout, 'sql': OLD, 'sql_status': 'ok', 'sql_round': '0', 'added_round': '0', 'approach': 'Count closures'}
    if queries is not None:
        question['queries'] = queries
    (path / 'bank.json').write_text(json.dumps([question]))
    return loop, state


def request(loop):
    return loop.request_sql_revision('BQ-expiry', reason=REASON, expected_query_hash=query_hash(loop.bank()[0]))


@pytest.mark.parametrize('queries', [None, [OLD], [OLD, 'SELECT COUNT(*) FROM lab.agreement']])
def test_default_freezing_calls_no_writer_and_preserves_exact_queries(tmp_path, queries):
    loop, state = fixture(tmp_path, queries=queries)
    before = loop.bank()
    first = loop.round('1', add_questions=False)
    loop.round('2', add_questions=False)
    assert loop.bank() == before and not state['writer_calls']
    assert 'sql_revisions' not in first and 'sql_query_versions' not in first
    assert 'sql_revision' not in first['verdicts'][0]


def test_hash_binds_every_exact_query_in_order_and_legacy_equivalence():
    listed = [OLD, NEW]
    expected = hashlib.sha256(json.dumps(listed, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    assert query_hash({'queries': listed, 'sql': 'ignored legacy value'}) == expected
    assert query_hash({'queries': listed[::-1]}) != expected
    assert query_hash({'queries': [OLD, NEW + ' ']}) != expected
    assert query_hash({'sql': OLD}) == query_hash({'queries': [OLD]})


@pytest.mark.parametrize('reason', ['', '   ', None, 42])
def test_required_reason_rejects_without_writing(tmp_path, reason):
    loop, state = fixture(tmp_path)
    before = (tmp_path / 'bank.json').read_bytes()
    with pytest.raises(ValueError, match='reason'):
        loop.request_sql_revision('BQ-expiry', reason=reason, expected_query_hash=query_hash(loop.bank()[0]))
    assert (tmp_path / 'bank.json').read_bytes() == before and not state['writer_calls']


def test_stale_hash_of_one_query_rejects_full_list_without_writing(tmp_path):
    loop, _ = fixture(tmp_path, queries=[OLD, NEW])
    before = (tmp_path / 'bank.json').read_bytes()
    with pytest.raises(ValueError, match='hash'):
        loop.request_sql_revision('BQ-expiry', reason=REASON, expected_query_hash=query_hash({'sql': OLD}))
    assert (tmp_path / 'bank.json').read_bytes() == before


@pytest.mark.parametrize('holdout', [True, None, 0, 'false'])
def test_only_explicit_nonholdout_questions_are_eligible(tmp_path, holdout):
    loop, state = fixture(tmp_path, holdout=holdout)
    before = (tmp_path / 'bank.json').read_bytes()
    with pytest.raises(ValueError, match='nonholdout'):
        request(loop)
    assert (tmp_path / 'bank.json').read_bytes() == before and not state['writer_calls']


def test_request_is_durable_pending_archive_and_keeps_prior_verdict_bytes(tmp_path):
    loop, state = fixture(tmp_path, queries=[OLD])
    loop.round('1', add_questions=False)
    verdicts = (tmp_path / 'verdicts.jsonl').read_bytes()
    previous = deepcopy(loop.bank()[0])
    state['writer_calls'].clear();state['judge_calls'].clear();state['executed'].clear()
    receipt = request(loop)
    pending = loop.bank()[0]
    assert receipt['status'] == 'pending' and receipt['from_version'] == 1 and receipt['to_version'] == 2
    assert receipt['original']['sql'] == OLD and receipt['original']['queries'] == [OLD]
    assert receipt['original_query_hash'] == query_hash(previous)
    assert pending['sql'] == OLD and pending['queries'] == [OLD] and pending['sql_status'] == 'pending'
    assert not state['writer_calls'] and not state['judge_calls'] and not state['executed']
    assert (tmp_path / 'verdicts.jsonl').read_bytes() == verdicts
    assert not list(tmp_path.glob('.sql-revision-*'))
    before = (tmp_path / 'bank.json').read_bytes()
    with pytest.raises(ValueError, match='already.*pending'):
        request(loop)
    assert (tmp_path / 'bank.json').read_bytes() == before


def test_next_round_uses_same_writer_and_judges_and_new_version_is_not_regression(tmp_path):
    loop, state = fixture(tmp_path)
    loop.round('1', add_questions=False)
    prior = (tmp_path / 'verdicts.jsonl').read_bytes()
    request(loop)
    restarted = QuestionLoop(loop.spec, loop.contract, rows=loop.rows, table_ref=loop.table_ref,
        dialect=loop.dialect, models=loop.models, store=tmp_path)
    state['severity'] = 'high'
    result = restarted.round('2', add_questions=False)
    assert restarted.models is loop.models and restarted.contract is loop.contract
    assert len(state['writer_calls']) == 1
    prompt = state['writer_calls'][0][-1]['content']
    assert REASON in prompt and OLD in prompt
    assert [name for name, _ in state['judge_calls'][-2:]] == ['original-a', 'original-b']
    answer = result['verdicts'][0]
    assert answer['sql'] == NEW and answer['sql_version'] == 2
    assert not answer['regression'] and answer['comparable_to_previous_sql'] is False
    assert result['sql_revision_count'] == 1 and result['sql_query_versions'] == {'BQ-expiry': 2}
    assert result['sql_revisions'][0]['classification'] == 'query_correction'
    assert result['sql_revisions'][0]['generated_data_improvement'] is False
    stored = loop.bank()[0]
    assert 'pending_sql_revision' not in stored and stored['sql_revisions'][0]['original']['sql'] == OLD
    assert stored['sql_revisions'][0]['new_query_hash'] == query_hash(stored)
    assert (tmp_path / 'verdicts.jsonl').read_bytes().startswith(prior)
    writer_count = len(state['writer_calls'])
    assert 'sql_revisions' not in loop.round('3', add_questions=False)
    assert len(state['writer_calls']) == writer_count


def test_failed_revision_retries_next_round_with_original_evidence_and_one_archive(tmp_path):
    loop, state = fixture(tmp_path)
    request(loop)
    state['invalid_reply'] = True
    failed = loop.round('1', add_questions=False)
    stored = loop.bank()[0]
    assert stored['pending_sql_revision'] and stored['sql_revisions'][0]['status'] == 'pending'
    assert 'sql_version' not in stored and failed['sql_revisions'][0]['status'] == 'pending'
    state['invalid_reply'] = False
    loop.round('2', add_questions=False)
    stored = loop.bank()[0]
    assert stored['sql_version'] == 2 and len(stored['sql_revisions']) == 1
    assert len(stored['sql_revisions'][0]['attempts']) == 2
    assert REASON in state['writer_calls'][-1][-1]['content'] and OLD in state['writer_calls'][-1][-1]['content']


def test_second_revision_archives_version_two_without_changing_first_archive(tmp_path):
    loop, state = fixture(tmp_path)
    request(loop);loop.round('1', add_questions=False)
    original = deepcopy(loop.bank()[0]['sql_revisions'][0])
    state['sql'] = 'SELECT COUNT(id) AS observed FROM lab.agreement'
    request(loop);loop.round('2', add_questions=False)
    stored = loop.bank()[0]
    assert stored['sql_version'] == 3 and stored['sql_revisions'][0] == original
    assert stored['sql_revisions'][1]['from_version'] == 2
    assert stored['sql_revisions'][1]['original']['queries'] == [NEW]


def test_revision_leaves_all_other_questions_frozen(tmp_path):
    loop, state = fixture(tmp_path)
    bank = loop.bank();other = deepcopy(bank[0]);other['question_id'] = 'BQ-other';bank.append(other)
    (tmp_path / 'bank.json').write_text(json.dumps(bank))
    request(loop);loop.round('1', add_questions=False)
    assert next(q for q in loop.bank() if q['question_id'] == 'BQ-other') == other
    assert len(state['writer_calls']) == 1


def test_pending_archive_tamper_and_holdout_flip_fail_before_writer(tmp_path):
    loop, state = fixture(tmp_path)
    request(loop)
    bank = loop.bank();bank[0]['sql_revisions'][0]['original']['sql'] += ' '
    (tmp_path / 'bank.json').write_text(json.dumps(bank))
    with pytest.raises(ValueError, match='archive hash'):
        loop.round('1', add_questions=False)
    assert not state['writer_calls']
    bank[0]['holdout'] = True
    (tmp_path / 'bank.json').write_text(json.dumps(bank))
    with pytest.raises(ValueError, match='holdout'):
        loop.round('1', add_questions=False)


def test_existing_stricter_guard_rewrite_stays_automatic_without_explicit_revision(tmp_path):
    loop, state = fixture(tmp_path)
    bank = loop.bank();bank[0]['sql'] = 'SELECT current_date() FROM lab.agreement'
    (tmp_path / 'bank.json').write_text(json.dumps(bank))
    result = loop.round('1', add_questions=False)
    assert len(state['writer_calls']) == 1 and loop.bank()[0]['sql'] == NEW
    assert 'sql_revision_count' not in result and 'sql_revisions' not in loop.bank()[0]


def save_report(path, rid, *, findings, versions=None, events=None):
    q = {'questions': 2, 'new_questions': 0, 'status_counts': {'plausible': 2 - len(findings)},
        'release': {'open_high': sum(f['severity'] == 'high' for f in findings), 'open_medium': 0,
                    'regressions': 0, 'holdout_red_flag_share': 0, 'holdout_questions': 0}, 'findings': findings}
    if versions:q['sql_query_versions'] = versions
    if events:q['sql_revisions'] = events
    report = {'round_id': rid, 'release': {'passed': False, 'hard_checks_passed': True, 'benchmarks_passed': True},
        'profile': {'release': {'open_high': 0, 'open_medium': 0}, 'findings': []}, 'questions': q, 'benchmarks': []}
    folder = path / f'round_{rid}';folder.mkdir();(folder / 'report.json').write_text(json.dumps(report))


def finding(qid):
    return {'finding_key': f'business_question|{qid}|', 'object_name': 'question.' + qid,
            'status': 'open', 'severity': 'high', 'message': qid + ' needs review'}


def test_compare_separates_corrected_query_and_does_not_credit_it_as_data_improvement(tmp_path):
    save_report(tmp_path, '1', findings=[finding('BQ-expiry')])
    save_report(tmp_path, '2', findings=[], versions={'BQ-expiry': 2}, events=[{'question_id': 'BQ-expiry'}])
    result = compare(tmp_path, '1', '2')
    assert result['closed'] == [] and result['query_corrections']['closed'] == ['BQ-expiry needs review']
    assert result['query_correction_counts'] == {'questions': 1, 'closed': 1, 'opened': 0}
    assert not result['suggestion'].startswith('keep')


def test_compare_allows_unaffected_data_fix_to_provide_keep_evidence(tmp_path):
    save_report(tmp_path, '1', findings=[finding('BQ-expiry'), finding('BQ-data')])
    save_report(tmp_path, '2', findings=[], versions={'BQ-expiry': 2}, events=[{'question_id': 'BQ-expiry'}])
    result = compare(tmp_path, '1', '2')
    assert result['closed'] == ['BQ-data needs review']
    assert result['suggestion'].startswith('keep')
    assert result['comparable_question_counts']['before']['high'] == 1
    assert result['comparable_question_counts']['after']['high'] == 0


def test_compare_spanning_revision_retains_scope_but_later_same_version_is_comparable(tmp_path):
    save_report(tmp_path, '1', findings=[finding('BQ-expiry')])
    save_report(tmp_path, '2', findings=[finding('BQ-expiry')], versions={'BQ-expiry': 2}, events=[{'question_id': 'BQ-expiry'}])
    save_report(tmp_path, '3', findings=[], versions={'BQ-expiry': 2})
    spanning = compare(tmp_path, '1', '3')
    assert spanning['closed'] == [] and not spanning['suggestion'].startswith('keep')
    later = compare(tmp_path, '2', '3')
    assert later['closed'] == ['BQ-expiry needs review'] and later['suggestion'].startswith('keep')
    assert 'sql_revised_questions' not in later


def test_prior_verdict_bytes_with_crlf_are_retained_exactly(tmp_path):
    loop, _ = fixture(tmp_path)
    loop.round('1', add_questions=False)
    path = tmp_path / 'verdicts.jsonl'
    original = path.read_bytes().replace(b'\n', b'\r\n')
    path.write_bytes(original)
    request(loop);loop.round('2', add_questions=False)
    assert path.read_bytes().startswith(original)


def test_archive_records_final_sql_after_existing_automatic_judge_correction(tmp_path):
    loop, state = fixture(tmp_path)
    request(loop)
    judge_calls = []
    def judge(messages, **kwargs):
        judge_calls.append(messages)
        problem = 'Use the precise planned expiry field' if len(judge_calls) <= 2 else ''
        if not problem:
            state['sql'] = 'SELECT COUNT(id) AS observed FROM lab.agreement'
        return json.dumps({'answerable': True, 'severity': 'none', 'query_problem': problem})
    calls = []
    def writer(messages, **kwargs):
        sql = NEW if not calls else 'SELECT COUNT(id) AS observed FROM lab.agreement'
        calls.append(sql)
        return json.dumps({'queries': [sql], 'approach': 'Planned contract review'})
    loop.models.sql_agent = writer
    loop.models.judges = [('original-a', judge), ('original-b', judge)]
    result = loop.round('1', add_questions=False)
    stored = loop.bank()[0]
    assert len(calls) == 2
    assert stored['sql_revisions'][0]['new_query_hash'] == query_hash(stored)
    assert stored['sql_revisions'][0]['attempts'][-1]['queries'] == [calls[-1]]
    assert result['sql_revisions'][0]['new_query_hash'] == query_hash(stored)


def test_round_report_and_brief_expose_correction_count_without_changing_release_rules(tmp_path, monkeypatch):
    import importlib
    module = importlib.import_module('telco_synthetic_data_framework.evaluate.round')
    loop, _ = fixture(tmp_path / 'questions')
    request(loop)
    monkeypatch.setattr(module, 'profile', lambda *args, **kwargs: {
        'release': {'passed': True, 'open_high': 0, 'open_medium': 0}, 'findings': []})
    report = module.evaluate_round({'name': 'empty', 'tables': []}, round_id='1', out_dir=tmp_path / 'reports',
        scalar=lambda sql: 0, rows=lambda sql: [], table_ref=lambda name: name, dialect='spark', question_loop=loop)
    assert report['questions']['sql_revision_count'] == 1
    assert report['questions']['sql_query_versions'] == {'BQ-expiry': 2}
    brief = (tmp_path / 'reports/round_1/brief.md').read_text()
    assert 'SQL measurement corrections: BQ-expiry' in brief
    assert 'not evidence of improved generated data' in brief
