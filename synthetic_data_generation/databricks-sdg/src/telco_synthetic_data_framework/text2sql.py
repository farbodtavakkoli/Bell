"""Optional SQL answer-correctness evaluation, separate from data realism scoring."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
import hashlib
import json
import math
import re

from .evaluate.loop import check_query, schema_text


def dataset_fingerprint(data):
    """Order-independent identity of public table values, including duplicate multiplicities."""
    digest = hashlib.sha256()
    for table, rows in sorted(data.items()):
        digest.update(table.encode())
        def canonical(value):
            if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
                return str(Decimal(str(value)).normalize())
            return _value(value)
        values = [json.dumps({k: canonical(v) for k, v in r.items() if not k.startswith('__')}, sort_keys=True,
                             default=str, separators=(',', ':')) for r in rows]
        for row in sorted(values):
            digest.update(row.encode()); digest.update(b'\n')
    return digest.hexdigest()


def render_sql(sql, table_ref, as_of):
    sql = re.sub(r'\{table:([^}]+)\}', lambda match: table_ref(match[1]), sql)
    return sql.replace('{as_of}', str(as_of))


def _value(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat(sep=' ') if isinstance(value, datetime) else value.isoformat()
    return value


def equal_results(columns, rows, expected, *, tolerance=.005, ordered=False):
    """Compare complete results with numeric tolerance and duplicate-aware row matching."""
    if columns != expected['columns'] or len(rows) != len(expected['rows']):
        return False
    def same(a, b):
        if len(a) != len(b):
            return False
        for x, y in zip(a, b):
            if x is None or y is None:
                if x is not y:
                    return False
            elif isinstance(x, (int, float, Decimal)) and not isinstance(x, bool) and isinstance(y, (int, float, Decimal)) and not isinstance(y, bool):
                if not math.isfinite(float(x)) or not math.isfinite(float(y)) or abs(float(x)-float(y)) > tolerance:
                    return False
            elif _value(x) != _value(y):
                return False
        return True
    if ordered:
        return all(same(a, b) for a, b in zip(rows, expected['rows']))
    # Find a complete matching: greedy tolerance matching can consume the only
    # admissible partner of a later row. Iterative augmentation also preserves duplicates.
    matched = {}
    for root in range(len(rows)):
        stack, seen_rows, seen_expected, parent = [root], {root}, set(), {}
        found = False
        while stack and not found:
            current = stack.pop()
            for j, other in enumerate(expected['rows']):
                if j in seen_expected or not same(rows[current], other):
                    continue
                seen_expected.add(j)
                if j not in matched:
                    matched[j] = current
                    while current != root:
                        previous, edge = parent[current]
                        matched[edge] = previous
                        current = previous
                    found = True
                    break
                next_row = matched[j]
                if next_row not in seen_rows:
                    seen_rows.add(next_row)
                    parent[next_row] = (current, j)
                    stack.append(next_row)
        if not found:
            return False
    return True



def evaluate(spec, suite, expected, engine, *, candidates=None, model=None, reference=False, data=None):
    """Run submitted SQL or a SQL model against independently prepared expected answers.

    Reference mode verifies the benchmark SQL and must not be reported as a model score.
    Every result is bounded; truncation is a failure. A fingerprint binds answers to actual rows.
    """
    if sum((candidates is not None, model is not None, reference)) != 1:
        raise ValueError('choose exactly one of candidates, model, or reference')
    if expected.get('suite') != suite['name'] or not expected.get('as_of'):
        raise ValueError('expected answers must name this suite and a snapshot date')
    if data is None:
        data = {t['name']: engine.rows(f"SELECT * FROM {engine.table_ref(t['name'])}") for t in spec['tables']}
    fingerprint = dataset_fingerprint(data)
    if fingerprint != expected.get('dataset_sha256'):
        raise ValueError('expected answers belong to a different dataset')
    questions = suite['questions']
    ids = [q['id'] for q in questions]
    if len(ids) != len(set(ids)) or set(ids) != set(expected.get('answers', {})):
        raise ValueError('question IDs and expected-answer IDs must match uniquely')
    results = []
    allowed = {engine.table_ref(t['name']) for t in spec['tables']}
    for q in questions:
        sql, error = None, None
        try:
            if reference:
                sql = q['reference_sql']
            elif candidates is not None:
                sql = candidates.get(q['id'])
            else:
                reply = model([{'role': 'system', 'content': 'Write one read-only Spark SQL query. Return SQL only. '+
                                f"Snapshot: {expected['as_of']}. " + schema_text(spec, engine.table_ref)},
                               {'role': 'user', 'content': q['question'] + '\nCounting rules: ' + q['definition']}], max_tokens=4000)
                sql = re.sub(r'^```(?:sql)?\s*|\s*```$', '', reply.strip())
            if not isinstance(sql, str) or not sql.strip():
                raise ValueError('no SQL submitted')
            sql = render_sql(sql, engine.table_ref, expected['as_of'])
            error = check_query(sql, allowed, 'spark')
            if error:
                raise ValueError(error)
            limit = int(q.get('row_limit', 10000))
            columns, rows = engine.columns_and_rows(sql, limit+1)
            passed = len(rows) <= limit and equal_results(columns, rows, expected['answers'][q['id']],
                        tolerance=float(q.get('tolerance', .005)), ordered=bool(q.get('ordered', False)))
            result = {'id': q['id'], 'status': 'PASS' if passed else 'FAIL', 'sql': sql,
                      'columns': columns, 'rows': rows[:limit], 'truncated': len(rows) > limit}
        except Exception as exc:
            result = {'id': q['id'], 'status': 'ERROR', 'sql': sql, 'error': str(exc)}
        results.append(result)
    passed = sum(r['status'] == 'PASS' for r in results)
    return {'suite': suite['name'], 'dataset_sha256': fingerprint, 'as_of': expected['as_of'],
            'mode': 'reference_verification' if reference else 'model' if model else 'submitted_sql',
            'passed': passed, 'total': len(results), 'accuracy': passed/len(results) if results else None,
            'results': results}
