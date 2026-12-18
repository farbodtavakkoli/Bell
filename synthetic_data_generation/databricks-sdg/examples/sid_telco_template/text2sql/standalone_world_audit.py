"""Public-value preservation when unsold catalog packages are added."""
from telco_synthetic_data_framework.text2sql import dataset_fingerprint

OFFER = 'commercial.product_offering'
PRICE = 'commercial.product_offering_price'
MEMBERSHIP = 'commercial.bundled_product_offering'
CATALOG_KEYS = {OFFER: 'product_offering_id', PRICE: 'product_offering_price_id'}


def snapshot_standalone_world(data):
    """Retain complete public table identities plus the small commercial catalog."""
    tables = {name: {'rows': len(rows), 'sha256': dataset_fingerprint({name: rows})}
              for name, rows in data.items()}
    catalog = {}
    violations = []
    for name, key in CATALOG_KEYS.items():
        rows = [{column: value for column, value in row.items() if not column.startswith('__')}
                for row in data.get(name, [])]
        identities = [row.get(key) for row in rows]
        if None in identities or len(set(identities)) != len(identities):
            violations.append('invalid_catalog_identity:' + name)
        catalog[name] = {row.get(key): row for row in rows}
    return {'tables': tables, 'catalog': catalog, 'violations': violations,
            'public_columns_only': True}


def audit_standalone_preservation(before, after):
    """Every noncatalog table must match, including materialized service metrics.

    Legitimate catalog differences are two unsold package offers, their own price
    rows, and replacement component memberships. Existing offers/prices cannot
    change. Use snapshots from the same raw or materialized table inventory.
    """
    violations = [*before['violations'], *after['violations']]
    if set(before['tables']) != set(after['tables']):
        violations.append('table_inventory_changed')
    unchanged = []
    for name in sorted(before['tables'].keys() | after['tables'].keys()):
        if name in {*CATALOG_KEYS, MEMBERSHIP}:
            continue
        if before['tables'].get(name) != after['tables'].get(name):
            violations.append('standalone_public_values_changed:' + name)
        else:
            unchanged.append(name)
    for name in CATALOG_KEYS:
        for key, row in before['catalog'][name].items():
            if after['catalog'][name].get(key) != row:
                violations.append('existing_catalog_row_changed:' + name + ':' + str(key))
    offers = after['catalog'][OFFER]
    added = offers.keys() - before['catalog'][OFFER].keys()
    if len(added) != 2 or any(offers[key].get('is_bundle') is not True for key in added):
        violations.append('exactly_two_additional_package_offers_required')
    extra_prices = after['catalog'][PRICE].keys() - before['catalog'][PRICE].keys()
    if any(after['catalog'][PRICE][key].get('product_offering_id') not in added for key in extra_prices):
        violations.append('additional_price_belongs_to_standalone_offer')
    return {'passed': not violations, 'violations': violations, 'public_columns_only': True,
            'all_non_catalog_tables_covered': True, 'table_inventory': len(before['tables']),
            'unchanged_non_catalog_tables': unchanged,
            'additional_package_offers': len(added), 'additional_package_price_rows': len(extra_prices),
            'existing_catalog_rows_verified': {name: len(before['catalog'][name]) for name in CATALOG_KEYS},
            'legitimate_additions': ['Two unsold catalog package offerings',
                                     'Price rows belonging only to the new packages',
                                     'Declared nonnested package component memberships']}
