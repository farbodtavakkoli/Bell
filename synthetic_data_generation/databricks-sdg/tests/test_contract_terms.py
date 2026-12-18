"""Known contract terms use calendar anniversaries without changing actual lifecycle."""
from copy import deepcopy
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sqlite3

import pytest

from telco_synthetic_data_framework.contract_terms import add_months, apply, projection, validate, validate_readback
from telco_synthetic_data_framework.controls import compile_checks
from telco_synthetic_data_framework.generate import World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec, validate_spec


def fixture():
    spec = complete_spec(spec_from_ddl('''
      CREATE TABLE custom.contract (contract_id STRING NOT NULL PRIMARY KEY,
        phase STRING NOT NULL CHECK (phase IN ('draft','active','expired','terminated')),
        signed_on DATE, starts_on DATE NOT NULL, closed_on DATE,
        term_months INT, renews BOOLEAN NOT NULL, current_on DATE, expiry_on DATE);
      CREATE TABLE custom.charge (charge_id STRING NOT NULL PRIMARY KEY,
        contract_id STRING NOT NULL REFERENCES custom.contract(contract_id), charged_at TIMESTAMP NOT NULL);
    ''', name='calendar-terms'))
    table = spec['tables'][0]
    roles = {'phase': 'status', 'signed_on': 'created_at', 'starts_on': 'start_time', 'closed_on': 'end_time',
             'term_months': 'other', 'renews': 'flag', 'current_on': 'other', 'expiry_on': 'planned_end'}
    for column in table['columns']:
        if column['name'] in roles:
            column['role'] = roles[column['name']]
    table['contract_terms'] = {'start': 'starts_on', 'signed': 'signed_on', 'actual_end': 'closed_on',
                              'months': 'term_months', 'auto_renew': 'renews', 'status': 'phase',
                              'current_start': 'current_on', 'scheduled_end': 'expiry_on',
                              'active_values': ['active'], 'policy': 'automatic_at_boundary'}
    table['temporal_order'] = [['signed_on', 'starts_on'], ['starts_on', 'closed_on']]
    return spec, table


def contract(**updates):
    row = {'contract_id': 'exact-contract', 'phase': 'active', 'signed_on': date(2024, 2, 28),
           'starts_on': date(2024, 2, 29), 'closed_on': None, 'term_months': 12, 'renews': True}
    return {**row, **updates}


@pytest.mark.parametrize('as_of,expected', [
    (date(2024, 2, 29), (date(2024, 2, 29), date(2025, 2, 27))),
    (date(2025, 2, 27), (date(2024, 2, 29), date(2025, 2, 27))),
    (date(2025, 2, 28), (date(2025, 2, 28), date(2026, 2, 27))),
    (date(2028, 2, 28), (date(2027, 2, 28), date(2028, 2, 28))),
    (date(2028, 2, 29), (date(2028, 2, 29), date(2029, 2, 27))),
])
def test_calendar_boundaries_are_inclusive_ends_and_do_not_lose_leap_anniversaries(as_of, expected):
    _, table = fixture()
    assert projection(table, contract(), as_of) == expected


def test_month_clamping_is_anchored_to_the_original_start():
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2026, 1, 31), 2) == date(2026, 3, 31)
    _, table = fixture()
    row = contract(starts_on=date(2026, 1, 31), signed_on=date(2026, 1, 30), term_months=1)
    assert projection(table, row, date(2026, 3, 30)) == (date(2026, 2, 28), date(2026, 3, 30))
    assert projection(table, row, date(2026, 3, 31)) == (date(2026, 3, 31), date(2026, 4, 29))


def test_nonrenewing_initial_term_is_known_then_unknown_without_changing_status():
    _, table = fixture()
    row = contract(renews=False)
    original = deepcopy(row)
    assert projection(table, row, date(2025, 2, 27)) == (date(2024, 2, 29), date(2025, 2, 27))
    apply(table, row, date(2025, 2, 28))
    assert row['current_on'] is None and row['expiry_on'] is None
    assert {key: row[key] for key in original} == original


@pytest.mark.parametrize('updates', [
    {'phase': 'draft'}, {'phase': 'expired'}, {'phase': 'terminated'},
    {'closed_on': date(2025, 1, 1)}, {'signed_on': None}, {'signed_on': date(2025, 1, 1)},
    {'starts_on': date(2027, 1, 1)}, {'term_months': None}, {'term_months': 0}, {'renews': None},
])
def test_unknown_or_inapplicable_terms_stay_unknown(updates):
    _, table = fixture()
    assert projection(table, contract(**updates), date(2026, 3, 31)) == (None, None)


def test_projection_uses_only_boundaries_reached_by_snapshot():
    _, table = fixture()
    row = contract()
    early = projection(table, row, datetime(2025, 2, 27, 23, 59, 59))
    late = projection(table, row, datetime(2025, 2, 28))
    assert early[0] == date(2024, 2, 29) and late[0] == date(2025, 2, 28)
    assert projection(table, row, date(2025, 2, 27)) == early


def test_future_actual_closure_cannot_supply_a_future_outcome():
    _, table = fixture()
    with pytest.raises(ValueError, match='observed by the snapshot'):
        projection(table, contract(closed_on=date(2027, 1, 1)), date(2026, 3, 31))


