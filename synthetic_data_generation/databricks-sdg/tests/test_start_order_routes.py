"""Acquisition evidence follows inventory ownership and actual activation dates."""
from copy import deepcopy

import pytest

from promotion_fixture import fixture, source_data, row
from telco_synthetic_data_framework.effects import effect_edges, start_order_skeletons, validate_effects
from telco_synthetic_data_framework.generate import generate, KeyedRandom
from telco_synthetic_data_framework.packs import Packs


def setup_route():
    spec, world, binding = fixture()
    binding['parameters'].pop('commercial_promotions')
    effect = binding['effects'][0]
    effect.update(via=['holdings.product.owner'], before_hours=[1, 24],
                  source_paths={'completed': 'began'})
    return spec, world, binding


def test_generated_acquisitions_complete_at_the_actual_product_activation():
    spec, world, binding = setup_route()
    assert not validate_effects(spec, binding)
    data = generate(spec, world, binding)
    assert data == generate(spec, world, binding)
    products = {r['key']: r for r in data['holdings.product']}
    purchases = {r['key']: r for r in data['sales.purchase']}
    assert purchases
    for item in data['sales.item']:
        source, order = products[item['product_id']], purchases[item['purchase_id']]
        assert order['owner'] == source['owner']
        assert order['completed'] == source['began']
        assert order['created'] < order['completed']
        assert item['action'] == 'add'
        assert item['plan_id'] == source['plan_id']


@pytest.mark.parametrize('option,value,message', [
    ('via', ['holdings.product.missing'], 'single-column foreign key'),
    ('via', [], 'non-empty'),
    ('source_paths', {'completed': 'owner'}, 'incompatible'),
    ('source_paths', {'key': 'key'}, 'non-primary-key'),
    ('source_paths', {'created': 'began'}, 'creation clock'),
])
def test_invalid_acquisition_routes_fail_before_generation(option, value, message):
    spec, _, binding = setup_route()
    binding['effects'][0][option] = value
    assert any(message in problem for problem in validate_effects(spec, binding))


def normalized_route():
    spec, world, binding, data = source_data()
    binding['parameters'].pop('commercial_promotions')
    early, activation = data['people.person'][0]['__start'], data['holdings.product'][0]['began']
    for name in ['holdings.account', 'sales.account']:
        spec['tables'].append({'name': name, 'primary_key': ['key'], 'columns': [
            {'name': 'key', 'type': 'string', 'role': 'identifier', 'nullable': False}]})
        data[name] = [row('A' if name.startswith('holdings') else 'B', early)]
    for name, account in [('holdings.owner_link', 'holdings.account'), ('sales.owner_link', 'sales.account')]:
        spec['tables'].append({'name': name, 'primary_key': ['key'], 'columns': [
            {'name': 'key', 'type': 'string', 'role': 'identifier', 'nullable': False},
            {'name': 'account', 'type': 'string', 'role': 'foreign_key'},
            {'name': 'person', 'type': 'string', 'role': 'foreign_key'}], 'foreign_keys': [
                {'columns': ['account'], 'references_table': account, 'references_columns': ['key']},
                {'columns': ['person'], 'references_table': 'people.person', 'references_columns': ['key']}]})
        data[name] = [row(name, early, account='A' if account.startswith('holdings') else 'B', person='C')]
    for name, account in [('holdings.product', 'holdings.account'), ('sales.purchase', 'sales.account')]:
        table = next(t for t in spec['tables'] if t['name'] == name)
        next(f for f in table['foreign_keys'] if f['columns'] == ['owner'])['references_table'] = account
    data['holdings.product'][0]['owner'] = 'A'
    effect = binding['effects'][0]
    effect.update(via=['holdings.product.owner', 'holdings.owner_link.account',
                       'holdings.owner_link.person', 'sales.owner_link.person', 'sales.owner_link.account'],
                  before_hours=[1, 24], source_paths={'completed': 'began'})
    world.volumes['sales.purchase'] = {'per': 'sales.account', 'via': ['owner'], 'mean': 0}
    return spec, world, binding, data, activation


def test_normalized_route_selects_the_matching_billing_account():
    spec, world, binding, data, activation = normalized_route()
    assert not validate_effects(spec, binding)
    packs = Packs(binding, spec)
    orders = start_order_skeletons(packs, 'sales.purchase', data, world, KeyedRandom(world.seed))
    assert len(orders) == 1
    assert orders[0]['__parent']['key'] == 'B'
    assert orders[0]['__preset']['completed'] == orders[0]['__end'] == activation
    edges = effect_edges(binding)
    assert ('sales.purchase', 'holdings.owner_link') in edges
    assert ('sales.purchase', 'sales.owner_link') in edges


