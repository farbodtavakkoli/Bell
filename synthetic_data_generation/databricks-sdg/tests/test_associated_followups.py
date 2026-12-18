from copy import deepcopy
from datetime import date, timedelta

import pytest

from telco_synthetic_data_framework.associated_followups import AssociatedFollowups
from telco_synthetic_data_framework.generate import World, KeyedRandom, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


def fixture():
    spec = spec_from_ddl('''
CREATE TABLE x.person (id TEXT PRIMARY KEY);
CREATE TABLE x.role (id TEXT PRIMARY KEY REFERENCES x.person(id));
CREATE TABLE x.account (id TEXT PRIMARY KEY, role_id TEXT REFERENCES x.role(id));
CREATE TABLE x.account_role (account_id TEXT REFERENCES x.account(id), role_id TEXT REFERENCES x.role(id), PRIMARY KEY(account_id,role_id));
CREATE TABLE x.quote (id TEXT PRIMARY KEY, issued TIMESTAMP);
CREATE TABLE x.quote_role (quote_id TEXT REFERENCES x.quote(id), role_id TEXT REFERENCES x.role(id), PRIMARY KEY(quote_id,role_id));
CREATE TABLE x.orders (id TEXT PRIMARY KEY, created TIMESTAMP, account_id TEXT REFERENCES x.account(id));
CREATE TABLE x.order_quote (order_id TEXT REFERENCES x.orders(id), quote_id TEXT REFERENCES x.quote(id), PRIMARY KEY(order_id,quote_id));
''', name='associated')
    tables = {t['name']: t for t in spec['tables']}
    for name, column in [('x.quote', 'issued'), ('x.orders', 'created')]:
        next(c for c in tables[name]['columns'] if c['name'] == column)['role'] = 'created_at'
    binding = {'concepts': {}, 'behaviors': [
        {'kind': 'records', 'table': 'x.role', 'parent': 'x.person', 'parent_column': 'id',
         'fields': {}, 'needs': ['x.person'], 'lifetime': 'inherit'},
        {'kind': 'records', 'table': 'x.account', 'parent': 'x.role', 'parent_column': 'role_id',
         'fields': {}, 'needs': ['x.role'], 'lifetime': 'inherit'},
        {'kind': 'records', 'table': 'x.account_role', 'parent': 'x.account', 'parent_column': 'account_id',
         'fields': {}, 'needs': ['x.account', 'x.role'], 'lifetime': 'inherit',
         'source_paths': {'role_id': 'role_id'}},
        {'kind': 'records', 'table': 'x.quote_role', 'parent': 'x.quote', 'parent_column': 'quote_id',
         'fields': {}, 'needs': ['x.quote', 'x.role'], 'lifetime': 'inherit',
         'reference_choices': {'role_id': {'table': 'x.role', 'required': True}}},
    ], 'associated_followups': [{
        'source': {'table': 'x.quote', 'time': 'issued', 'association': 'x.quote_role',
                   'event': 'quote_id', 'identity': 'role_id.id'},
        'target': {'table': 'x.orders', 'time': 'created', 'column': 'account_id',
                   'association': 'x.account_role', 'owner': 'account_id', 'identity': 'role_id.id'},
        'bridge': {'table': 'x.order_quote', 'source': 'quote_id', 'target': 'order_id'},
        'share': .65, 'after_hours': [24, 120],
    }]}
    world = World(seed=931, start=date(2026,8,1), end=date(2026,10,31), customers=50,
                  volumes={'x.person': {'rows': 50, 'age_days': [2000,2200], 'churn_share': 0},
                           'x.quote': {'rows': 100, 'in_window': True},
                           'x.orders': {'rows': 3, 'in_window': True}, 'x.order_quote': {'rows': 0}})
    return spec, binding, world


def test_events_keep_the_same_public_owner_and_original_source():
    spec, binding, world = fixture()
    data = generate(spec, world, binding)
    assert data == generate(spec, world, binding)
    quotes = {r['id']: r for r in data['x.quote']}
    orders = {r['id']: r for r in data['x.orders']}
    quote_role = {r['quote_id']: r['role_id'] for r in data['x.quote_role']}
    account_role = {r['account_id']: r['role_id'] for r in data['x.account_role']}
    links = data['x.order_quote']
    assert 45 < len(links) < 80
    assert len(orders) == len(links) + 3
    assert len({r['quote_id'] for r in links}) == len(links)
    for link in links:
        quote, order = quotes[link['quote_id']], orders[link['order_id']]
        assert quote_role[quote['id']] == account_role[order['account_id']]
        assert 24 <= (order['created']-quote['issued']).total_seconds()/3600 <= 120
        assert order['created'] <= world.end_ts
    plain = deepcopy(binding)
    plain.pop('associated_followups')
    baseline = generate(spec, world, plain)
    assert data['x.quote'] == baseline['x.quote']
    assert all(row in data['x.orders'] for row in baseline['x.orders'])


