"""Outstanding requests retain ownership without inventing activated inventory."""
from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path

import pytest

from test_commercial_funnel import fixture as funnel_fixture
from telco_synthetic_data_framework.commercial_funnel import CommercialFunnel
from telco_synthetic_data_framework.commercial_promotions import CommercialPromotions
from telco_synthetic_data_framework.controls import compile_checks
from telco_synthetic_data_framework.generate import KeyedRandom, generate, public_rows
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec


def fixture(enabled=True):
    spec, world, binding = funnel_fixture()
    added = complete_spec(spec_from_ddl('''
      CREATE TABLE sales.purchase (key STRING PRIMARY KEY);
      CREATE TABLE sales.item (key STRING PRIMARY KEY);
      CREATE TABLE holdings.product (key STRING PRIMARY KEY);
      CREATE TABLE delivery.job (key STRING PRIMARY KEY,
        purchase STRING NOT NULL REFERENCES sales.purchase(key),
        submitted TIMESTAMP NOT NULL, finished TIMESTAMP, state STRING NOT NULL);
      CREATE TABLE delivery.line (key STRING PRIMARY KEY,
        job STRING NOT NULL REFERENCES delivery.job(key),
        item STRING NOT NULL REFERENCES sales.item(key),
        inventory STRING REFERENCES holdings.product(key),
        action STRING NOT NULL, state STRING NOT NULL, finished TIMESTAMP);
    ''', name='request-fulfillment'))
    spec['tables'] += [t for t in added['tables'] if t['name'].startswith('delivery.')]
    tables = {t['name']: t for t in spec['tables']}
    tables['sales.purchase']['columns'].append({'name':'requested','type':'timestamp','nullable':True,'role':'planned_end'})
    next(c for c in tables['sales.item']['columns'] if c['name']=='product_id')['nullable'] = True
    for name in ['sales.purchase','sales.item','delivery.job','delivery.line']:
        for c in tables[name]['columns']:
            if c['name'] in {'status','state'}:c.update(role='status',allowed_values=['completed','failed','pending','in_progress'])
            if c['name']=='finished':c['role']='end_time'
            if c['name']=='submitted':c['role']='created_at'
            if name=='delivery.line' and c['name']=='action':c['allowed_values']=['add']
    cfg = {'annual_rate':80,'lead_hours':[24,480],'in_progress_after_hours':24,
           'families':['mobile'],'states':{'pending':'pending','in_progress':'in_progress'},
           'offering_eligibility':{'start':'available','end':'withdrawn','where':{},'customer_match':{}},
           'order_requested':'requested',
           'service_order':{'table':'delivery.job','order':'purchase','start':'submitted','end':'finished','status':'state'},
           'service_item':{'table':'delivery.line','order':'job','product_item':'item','service':'inventory',
                           'action':'action','status':'state','end':'finished','add_value':'add'}}
    if enabled:binding['parameters']['commercial_funnel']['pending_requests']=cfg
    world.volumes.update({'delivery.job':{'per':'sales.purchase','via':['purchase'],'mean':1},
                          'delivery.line':{'per':'delivery.job','via':['job'],'mean':1}})
    return spec, world, binding


def rows(data, name):
    return {row['key']:row for row in data[name]}


def configured_funnel(spec, world, binding):
    rng=KeyedRandom(world.seed)
    return CommercialFunnel(spec,binding,world,rng,CommercialPromotions(spec,binding,world,rng))


@pytest.fixture(scope='module')
def generated():
    spec,world,binding=fixture()
    return spec,world,binding,generate(spec,world,binding)


def test_native_generation_emits_matched_open_add_request_chains(generated):
    spec,world,binding,data=generated
    orders,items,jobs,lines=[rows(data,n) for n in ['sales.purchase','sales.item','delivery.job','delivery.line']]
    pending=[r for r in orders.values() if r['key'].startswith('PR-O-')]
    assert len(pending)>3
    assert {r['status'] for r in pending}=={'pending','in_progress'}
    for order in pending:
        assert order['completed'] is None and order['__end'] is None
        assert world.start_ts <= order['created'] <= world.end_ts < order['requested']
        item=[r for r in items.values() if r['purchase_id']==order['key']]
        job=[r for r in jobs.values() if r['purchase']==order['key']]
        assert len(item)==len(job)==1
        assert item[0]['product_id'] is None and item[0]['action']=='add'
        assert item[0]['status']==job[0]['state']==order['status']
        assert job[0]['finished'] is None and job[0]['submitted']==order['created']
        line=[r for r in lines.values() if r['job']==job[0]['key']]
        assert len(line)==1 and line[0]['item']==item[0]['key']
        assert line[0]['inventory'] is None and line[0]['finished'] is None
        assert line[0]['action']=='add' and line[0]['state']==order['status']


