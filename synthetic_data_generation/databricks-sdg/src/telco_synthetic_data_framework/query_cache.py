"""Optional exact-result reuse after hashing the current persisted public tables."""
from __future__ import annotations

from base64 import b64decode, b64encode
from datetime import date, datetime
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import tempfile
from threading import Lock

import sqlglot
from sqlglot import exp


# An explicit whitelist keeps session-dependent, external and unknown functions uncached.
DETERMINISTIC_FUNCTIONS = {
    'ABS', 'AND', 'ARRAY', 'ARRAY_SIZE', 'AVG', 'BETWEEN', 'CAST', 'CEIL', 'COALESCE',
    'CONCAT', 'CONCAT_WS', 'COUNT', 'CASE', 'EXISTS', 'DATE', 'DATE_ADD', 'DATE_DIFF', 'DATE_FORMAT',
    'DATE_SUB', 'DATE_TRUNC', 'DATEDIFF', 'DAY', 'DAY_OF_MONTH', 'EXTRACT', 'FLOOR',
    'GREATEST', 'IF', 'IFF', 'IFNULL', 'LEAST', 'LENGTH', 'LOWER', 'MAX', 'MIN',
    'MONTH', 'NULLIF', 'OR', 'POWER', 'REGEXP_LIKE', 'REGEXP_REPLACE', 'ROUND',
    'SQRT', 'STDDEV', 'STDDEV_POP', 'STDDEV_SAMP', 'SUBSTRING', 'SUM', 'TIMESTAMP',
    'TIME_TO_STR', 'TRIM', 'TRY_CAST', 'TS_OR_DS_TO_DATE', 'UPPER', 'YEAR',
}


def fingerprint_sql(ref, *, max_rows=100_000):
    """Hash every field, its type, row multiplicity and full-precision UTC timestamps.

    Over-limit tables return NULL and are never eligible for reuse. LIMIT bounds
    driver aggregation without making a sampled hash eligible for caching.
    """
    if type(max_rows) is not int or max_rows < 1:
        raise ValueError('fingerprint max_rows must be a positive integer')
    serial = ("to_json(struct(*), map('ignoreNullFields','false',"
              "'timestampFormat',\"yyyy-MM-dd'T'HH:mm:ss.SSSSSSXXX\","
              "'timestampNTZFormat',\"yyyy-MM-dd'T'HH:mm:ss.SSSSSS\"))")
    return (f"SELECT CASE WHEN count(*) > {max_rows} THEN NULL ELSE "
            "sha2(to_json(named_struct('schema', typeof(first(struct(*))), 'rows', "
            f"sort_array(collect_list({serial})))), 256) END "
            f"FROM (SELECT * FROM {ref} LIMIT {max_rows + 1}) fingerprint_input")


def fingerprint_tables(spec, table_ref, run_many):
    names = [t['name'] for t in spec['tables']]
    values = run_many([fingerprint_sql(table_ref(name)) for name in names])
    if len(values) != len(names) or any(value is not None and (
            not isinstance(value, str) or len(value) != 64 or any(c not in '0123456789abcdef' for c in value))
            for value in values):
        raise ValueError('Incomplete or invalid persisted-table fingerprints')
    return dict(zip(names, values))


def _encode(value):
    if value is None or type(value) in {bool, int, str}:
        return ['literal', value]
    if type(value) is float:
        return ['float', value.hex()]
    if isinstance(value, Decimal):
        return ['decimal', str(value)]
    if isinstance(value, datetime):
        return ['datetime', value.isoformat()]
    if isinstance(value, date):
        return ['date', value.isoformat()]
    if isinstance(value, bytes):
        return ['bytes', b64encode(value).decode('ascii')]
    if isinstance(value, list):
        return ['list', [_encode(item) for item in value]]
    if isinstance(value, tuple):
        return ['tuple', [_encode(item) for item in value]]
    if isinstance(value, dict) and all(isinstance(k, str) for k in value):
        return ['dict', {k: _encode(v) for k, v in value.items()}]
    raise TypeError('Unsupported query-cache value type')


def _decode(value):
    tag, content = value
    if tag == 'literal' and (content is None or type(content) in {bool, int, str}):
        return content
    if tag == 'float':return float.fromhex(content)
    if tag == 'decimal':return Decimal(content)
    if tag == 'datetime':return datetime.fromisoformat(content)
    if tag == 'date':return date.fromisoformat(content)
    if tag == 'bytes':return b64decode(content, validate=True)
    if tag in {'list', 'tuple'}:
        values = [_decode(item) for item in content]
        return tuple(values) if tag == 'tuple' else values
    if tag == 'dict':return {k: _decode(v) for k, v in content.items()}
    raise ValueError('Invalid query-cache value')


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


