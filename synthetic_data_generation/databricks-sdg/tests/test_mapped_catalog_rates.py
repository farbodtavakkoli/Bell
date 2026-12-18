"""Explicit catalog kinds preserve ordinary charges under renamed schemas."""
from copy import deepcopy
from datetime import date, datetime
from itertools import permutations

import pytest

from promotion_fixture import row, source_data
from telco_synthetic_data_framework.generate import KeyedRandom
from telco_synthetic_data_framework.packs import Packs


def setup():
    spec, world, binding, data = source_data()
    for table in spec['tables']:
        if table['name'] == 'finance.line':
            table['columns'].append({'name': 'catalog_ref', 'type': 'string', 'nullable': True, 'role': 'foreign_key'})
            table['foreign_keys'].append({'columns': ['catalog_ref'], 'references_table': 'catalog.rate', 'references_columns': ['key']})
        if table['name'] == 'catalog.plan':
            table['columns'].append({'name': 'pay', 'type': 'string', 'nullable': False, 'role': 'category'})
    binding['concepts']['invoice_line']['columns']['rate'] = 'catalog_ref'
    binding['concepts']['offering']['columns']['payment_type'] = 'pay'
    binding['parameters']['commercial_promotions']['price']['recurring_value'] = 'lease'
    binding['parameters']['commercial_funnel'] = {'proposed_deals': {'one_time_value': 'install'}}
    for plan in data['catalog.plan']:
        plan['pay'] = 'postpaid'
    for rate in data['catalog.rate']:
        rate['kind'] = 'lease'
    for month in [1, 2, 3]:
        at = datetime(2026, month, 10)
        data['finance.invoice'].append(row('I'+str(month), at, owner='C', issued=at,
            __meta={'period': (date(2026, month, 1), date(2026, month, 28))}))
    binding['parameters']['promo_discount_share_new_lines'] = 0
    binding['parameters']['segment_profiles'] = deepcopy(Packs(binding, spec).params['segment_profiles'])
    for profile in binding['parameters']['segment_profiles'].values():
        profile['discount_share'] = 0
    return spec, world, binding, data


def invoices(spec, world, binding, data):
    return Packs(binding, spec)._invoice_line(data, world, KeyedRandom(34))


def test_nrc_order_and_kind_labels_cannot_change_recurring_invoice_amounts_or_foreign_keys():
    spec, world, binding, data = setup()
    baseline = invoices(spec, world, binding, data)
    early = datetime(2020, 1, 1)
    added = [row('N'+plan, early, plan_id=plan, amount=7.5, kind='install', currency='USD',
                 period=None, available=early, withdrawn=None) for plan in ['LOW', 'HIGH']]
    all_rates = data['catalog.rate'] + added
    for rates in permutations(all_rates):
        data['catalog.rate'] = list(rates)
        assert Packs(binding, spec)._prices(data, world.start_ts) == {'LOW': 10., 'HIGH': 20.}
        assert invoices(spec, world, binding, data) == baseline
    ordinary = [s['__preset'] for s in baseline if s['__preset']['kind'] == 'recurring']
    assert ordinary and all(p['amount'] == 20 and p['catalog_ref'] == 'RHIGH' for p in ordinary)


def test_public_effective_dates_exclude_future_and_expired_prices_and_use_latest_start():
    spec, world, binding, data = setup()
    early = datetime(2020, 1, 1)
    data['catalog.rate'].extend([
        row('H-old', early, plan_id='HIGH', amount=15, kind='lease', available=early, withdrawn=datetime(2025, 1, 1)),
        row('H-new', early, plan_id='HIGH', amount=25, kind='lease', available=datetime(2026, 2, 1), withdrawn=datetime(2026, 3, 1)),
        row('H-future', early, plan_id='HIGH', amount=99, kind='lease', available=datetime(2027, 1, 1), withdrawn=None),
    ])
    for rates in [data['catalog.rate'], list(reversed(data['catalog.rate']))]:
        data['catalog.rate'] = rates
        ordinary = [s['__preset'] for s in invoices(spec, world, binding, data) if s['__preset']['kind'] == 'recurring']
        assert [(p['amount'], p['catalog_ref']) for p in ordinary] == [(20., 'RHIGH'), (25., 'H-new'), (20., 'RHIGH')]


