"""Independent preservation detects unrelated raw and derived changes."""
from copy import deepcopy
import importlib.util
from pathlib import Path

import pytest

PATH = Path(__file__).resolve().parents[1] / 'examples/sid_telco_template/text2sql/standalone_world_audit.py'
loader = importlib.util.spec_from_file_location('standalone_public_audit', PATH)
audit = importlib.util.module_from_spec(loader)
loader.loader.exec_module(audit)


def fixture():
    before = {audit.OFFER: [{'product_offering_id': 'P', 'is_bundle': False}],
              audit.PRICE: [{'product_offering_price_id': 'R', 'product_offering_id': 'P', 'amount': 10}],
              audit.MEMBERSHIP: [{'link': 'INVALID'}],
              'commercial.product_characteristic': [{'key': 'X', 'value': '100'}],
              'service.service_performance_daily': [{'key': 'D', 'sold_download_mbps': 100}],
              'analytics.service_daily_snapshot': [{'key': 'D', 'speed': 95}],
              'other.unrelated': [{'key': 'U', 'value': None}]}
    after = deepcopy(before)
    after[audit.OFFER].extend({'product_offering_id': p, 'is_bundle': True} for p in ['B1', 'B2'])
    after[audit.PRICE].extend({'product_offering_price_id': p, 'product_offering_id': b, 'amount': 100}
                             for p, b in [('BR1', 'B1'), ('BR2', 'B2')])
    after[audit.MEMBERSHIP] = [{'link': 'VALID'}]
    return before, after


def test_public_audit_covers_all_non_catalog_and_derived_tables_without_metadata_or_order():
    before, after = fixture()
    for rows in after.values():
        rows.reverse()
        for row in rows: row['__private'] = object()
    result = audit.audit_standalone_preservation(audit.snapshot_standalone_world(before),
                                                audit.snapshot_standalone_world(after))
    assert result['passed'], result['violations']
    assert len(result['unchanged_non_catalog_tables']) == 4
    assert result['additional_package_price_rows'] == 2


@pytest.mark.parametrize('corruption', ['characteristic', 'performance', 'derived', 'null', 'missing_table',
                                      'extra_table', 'old_offer', 'old_price', 'nonpackage_offer',
                                      'extra_standalone_price', 'duplicate_identity'])
def test_public_audit_rejects_semantic_or_coverage_regression(corruption):
    before, after = fixture()
    if corruption == 'characteristic': after['commercial.product_characteristic'][0]['value'] = '1000'
    if corruption == 'performance': after['service.service_performance_daily'][0]['sold_download_mbps'] = 1000
    if corruption == 'derived': after['analytics.service_daily_snapshot'][0]['speed'] = 950
    if corruption == 'null': after['other.unrelated'][0]['value'] = 0
    if corruption == 'missing_table': after.pop('other.unrelated')
    if corruption == 'extra_table': after['other.extra'] = []
    if corruption == 'old_offer': after[audit.OFFER][0]['is_bundle'] = True
    if corruption == 'old_price': after[audit.PRICE][0]['amount'] = 100
    if corruption == 'nonpackage_offer': after[audit.OFFER][1]['is_bundle'] = False
    if corruption == 'extra_standalone_price': after[audit.PRICE][1]['product_offering_id'] = 'P'
    if corruption == 'duplicate_identity': after[audit.PRICE].append(deepcopy(after[audit.PRICE][0]))
    result = audit.audit_standalone_preservation(audit.snapshot_standalone_world(before),
                                                audit.snapshot_standalone_world(after))
    assert not result['passed']
