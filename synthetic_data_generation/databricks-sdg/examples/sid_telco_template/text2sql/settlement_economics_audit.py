"""Audit ordinary partner settlements from the telecom operator's perspective."""
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone

AGREEMENTS = {'device_manufacturer': 'supply', 'network_vendor': 'supply',
              'field_contractor': 'field_services', 'authorized_dealer': 'dealer_commission',
              'mvno': 'wholesale_mvno', 'roaming_operator': 'roaming',
              'interconnect_carrier': 'interconnect'}
ORDINARY_DIRECTIONS = {'supply': 'payable', 'field_services': 'payable',
                       'dealer_commission': 'payable', 'wholesale_mvno': 'receivable'}
# These are the example's existing generation ranges, not measured market values.
AMOUNT_RANGES = {'payable': (100, 1400), 'receivable': (50, 700)}


def at(value, end=False):
    if value is None:
        return None
    is_date = (isinstance(value, date) and not isinstance(value, datetime)
               or isinstance(value, str) and len(value) == 10)
    result = value if isinstance(value, datetime) else datetime.combine(value, time()) if isinstance(value, date) else datetime.fromisoformat(str(value))
    if is_date and end:
        result += timedelta(days=1)
    return result.astimezone(timezone.utc).replace(tzinfo=None) if result.tzinfo else result


def index(data, table, key):
    result = {row[key]: row for row in data[table]}
    assert None not in result and len(result) == len(data[table]), ('duplicate_public_identity', table)
    return result


def audit_settlement_economics(data):
    partners = index(data, 'commercial.partner', 'partner_id')
    agreements = index(data, 'commercial.partner_agreement', 'partner_agreement_id')
    accounts = index(data, 'commercial.settlement_account', 'settlement_account_id')
    settlements = index(data, 'commercial.partner_settlement', 'partner_settlement_id')
    counts = Counter()
    for identifier, row in settlements.items():
        agreement = agreements[row['partner_agreement_id']]
        partner = partners[agreement['partner_id']]
        account = accounts[row['settlement_account_id']]
        kind, contract = partner['partner_type'], agreement['agreement_type']
        assert AGREEMENTS.get(kind) == contract, ('partner_agreement_economic_context', identifier)
        direction = row['direction']
        assert direction in AMOUNT_RANGES, ('unknown_settlement_direction', identifier)
        assert contract not in ORDINARY_DIRECTIONS or direction == ORDINARY_DIRECTIONS[contract], (
            'ordinary_settlement_direction', identifier, kind, contract, direction)
        low, high = AMOUNT_RANGES[direction]
        assert low <= float(row['amount']) <= high, ('amount_outside_final_direction_range', identifier, direction)
        assert row['settlement_account_id'] == agreement['settlement_account_id'], ('settlement_account_context', identifier)
        assert account['partner_id'] == agreement['partner_id'], ('settlement_partner_context', identifier)
        assert account['settlement_currency'] == agreement['settlement_currency'], ('settlement_currency_context', identifier)
        begin, stop = at(row['period_start']), at(row['period_end'], end=True)
        assert begin is not None and stop is not None and 1 <= (stop - begin).total_seconds() / 86400 <= 31, (
            'positive_reporting_period', identifier)
        for parent, start_column, end_column in ((account, 'valid_from', 'valid_to'),
                                                (agreement, 'start_date', 'end_date')):
            lower, upper = at(parent[start_column]), at(parent.get(end_column), end=True)
            assert lower is not None and lower <= begin and (upper is None or stop <= upper), (
                'full_reporting_period_coverage', identifier, start_column)
        counts[kind, contract, direction] += 1
    return {'passed': True, 'settlements': len(settlements), 'operator_perspective': True,
            'contexts': [{'partner_type': kind, 'agreement_type': contract, 'direction': direction, 'rows': count}
                         for (kind, contract, direction), count in sorted(counts.items())],
            'direction_violations': 0, 'final_amount_range_violations': 0,
            'ownership_currency_violations': 0, 'full_period_violations': 0}
