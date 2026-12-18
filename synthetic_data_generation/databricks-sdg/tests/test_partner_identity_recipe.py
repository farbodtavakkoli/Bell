"""Partner type eligibility preserves ownership and reports limited organization context."""
from copy import deepcopy
from datetime import date, datetime
import importlib.util
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.generate import World, generate, public_rows
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'examples/sid_telco_template'
module_spec = importlib.util.spec_from_file_location(
    'sid_partner_public_audit', SOURCE / 'text2sql/partner_identity_audit.py')
module = importlib.util.module_from_spec(module_spec)
module_spec.loader.exec_module(module)


def population():
    spec = spec_from_ddl('''
        CREATE TABLE commercial.party (party_id STRING NOT NULL PRIMARY KEY,
            party_type STRING NOT NULL, created_at TIMESTAMP NOT NULL);
        CREATE TABLE commercial.partner (partner_id STRING NOT NULL PRIMARY KEY,
            party_id STRING NOT NULL REFERENCES commercial.party(party_id),
            partner_type STRING NOT NULL, onboarded_date DATE NOT NULL);
    ''', name='partner-identity-native')
    full = json.loads((SOURCE / 'schema_spec.json').read_text())
    original = {t['name']: t for t in full['tables']}
    for table in spec['tables']:
        for column in table['columns']:
            source = next(c for c in original[table['name']]['columns'] if c['name'] == column['name'])
            column.update(deepcopy(source))
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 1, 3), customers=20,
                  volumes={'commercial.party': {'rows': 20, 'age_days': [200, 1000]},
                           'commercial.partner': {'per': 'commercial.party', 'total': 100}})
    return spec, world


def audit_input(public):
    return {**public, 'commercial.party_role': [], 'commercial.customer': [],
            'commercial.settlement_account': [], 'commercial.partner_agreement': [],
            'commercial.partner_settlement': []}


def test_recipe_retains_original_relative_weights_and_source_path():
    full = json.loads((SOURCE / 'schema_spec.json').read_text())
    column = next(c for t in full['tables'] if t['name'] == 'commercial.partner'
                  for c in t['columns'] if c['name'] == 'partner_type')
    weights = column['value_weights']
    cfg = column['weights_by']
    assert cfg['by'] == 'party_id.party_type'
    assert cfg['values']['organization'] == weights
    assert cfg['values']['individual'] == {k: weights[k] for k in ['authorized_dealer', 'field_contractor']}


def test_native_conditional_types_keep_existing_party_ownership_and_dates():
    spec, world = population()
    baseline_spec = deepcopy(spec)
    next(c for t in baseline_spec['tables'] if t['name'] == 'commercial.partner'
         for c in t['columns'] if c['name'] == 'partner_type').pop('weights_by')
    before = audit_input({name: public_rows(rows) for name, rows in generate(baseline_spec, world).items()})
    after = audit_input({name: public_rows(rows) for name, rows in generate(spec, world).items()})
    result = module.audit_partner_identity(after, expected=before)
    assert result['passed']
    assert result['organization_parties_available'] > 0
    assert after == audit_input({name: public_rows(rows) for name, rows in generate(spec, world).items()})


def test_no_organization_supply_reports_unavailable_context_without_inventing_parties():
    spec, world = population()
    party_type = next(c for t in spec['tables'] if t['name'] == 'commercial.party'
                      for c in t['columns'] if c['name'] == 'party_type')
    party_type['value_weights'] = {'individual': 1, 'organization': 0}
    data = audit_input({name: public_rows(rows) for name, rows in generate(spec, world).items()})
    result = module.audit_partner_identity(data)
    assert result['organization_parties_available'] == 0
    assert len(result['unrepresented_organization_partner_types']) == 5
    assert result['warnings']
    assert {r['partner_type'] for r in data['commercial.partner']} <= {'authorized_dealer', 'field_contractor'}


@pytest.mark.parametrize('partner_type', sorted(module.ORGANIZATION_TYPES))
def test_public_audit_rejects_organization_only_type_on_individual(partner_type):
    data = audit_input({'commercial.party': [{'party_id': 'p', 'party_type': 'individual'}],
                        'commercial.partner': [{'partner_id': 'x', 'party_id': 'p',
                                                'partner_type': partner_type}]})
    with pytest.raises(AssertionError):
        module.audit_partner_identity(data)


@pytest.mark.parametrize('partner_type', ['authorized_dealer', 'field_contractor'])
def test_public_audit_allows_sole_proprietors_and_multiple_partner_rows(partner_type):
    data = audit_input({'commercial.party': [{'party_id': 'p', 'party_type': 'individual'}],
                        'commercial.partner': [{'partner_id': key, 'party_id': 'p',
                                                'partner_type': partner_type} for key in ['x', 'y']]})
    assert module.audit_partner_identity(data)['largest_party_reuse'] == 2


def test_public_audit_rejects_settlement_owner_corruption():
    data = audit_input({'commercial.party': [{'party_id': 'p', 'party_type': 'organization'}],
                        'commercial.partner': [{'partner_id': 'x', 'party_id': 'p', 'partner_type': 'mvno'}]})
    data['commercial.settlement_account'] = [{'settlement_account_id': 'a', 'partner_id': 'other'}]
    data['commercial.partner_agreement'] = [{'partner_agreement_id': 'g', 'partner_id': 'x',
                                            'settlement_account_id': 'a'}]
    with pytest.raises(AssertionError):
        module.audit_partner_identity(data)


def preservation_fixture():
    return audit_input({
        'commercial.party': [{'party_id': 'p', 'party_type': 'organization'}],
        'commercial.partner': [
            {'partner_id': key, 'party_id': 'p', 'partner_type': 'network_vendor',
             'onboarded_date': date(2020, 1, 1), 'country_code': 'US'} for key in ['x', 'y']],
    })


def test_public_preservation_ignores_partner_dictionary_key_and_row_order():
    expected = preservation_fixture()
    data = deepcopy(expected)
    data['commercial.partner'] = [dict(reversed(list(row.items())))
                                  for row in reversed(data['commercial.partner'])]
    data['commercial.partner'][0]['partner_type'] = 'authorized_dealer'
    assert module.audit_partner_identity(data, expected=expected)['passed']
    expected['commercial.partner'].reverse()
    assert module.audit_partner_identity(data, expected=expected)['passed']


@pytest.mark.parametrize('change', ['business_date', 'other_field', 'key', 'duplicate_actual',
                                    'duplicate_expected', 'missing_expected_key'])
def test_public_preservation_rejects_real_field_key_and_duplicate_changes(change):
    expected = preservation_fixture()
    data = deepcopy(expected)
    if change == 'business_date':
        data['commercial.partner'][0]['onboarded_date'] = date(2020, 1, 2)
    elif change == 'other_field':
        data['commercial.partner'][0]['country_code'] = 'CA'
    elif change == 'key':
        data['commercial.partner'][0]['partner_id'] = 'changed'
    elif change == 'duplicate_actual':
        data['commercial.partner'].append(deepcopy(data['commercial.partner'][0]))
    elif change == 'duplicate_expected':
        expected['commercial.partner'].append(deepcopy(expected['commercial.partner'][0]))
    else:
        expected['commercial.partner'][0].pop('partner_id')
    result = module.audit_partner_identity(data, expected=expected, require_valid=False)
    assert not result['passed']
    if change in {'duplicate_expected', 'missing_expected_key'}:
        assert result['violations']['invalid_or_duplicate_expected_partner_id'] == 1
    with pytest.raises(AssertionError):
        module.audit_partner_identity(data, expected=expected)
