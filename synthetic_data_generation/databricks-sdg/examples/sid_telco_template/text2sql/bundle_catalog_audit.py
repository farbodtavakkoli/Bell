"""Public catalog package semantics and absence of installed package claims."""
from collections import Counter, defaultdict
from datetime import date, datetime, time
from math import isfinite

PACKAGES = {
    'PS-FIXED-FIBER-BROADBAND': {'PS-FIXED-FIBER-BROADBAND', 'PS-FIXED-FIXED-WIRELESS'},
    'PS-FIXED-DEDICATED-INTERNET': {'PS-FIXED-DEDICATED-INTERNET', 'PS-FIXED-ETHERNET'},
}


def instant(value):
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, time())
    return datetime.fromisoformat(str(value))


def covers(row, start, end):
    return (row.get('valid_from') is not None and instant(row['valid_from']) <= start
            and (row.get('valid_to') is None or end is not None and end <= instant(row['valid_to'])))


def audit_bundle_catalog(data):
    """Read public columns only, without modifying rows or consulting generator metadata."""
    violations = []
    offers = {row['product_offering_id']: row for row in data['commercial.product_offering']}
    if len(offers) != len(data['commercial.product_offering']) or None in offers:
        violations.append('offering_identity')
    bundles = {key: row for key, row in offers.items() if row.get('is_bundle') is True}
    for key, row in offers.items():
        if (row.get('offering_type') == 'bundle') != (row.get('is_bundle') is True):
            violations.append('bundle_flag_type:' + str(key))
    membership = defaultdict(list)
    pairs = Counter()
    for row in data['commercial.bundled_product_offering']:
        parent_id, component_id = row['bundle_product_offering_id'], row['component_product_offering_id']
        parent, component = offers.get(parent_id), offers.get(component_id)
        if parent is None or parent.get('is_bundle') is not True:
            violations.append('nonbundle_parent:' + str(parent_id))
        if component is None or component.get('is_bundle') is not False:
            violations.append('missing_or_nested_component:' + str(component_id))
        if parent_id == component_id:
            violations.append('self_component:' + str(parent_id))
        pairs[(parent_id, component_id)] += 1
        minimum, maximum = row.get('min_quantity'), row.get('max_quantity')
        if (type(minimum) is not int or minimum < 0 or
                maximum is not None and (type(maximum) is not int or maximum < minimum)):
            violations.append('quantity_bounds:' + str(row['bundled_product_offering_id']))
        membership[parent_id].append(row)
        if parent and component and parent.get('valid_from') is not None:
            end = instant(parent['valid_to']) if parent.get('valid_to') is not None else None
            if not covers(component, instant(parent['valid_from']), end):
                violations.append('component_interval:' + str(component_id))
    if any(count != 1 for count in pairs.values()):
        violations.append('duplicate_membership')
    prices = defaultdict(list)
    for row in data['commercial.product_offering_price']:
        prices[row['product_offering_id']].append(row)
    package_specs = Counter()
    for key, bundle in bundles.items():
        spec = bundle['product_specification_id']
        package_specs[spec] += 1
        if spec not in PACKAGES:
            violations.append('undeclared_package:' + str(key))
        selected = [offers.get(row['component_product_offering_id'], {}) for row in membership[key]]
        actual = Counter(row.get('product_specification_id') for row in selected)
        if actual != Counter(PACKAGES.get(spec, set())):
            violations.append('package_component_coverage:' + str(key))
        if any(row.get('min_quantity') != 1 or row.get('max_quantity') != 1 for row in membership[key]):
            violations.append('package_component_quantity:' + str(key))
        if bundle.get('valid_from') is None:
            violations.append('package_start:' + str(key))
            continue
        start, end = instant(bundle['valid_from']), instant(bundle['valid_to']) if bundle.get('valid_to') else None
        eligible = [row for row in prices[key] if row.get('price_type') == 'recurring'
                    and row.get('recurring_period') == 'month' and row.get('currency_code') == 'USD'
                    and row.get('unit_of_measure') is None and row.get('amount') is not None
                    and isfinite(float(row['amount'])) and float(row['amount']) > 0 and covers(row, start, end)]
        if not eligible:
            violations.append('package_monthly_price:' + str(key))
    if package_specs != Counter(PACKAGES.keys()):
        violations.append('declared_package_coverage')
    installed = [row for row in data.get('commercial.product', []) if row.get('product_offering_id') in bundles]
    histories = [row for row in data.get('commercial.product_offering_history', [])
                 if row.get('product_offering_id') in bundles]
    if installed:
        violations.append('catalog_package_installed_as_single_line')
    if histories:
        violations.append('catalog_package_in_single_line_history')
    return {'passed': not violations, 'violations': violations,
            'bundles': len(bundles), 'memberships': sum(len(rows) for rows in membership.values()),
            'package_specification_counts': dict(package_specs),
            'installed_package_products': len(installed), 'package_product_history_rows': len(histories),
            'public_columns_only': True, 'recording_clocks_used': False,
            'scenario_scope': 'Catalog packages with standalone product sales. Purchased package expansion is unsupported.'}
