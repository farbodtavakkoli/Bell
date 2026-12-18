"""Audit commercial ownership and qualification using only public table rows.

Call audit_commercial_integrity(data) with materialized SID example tables. The
audit does not use generator metadata or the generation configuration.
"""
from datetime import date, datetime, time, timezone


FIXED_FAMILIES = frozenset({
    'fiber_broadband', 'dsl_broadband', 'fixed_wireless', 'dedicated_internet', 'ethernet',
})


def _require(condition, code, *details):
    if not condition:
        raise AssertionError((code, *details))


def _time(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, date):
        result = datetime.combine(value, time())
    else:
        result = datetime.fromisoformat(str(value))
    return result.astimezone(timezone.utc).replace(tzinfo=None) if result.tzinfo else result


def _index(data, table, key):
    result = {}
    for row in data[table]:
        identifier = row.get(key)
        _require(identifier is not None, 'missing_public_identity', table, key)
        _require(identifier not in result, 'duplicate_public_identity', table, identifier)
        result[identifier] = row
    return result


def _reference(index, row, column, table):
    identifier = row.get(column)
    _require(identifier in index, 'missing_public_reference', table, column, identifier)
    return index[identifier]


def _interval(row, start, end, identity):
    left, right = _time(row.get(start)), _time(row.get(end))
    raw_end = row.get(end)
    if ((isinstance(raw_end, date) and not isinstance(raw_end, datetime)) or
            (isinstance(raw_end, str) and len(raw_end) == 10)):
        right = right.replace(hour=23, minute=59, second=59)
    _require(left is not None, 'missing_public_start', identity, start)
    _require(right is None or left <= right, 'reversed_public_interval', identity, start, end)
    return left, right


def _covers(interval, left, right, code, identity):
    start, end = interval
    _require(start <= left and (end is None or right is not None and right <= end), code, identity)


def audit_commercial_integrity(data):
    partners = _index(data, 'commercial.partner', 'partner_id')
    accounts = _index(data, 'commercial.settlement_account', 'settlement_account_id')
    agreements = _index(data, 'commercial.partner_agreement', 'partner_agreement_id')
    settlements = _index(data, 'commercial.partner_settlement', 'partner_settlement_id')
    products = _index(data, 'commercial.product_specification', 'product_specification_id')
    offers = _index(data, 'commercial.product_offering', 'product_offering_id')
    bridges = _index(data, 'commercial.product_spec_service_spec', 'product_spec_service_spec_id')
    specifications = _index(data, 'service.service_specification', 'service_specification_id')
    checks = _index(data, 'service.service_qualification', 'service_qualification_id')
    account_intervals, agreement_intervals = {}, {}
    for identifier, account in accounts.items():
        partner = _reference(partners, account, 'partner_id', 'commercial.settlement_account')
        interval = _interval(account, 'valid_from', 'valid_to', identifier)
        onboarded = _time(partner.get('onboarded_date'))
        _require(onboarded is not None and onboarded <= interval[0], 'account_before_partner_onboarding', identifier)
        account_intervals[identifier] = interval
    for identifier, agreement in agreements.items():
        partner = _reference(partners, agreement, 'partner_id', 'commercial.partner_agreement')
        account = _reference(accounts, agreement, 'settlement_account_id', 'commercial.partner_agreement')
        _require(account['partner_id'] == agreement['partner_id'], 'agreement_account_partner_mismatch', identifier)
        _require(account.get('settlement_currency') is not None and
                 account['settlement_currency'] == agreement.get('settlement_currency'),
                 'agreement_account_currency_mismatch', identifier)
        interval = _interval(agreement, 'start_date', 'end_date', identifier)
        onboarded = _time(partner.get('onboarded_date'))
        _require(onboarded is not None and onboarded <= interval[0], 'agreement_before_partner_onboarding', identifier)
        _covers(account_intervals[agreement['settlement_account_id']], *interval,
                'account_does_not_cover_agreement', identifier)
        agreement_intervals[identifier] = interval
    for identifier, settlement in settlements.items():
        agreement = _reference(agreements, settlement, 'partner_agreement_id', 'commercial.partner_settlement')
        _reference(accounts, settlement, 'settlement_account_id', 'commercial.partner_settlement')
        _require(settlement['settlement_account_id'] == agreement['settlement_account_id'],
                 'settlement_account_differs_from_agreement', identifier)
        interval = _interval(settlement, 'period_start', 'period_end', identifier)
        _require(interval[1] is not None, 'missing_settlement_period_end', identifier)
        _covers(agreement_intervals[settlement['partner_agreement_id']], *interval,
                'settlement_outside_agreement', identifier)
        _covers(account_intervals[settlement['settlement_account_id']], *interval,
                'settlement_outside_account', identifier)
    families, outcomes = set(), set()
    for identifier, check in checks.items():
        offer = _reference(offers, check, 'product_offering_id', 'service.service_qualification')
        product = _reference(products, check, 'product_specification_id', 'service.service_qualification')
        _require(offer.get('product_specification_id') == check['product_specification_id'],
                 'qualification_offering_product_mismatch', identifier)
        bridge = _reference(bridges, check, 'product_spec_service_spec_id', 'service.service_qualification')
        service = _reference(specifications, check, 'service_specification_id', 'service.service_qualification')
        family = product.get('product_family')
        _require(offer.get('offering_type') == 'plan' and family in FIXED_FAMILIES,
                 'qualification_requires_fixed_plan', identifier)
        _require(bridge.get('product_specification_id') == offer['product_specification_id'],
                 'qualification_bridge_product_mismatch', identifier)
        _require(bridge.get('service_specification_id') == check['service_specification_id'],
                 'qualification_bridge_service_mismatch', identifier)
        _require(service.get('specification_type') == 'customer_facing',
                 'qualification_requires_customer_facing_specification', identifier)
        _require(service.get('service_type') == family, 'qualification_service_family_mismatch', identifier)
        checked = _time(check.get('checked_at'))
        _require(checked is not None, 'missing_qualification_check_time', identifier)
        for label, row in [('offering', offer), ('product', product), ('service', service)]:
            left, right = _interval(row, 'valid_from', 'valid_to', identifier)
            _require(left <= checked and (right is None or checked < right),
                     'qualification_outside_' + label + '_interval', identifier)
        outcome = check.get('qualification_result')
        _require(outcome in {'qualified', 'alternate', 'unqualified'}, 'unknown_qualification_result', identifier, outcome)
        _require(outcome != 'unqualified' or check.get('max_download_mbps') is None,
                 'unqualified_check_has_download_speed', identifier)
        families.add(family)
        outcomes.add(outcome)
    return {'passed': True, 'partners': len(partners), 'settlement_accounts': len(accounts),
            'partner_agreements': len(agreements), 'partner_settlements': len(settlements),
            'qualification_checks': len(checks), 'qualification_families': sorted(families),
            'qualification_outcomes': sorted(outcomes), 'ownership_currency_violations': 0,
            'public_interval_violations': 0, 'qualification_catalog_violations': 0}