def test_unavailable_future_orders_are_omitted():
    spec, binding, world = fixture()
    binding['associated_followups'][0]['after_hours'] = [10000,10000]
    data = generate(spec, world, binding)
    assert len(data['x.orders']) == 3 and not data['x.order_quote']


@pytest.mark.parametrize('share', [float('nan'), float('inf'), -.1, 2, True])
def test_invalid_share_fails_before_generation(share):
    spec, binding, world = fixture()
    binding['associated_followups'][0]['share'] = share
    with pytest.raises(ValueError, match='associated_followups'):
        generate(spec, world, binding)


def test_independent_bridge_rows_are_rejected():
    spec, binding, world = fixture()
    world.volumes['x.order_quote'] = {'rows': 1}
    with pytest.raises(ValueError, match='bridge volume'):
        generate(spec, world, binding)


def test_wrong_account_identity_is_rejected():
    spec, binding, world = fixture()
    binding['associated_followups'][0]['target']['identity'] = 'account_id'
    with pytest.raises(ValueError, match='same identity'):
        generate(spec, world, binding)


def test_explicit_primary_key_alias_preserves_public_identity():
    spec, binding, world = fixture()
    binding['associated_followups'][0]['identity_aliases'] = {'x.person': 'x.role'}
    data = generate(spec, world, binding)
    assert 45 < len(data['x.order_quote']) < 80


def test_unrelated_alias_is_rejected():
    spec, binding, world = fixture()
    binding['associated_followups'][0]['identity_aliases'] = {'x.person': 'x.account'}
    with pytest.raises(ValueError, match='associated_followups'):
        generate(spec, world, binding)


@pytest.mark.parametrize('mutation', ['time', 'owner', 'bridge', 'source_time', 'source_context', 'target_context'])
def test_final_public_changes_are_rejected(mutation):
    spec, binding, world = fixture()
    data = generate(spec, world, binding)
    feature = AssociatedFollowups(spec, binding, world, KeyedRandom(world.seed))
    feature.plans = {(r['__meta']['associated_followup']['config'],r['__meta']['associated_followup']['source']):
                     deepcopy(r['__meta']['associated_followup']) for r in data['x.orders']
                     if 'associated_followup' in r.get('__meta', {})}
    feature.capture('x.orders', data)
    link = data['x.order_quote'][0]
    order = next(r for r in data['x.orders'] if r['id'] == link['order_id'])
    if mutation == 'time':
        order['created'] += timedelta(microseconds=1)
    elif mutation == 'owner':
        order['account_id'] = next(r['id'] for r in data['x.account'] if r['id'] != order['account_id'])
    elif mutation == 'source_time':
        next(r for r in data['x.quote'] if r['id'] == link['quote_id'])['issued'] += timedelta(microseconds=1)
    elif mutation == 'source_context':
        next(r for r in data['x.quote_role'] if r['quote_id'] == link['quote_id'])['__start'] = world.end_ts+timedelta(days=1)
    elif mutation == 'target_context':
        next(r for r in data['x.account_role'] if r['account_id'] == order['account_id'])['__start'] = world.end_ts+timedelta(days=1)
    else:
        link['quote_id'] = next(r['id'] for r in data['x.quote'] if r['id'] != link['quote_id'])
    with pytest.raises(ValueError, match='associated_followups'):
        feature.validate(data)


def test_future_target_ownership_does_not_supply_an_account():
    spec, binding, world = fixture()
    plain = deepcopy(binding)
    plain.pop('associated_followups')
    data = generate(spec, world, plain)
    for row in data['x.account_role']:
        row['__start'] = world.end_ts+timedelta(days=1)
    feature = AssociatedFollowups(spec, binding, world, KeyedRandom(world.seed))
    with pytest.raises(ValueError, match='no effective target account'):
        feature.extend('x.orders', [], data)


def test_ambiguous_source_identity_is_rejected():
    spec, binding, world = fixture()
    plain = deepcopy(binding)
    plain.pop('associated_followups')
    data = generate(spec, world, plain)
    extra = deepcopy(data['x.quote_role'][0])
    extra['role_id'] = next(r['id'] for r in data['x.role'] if r['id'] != extra['role_id'])
    data['x.quote_role'].append(extra)
    feature = AssociatedFollowups(spec, binding, world, KeyedRandom(world.seed))
    with pytest.raises(ValueError, match='exactly one party'):
        feature.extend('x.orders', [], data)