class CachedReads:
    """Cache deterministic reads only for complete persisted public-table hashes.

    No cache entry is committed until a second fingerprint pass proves the tables
    stayed unchanged through the measurement. Questions and judges use their own
    original readers. SQL text, engine version and every dependency hash form the key.
    """
    def __init__(self, spec, table_ref, scalar, rows, run_many, path, *, dialect='spark', fingerprints=None):
        self.spec, self.table_ref, self.raw_scalar, self.raw_rows, self.raw_many = spec, table_ref, scalar, rows, run_many
        self.path, self.dialect = Path(path), dialect
        self.path.mkdir(parents=True, exist_ok=True)
        self.refs = {table_ref(t['name']).replace('`', '').replace('"', '').lower(): t['name'] for t in spec['tables']}
        self.snapshot = fingerprints if fingerprints is not None else fingerprint_tables(spec, table_ref, run_many)
        self.engine = scalar('SELECT version()')
        if not isinstance(self.engine, str) or not self.engine.strip():
            raise ValueError('Validation reuse requires the actual Spark version')
        self.pending, self.lock = {}, Lock()
        self.hits, self.executed = 0, 0

    def key(self, sql, operation):
        try:
            parsed = sqlglot.parse(sql, read=self.dialect)
            if len(parsed) != 1 or not isinstance(parsed[0], (exp.Select, exp.Union, exp.Intersect, exp.Except)):
                return None
            tree = parsed[0]
            if any(tree.find(kind) for kind in (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter, exp.Merge)):
                return None
            if any(isinstance(function, exp.Anonymous) or function.sql_name() not in DETERMINISTIC_FUNCTIONS
                   for function in tree.find_all(exp.Func)):
                return None
            if any(isinstance(node, (exp.Parameter, exp.Placeholder)) for node in tree.walk()):
                return None
            ctes = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
            dependencies = set()
            for table in tree.find_all(exp.Table):
                name = '.'.join(part for part in (table.catalog, table.db, table.name) if part).lower()
                if name in ctes and not table.db and not table.catalog:
                    continue
                if any(v for k, v in table.args.items() if k not in {'this', 'db', 'catalog', 'alias'}):
                    return None
                if name not in self.refs:
                    return None
                dependency = self.refs[name]
                if not self.snapshot.get(dependency):
                    return None
                dependencies.add(dependency)
            if not dependencies:
                return None
            return _digest({'format': 1, 'operation': operation, 'sql': sql, 'dialect': self.dialect,
                            'engine': self.engine, 'tables': {n: self.snapshot[n] for n in sorted(dependencies)}})
        except (ValueError, TypeError, sqlglot.errors.SqlglotError):
            return None

    def load(self, key):
        if key is None:
            return False, None
        path = self.path / (key + '.json')
        try:
            if path.stat().st_size > 1_048_576:
                return False, None
            record = json.loads(path.read_text())
            if record['key'] != key or _digest(record['value']) != record['checksum']:
                return False, None
            value = _decode(record['value'])
            with self.lock:self.hits += 1
            return True, value
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            return False, None

    def remember(self, key, value):
        with self.lock:self.executed += 1
        if key is not None:
            try:
                encoded = _encode(value)
                record = {'key': key, 'value': encoded, 'checksum': _digest(encoded)}
                text = json.dumps(record, separators=(',', ':'), allow_nan=False)
                if len(text.encode()) <= 1_048_576:
                    with self.lock:self.pending[key] = text
            except (ValueError, TypeError, OverflowError):
                pass
        return value

    def scalar(self, sql):
        key = self.key(sql, 'scalar')
        hit, value = self.load(key)
        return value if hit else self.remember(key, self.raw_scalar(sql))

    def rows(self, sql):
        key = self.key(sql, 'rows')
        hit, value = self.load(key)
        return value if hit else self.remember(key, self.raw_rows(sql))

    def scalars(self, sqls):
        keys = [self.key(sql, 'scalar') for sql in sqls]
        found = [self.load(key) for key in keys]
        missing = [i for i, (hit, _) in enumerate(found) if not hit]
        values = self.raw_many([sqls[i] for i in missing]) if missing else []
        if len(values) != len(missing):
            raise ValueError('Incomplete scalar result batch')
        out = [value for _, value in found]
        for index, value in zip(missing, values):
            out[index] = self.remember(keys[index], value)
        return out

    def finish(self, *, fingerprints=None):
        after = fingerprints if fingerprints is not None else fingerprint_tables(self.spec, self.table_ref, self.raw_many)
        if after != self.snapshot:
            raise ValueError('Persisted tables changed during cached evaluation; no results committed')
        for key, text in self.pending.items():
            with tempfile.NamedTemporaryFile(mode='w', dir=self.path, prefix='.pending-', delete=False) as target:
                temporary = Path(target.name)
                target.write(text)
            temporary.replace(self.path / (key + '.json'))
        return {'reused_reads': self.hits, 'executed_reads': self.executed,
                'fingerprinted_tables': sum(v is not None for v in self.snapshot.values()),
                'uncacheable_tables': sum(v is None for v in self.snapshot.values()),
                'snapshot_verified': True}
