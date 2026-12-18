from datetime import date
import sqlite3

from telco_synthetic_data_framework.controls import compile_checks
from telco_synthetic_data_framework.generate import World, generate, public_rows
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec, validate_spec


def test_alternate_key_check_rejects_duplicates_and_allows_partial_nulls():
    ddl = 'CREATE TABLE item (id TEXT PRIMARY KEY, a TEXT, b TEXT, UNIQUE(a,b));'
    spec = complete_spec(spec_from_ddl(ddl, name='unique', dialect='sqlite'))
    check = next(c for c in compile_checks(spec, lambda name: name) if c['kind'] == 'unique_key')
    db = sqlite3.connect(':memory:')
    # The check must detect corrupt rows even when the destination does not
    # enforce source constraints, as with informational keys in Unity Catalog.
    db.execute('CREATE TABLE item (id TEXT, a TEXT, b TEXT)')
    db.executemany('INSERT INTO item VALUES (?,?,?)',
                   [('1', 'x', None), ('2', 'x', None), ('3', 'x', 'y'), ('4', 'x', 'y')])
    assert db.execute(check['sql']).fetchone()[0] == 1
    db.execute("DELETE FROM item WHERE id='4'")
    assert db.execute(check['sql']).fetchone()[0] == 0
    db.close()


def _spec():
    spec = complete_spec(spec_from_ddl('''CREATE TABLE item (
        id TEXT PRIMARY KEY, a TEXT NOT NULL, b TEXT,
        UNIQUE(a,b), CHECK(a IN ('x','y')), CHECK(b IN ('one','two'))
    );''', name='unique', dialect='sqlite'))
    return spec


def test_generation_keeps_distinct_legal_combinations_without_rewriting_values():
    spec = _spec()
    world = World(42, date(2026, 1, 1), date(2026, 3, 31), 50, {'item': {'rows': 50}})
    first = generate(spec, world)['item']
    assert len(first) == 4
    assert len({(r['a'], r['b']) for r in first}) == 4
    assert first == generate(spec, world)['item']
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE item (id TEXT PRIMARY KEY, a TEXT NOT NULL, b TEXT, UNIQUE(a,b))')
    db.executemany('INSERT INTO item VALUES (:id,:a,:b)', public_rows(first))
    db.close()


def test_generation_does_not_reserve_nullable_unique_combinations():
    spec = _spec()
    spec['tables'][0]['columns'][2]['null_when'] = {'a': ['x', 'y']}
    world = World(42, date(2026, 1, 1), date(2026, 3, 31), 50, {'item': {'rows': 50}})
    rows = generate(spec, world)['item']
    assert len(rows) == 50
    assert all(row['b'] is None for row in rows)


def test_validation_rejects_unknown_or_repeated_alternate_key_columns():
    spec = _spec()
    spec['tables'][0]['unique_keys'] = [['missing'], ['a', 'a']]
    errors = validate_spec(spec)
    assert any('unique key column missing' in error for error in errors)
    assert any('unique key repeats' in error for error in errors)
