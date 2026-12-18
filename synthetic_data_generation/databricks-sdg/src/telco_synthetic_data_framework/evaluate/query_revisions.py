"""Explicit, locally queued revisions of nonholdout frozen SQL."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile


def query_hash(question):
    """SHA256 of the exact ordered SQL strings, encoded as compact UTF-8 JSON.

    Whitespace and query order are significant. Legacy single-SQL banks use a
    one-element list, matching the queries executed by the question loop.
    """
    queries = question.get('queries') or ([question['sql']] if question.get('sql') else [])
    if not isinstance(queries, list) or any(not isinstance(sql, str) for sql in queries):
        raise ValueError('Frozen queries must be a list of SQL strings')
    return hashlib.sha256(json.dumps(queries, ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()


def _request_revision(store, question_id, *, reason, expected_query_hash, source_status):
    """Archive one nonholdout query and queue its revision without invoking models.

    Call only while the loop is idle. The local bank update is atomic. Existing
    verdicts, reports and all other question definitions are never written here.
    """
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError('A specific SQL revision reason is required')
    bank_path = Path(store) / 'bank.json'
    bank = json.loads(bank_path.read_text())
    matches = [question for question in bank if question.get('question_id') == question_id]
    if len(matches) != 1:
        raise ValueError('Expected exactly one existing question')
    question = matches[0]
    if question.get('holdout') is not False:
        raise ValueError('SQL revision requires an explicitly nonholdout question')
    if question.get('pending_sql_revision'):
        raise ValueError('This question already has a pending SQL revision')
    executable = bool(question.get('queries') or question.get('sql'))
    if source_status == 'ok' and (question.get('sql_status') != 'ok' or not executable):
        raise ValueError('SQL revision requires an executable frozen query')
    if source_status == 'unanswerable' and (question.get('sql_status') != 'unanswerable' or executable):
        raise ValueError('Context retry requires an unanswerable decision without SQL')
    actual_hash = query_hash(question)
    if expected_query_hash != actual_hash:
        raise ValueError('Original-query hash is stale or does not match the exact frozen queries')
    version = question.get('sql_version', 1)
    if type(version) is not int or version < 1:
        raise ValueError('SQL version must be a positive integer')
    revision_id = 'SQLR-' + hashlib.sha256(f'{question_id}|{version}|{actual_hash}'.encode()).hexdigest()[:16]
    archive = {key: deepcopy(question.get(key)) for key in ('sql', 'queries', 'approach', 'sql_status', 'sql_round')}
    revision = {'revision_id': revision_id, 'from_version': version, 'to_version': version + 1,
                'original_query_hash': actual_hash, 'original': archive, 'reason': reason.strip(),
                'requested_at': datetime.now(timezone.utc).isoformat(), 'status': 'pending', 'attempts': []}
    question.setdefault('sql_revisions', []).append(revision)
    question['pending_sql_revision'] = revision_id
    question['sql_status'] = 'pending'
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=bank_path.parent,
                                         prefix='.sql-revision-', delete=False) as target:
            temporary = Path(target.name)
            json.dump(bank, target, indent=1, ensure_ascii=False)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, bank_path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
    return deepcopy(revision)


def request_sql_revision(store, question_id, *, reason, expected_query_hash):
    """Archive and revise one executable nonholdout query while the loop is idle."""
    return _request_revision(store, question_id, reason=reason,
                             expected_query_hash=expected_query_hash, source_status='ok')


def request_context_retry(store, question_id, *, reason, expected_query_hash):
    """Archive a nonholdout no-SQL decision for an explicit schema-context retry.

    The question, expectation, judges and previous verdicts remain unchanged.
    A genuine schema limitation can remain unanswerable after the retry.
    """
    return _request_revision(store, question_id, reason=reason,
                             expected_query_hash=expected_query_hash, source_status='unanswerable')


def rewrite_pending(loop, question, round_id):
    """Use the existing writer and preserve the original evidence across retries."""
    revision_id = question.get('pending_sql_revision')
    if not revision_id:
        return loop.write_sql(question, round_id)
    if question.get('holdout') is not False:
        raise ValueError('Pending SQL revisions cannot target a holdout')
    current = deepcopy(question)
    records = [row for row in current.get('sql_revisions', []) if row.get('revision_id') == revision_id]
    if len(records) != 1:
        raise ValueError('Pending SQL revision has no unique archive')
    revision = records[0]
    if query_hash(revision['original']) != revision['original_query_hash']:
        raise ValueError('Pending SQL revision archive hash does not match')
    original = revision['original']
    current.update({key: deepcopy(original.get(key)) for key in ('sql', 'queries', 'approach')})
    feedback = 'An explicit SQL semantic revision was requested. Evidence and reason: ' + revision['reason']
    rewritten = loop.write_sql(current, round_id, feedback=feedback)
    record = next(row for row in rewritten['sql_revisions'] if row['revision_id'] == revision_id)
    record['attempts'].append({'round_id': round_id, 'sql_status': rewritten['sql_status'],
                               'sql': rewritten.get('sql'), 'queries': rewritten.get('queries'),
                               'approach': rewritten.get('approach')})
    rewritten['sql_revision_attempt_round'] = round_id
    rewritten['rewritten_round'] = round_id
    record['status'] = 'pending'
    return rewritten


def revision_event(question, round_id):
    if question.get('sql_revision_attempt_round') != round_id:
        return None
    record = next(row for row in reversed(question['sql_revisions'])
                  if row['attempts'] and row['attempts'][-1]['round_id'] == round_id)
    if question.get('pending_sql_revision') == record['revision_id']:
        record['attempts'][-1].update({key: deepcopy(question.get(key))
            for key in ('sql_status', 'sql', 'queries', 'approach')})
        if question['sql_status'] in {'ok', 'unanswerable'}:
            question['sql_version'] = record['to_version']
            record.update(status='applied', applied_round=round_id, new_query_hash=query_hash(question))
            question.pop('pending_sql_revision')
    return {'question_id': question['question_id'],
            **{key: record.get(key) for key in ('revision_id', 'from_version', 'to_version',
                'original_query_hash', 'new_query_hash', 'reason', 'status')},
            'classification': 'query_correction', 'generated_data_improvement': False}
