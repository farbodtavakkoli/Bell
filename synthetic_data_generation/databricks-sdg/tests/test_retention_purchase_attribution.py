"""Retention attribution uses completed, priced purchases in an alternate schema."""
from datetime import datetime
import pytest
from test_commercial_funnel import source_data, published
from telco_synthetic_data_framework.commercial_funnel import CommercialFunnel
from telco_synthetic_data_framework.commercial_promotions import CommercialPromotions
from telco_synthetic_data_framework.generate import KeyedRandom


def case(option=None, *, recent=False):
    spec, world, binding, data = source_data()
    cfg = binding['parameters']['commercial_funnel']
    cfg['contacts_per_customer_year'] = 0
    data['outreach.campaign'][1]['kind'] = 'retention'
    if option is not None:
        cfg['retention_purchase_kinds'] = option
    if recent:
        owner = data['people.person'][0]
        owner['joined'] = owner['__start'] = datetime(2026, 1, 1)
        cfg['new_customer_days'] = 90
    rng = KeyedRandom(world.seed)
    base = CommercialPromotions(spec, binding, world, rng)
    funnel = CommercialFunnel(spec, binding, world, rng, base)
    data['outreach.quote'] = published(funnel.prepare('outreach.quote', [], data, None))
    anchor = {'references_table': 'people.person'}
    data['sales.purchase'] = published(funnel.prepare('sales.purchase', base.prepare_skeletons('sales.purchase', [], data, anchor), data, anchor))
    anchor = {'references_table': 'sales.purchase'}
    data['sales.item'] = published(funnel.prepare('sales.item', base.prepare_skeletons('sales.item', [], data, anchor), data, anchor))
    data['outreach.contact'] = published(funnel.prepare('outreach.contact', [], data, None))
    return spec, world, binding, data, funnel


def test_default_and_empty_retention_scope_keep_the_same_public_rows():
    left = case()[3]
    right = case([])[3]
    assert left == right
    assert not any(r['campaign'] == 'UP' and r['state'] == 'converted' for r in left['outreach.contact'])


@pytest.mark.parametrize('kinds', [['upgrade'], ['attachment'], ['upgrade', 'attachment']])
def test_retention_positive_outcomes_have_exact_public_purchase_evidence(kinds):
    _, _, _, data, funnel = case(kinds)
    funnel.validate_readback(data)
    converted = [r for r in data['outreach.contact'] if r['campaign'] == 'UP' and r['state'] == 'converted']
    expected = {event['order_id'] for event in funnel.events.values() if event['kind'] in kinds}
    assert {r['purchase'] for r in converted} == expected
    assert len(converted) == len(expected) == len(kinds)
    orders = {r['key']: r for r in data['sales.purchase']}
    for response in converted:
        order = orders[response['purchase']]
        assert order['status'] == 'completed'
        assert response['customer'] == order['owner']
        assert response['observed'] == order['completed']
        stages = {r['state'] for r in data['outreach.contact'] if r['campaign'] == 'UP' and r['person'] == response['person']}
        assert {'sent', 'opened', 'clicked', 'offer_accepted', 'converted'} <= stages


def test_recent_customers_do_not_receive_retention_purchase_attribution():
    _, _, _, data, _ = case(['upgrade', 'attachment'], recent=True)
    assert not any(r['campaign'] == 'UP' for r in data['outreach.contact'])


@pytest.mark.parametrize('problem', ['failed_order', 'failed_item', 'missing_item', 'missing_price', 'wrong_segment', 'ended_campaign'])
def test_retention_does_not_fabricate_positive_outcomes_without_purchase_or_campaign(problem):
    _, _, _, data, funnel = case(['upgrade', 'attachment'])
    event = next(e for e in funnel.events.values() if e['kind'] == 'attachment')
    if problem == 'failed_order':
        next(r for r in data['sales.purchase'] if r['key'] == event['order_id'])['status'] = 'failed'
    elif problem == 'failed_item':
        next(r for r in data['sales.item'] if r['key'] == event['item_id'])['status'] = 'failed'
    elif problem == 'missing_item':
        data['sales.item'] = [r for r in data['sales.item'] if r['key'] != event['item_id']]
    elif problem == 'missing_price':
        data['catalog.rate'] = [r for r in data['catalog.rate'] if r['plan_id'] != 'EXTRA']
    elif problem == 'wrong_segment':
        data['outreach.campaign'][1]['segment'] = 'business'
    elif problem == 'ended_campaign':
        data['outreach.campaign'][1]['ended'] = datetime(2026, 1, 1)
    responses = published(funnel.response_rows(data))
    assert not any(r['purchase'] == event['order_id'] for r in responses)


@pytest.mark.parametrize('value', [None, True, 'upgrade', ['activation'], ['upgrade', 'upgrade'], [None], {'upgrade': 1}])
def test_invalid_retention_scope_is_rejected_before_generation(value):
    spec, world, binding, _ = source_data()
    binding['parameters']['commercial_funnel']['retention_purchase_kinds'] = value
    rng = KeyedRandom(world.seed)
    with pytest.raises(ValueError, match='retention_purchase_kinds'):
        CommercialFunnel(spec, binding, world, rng, CommercialPromotions(spec, binding, world, rng))