def test_optional_source_outcome_is_the_actual_conversion_clock():
    spec, binding, world = fixture()
    quote = next(t for t in spec['tables'] if t['name'] == 'x.quote')
    quote['columns'] += [
        {'name': 'state', 'type': 'string', 'nullable': True, 'role': 'status',
         'allowed_values': ['completed', 'inProgress', 'cancelled']},
        {'name': 'finished', 'type': 'timestamp', 'nullable': True, 'role': 'end_time'},
    ]
    binding['associated_followups'][0]['source_outcome'] = {
        'status': 'state', 'converted': 'completed', 'time': 'finished'}
    data = generate(spec, world, binding)
    quotes = {r['id']: r for r in data['x.quote']}
    orders = {r['id']: r for r in data['x.orders']}
    assert data['x.order_quote']
    for link in data['x.order_quote']:
        quote, order = quotes[link['quote_id']], orders[link['order_id']]
        assert quote['state'] == 'completed'
        assert quote['finished'] == quote['__end'] == order['created'] <= world.end_ts


def test_unmapped_source_outcome_status_is_rejected():
    spec, binding, world = fixture()
    binding['associated_followups'][0]['source_outcome'] = {
        'status': 'missing', 'converted': 'completed', 'time': 'issued'}
    with pytest.raises(ValueError, match='declared status'):
        generate(spec, world, binding)



def test_two_source_streams_share_a_target_without_mixing_original_causes():
    spec,binding,world=fixture()
    extra=spec_from_ddl("""
CREATE TABLE x.checks(id TEXT PRIMARY KEY, issued TIMESTAMP);
CREATE TABLE x.check_role(check_id TEXT REFERENCES x.checks(id), role_id TEXT REFERENCES x.role(id), PRIMARY KEY(check_id,role_id));
CREATE TABLE x.order_check(order_id TEXT REFERENCES x.orders(id), check_id TEXT REFERENCES x.checks(id), PRIMARY KEY(order_id,check_id));
""",name='checks')
    spec['tables'].extend(extra['tables'])
    next(c for t in spec['tables'] if t['name']=='x.checks' for c in t['columns'] if c['name']=='issued')['role']='created_at'
    binding['behaviors'].append({'kind':'records','table':'x.check_role','parent':'x.checks','parent_column':'check_id',
        'fields':{},'needs':['x.checks','x.role'],'lifetime':'inherit','reference_choices':{'role_id':{'table':'x.role','required':True}}})
    cfg=deepcopy(binding['associated_followups'][0])
    cfg['source'].update(table='x.checks',association='x.check_role',event='check_id')
    cfg['bridge'].update(table='x.order_check',source='check_id')
    binding['associated_followups'].append(cfg)
    world.volumes.update({'x.checks':{'rows':100,'in_window':True},'x.order_check':{'rows':0}})
    data=generate(spec,world,binding)
    assert data==generate(spec,world,binding)
    first={r['order_id'] for r in data['x.order_quote']};second={r['order_id'] for r in data['x.order_check']}
    assert len(first)>40 and len(second)>40 and not first&second
    assert len(data['x.orders'])==3+len(first)+len(second)
    account={r['account_id']:r['role_id'] for r in data['x.account_role']}
    orders={r['id']:r for r in data['x.orders']}
    checks={r['id']:r for r in data['x.checks']}
    owner={r['check_id']:r['role_id'] for r in data['x.check_role']}
    for link in data['x.order_check']:
        order,source=orders[link['order_id']],checks[link['check_id']]
        assert account[order['account_id']]==owner[source['id']]
        assert 24<=(order['created']-source['issued']).total_seconds()/3600<=120


def test_duplicate_source_bridge_remains_invalid():
    spec,binding,world=fixture();binding['associated_followups'].append(deepcopy(binding['associated_followups'][0]))
    with pytest.raises(ValueError,match='one causal producer per bridge'):generate(spec,world,binding)



def test_explicit_ineligible_source_filter_generates_no_causal_orders():
    spec,binding,world=fixture();binding['associated_followups'][0]['where']={'id':['absent']}
    data=generate(spec,world,binding)
    assert len(data['x.orders'])==3 and not data['x.order_quote']


def test_missing_account_skip_preserves_unconverted_sources_and_reports_diagnostics():
    spec,binding,world=fixture();binding['associated_followups'][0]['on_missing_account']='skip'
    binding['behaviors']=[b for b in binding['behaviors'] if b['table'] not in {'x.account','x.account_role'}]
    world.volumes.update({'x.account':{'rows':0},'x.account_role':{'rows':0},'x.orders':{'rows':0}})
    diagnostics={};data=generate(spec,world,binding,diagnostics=diagnostics)
    assert not data['x.orders'] and not data['x.order_quote']
    assert len(data['x.quote'])==100
    assert diagnostics['associated_followups']['skipped_missing_accounts'][0]>40


@pytest.mark.parametrize('option,value',[('where',{'missing':['active']}),('where',{'id':[]}),('on_missing_account','borrow')])
def test_invalid_source_filters_and_missing_account_policy_are_rejected(option,value):
    spec,binding,world=fixture();binding['associated_followups'][0][option]=value
    with pytest.raises(ValueError,match='associated_followups'):generate(spec,world,binding)
