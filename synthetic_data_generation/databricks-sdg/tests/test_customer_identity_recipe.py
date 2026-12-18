"""Canonical identity choices and independent public evidence."""
from copy import deepcopy
from datetime import date, datetime, timedelta
import importlib.util
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
AUDIT = ROOT / 'examples/sid_telco_template/text2sql/customer_identity_audit.py'
module_spec = importlib.util.spec_from_file_location('sid_customer_identity_public_audit', AUDIT)
audit_module = importlib.util.module_from_spec(module_spec)
module_spec.loader.exec_module(audit_module)
audit = audit_module.audit_customer_identity


def fixture():
    party = dict(party_id='p', party_type='individual', created_at=datetime(2026, 1, 1))
    original = dict(party_role_id='agent', party_id='p', role_type='employee',
                    valid_from=datetime(2026, 1, 1), valid_to=None)
    customer = dict(customer_id='c', party_role_id='agent', customer_since=date(2026, 1, 2),
                    closed_at=None, customer_segment='small_business')
    before = {'commercial.party': [party], 'commercial.party_role': [original],
              'commercial.customer': [customer]}
    after = deepcopy(before)
    after['commercial.party_role'].append({**original, 'party_role_id': 'reserved', 'role_type': 'customer'})
    after['commercial.customer'][0]['party_role_id'] = 'reserved'
    return before, after


def test_canonical_population_and_conditional_weights_have_the_declared_expectation():
    spec = json.loads((ROOT / 'examples/sid_telco_template/schema_spec.json').read_text())
    tables = {t['name']: t for t in spec['tables']}
    party = next(c for c in tables['commercial.party']['columns'] if c['name'] == 'party_type')
    segment = next(c for c in tables['commercial.customer']['columns'] if c['name'] == 'customer_segment')
    assert party['value_weights'] == {'individual': .82, 'organization': .18}
    conditional = segment['weights_by']
    assert conditional['by'] == 'party_role_id.party_id.party_type'
    individual, organization = conditional['values']['individual'], conditional['values']['organization']
    assert set(individual) == {'consumer', 'small_business'}
    assert set(organization) == {'small_business', 'enterprise', 'government', 'wholesale'}
    assert .82 * individual['consumer'] / sum(individual.values()) == pytest.approx(.75)
    assert .82 * individual['small_business'] / sum(individual.values()) + (
        .18 * organization['small_business'] / sum(organization.values())) == pytest.approx(.17)
    assert .18 * sum(v for k, v in organization.items() if k != 'small_business') / sum(organization.values()) == pytest.approx(.08)
    cfg = spec['generation']['binding']['identity_relationships']
    assert len(cfg) == 1 and cfg[0]['roles']['required_value'] == 'customer'
    assert cfg[0]['start_precision'] == 'calendar_day'
    assert not any(b['kind'] == 'resource_observations' for b in spec['generation']['binding']['behaviors'])


def test_independent_public_audit_preserves_source_rows_and_valid_sole_proprietors():
    before, after = fixture()
    assert audit(before, require_valid=False)['violations'] == {'non_customer_role': 1}
    result = audit(after, expected=before)
    assert result['passed'] and result['customer_segments_by_party_kind'] == [
        dict(party_kind='individual', segment='small_business', rows=1)]


@pytest.mark.parametrize('change', ['role_kind', 'source_role', 'customer_date', 'customer_party', 'segment', 'shared'])
def test_independent_public_audit_rejects_corrupted_relationships(change):
    before, after = fixture()
    if change == 'role_kind':
        after['commercial.party_role'][-1]['role_type'] = 'employee'
    elif change == 'source_role':
        after['commercial.party_role'][0]['valid_from'] += timedelta(microseconds=1)
    elif change == 'customer_date':
        after['commercial.customer'][0]['customer_since'] += timedelta(days=1)
    elif change == 'customer_party':
        after['commercial.party_role'][-1]['party_id'] = 'missing'
    elif change == 'segment':
        after['commercial.customer'][0]['customer_segment'] = 'enterprise'
    else:
        after['commercial.customer'].append({**after['commercial.customer'][0], 'customer_id': 'c2'})
    with pytest.raises(AssertionError):
        audit(after, expected=before)


def test_public_audit_keeps_calendar_day_uncertainty_and_exact_end_precision():
    before, after = fixture()
    for data in (before, after):
        data['commercial.party'][0]['created_at'] = datetime(2026, 1, 2, 12)
        for role in data['commercial.party_role']:
            role['valid_from'] = datetime(2026, 1, 2, 12)
    assert audit(after, expected=before)['same_day_creation_uncertain'] == 1
    after['commercial.customer'][0]['closed_at'] = datetime(2026, 1, 3)
    after['commercial.party_role'][-1]['valid_to'] = datetime(2026, 1, 3) - timedelta(microseconds=1)
    with pytest.raises(AssertionError):
        audit(after)