def test_setup_prices_cannot_change_subscription_selection_or_lifetimes():
    spec, world, binding, data = setup()
    def subscriptions():
        packs = Packs(binding, spec)
        packs._rng = KeyedRandom(34)
        return packs._subscription(data, world, packs._rng)
    baseline = subscriptions()
    early = datetime(2020, 1, 1)
    data['catalog.rate'].extend(row('N'+plan, early, plan_id=plan, amount=7.5,
        kind='install', available=early, withdrawn=None) for plan in ['LOW', 'HIGH'])
    assert subscriptions() == baseline
    data['catalog.rate'].reverse()
    assert subscriptions() == baseline


def test_no_active_mapped_price_uses_base_price_without_billing_an_expired_rate():
    spec, world, binding, data = setup()
    for rate in data['catalog.rate']:
        rate['withdrawn'] = world.start_ts
    ordinary = [s['__preset'] for s in invoices(spec, world, binding, data) if s['__preset']['kind'] == 'recurring']
    assert all(p['catalog_ref'] is None and p['amount'] == 35 for p in ordinary)


def test_one_time_devices_retain_their_mapped_upfront_charge():
    spec, world, binding, data = setup()
    for plan in data['catalog.plan']:
        plan['pay'] = 'upfront'
    for rate in data['catalog.rate']:
        rate['kind'], rate['amount'] = 'install', 500
    result = invoices(spec, world, binding, data)
    purchases = [s for s in result if s['__i'].endswith('purchase0')]
    assert len(purchases) == 1
    assert purchases[0]['__preset']['amount'] == 500
    assert purchases[0]['__preset']['catalog_ref'] == 'RHIGH'


def test_zero_one_time_price_is_supported_without_zero_recurring_prices():
    spec, world, binding, data = setup()
    fee = {**data['catalog.rate'][1], 'kind': 'install', 'amount': 0}
    assert Packs(binding, spec)._catalog_rate_at([fee], world.start_ts, one_time=True) is fee


@pytest.mark.parametrize('amount', [-1, float('inf'), float('nan'), True, 0])
def test_invalid_mapped_recurring_amount_fails_explicitly(amount):
    spec, world, binding, data = setup()
    data['catalog.rate'][1]['amount'] = amount
    with pytest.raises(ValueError, match='finite positive'):
        invoices(spec, world, binding, data)


def test_duplicate_latest_same_kind_is_rejected_instead_of_using_input_order():
    spec, world, binding, data = setup()
    data['catalog.rate'].append({**data['catalog.rate'][1], 'key': 'duplicate'})
    with pytest.raises(ValueError, match='ambiguous'):
        invoices(spec, world, binding, data)


def test_unmapped_price_type_retains_legacy_order_and_interval_behavior():
    spec, world, binding, data = setup()
    del binding['parameters']['commercial_promotions']['price']['kind']
    early = datetime(2020, 1, 1)
    fee = row('N', early, plan_id='HIGH', amount=7.5, kind='install', available=early, withdrawn=None)
    data['catalog.rate'].append(fee)
    packs = Packs(binding, spec)
    assert packs._prices(data)['HIGH'] == 7.5
    assert [s['__preset']['amount'] for s in invoices(spec, world, binding, data) if s['__preset']['kind'] == 'recurring'] == [7.5]*3
    data['catalog.rate'].reverse()
    assert packs._prices(data)['HIGH'] == 20


def test_mapped_price_groups_keep_their_own_fee_when_offering_has_a_direct_price():
    spec, world, binding, data = setup()
    binding['concepts']['offering']['columns']['price'] = 'list_amount'
    for plan in data['catalog.plan']:
        plan['list_amount'] = 90
    early = datetime(2020, 1, 1)
    data['catalog.rate'].append(row('N', early, plan_id='HIGH', amount=7.5, kind='install', available=early, withdrawn=None))
    Packs(binding, spec)._shape_rates(data, KeyedRandom(34))
    assert [r['amount'] for r in data['catalog.rate']] == [90, 90, 7.5]
