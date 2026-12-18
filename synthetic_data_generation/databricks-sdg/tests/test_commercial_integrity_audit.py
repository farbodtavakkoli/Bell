"""Independent public-row audit, including deliberate commercial corruptions."""
from copy import deepcopy
from datetime import datetime

import pytest

from test_commercial_integrity import run_case, PUBLIC_AUDIT as AUDIT


def public_rows(seed=7):
    return {table: [{key: value for key, value in row.items() if not key.startswith('__')}
                    for row in rows] for table, rows in run_case(seed=seed).items()}


@pytest.fixture(scope='module')
def public_data():
    return public_rows()


@pytest.mark.parametrize('seed', [7, 11, 29])
def test_independent_audit_accepts_public_rows_without_generator_metadata(seed):
    data = public_rows(seed)
    assert all(not key.startswith('__') for rows in data.values() for row in rows for key in row)
    result = AUDIT.audit_commercial_integrity(data)
    assert result['passed'] is True
    assert result['partner_settlements'] == 240 and result['qualification_checks'] == 120
    assert result['settlement_accounts'] == result['partners'] == result['partner_agreements'] == 8
    assert set(result['qualification_families']) == AUDIT.FIXED_FAMILIES
    assert result['qualification_outcomes'] == ['alternate', 'qualified', 'unqualified']


def test_independent_audit_rejects_duplicate_public_identity(public_data):
    data = deepcopy(public_data)
    data['commercial.partner_settlement'].append(deepcopy(data['commercial.partner_settlement'][0]))
    with pytest.raises(AssertionError, match='duplicate_public_identity'):
        AUDIT.audit_commercial_integrity(data)


@pytest.mark.parametrize('table,column,value,expected', [
    ('commercial.settlement_account', 'partner_id', 'missing', 'missing_public_reference'),
    ('commercial.partner_agreement', 'settlement_account_id', 'missing', 'missing_public_reference'),
    ('commercial.partner_settlement', 'partner_agreement_id', 'missing', 'missing_public_reference'),
    ('commercial.partner_settlement', 'settlement_account_id', 'missing', 'missing_public_reference'),
    ('service.service_qualification', 'product_offering_id', 'missing', 'missing_public_reference'),
    ('service.service_qualification', 'product_specification_id', 'missing', 'missing_public_reference'),
    ('service.service_qualification', 'product_spec_service_spec_id', 'missing', 'missing_public_reference'),
    ('service.service_qualification', 'service_specification_id', 'missing', 'missing_public_reference'),
    ('commercial.partner_agreement', 'settlement_currency', 'invalid', 'agreement_account_currency_mismatch'),
    ('commercial.settlement_account', 'valid_from', datetime(2026, 2, 1), 'account_does_not_cover_agreement'),
    ('commercial.settlement_account', 'valid_to', datetime(2026, 2, 1), 'account_does_not_cover_agreement'),
    ('commercial.settlement_account', 'valid_from', datetime(2000, 1, 1), 'account_before_partner_onboarding'),
    ('commercial.partner_agreement', 'start_date', datetime(2000, 1, 1), 'agreement_before_partner_onboarding'),
    ('commercial.partner_settlement', 'period_start', datetime(2000, 1, 1), 'settlement_outside_agreement'),
    ('commercial.partner_settlement', 'period_end', datetime(2000, 1, 1), 'reversed_public_interval'),
    ('commercial.partner_settlement', 'period_end', None, 'missing_settlement_period_end'),
    ('service.service_qualification', 'checked_at', datetime(2000, 1, 1), 'qualification_outside_offering_interval'),
])
def test_independent_audit_rejects_broken_references_currency_and_public_dates(public_data, table, column, value, expected):
    data = deepcopy(public_data)
    data[table][0][column] = value
    with pytest.raises(AssertionError, match=expected):
        AUDIT.audit_commercial_integrity(data)


def test_independent_audit_rejects_other_partner_and_other_designated_account(public_data):
    for table, expected in [('commercial.partner_agreement', 'agreement_account_partner_mismatch'),
                            ('commercial.partner_settlement', 'settlement_account_differs_from_agreement')]:
        data = deepcopy(public_data)
        row = data[table][0]
        other = next(account for account in data['commercial.settlement_account']
                     if account['settlement_account_id'] != row['settlement_account_id'])
        row['settlement_account_id'] = other['settlement_account_id']
        with pytest.raises(AssertionError, match=expected):
            AUDIT.audit_commercial_integrity(data)


@pytest.mark.parametrize('target,column,value,expected', [
    ('offering', 'offering_type', 'device', 'qualification_requires_fixed_plan'),
    ('product', 'product_family', 'mobile', 'qualification_requires_fixed_plan'),
    ('bridge', 'product_specification_id', 'missing', 'qualification_bridge_product_mismatch'),
    ('bridge', 'service_specification_id', 'missing', 'qualification_bridge_service_mismatch'),
    ('service', 'specification_type', 'resource_facing', 'qualification_requires_customer_facing_specification'),
    ('service', 'service_type', 'mobile_data', 'qualification_service_family_mismatch'),
    ('offering', 'valid_to', datetime(2025, 1, 1), 'qualification_outside_offering_interval'),
    ('product', 'valid_to', datetime(2025, 1, 1), 'qualification_outside_product_interval'),
    ('service', 'valid_to', datetime(2025, 1, 1), 'qualification_outside_service_interval'),
])
def test_independent_audit_rejects_wrong_catalog_context(public_data, target, column, value, expected):
    data = deepcopy(public_data)
    check = data['service.service_qualification'][0]
    offer = next(row for row in data['commercial.product_offering']
                 if row['product_offering_id'] == check['product_offering_id'])
    rows = {
        'offering': offer,
        'product': next(row for row in data['commercial.product_specification']
                        if row['product_specification_id'] == offer['product_specification_id']),
        'bridge': next(row for row in data['commercial.product_spec_service_spec']
                       if row['product_spec_service_spec_id'] == check['product_spec_service_spec_id']),
        'service': next(row for row in data['service.service_specification']
                        if row['service_specification_id'] == check['service_specification_id']),
    }
    rows[target][column] = value
    with pytest.raises(AssertionError, match=expected):
        AUDIT.audit_commercial_integrity(data)


def test_independent_audit_rejects_speed_on_unqualified_check(public_data):
    data = deepcopy(public_data)
    next(row for row in data['service.service_qualification']
         if row['qualification_result'] == 'unqualified')['max_download_mbps'] = 100
    with pytest.raises(AssertionError, match='unqualified_check_has_download_speed'):
        AUDIT.audit_commercial_integrity(data)


def test_independent_audit_rejects_different_requested_product(public_data):
    data = deepcopy(public_data)
    check = data['service.service_qualification'][0]
    check['product_specification_id'] = next(row['product_specification_id']
        for row in data['commercial.product_specification']
        if row['product_specification_id'] != check['product_specification_id'])
    with pytest.raises(AssertionError, match='qualification_offering_product_mismatch'):
        AUDIT.audit_commercial_integrity(data)
