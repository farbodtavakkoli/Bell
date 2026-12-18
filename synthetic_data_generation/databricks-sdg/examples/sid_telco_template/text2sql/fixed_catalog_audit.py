"""Verify public business-effective catalog paths throughout a reporting window."""
from datetime import date, datetime, time, timezone
from math import isfinite

FAMILIES = ('fiber_broadband', 'dsl_broadband', 'fixed_wireless', 'dedicated_internet', 'ethernet')


def instant(value):
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, date):
        result = datetime.combine(value, time())
    else:
        result = datetime.fromisoformat(str(value))
    return result.astimezone(timezone.utc).replace(tzinfo=None) if result.tzinfo else result


def covers(row, start, end):
    return (row.get('valid_from') is not None and instant(row['valid_from']) <= start
            and (row.get('valid_to') is None or end < instant(row['valid_to'])))


def indexed(data, table, key):
    rows = data[table]
    result = {row[key]: row for row in rows}
    assert None not in result and len(result) == len(rows), ('catalog_identity', table)
    return result


def audit_fixed_catalog(data, start, end):
    """Require one common priced product-plan-CFS path per family over the full window.

    valid_from/valid_to are business-effective dates. No recording or observation
    timestamps, generator metadata or catalog configuration are consulted.
    """
    start, end = instant(start), instant(end)
    assert start <= end, 'reversed_reporting_window'
    products = indexed(data, 'commercial.product_specification', 'product_specification_id')
    plans = indexed(data, 'commercial.product_offering', 'product_offering_id')
    services = indexed(data, 'service.service_specification', 'service_specification_id')
    bridges = indexed(data, 'commercial.product_spec_service_spec', 'product_spec_service_spec_id')
    prices = indexed(data, 'commercial.product_offering_price', 'product_offering_price_id')
    paths = {family: [] for family in FAMILIES}
    for plan_id, plan in plans.items():
        product = products[plan['product_specification_id']]
        family = product['product_family']
        if family not in paths or plan['offering_type'] != 'plan' or plan['payment_type'] != 'postpaid':
            continue
        expected_line = 'business_connectivity' if family in {'dedicated_internet', 'ethernet'} else 'home_internet'
        if product['product_line'] != expected_line or any(
                row['lifecycle_status'] not in {'active', 'launched'} or not covers(row, start, end)
                for row in (product, plan)):
            continue
        eligible_prices = [row for row in prices.values() if row['product_offering_id'] == plan_id
                           and row['price_type'] == 'recurring' and row['recurring_period'] == 'month'
                           and row['currency_code'] == 'USD' and row.get('unit_of_measure') is None
                           and isfinite(float(row['amount'])) and float(row['amount']) > 0
                           and covers(row, start, end)]
        if not eligible_prices:
            continue
        for bridge_id, bridge in bridges.items():
            if bridge['product_specification_id'] != product['product_specification_id']:
                continue
            service = services[bridge['service_specification_id']]
            if (service['specification_type'] != 'customer_facing' or service['service_type'] != family
                    or service['lifecycle_status'] != 'active' or not covers(service, start, end)):
                continue
            price = sorted(eligible_prices, key=lambda row: str(row['product_offering_price_id']))[0]
            paths[family].append({'product_specification_id': product['product_specification_id'],
                'product_offering_id': plan_id, 'product_spec_service_spec_id': bridge_id,
                'service_specification_id': service['service_specification_id'],
                'product_offering_price_id': price['product_offering_price_id'],
                'start_boundary_covered': True, 'end_boundary_covered': True})
    missing = [family for family, rows in paths.items() if not rows]
    assert not missing, ('missing_full_window_fixed_catalog_path', missing)
    return {'passed': True, 'families': list(FAMILIES), 'paths': paths,
            'window_start': start.isoformat(), 'window_end': end.isoformat(),
            'public_columns_only': True, 'business_effective_dates': ['valid_from', 'valid_to'],
            'recording_clocks_used': False, 'full_window_common_paths': True,
            'monthly_recurring_price_coverage': True}