def test_requests_do_not_create_inventory_conversions_promotions_or_billing(generated):
    spec,world,binding,data=generated
    baseline=deepcopy(binding);baseline['parameters']['commercial_funnel'].pop('pending_requests')
    original=generate(spec,world,baseline)
    for name in ['holdings.product','holdings.version','sales.alteration','finance.invoice','finance.line','outreach.contact','outreach.quote']:
        assert public_rows(data[name])==public_rows(original[name]), name
    for name in ['sales.purchase','sales.item','delivery.job','delivery.line']:
        assert [r for r in data[name] if not r['key'].startswith('PR-')] == original[name], name
    request_ids={r['key'] for r in data['sales.purchase'] if r['key'].startswith('PR-O-')}
    assert not any(r.get('purchase') in request_ids for r in data['outreach.contact'])
    assert compile_checks(spec,lambda n:f'`{n}`',binding=binding)==compile_checks(spec,lambda n:f'`{n}`',binding=baseline)


def test_default_disabled_option_and_keyed_request_generation_are_deterministic(generated):
    spec,world,binding,data=generated
    assert data==generate(spec,world,binding)
    no_option=deepcopy(binding);no_option['parameters']['commercial_funnel'].pop('pending_requests')
    zero=deepcopy(binding);zero['parameters']['commercial_funnel']['pending_requests']['annual_rate']=0
    assert generate(spec,world,no_option)==generate(spec,world,zero)


@pytest.mark.parametrize('change', ['negative_rate','nan_rate','bad_lead','bad_phase','terminal_state','required_inventory',
                                   'wrong_order_fk','duplicate_fields','wrong_timestamp','unknown_option','bad_table_type'])
def test_invalid_mappings_or_semantics_fail_before_generation(change):
    spec,world,binding=fixture();c=binding['parameters']['commercial_funnel']['pending_requests']
    if change=='negative_rate':c['annual_rate']=-1
    elif change=='nan_rate':c['annual_rate']=float('nan')
    elif change=='bad_lead':c['lead_hours']=[0,24]
    elif change=='bad_phase':c['in_progress_after_hours']=True
    elif change=='terminal_state':c['states']['pending']='failed'
    elif change=='required_inventory':
        t=next(t for t in spec['tables'] if t['name']=='sales.item');next(v for v in t['columns'] if v['name']=='product_id')['nullable']=False
    elif change=='wrong_order_fk':c['service_order']['order']='state'
    elif change=='duplicate_fields':c['service_item']['end']='state'
    elif change=='wrong_timestamp':c['order_requested']='created'
    elif change=='unknown_option':c['failed_share']=.2
    elif change=='bad_table_type':c['service_order']['table']=[]
    with pytest.raises(ValueError,match='pending_requests'):
        configured_funnel(spec,world,binding)


@pytest.mark.parametrize('change', ['inventory','completion','wrong_item','conversion'])
def test_readback_rejects_request_mutation_without_repair(generated, change):
    spec,world,binding,original=generated;data=deepcopy(original)
    f=configured_funnel(spec,world,binding)
    # Rebuild only planner expectations against the same immutable public sources.
    f.plan(data)
    for name in ['sales.purchase','sales.item','delivery.job','delivery.line']:
        f.requests.prepare(name,[],data)
    if change=='inventory':next(r for r in data['sales.item'] if r['key'].startswith('PR-I-'))['product_id']=data['holdings.product'][0]['key']
    elif change=='completion':next(r for r in data['delivery.job'] if r['key'].startswith('PR-S-'))['finished']=world.end_ts
    elif change=='wrong_item':next(r for r in data['delivery.line'] if r['key'].startswith('PR-SI-'))['item']='wrong'
    else:
        order=next(r for r in data['sales.purchase'] if r['key'].startswith('PR-O-'))
        contact={'key':'bad-conversion','purchase':order['key'],'customer':order['owner'],'state':'converted'}
        data['outreach.contact'].append(contact)
    before=deepcopy(data)
    with pytest.raises(ValueError,match='commercial_funnel'):
        f.validate_readback(data)
    assert data==before


@pytest.mark.parametrize('unavailable', ['closed_customer','withdrawn_price','wrong_family'])
def test_unavailable_request_ownership_or_offering_does_not_borrow_inventory(unavailable):
    from test_commercial_funnel import source_data
    spec,world,binding=fixture()
    _,_,_,data=source_data()
    c=binding['parameters']['commercial_funnel']['pending_requests']
    c.update(annual_rate=365,lead_hours=[8760,8760])
    normal=configured_funnel(spec,world,deepcopy(binding))
    normal.requests.plan(deepcopy(data))
    assert normal.requests.events
    if unavailable=='closed_customer':data['people.person'][0]['closed']=world.start_ts
    elif unavailable=='withdrawn_price':
        for price in data['catalog.rate']:price['withdrawn']=world.start_ts
    else:c['families']=['unoffered-family']
    blocked=configured_funnel(spec,world,binding)
    blocked.requests.plan(data)
    assert not blocked.requests.events