@pytest.mark.parametrize('failure', ['expired', 'ambiguous', 'missing'])
def test_routing_never_substitutes_an_unrelated_or_ambiguous_account(failure):
    spec, world, binding, data, activation = normalized_route()
    if failure == 'expired':
        data['sales.owner_link'][0]['__end'] = activation.replace(day=1)
    elif failure == 'missing':
        data['sales.owner_link'][0]['person'] = 'OTHER'
    else:
        second = deepcopy(data['sales.account'][0]);second['key'] = 'B2'
        data['sales.account'].append(second)
        second = deepcopy(data['sales.owner_link'][0]);second.update(key='L2', account='B2')
        data['sales.owner_link'].append(second)
    assert not start_order_skeletons(Packs(binding, spec), 'sales.purchase', data, world, KeyedRandom(world.seed))


def root_order():
    spec, world, binding = setup_route()
    effect = binding['effects'][0]
    effect.pop('via')
    order = next(t for t in spec['tables'] if t['name'] == 'sales.purchase')
    order['columns'] = [c for c in order['columns'] if c['name'] != 'owner']
    order.pop('foreign_keys')
    world.volumes['sales.purchase'] = {'rows': 3}
    return spec, world, binding


def test_root_acquisitions_keep_activation_and_do_not_duplicate_items_between_effects():
    spec, world, binding = root_order()
    next(c for t in spec['tables'] if t['name'] == 'catalog.plan' for c in t['columns'] if c['name'] == 'family')['allowed_values'] = ['mobile','fixed']
    second = deepcopy(binding['effects'][0])
    binding['effects'][0]['where'] = {'plan_id.family': ['mobile']}
    second['where'] = {'plan_id.family': ['fixed']}
    binding['effects'].append(second)
    assert not validate_effects(spec, binding)
    data = generate(spec, world, binding)
    assert data == generate(spec, world, binding)
    products = {r['key']: r for r in data['holdings.product']}
    orders = {r['key']: r for r in data['sales.purchase']}
    items = data['sales.item']
    assert len(items) == len(products)
    assert len({r['product_id'] for r in items}) == len(products)
    for item in items:
        assert orders[item['purchase_id']]['completed'] == products[item['product_id']]['began']
        assert orders[item['purchase_id']]['created'] < orders[item['purchase_id']]['completed']


@pytest.mark.parametrize('option,value,message', [
    ('where', [], 'where must be an object'),
    ('where', {'missing': ['mobile']}, 'source filter path'),
    ('where', {'plan_id.family': []}, 'nonempty lists'),
    ('parent_paths', {'completed': 'completed'}, 'cannot copy parent_paths'),
    ('source_paths', {'created': 'began'}, 'creation clock'),
    ('source_paths', {'completed': 'owner'}, 'incompatible'),
])
def test_invalid_root_acquisition_settings_are_rejected(option, value, message):
    spec, _, binding = root_order()
    binding['effects'][0][option] = value
    assert any(message in error for error in validate_effects(spec, binding))


def test_parented_copies_still_require_explicit_route():
    spec, _, binding = setup_route()
    binding['effects'][0].pop('via')
    assert any('explicit via path' in error for error in validate_effects(spec, binding))


def test_record_modifications_can_exclude_causal_acquisition_orders():
    spec, world, binding = root_order()
    binding['behaviors'].append({'kind':'records', 'table':'sales.item', 'parent':'sales.purchase',
        'parent_column':'purchase_id', 'fields':{}, 'needs':['sales.purchase','holdings.product'],
        'exclude_start_orders':True, 'preset':{'action':'modify','quantity':1},
        'source_paths':{'status':'status'},
        'reference_choices':{'product_id':{'table':'holdings.product','required':True}}})
    data = generate(spec, world, binding)
    orders = {r['key']:r for r in data['sales.purchase']}
    items = data['sales.item']
    assert any(r['action']=='modify' for r in items)
    assert any(r['action']=='add' for r in items)
    for order in orders.values():
        selected = [r for r in items if r['purchase_id']==order['key']]
        if 'start_order_of' in order.get('__meta',{}):
            assert len(selected)==1 and selected[0]['action']=='add'
        else:
            assert all(r['action']=='modify' for r in selected)
    binding['behaviors'][-1]['exclude_start_orders'] = 'yes'
    from telco_synthetic_data_framework.behaviors import validate as validate_behaviors
    assert any('exclude_start_orders must be boolean' in e for e in validate_behaviors(spec,binding))


def test_copied_activation_survives_duration_and_offset_defaults():
    spec, world, binding = root_order()
    order = next(t for t in spec['tables'] if t['name'] == 'sales.purchase')
    order['durations'] = {'by':'status','hours':{'completed':[240,480]}}
    next(c for c in order['columns'] if c['name']=='completed')['offset'] = {'from':'created','hours':[120,240]}
    data = generate(spec, world, binding)
    products = {r['key']:r for r in data['holdings.product']}
    orders = {r['key']:r for r in data['sales.purchase']}
    assert data['sales.item']
    for item in data['sales.item']:
        assert orders[item['purchase_id']]['completed'] == products[item['product_id']]['began']
    from telco_synthetic_data_framework.start_order_routes import validate_readback
    acquisition = next(r for r in orders.values() if r.get('__meta',{}).get('start_order_copies'))
    acquisition['completed'] = acquisition['created']
    with pytest.raises(ValueError, match='source copy changed'):
        validate_readback(data)
