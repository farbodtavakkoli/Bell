"""Independently calculate expected association projections for publication checks."""
from collections import Counter
import json
import re
import sqlite3


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def expected_projections(spec, data, binding, world):
    from telco_synthetic_data_framework.writers import derived_order, render_derived_sql, validate_derived, PLACEHOLDER
    problems = validate_derived(spec, binding.get('derived', {}))
    if problems:
        raise ValueError(str(problems))
    derived = binding.get('derived', {})
    if not derived:
        return {}
    tables = {t['name']: t for t in spec['tables']}
    required = set(derived)
    for sql in derived.values():
        required.update(n for n in PLACEHOLDER.findall(sql) if n in tables)
    out = {}
    with sqlite3.connect(':memory:') as db:
        for name in sorted(required):
            columns = [c['name'] for c in tables[name]['columns']]
            db.execute('CREATE TABLE ' + quote(name) + ' (' + ','.join(quote(c) for c in columns) + ')')
            if name not in derived:
                rows = [[r.get(c) if type(r.get(c)) in {int, float, str, type(None)} else str(r[c]) for c in columns]
                        for r in data[name]]
                db.executemany('INSERT INTO ' + quote(name) + ' VALUES (' + ','.join('?' for _ in columns) + ')', rows)
            for i, fk in enumerate(tables[name].get('foreign_keys', [])):
                db.execute('CREATE INDEX ' + quote(name + '_fk_' + str(i)) + ' ON ' + quote(name) + ' (' + ','.join(quote(c) for c in fk['columns']) + ')')
        for name in derived_order(derived):
            columns = tables[name]['columns']
            if any(c['type'] != 'string' for c in columns):
                raise ValueError('Independent association projection verification requires string columns')
            sql = render_derived_sql(derived[name], quote, world, set(tables))
            sql = re.sub(r"\b(?:TIMESTAMP|DATE)\s*('[^']*')", r"\1", sql, flags=re.IGNORECASE)
            cursor = db.execute(sql)
            result_columns = [c[0] for c in cursor.description]
            if set(result_columns) != {c['name'] for c in columns}:
                raise ValueError('Unexpected projection columns for ' + name)
            records = [dict(zip(result_columns, row)) for row in cursor.fetchall()]
            order = [c['name'] for c in columns]
            db.executemany('INSERT INTO ' + quote(name) + ' VALUES (' + ','.join('?' for _ in order) + ')',
                           [[r[c] for c in order] for r in records])
            out[name] = records
    return out


def canonical_rows(rows):
    return Counter(json.dumps(row, sort_keys=True, default=str) for row in rows)


def verify_projection_rows(expected, rows, table_ref):
    for name, wanted in expected.items():
        actual = rows('SELECT * FROM ' + table_ref(name))
        if canonical_rows(actual) != canonical_rows(wanted):
            raise ValueError('Persisted projection does not match independent public association evidence: ' + name)
