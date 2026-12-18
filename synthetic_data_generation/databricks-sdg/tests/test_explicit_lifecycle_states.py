"""Declared workflow outcomes drive both generation and consistency checks."""
from copy import deepcopy
from datetime import date

import pytest

from telco_synthetic_data_framework.generate import World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import ABANDONED_WORDS, DONE_WORDS, complete_spec, is_final, validate_spec
from test_inventory_status import status_violations


def fixture():
    spec = complete_spec(spec_from_ddl('''CREATE TABLE arbitrary.units (
        id TEXT PRIMARY KEY,
        state TEXT NOT NULL CHECK (state IN ('draft','approved','accepted','rejected','cancelled')),
        created_at TIMESTAMP NOT NULL, completed_at TIMESTAMP, cancelled_at TIMESTAMP);
    ''', name='workflow_outcomes'))
    table = spec['tables'][0]
    table['lifecycle_states'] = {'done': ['accepted'], 'abandoned': ['rejected', 'cancelled']}
    table['end_share'] = 1
    world = World(seed=18, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=100,
                  volumes={table['name']: {'rows': 100, 'age_days': [365, 365]}})
    return spec, table, world


def test_explicit_outcomes_keep_generation_and_checks_consistent():
    spec, table, world = fixture()
    assert validate_spec(spec) == []
    rows = generate(spec, world)[table['name']]
    accepted = [r for r in rows if r['state'] == 'accepted']
    assert accepted and all(r['completed_at'] is not None and r['cancelled_at'] is None for r in accepted)
    assert not any(status_violations(spec, rows))
    assert rows == generate(spec, world)[table['name']]
    broken = deepcopy(rows)
    next(r for r in broken if r['state'] == 'accepted')['completed_at'] = None
    assert any(status_violations(spec, broken))


def test_declared_outcomes_use_exact_values_and_preserve_intermediate_approval():
    _, table, _ = fixture()
    assert is_final('accepted', DONE_WORDS, table=table)
    assert not is_final('accepted', ABANDONED_WORDS, table=table)
    assert is_final('rejected', ABANDONED_WORDS, table=table)
    assert not is_final('approved', table=table)
    assert not is_final('accepted_pending', table=table)


@pytest.mark.parametrize('value', [
    {'done': ['missing'], 'abandoned': []},
    {'done': ['accepted'], 'abandoned': ['accepted']},
    {'done': [], 'abandoned': ['missing']},
])
def test_invalid_outcome_values_fail_spec_validation(value):
    spec, table, _ = fixture()
    table['lifecycle_states'] = value
    assert validate_spec(spec)