def test_readback_rejects_an_unplanned_descendant_borrowing_a_request(generated):
    spec,world,binding,original=generated;data=deepcopy(original)
    f=configured_funnel(spec,world,binding);f.plan(data)
    for name in ['sales.purchase','sales.item','delivery.job','delivery.line']:
        f.requests.prepare(name,[],data)
    rogue=deepcopy(next(r for r in data['delivery.line'] if r['key'].startswith('PR-SI-')))
    rogue['key']='unexpected-line';data['delivery.line'].append(rogue)
    with pytest.raises(ValueError,match='unexpected descendant.*delivery.line key=unexpected-line column=job parent=PR-S-'):
        f.validate_readback(data)


def test_unanchored_generic_fulfillment_cannot_borrow_an_outstanding_request():
    spec,world,binding=fixture()
    binding['parameters']['commercial_funnel']['pending_requests'].update(annual_rate=365,lead_hours=[8760,8760])
    # Fixed rows have no __parent when request skeletons are prepared. Reference
    # selection, rather than the anchor-parent guard, must isolate these rows.
    world.volumes['delivery.line']={'rows':20}
    data=generate(spec,world,binding)
    request_orders={r['key'] for r in data['delivery.job'] if r['key'].startswith('PR-S-')}
    request_items={r['key'] for r in data['sales.item'] if r['key'].startswith('PR-I-')}
    lines=[r for r in data['delivery.line'] if not r['key'].startswith('PR-SI-')]
    assert request_orders and request_items and lines
    assert all(r['job'] not in request_orders and r['item'] not in request_items for r in lines)
    own=[r for r in data['delivery.line'] if r['key'].startswith('PR-SI-')]
    assert len(own)==len(request_orders)==len(request_items)
    assert all(r['job'] in request_orders and r['item'] in request_items and r['inventory'] is None for r in own)


@pytest.mark.parametrize('table', ['sales.purchase','sales.item','delivery.job','delivery.line'])
def test_required_actual_lifecycle_ends_fail_before_generation(table):
    spec,world,binding=fixture()
    target=next(t for t in spec['tables'] if t['name']==table)
    target['columns'].append({'name':'actual_end','type':'timestamp','nullable':False,'role':'end_time'})
    with pytest.raises(ValueError,match='nullable actual lifecycle ends'):
        configured_funnel(spec,world,binding)


def test_required_quote_link_fails_before_generation():
    spec,world,binding=fixture()
    target=next(t for t in spec['tables'] if t['name']=='sales.purchase')
    next(c for c in target['columns'] if c['name']=='proposal')['nullable']=False
    with pytest.raises(ValueError,match='order_quote requires a nullable'):
        configured_funnel(spec,world,binding)


def test_all_optional_actual_lifecycle_ends_remain_null_even_with_completed_presets():
    spec,world,binding=fixture()
    for table in ['sales.purchase','sales.item','delivery.job','delivery.line']:
        target=next(t for t in spec['tables'] if t['name']==table)
        target['columns'].append({'name':'actual_end','type':'timestamp','nullable':True,'role':'end_time'})
    for mapping in ['order','item']:
        binding['parameters']['commercial_promotions'][mapping].setdefault('preset',{})['actual_end']=world.end_ts
    data=generate(spec,world,binding)
    for table in ['sales.purchase','sales.item','delivery.job','delivery.line']:
        requests=[r for r in data[table] if r['key'].startswith('PR-')]
        assert requests and all(r['actual_end'] is None for r in requests)


