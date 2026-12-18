"""Native checks for settlement direction before dependent amount generation."""
from copy import deepcopy
from datetime import date, datetime
import importlib.util
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.generate import KeyedRandom, apply_ranges

ROOT = Path(__file__).resolve().parents[1]
SPEC = json.loads((ROOT / 'examples/sid_telco_template/schema_spec.json').read_text())
TABLE = next(table for table in SPEC['tables'] if table['name'] == 'commercial.partner_settlement')
loader = importlib.util.spec_from_file_location('settlement_public_economics', ROOT /
    'examples/sid_telco_template/text2sql/settlement_economics_audit.py')
audit = importlib.util.module_from_spec(loader)
loader.loader.exec_module(audit)


@pytest.mark.parametrize('kind,contract,expected', [
    ('device_manufacturer', 'supply', 'payable'), ('network_vendor', 'supply', 'payable'),
    ('field_contractor', 'field_services', 'payable'), ('authorized_dealer', 'dealer_commission', 'payable'),
    ('mvno', 'wholesale_mvno', 'receivable')])
@pytest.mark.parametrize('seed', [1, 5, 29])
def test_direction_precedes_unchanged_amount_rules(kind, contract, expected, seed):
    columns = {column['name']: column for column in TABLE['columns']}
    assert list(columns).index('direction') < list(columns).index('amount')
    assert columns['amount']['ranges'] == {'by': 'direction', 'values': {
        'payable': [100, 1400], 'receivable': [50, 700]}}
    row = {'direction': 'receivable' if expected == 'payable' else 'payable', 'amount': -1}
    def resolve(path):
        return contract if path == 'partner_agreement_id.agreement_type' else kind if path == 'partner_agreement_id.partner_id.partner_type' else row.get(path)
    apply_ranges(TABLE, row, {}, KeyedRandom(seed), ('settlement', kind), resolve)
    assert row['direction'] == expected
    low, high = audit.AMOUNT_RANGES[expected]
    assert low <= row['amount'] <= high
    # Exact keyed draw proves the final direction's range was used, including
    # values which would be invalid under the originally sampled direction.
    expected_amount = round(low + (high - low) * KeyedRandom(seed).uniform('settlement', kind, 'amount', 'range'), 2)
    assert row['amount'] == expected_amount


@pytest.mark.parametrize('kind,contract', [('roaming_operator', 'roaming'), ('interconnect_carrier', 'interconnect')])
@pytest.mark.parametrize('direction', ['payable', 'receivable'])
def test_bilateral_direction_and_amount_draw_are_unchanged(kind, contract, direction):
    plain = deepcopy(TABLE)
    next(column for column in plain['columns'] if column['name'] == 'direction').pop('weights_by')
    before, after = {'direction': direction, 'amount': 0}, {'direction': direction, 'amount': 0}
    def resolve(row, path):
        return contract if path == 'partner_agreement_id.agreement_type' else kind if path == 'partner_agreement_id.partner_id.partner_type' else row.get(path)
    apply_ranges(plain, before, {}, KeyedRandom(7), ('settlement', kind), lambda path: resolve(before, path))
    apply_ranges(TABLE, after, {}, KeyedRandom(7), ('settlement', kind), lambda path: resolve(after, path))
    assert before == after and after['direction'] == direction


def public_fixture():
    return {'commercial.partner': [{'partner_id': 'p', 'partner_type': 'field_contractor'}],
        'commercial.partner_agreement': [{'partner_agreement_id': 'g', 'partner_id': 'p',
            'agreement_type': 'field_services', 'settlement_account_id': 'a', 'settlement_currency': 'USD',
            'start_date': date(2026, 1, 1), 'end_date': date(2026, 1, 31)}],
        'commercial.settlement_account': [{'settlement_account_id': 'a', 'partner_id': 'p',
            'settlement_currency': 'USD', 'valid_from': datetime(2026, 1, 1), 'valid_to': datetime(2026, 2, 1)}],
        'commercial.partner_settlement': [{'partner_settlement_id': 's', 'partner_agreement_id': 'g',
            'settlement_account_id': 'a', 'direction': 'payable', 'amount': 101.,
            'period_start': date(2026, 1, 1), 'period_end': date(2026, 1, 31)}]}


def test_public_audit_accepts_full_coverage_and_operator_payable():
    assert audit.audit_settlement_economics(public_fixture())['passed']


@pytest.mark.parametrize('change', ['wrong_direction', 'wrong_final_amount', 'wrong_partner',
    'wrong_currency', 'wrong_agreement', 'account_end_microsecond', 'agreement_end', 'over31days'])
def test_public_audit_rejects_economic_or_existing_integrity_corruption(change):
    data = public_fixture()
    row = data['commercial.partner_settlement'][0]
    if change == 'wrong_direction': row['direction'] = 'receivable'
    elif change == 'wrong_final_amount': row['amount'] = 50.
    elif change == 'wrong_partner': data['commercial.settlement_account'][0]['partner_id'] = 'other'
    elif change == 'wrong_currency': data['commercial.settlement_account'][0]['settlement_currency'] = 'EUR'
    elif change == 'wrong_agreement': data['commercial.partner_agreement'][0]['agreement_type'] = 'roaming'
    elif change == 'account_end_microsecond': data['commercial.settlement_account'][0]['valid_to'] = datetime(2026, 1, 31, 23, 59, 59, 999999)
    elif change == 'agreement_end': data['commercial.partner_agreement'][0]['end_date'] = date(2026, 1, 30)
    else: row['period_end'] = date(2026, 2, 1)
    with pytest.raises(AssertionError): audit.audit_settlement_economics(data)