def test_generator_preserves_all_original_columns_rows_children_and_statuses():
    spec, table = fixture()
    for column in table['columns']:
        if column['name'] == 'term_months':
            column['allowed_values'] = [12, 24, 36]
    world = World(seed=9, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=80, churn_share=.1,
                  volumes={'custom.contract': {'rows': 80, 'age_days': [0, 1200]},
                           'custom.charge': {'per': 'custom.contract', 'mean': 2}})
    baseline = deepcopy(spec)
    base_table = baseline['tables'][0]
    base_table.pop('contract_terms')
    base_table['columns'] = [column for column in base_table['columns'] if column['name'] not in {'current_on', 'expiry_on'}]
    original = generate(baseline, world)
    result = generate(spec, world)
    assert result == generate(spec, world)
    observed = 0
    for row in result['custom.contract']:
        if row['current_on'] is not None:
            observed += 1
            assert row['current_on'] <= world.end <= row['expiry_on']
            assert row['closed_on'] is None and row['phase'] == 'active'
        row.pop('current_on')
        row.pop('expiry_on')
    assert observed > 0
    assert original == result


def test_final_readback_rejects_later_output_or_source_mutations():
    spec, table = fixture()
    snapshot = date(2026, 3, 31)
    row = contract()
    apply(table, row, snapshot)
    data = {table['name']: [row]}
    validate_readback(spec, data, snapshot)
    row['expiry_on'] += timedelta(days=1)
    with pytest.raises(ValueError, match='final public term'):
        validate_readback(spec, data, snapshot)
    apply(table, row, snapshot)
    row['term_months'] = 24
    with pytest.raises(ValueError, match='final public term'):
        validate_readback(spec, data, snapshot)


def test_new_public_checks_catch_partial_outputs_inapplicable_state_and_calendar_drift():
    spec, table = fixture()
    connection = sqlite3.connect(':memory:')
    connection.create_function('year', 1, lambda v: date.fromisoformat(v).year if v else None)
    connection.create_function('month', 1, lambda v: date.fromisoformat(v).month if v else None)
    connection.create_function('pmod', 2, lambda a, b: a % b if a is not None and b else None)
    connection.create_function('add_months', 2, lambda v, n: add_months(date.fromisoformat(v), int(n)).isoformat() if v is not None and n is not None else None)
    connection.create_function('date_sub', 2, lambda v, n: (date.fromisoformat(v) - timedelta(days=n)).isoformat() if v else None)
    connection.execute('CREATE TABLE contract (contract_id TEXT, phase TEXT, signed_on TEXT, starts_on TEXT, closed_on TEXT, term_months INTEGER, renews BOOLEAN, current_on TEXT, expiry_on TEXT)')
    checks = [check for check in compile_checks(spec, lambda _: 'contract') if check['kind'] == 'contract_terms']
    assert len(checks) == 2
    row = contract()
    apply(table, row, date(2026, 3, 31))
    columns = ['contract_id', 'phase', 'signed_on', 'starts_on', 'closed_on', 'term_months', 'renews', 'current_on', 'expiry_on']
    def violations(item):
        connection.execute('DELETE FROM contract')
        connection.execute('INSERT INTO contract VALUES (?,?,?,?,?,?,?,?,?)', [value.isoformat() if isinstance(value, date) else value for value in (item[key] for key in columns)])
        return [connection.execute(check['sql']).fetchone()[0] for check in checks]
    assert violations(row) == [0, 0]
    assert violations({**row, 'current_on': None})[0] == 1
    assert violations({**row, 'phase': 'expired'})[0] == 1
    assert violations({**row, 'closed_on': date(2026, 3, 1)})[0] == 1
    assert violations({**row, 'expiry_on': row['expiry_on'] + timedelta(days=1)})[1] == 1
    assert violations({**row, 'current_on': row['current_on'] + timedelta(days=1)})[1] == 1


@pytest.mark.parametrize('change,fragment', [
    ({'policy': 'guess'}, 'automatic_at_boundary'),
    ({'current_start': 'starts_on'}, 'distinct'),
    ({'active_values': ['expired']}, 'nonterminal'),
    ({'months': 'renews'}, 'integral'),
    ({'scheduled_end': 'missing'}, 'planned_end'),
    ({'extra': True}, 'requires exactly'),
])
def test_invalid_policy_mappings_fail_before_generation(change, fragment):
    spec, table = fixture()
    table['contract_terms'].update(change)
    assert any(fragment in error for error in validate(spec))
    with pytest.raises(ValueError, match='contract terms'):
        generate(spec, World(seed=1, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1, volumes={}))


def test_outputs_reject_other_producers_and_derived_tables():
    spec, table = fixture()
    assert validate(spec) == []
    for binding in [
        {'effects': [{'table': table['name'], 'column': 'expiry_on', 'type': 'scale'}]},
        {'effects': [{'to': table['name'], 'preset': {'expiry_on': '2026-01-01'}}]},
        {'behaviors': [{'table': table['name'], 'source_paths': {'current_on': 'date'}}]},
        {'derived': {table['name']: 'SELECT 1'}},
    ]:
        assert validate(spec, binding)


def test_complete_example_preserves_actual_end_role_and_all_old_check_definitions():
    root = Path(__file__).resolve().parents[1]
    spec = json.loads((root / 'examples/sid_telco_template/schema_spec.json').read_text())
    assert validate_spec(spec) == []
    table = next(t for t in spec['tables'] if t['name'] == 'commercial.agreement')
    assert next(c for c in table['columns'] if c['name'] == 'end_date')['role'] == 'end_time'
    baseline = deepcopy(spec)
    original_table = next(t for t in baseline['tables'] if t['name'] == table['name'])
    original_table.pop('contract_terms')
    original_table['columns'] = [c for c in original_table['columns'] if c['name'] not in {'current_term_start_date', 'scheduled_end_date'}]
    old = compile_checks(baseline, lambda name: name)
    new = compile_checks(spec, lambda name: name)
    assert new[:-2] == old  # Preserve duplicate-ID entries and the complete check order.
    assert {c['check_id'] for c in new[-2:]} == {'contract_terms:commercial.agreement:shape', 'contract_terms:commercial.agreement:calendar'}
