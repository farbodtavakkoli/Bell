"""Reference-only physical-access fees retain catalog and quantity evidence."""
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import runpy

import pytest

from test_fixed_catalog import FULL, catalog_fixture
from telco_synthetic_data_framework.effects import validate_effects
from telco_synthetic_data_framework.generate import generate, KeyedRandom
from telco_synthetic_data_framework.commercial_promotions import CommercialPromotions
from telco_synthetic_data_framework.commercial_funnel import CommercialFunnel
from test_commercial_funnel import source_data, published
from test_proposed_deals import configure, proposals
from promotion_fixture import row

HELPER = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                           'examples/sid_telco_template/source/business_setup_fees.py'))


@pytest.mark.parametrize('seed', [1, 5, 11, 29])
def test_native_catalog_adds_only_physical_business_fees_and_keeps_every_existing_price(seed):
    spec, world, binding = catalog_fixture(seed)
    factor = next(effect for effect in binding['effects'] if effect.get('type') == 'scale'
                  and effect.get('column') == 'amount')
    factor['factors']['business_connectivity'] = 16
    baseline = generate(spec, world, binding)
    enabled_binding = HELPER['activate'](binding)
    assert enabled_binding['effects'][:-2] == binding['effects']
    assert validate_effects(spec, enabled_binding) == []
    enabled = generate(spec, world, enabled_binding)
    for table in baseline:
        if table != 'commercial.product_offering_price':
            assert enabled[table] == baseline[table]
    original = {r['product_offering_price_id']: r for r in baseline['commercial.product_offering_price']}
    added = []
    for price in enabled['commercial.product_offering_price']:
        if price['product_offering_price_id'] in original:
            assert price == original[price['product_offering_price_id']]
        else:
            added.append(price)
    assert added
    offerings = {r['product_offering_id']: r for r in enabled['commercial.product_offering']}
    specs = {r['product_specification_id']: r for r in enabled['commercial.product_specification']}
    expected = {'dedicated_internet': 1000., 'ethernet': 2000.}
    families = set()
    for price in added:
        offering = offerings[price['product_offering_id']]
        product = specs[offering['product_specification_id']]
        family = product['product_family']
        families.add(family)
        assert family in expected and product['product_line'] == 'business_connectivity'
        assert offering['offering_type'] == 'plan' and offering['is_bundle'] is False
        assert offering['payment_type'] == 'postpaid'
        assert price['amount'] == expected[family]
        assert price['price_type'] == 'one_time' and price['currency_code'] == 'USD'
        assert price['recurring_period'] is None and price['unit_of_measure'] is None
        assert (price['valid_from'], price['valid_to']) == (offering['valid_from'], offering['valid_to'])
    assert families == set(expected)
    assert generate(spec, world, enabled_binding) == enabled


def test_activation_is_reference_only_and_does_not_mutate_shared_defaults():
    original = deepcopy(FULL['generation']['binding'])
    enabled = HELPER['activate'](original)
    assert enabled != original == FULL['generation']['binding']
    assert enabled['parameters'] == original['parameters']
    assert enabled['behaviors'] == original['behaviors']


@pytest.mark.parametrize('fee', [1000, 2000])
def test_quoted_installation_total_equals_quantity_times_actual_same_offering_catalog_fee(fee):
    spec, world, binding, data = source_data()
    configure(spec, binding)
    early = datetime(2020, 1, 1)
    for offer in data['catalog.plan']:
        offer.update(audience='business', saleable=True)
        data['catalog.rate'].append(row('NRC-'+offer['key'], early,
            plan_id=offer['key'], amount=fee, kind='one_time', currency='USD',
            period=None, available=early, withdrawn=None))
    data['people.person'][0]['segment'] = 'business'
    rng = KeyedRandom(34)
    base = CommercialPromotions(spec, binding, world, rng)
    funnel = CommercialFunnel(spec, binding, world, rng, base)
    funnel.count = lambda *args: 30
    funnel.plan(data)
    data['outreach.quote'] = published(funnel.quote_rows(data))
    quotes = proposals(data)
    assert quotes
    for quote in quotes:
        catalog = next(r for r in data['catalog.rate'] if r['plan_id'] == quote['candidate_plan'] and r['kind'] == 'one_time')
        assert quote['unit_install'] == catalog['amount'] == fee
        assert quote['one_time'] == quote['units'] * catalog['amount']