@pytest.mark.parametrize('unavailable', ['unsold','withdrawn_offer','bundle','add_on','unlaunched','wrong_customer_segment'])
def test_explicit_catalog_eligibility_excludes_unavailable_or_incompatible_offers(unavailable):
    from test_commercial_funnel import source_data
    spec,world,binding=fixture();_,_,_,data=source_data()
    offering=next(t for t in spec['tables'] if t['name']=='catalog.plan')
    offering['columns'] += [
        {'name':'kind','type':'string','nullable':False,'role':'category'},
        {'name':'bundle','type':'boolean','nullable':False,'role':'category'},
        {'name':'sale_state','type':'string','nullable':False,'role':'category'},
        {'name':'audience','type':'string','nullable':True,'role':'category'}]
    for offer in data['catalog.plan']:
        offer.update(kind='plan',bundle=False,sale_state='launched',audience='consumer')
    c=binding['parameters']['commercial_funnel']['pending_requests']
    c.update(annual_rate=365,lead_hours=[8760,8760])
    c['offering_eligibility'].update(where={'kind':['plan'],'bundle':[False],'sale_state':['active','launched']},
                                     customer_match={'segment':'audience'})
    normal=configured_funnel(spec,world,deepcopy(binding));normal.requests.plan(deepcopy(data))
    assert normal.requests.events
    for offer in data['catalog.plan']:
        if unavailable=='unsold':offer['available']=world.end_ts+timedelta(days=1)
        elif unavailable=='withdrawn_offer':offer['withdrawn']=world.start_ts
        elif unavailable=='bundle':offer['bundle']=True
        elif unavailable=='add_on':offer['kind']='add_on'
        elif unavailable=='unlaunched':offer['sale_state']='in_test'
        else:offer['audience']='business'
    blocked=configured_funnel(spec,world,binding);blocked.requests.plan(data)
    assert not blocked.requests.events


def test_nullable_catalog_audience_means_unrestricted_explicitly_mapped_scope():
    from test_commercial_funnel import source_data
    spec,world,binding=fixture();_,_,_,data=source_data()
    offering=next(t for t in spec['tables'] if t['name']=='catalog.plan')
    offering['columns'].append({'name':'audience','type':'string','nullable':True,'role':'category'})
    for offer in data['catalog.plan']:offer['audience']=None
    c=binding['parameters']['commercial_funnel']['pending_requests']
    c.update(annual_rate=365,lead_hours=[8760,8760])
    c['offering_eligibility']['customer_match']={'segment':'audience'}
    f=configured_funnel(spec,world,binding);f.requests.plan(data)
    assert f.requests.events


@pytest.mark.parametrize('change', ['missing_start','unknown_filter','invalid_values','invalid_match','wrong_match_type'])
def test_invalid_catalog_scope_fails_before_generation(change):
    spec,world,binding=fixture();c=binding['parameters']['commercial_funnel']['pending_requests']['offering_eligibility']
    if change=='missing_start':c['start']='unknown'
    elif change=='unknown_filter':c['where']={'unknown':['plan']}
    elif change=='invalid_values':c['where']={'family':[]}
    elif change=='invalid_match':c['customer_match']={'segment':'unknown'}
    else:c['customer_match']={'joined':'family'}
    with pytest.raises(ValueError,match='commercial_funnel'):
        configured_funnel(spec,world,binding)


def test_catalog_customer_matching_walks_explicit_foreign_keys():
    from test_commercial_funnel import source_data
    spec,world,binding=fixture();_,_,_,data=source_data()
    offering=next(t for t in spec['tables'] if t['name']=='catalog.plan')
    offering['columns'].append({'name':'market','type':'string','nullable':True,'role':'foreign_key'})
    offering['foreign_keys']=[{'columns':['market'],'references_table':'catalog.market','references_columns':['key']}]
    spec['tables'].append({'name':'catalog.market','primary_key':['key'],'columns':[
        {'name':'key','type':'string','nullable':False,'role':'primary_key'},
        {'name':'audience','type':'string','nullable':False,'role':'category'}]})
    data['catalog.market']=[{'key':'M','audience':'consumer'}]
    for offer in data['catalog.plan']:offer['market']='M'
    c=binding['parameters']['commercial_funnel']['pending_requests']
    c.update(annual_rate=365,lead_hours=[8760,8760])
    c['offering_eligibility']['customer_match']={'segment':'market.audience'}
    normal=configured_funnel(spec,world,deepcopy(binding));normal.requests.plan(deepcopy(data))
    assert normal.requests.events
    data['catalog.market'][0]['audience']='business'
    blocked=configured_funnel(spec,world,binding);blocked.requests.plan(data)
    assert not blocked.requests.events


@pytest.mark.parametrize('changed', ['customer','catalogue'])
def test_readback_rejects_lost_request_admission_evidence(generated, changed):
    spec,world,binding,original=generated;data=deepcopy(original)
    f=configured_funnel(spec,world,binding);f.plan(data)
    for name in ['sales.purchase','sales.item','delivery.job','delivery.line']:
        f.requests.prepare(name,[],data)
    event=next(iter(f.requests.events.values()))
    if changed=='customer':
        person=next(r for r in data['people.person'] if r['key']==event['owner']['key'])
        person['closed']=world.start_ts
    else:
        offer=next(r for r in data['catalog.plan'] if r['key']==event['offering'])
        offer['available']=world.end_ts+timedelta(days=1)
    with pytest.raises(ValueError,match='commercial_funnel'):
        f.requests.validate_readback(data)
