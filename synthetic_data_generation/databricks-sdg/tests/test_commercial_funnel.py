"""Alternate-schema public causality and opt-in commercial funnel tests."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import pytest
from promotion_fixture import fixture as benefits_fixture, source_data as benefit_data, row
from telco_synthetic_data_framework.commercial_funnel import CommercialFunnel
from telco_synthetic_data_framework.commercial_promotions import CommercialPromotions
from telco_synthetic_data_framework.generate import KeyedRandom, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec
from telco_synthetic_data_framework.text2sql import dataset_fingerprint


def fixture():
    spec, world, binding = benefits_fixture()
    added = complete_spec(spec_from_ddl('''
    CREATE TABLE people.person (key STRING PRIMARY KEY);
    CREATE TABLE sales.purchase (key STRING PRIMARY KEY);
    CREATE TABLE outreach.campaign (key STRING PRIMARY KEY, kind STRING NOT NULL, segment STRING,
        began TIMESTAMP NOT NULL, ended TIMESTAMP);
    CREATE TABLE outreach.quote (key STRING PRIMARY KEY, person STRING NOT NULL REFERENCES people.person(key),
        created TIMESTAMP NOT NULL, expires DATE, state STRING NOT NULL,
        monthly DECIMAL(12,2) NOT NULL, one_time DECIMAL(12,2) NOT NULL);
    CREATE TABLE outreach.contact (key STRING PRIMARY KEY, person STRING NOT NULL REFERENCES people.person(key),
        customer STRING REFERENCES people.person(key), campaign STRING NOT NULL REFERENCES outreach.campaign(key),
        purchase STRING REFERENCES sales.purchase(key), state STRING NOT NULL, observed TIMESTAMP NOT NULL);
    ''', name='mapped-funnel'))
    for table in added['tables']:
        if table['name'] not in {'people.person','sales.purchase'}:
            spec['tables'].append(table)
    purchase = next(t for t in spec['tables'] if t['name']=='sales.purchase')
    purchase['columns'].append({'name':'proposal','type':'string','nullable':True,'role':'foreign_key'})
    purchase.setdefault('foreign_keys', []).append({'columns':['proposal'],'references_table':'outreach.quote','references_columns':['key']})
    for table in spec['tables']:
        for col in table['columns']:
            if table['name']=='catalog.plan' and col['name']=='family':col['allowed_values']=['mobile','extra']
            if col['name']=='began':col['role']='start_time'
            if col['name']=='ended':col['role']='end_time'
            if col['name']=='created':col['role']='created_at'
            if col['name']=='observed':col['role']='event_time'
    binding['parameters']['commercial_funnel']={
        'party_path':'key','order_quote':'proposal',
        'quote':{'table':'outreach.quote','party':'person','created':'created','expires':'expires','status':'state','monthly':'monthly','one_time':'one_time'},
        'campaign':{'table':'outreach.campaign','kind':'kind','start':'began','end':'ended','segment_path':'segment'},
        'response':{'table':'outreach.contact','party':'person','customer':'customer','campaign':'campaign','order':'purchase','kind':'state','time':'observed'},
        'quote_segments':['consumer','business'],'quotes_per_customer_year':2,'quote_valid_days':30,
        'new_customer_days':30,'price_period_months':{'month':1,'year':12},
        'contacts_per_customer_year':4,'engagement_probability':.28,'attribution_probability':1,
        'attachments':{'core_families':['mobile'],'paid_families':['extra'],'annual_hazard':.35}}
    world.volumes.update({'outreach.campaign':{'rows':0},
        'outreach.quote':{'per':'people.person','via':['person'],'mean':0},
        'outreach.contact':{'per':'people.person','via':['person'],'mean':0}})
    return spec, world, binding


def source_data():
    spec, world, binding = fixture()
    _, _, _, data = benefit_data()
    early=datetime(2020,1,1)
    data.update({'outreach.quote':[], 'outreach.contact':[],
        'outreach.campaign':[row('ACQ',early,kind='acquisition',segment='consumer',began=early,ended=None),
            row('UP',early,kind='upsell',segment='consumer',began=early,ended=None)]})
    # A priced supplementary holding has a real activation and history, not a marketing status.
    when=datetime(2026,1,20)
    data['catalog.plan'].append(row('EXTRA',early,family='extra',available=early,withdrawn=None))
    data['catalog.rate'].append(row('REXTRA',early,plan_id='EXTRA',amount=5,kind='recurring',currency='USD',period='month',available=early,withdrawn=None))
    data['holdings.product'].append(row('AP',when,owner='C',plan_id='EXTRA',began=when,ended=None))
    data['holdings.version'].append(row('AH',when,product_id='AP',plan_id='EXTRA',began=when,ended=None))
    return spec, world, binding, data


def published(skeletons):
    return [{**s['__preset'],'__start':s['__start'],'__end':s.get('__end'), '__meta':deepcopy(s['__meta'])} for s in skeletons]


def planner_fixture():
    spec,world,binding,data=source_data();rng=KeyedRandom(world.seed)
    base=CommercialPromotions(spec,binding,world,rng);funnel=CommercialFunnel(spec,binding,world,rng,base)
    data['outreach.quote']=published(funnel.prepare('outreach.quote',[],data,None))
    anchor={'references_table':'people.person'}
    ordinary=base.prepare_skeletons('sales.purchase',[],data,anchor)
    data['sales.purchase']=published(funnel.prepare('sales.purchase',ordinary,data,anchor))
    anchor={'references_table':'sales.purchase'}
    ordinary=base.prepare_skeletons('sales.item',[],data,anchor)
    data['sales.item']=published(funnel.prepare('sales.item',ordinary,data,anchor))
    data['outreach.contact']=published(funnel.prepare('outreach.contact',[],data,None))
    return spec,world,binding,data,base,funnel


def test_public_funnel_joins_quotes_orders_items_holdings_and_priced_upgrades():
    _,_,_,data,base,funnel=planner_fixture();funnel.validate_readback(data)
    assert {e['kind'] for e in funnel.events.values()}=={'activation','upgrade','attachment'}
    assert {e['id'] for e in base.events.values()} < set(funnel.events)
    assert len(data['sales.purchase'])==len(data['sales.item'])==len(funnel.events)==3
    converted=[r for r in data['outreach.contact'] if r['state']=='converted']
    assert len(converted)==3
    orders={r['key']:r for r in data['sales.purchase']}
    quotes={r['key']:r for r in data['outreach.quote']}
    for response in converted:
        order=orders[response['purchase']];quote=quotes[order['proposal']]
        assert response['customer']==order['owner']==quote['person']
        assert quote['state']=='accepted' and quote['created']<=order['completed']==response['observed']
        stages={r['state'] for r in data['outreach.contact'] if r['campaign']==response['campaign'] and r['person']==response['person']}
        assert {'sent','opened','clicked','offer_accepted','converted'} <= stages


@pytest.mark.parametrize('change',['failed_order','failed_item','missing_item','future_completion','campaign_expired','wrong_segment','missing_rate'])
def test_no_fabricated_conversion_when_public_purchase_or_campaign_ineligible(change):
    _,_,_,data,base,funnel=planner_fixture();event=next(e for e in funnel.events.values() if e['kind']=='attachment')
    order=next(r for r in data['sales.purchase'] if r['key']==event['order_id'])
    item=next(r for r in data['sales.item'] if r['key']==event['item_id'])
    if change=='failed_order':order['status']='failed'
    elif change=='failed_item':item['status']='failed'
    elif change=='missing_item':data['sales.item'].remove(item)
    elif change=='future_completion':order['completed']=datetime(2030,1,1)
    elif change=='campaign_expired':data['outreach.campaign'][1]['ended']=datetime(2026,1,1)
    elif change=='wrong_segment':data['outreach.campaign'][1]['segment']='business'
    elif change=='missing_rate':data['catalog.rate']=[r for r in data['catalog.rate'] if r['plan_id']!='EXTRA']
    responses=published(funnel.response_rows(data))
    assert not any(r['state']=='converted' and r['purchase']==event['order_id'] for r in responses)


@pytest.mark.parametrize('change',['quote','order','item','response','missing_order','source_price'])
def test_public_readback_rejects_late_mutation_instead_of_repair(change):
    _,_,_,data,base,funnel=planner_fixture();funnel.validate_readback(data)
    if change=='quote':data['outreach.quote'][0]['monthly']+=1
    elif change=='order':data['sales.purchase'][0]['proposal']=None
    elif change=='item':data['sales.item'][0]['product_id']='WRONG'
    elif change=='response':data['outreach.contact'][0]['person']='WRONG'
    elif change=='missing_order':data['sales.purchase'].pop()
    elif change=='source_price':data['catalog.rate'][0]['amount']+=1
    with pytest.raises(ValueError,match='commercial_funnel'):funnel.validate_readback(data)


def test_contact_negative_cases_and_nonconverting_quotes_remain_possible():
    spec,world,binding,data=source_data();cfg=binding['parameters']['commercial_funnel']
    cfg.update(contacts_per_customer_year=200,quotes_per_customer_year=200,engagement_probability=0,attribution_probability=0)
    base=CommercialPromotions(spec,binding,world,KeyedRandom(world.seed));f=CommercialFunnel(spec,binding,world,KeyedRandom(world.seed),base)
    f.plan(data);responses=published(f.response_rows(data));quotes=published(f.quote_rows(data))
    assert responses and {r['state'] for r in responses}=={'sent'}
    assert any(q['state'] in {'pending','rejected','expired'} for q in quotes)
    assert all(r['purchase'] is None for r in responses)


def test_attachment_waiting_time_is_bounded_priced_and_requires_an_existing_core():
    spec,world,binding,data=source_data();binding['parameters']['commercial_funnel']['attachments']['annual_hazard']=10
    base=CommercialPromotions(spec,binding,world,KeyedRandom(5));f=CommercialFunnel(spec,binding,world,KeyedRandom(5),base)
    owner=data['people.person'][0]
    core={'__parent':owner,'__start':datetime(2026,1,1),'__end':None,'__i':'core','__preset':{'plan_id':'LOW'}}
    added=f.attach([core],data,{'references_table':'people.person'})
    assert len(added)==2
    new=added[-1];assert world.start_ts<=new['__start']<world.end_ts
    assert new['__preset']['plan_id']=='EXTRA'
    assert base.rate(data,'EXTRA',new['__start'])[0]>0
    assert f.attach([],data,{'references_table':'people.person'})==[]
    assert len(f.attach([core,{**core,'__i':'existing','__preset':{'plan_id':'EXTRA'}}],data,{'references_table':'people.person'}))==2
    data['catalog.rate']=[r for r in data['catalog.rate'] if r['plan_id']!='EXTRA']
    assert f.attach([core],data,{'references_table':'people.person'})==[core]


def test_disabled_option_preserves_existing_native_generation_fingerprint():
    spec,world,binding=benefits_fixture()
    before=dataset_fingerprint(generate(spec,world,binding))
    binding['parameters']['commercial_funnel']=None
    assert dataset_fingerprint(generate(spec,world,binding))==before


@pytest.mark.parametrize('change',['mapping','unknown','probability','nan','path','quote_fk','attachments','negative_hazard','disabled_base'])
def test_invalid_mapping_or_assumption_fails_early(change):
    spec,world,binding=fixture();cfg=binding['parameters']['commercial_funnel']
    if change=='mapping':cfg['response']['order']='missing'
    elif change=='unknown':cfg['magic']=1
    elif change=='probability':cfg['attribution_probability']=2
    elif change=='nan':cfg['contacts_per_customer_year']=float('nan')
    elif change=='path':cfg['party_path']='missing.key'
    elif change=='quote_fk':cfg['order_quote']='owner'
    elif change=='attachments':cfg['attachments']['core_families']=['extra']
    elif change=='negative_hazard':cfg['attachments']['annual_hazard']=-1
    elif change=='disabled_base':binding['parameters']['commercial_promotions']=None
    base=CommercialPromotions(spec,binding,world,KeyedRandom(world.seed))
    with pytest.raises(ValueError,match='commercial_funnel'):CommercialFunnel(spec,binding,world,KeyedRandom(world.seed),base)


def test_event_selection_and_marketing_contacts_are_stable_under_input_reordering():
    spec,world,binding,data=source_data();base=CommercialPromotions(spec,binding,world,KeyedRandom(world.seed))
    f=CommercialFunnel(spec,binding,world,KeyedRandom(world.seed),base);f.plan(data)
    first_quotes=published(f.quote_rows(data));first_response=published(f.response_rows(data))
    for rows in data.values():rows.reverse()
    other=CommercialFunnel(spec,binding,world,KeyedRandom(world.seed),CommercialPromotions(spec,binding,world,KeyedRandom(world.seed)))
    other.plan(data)
    assert sorted(first_quotes,key=lambda r:r['key'])==sorted(published(other.quote_rows(data)),key=lambda r:r['key'])
    assert sorted(first_response,key=lambda r:r['key'])==sorted(published(other.response_rows(data)),key=lambda r:r['key'])


def test_small_native_alternate_schema_pipeline_publishes_causal_funnel():
    spec,world,binding=fixture();world.customers=8;world.volumes['people.person']['rows']=8
    world.volumes['people.person']['age_days']=[0,0]
    world.volumes['outreach.campaign']={'rows':0,'age_days':[3650,3650],'catalog_entries':[
        {'key':'CAMPAIGN','kind':'acquisition','segment':'consumer'}]}
    # Literal campaign uses the supported catalog mechanism and normal generated rows.
    quote=next(t for t in spec['tables'] if t['name']=='outreach.quote')
    next(c for c in quote['columns'] if c['name']=='expires')['offset']={'from':'created','days':[14,45]}
    result=generate(spec,world,binding)
    assert result['sales.purchase'] and result['sales.item'] and result['outreach.contact']
    assert any(row['state']=='converted' for row in result['outreach.contact'])
    assert dataset_fingerprint(result)==dataset_fingerprint(generate(spec,world,binding))


def test_yearly_quote_amount_is_normalized_to_monthly_without_altering_prices():
    spec,world,binding,data=source_data()
    for rate in data['catalog.rate']:rate['period']='year'
    original=deepcopy(data['catalog.rate'])
    base=CommercialPromotions(spec,binding,world,KeyedRandom(world.seed));f=CommercialFunnel(spec,binding,world,KeyedRandom(world.seed),base)
    f.plan(data);quotes={r['key']:r for r in published(f.quote_rows(data))}
    for event in f.events.values():
        assert quotes[f.quotes[event['order_id']]]['monthly']==round(float(base.rate(data,event['new'],event['time'])[0])/12,2)
    assert data['catalog.rate']==original


def test_no_conversion_after_campaign_closure_or_without_eligible_campaign():
    _,_,_,data,base,f=planner_fixture()
    event=next(e for e in f.events.values() if e['kind']=='upgrade')
    campaign=next(r for r in data['outreach.campaign'] if r['kind']=='upsell')
    campaign['ended']=event['created']
    assert not any(r['__preset'].get('purchase')==event['order_id'] for r in f.response_rows(data))
    data['outreach.campaign']=[]
    assert f.response_rows(data)==[]


def test_contact_cohorts_are_not_forced_to_convert_or_reach_a_population_target():
    spec,world,binding,data=source_data();cfg=binding['parameters']['commercial_funnel']
    cfg.update(attribution_probability=0,contacts_per_customer_year=200,engagement_probability=1)
    base=CommercialPromotions(spec,binding,world,KeyedRandom(world.seed));f=CommercialFunnel(spec,binding,world,KeyedRandom(world.seed),base)
    f.plan(data);responses=published(f.response_rows(data))
    assert any(r['state']=='opened' for r in responses)
    assert all(r['state']!='converted' and r['purchase'] is None for r in responses)
    assert all(r['campaign']=='UP' for r in responses)  # existing customer is outside acquisition window


def test_sid_configuration_changes_generation_only_and_preserves_compiled_controls():
    from telco_synthetic_data_framework.controls import compile_checks
    from telco_synthetic_data_framework.benchmarks import compile_concept_checks,compile_benchmarks
    from telco_synthetic_data_framework.packs import draft_binding,binding_edges
    from telco_synthetic_data_framework.behaviors import edges as behavior_edges
    from telco_synthetic_data_framework.evidence import lookup_edges
    from telco_synthetic_data_framework.identity_relationships import group_edges as identity_edges
    from telco_synthetic_data_framework.spec import dependency_order
    root=Path(__file__).resolve().parents[1]
    after=json.loads((root/'examples/sid_telco_template/schema_spec.json').read_text())
    import hashlib
    expected=json.loads((root/'tests/fixtures/commercial_funnel_contract.json').read_text())
    ref=lambda n:'`'+n.replace('.','__')+'`'
    after_binding=draft_binding(after)
    # Optional schema extensions are removed only for the frozen commercial baseline.
    credit_columns = {
        'commercial.billing_account': {'available_credit_balance'},
        'billing.customer_bill': {'applied_credit_amount', 'allocated_cash_amount', 'outstanding_amount'},
        'billing.collection_case': {'closure_method'},
        'commercial.sla_violation': {'posting_status', 'posted_at'},
    }
    credit_baseline = deepcopy(after)
    # Pin financial relationship prose before comparing the structural baseline.
    outage_credit_descriptions = [('billing.adjustment',
      ('billing_account_id',),
      'commercial.billing_account',
      'Account that owns this adjustment. Outage, dispute and goodwill care credits are account-level grants and '
      'keep customer_bill_id empty. A grant alone does not prove that a bill was reduced or that its value '
      'entered the noncash ledger.'),
     ('billing.adjustment',
      ('customer_bill_id',),
      'billing.customer_bill',
      'Originating bill when the adjustment has an explicit bill basis. Account-level outage, dispute and '
      'goodwill care grants leave this reference empty. A shared account does not establish a bill origin. For '
      'actual debt reduction, use net allocation and release events in billing.account_credit_event. The current '
      'posting activation funds SLA credits only.'),
     ('billing.adjustment',
      ('trouble_ticket_id',),
      'operations.trouble_ticket',
      "Exact causal technical ticket for an outage care grant. The ticket's no-service problem and service "
      'product establish outage evidence and account ownership. This reference does not establish an originating '
      'bill or a financial allocation.'),
     ('billing.account_credit_event',
      ('customer_bill_adjustment_id',),
      'billing.adjustment',
      'Exact posted adjustment that funds this noncash ledger event. The current posting activation admits '
      'evidence-backed SLA credits only. Native outage, dispute and goodwill care grants are retained outside '
      'this ledger and do not reduce bill debt through this activation.'),
     ('billing.account_credit_event',
      ('customer_bill_id',),
      'billing.customer_bill',
      'Bill whose debt changes through an allocation or release. Funding and reversal events leave this '
      'reference empty. For each bill and credit, negative allocation amounts reduce debt and positive release '
      'amounts undo that reduction. Net both event types at the requested snapshot. An allocated bill is the use '
      'of account credit and need not be its originating bill.')]
    for table_name, columns, references_table, description in outage_credit_descriptions:
        table = next(t for t in credit_baseline['tables'] if t['name']==table_name)
        relationships = [f for f in table['foreign_keys'] if tuple(f['columns'])==columns]
        assert len(relationships)==1
        assert relationships[0]['references_table']==references_table
        assert relationships[0].get('description')==description
        relationships[0].pop('description')
    assert sum(t['name']=='billing.account_credit_event' for t in credit_baseline['tables'])==1
    credit_baseline['tables'] = [t for t in credit_baseline['tables'] if t['name']!='billing.account_credit_event']
    for table in credit_baseline['tables']:
        extra=credit_columns.get(table['name'],set())
        assert extra <= {c['name'] for c in table['columns']}
        table['columns'] = [c for c in table['columns'] if c['name'] not in extra]
    baseline_check_ids = {c['check_id'] for c in compile_checks(credit_baseline,ref,binding=after_binding)}
    credit_ids = {c['check_id'] for c in compile_checks(after,ref,binding=after_binding)} - baseline_check_ids
    commercial_schema = deepcopy(credit_baseline)
    agreement = next(t for t in commercial_schema['tables'] if t['name']=='commercial.agreement')
    agreement.pop('contract_terms')
    agreement['columns'] = [c for c in agreement['columns'] if c['name'] not in {'current_term_start_date','scheduled_end_date'}]
    survey = next(t for t in commercial_schema['tables'] if t['name']=='operations.nps_survey')
    survey['columns'] = [c for c in survey['columns'] if c['name']!='trouble_ticket_id']
    survey['foreign_keys'] = [f for f in survey['foreign_keys'] if f['columns']!=['trouble_ticket_id']]
    survey['description'] = 'Survey answers: NPS, CSAT and effort scores. Interaction-linked CSAT records contact experience during the initiating interaction, rather than a later ticket outcome.'
    # Relationship descriptions have separate semantic tests. Remove only these
    # documented metadata additions from the frozen generation-only comparison.
    for foreign_key in survey['foreign_keys']:
        if foreign_key['columns']==['customer_interaction_id']:
            foreign_key.pop('description')
    customer = next(t for t in commercial_schema['tables'] if t['name']=='commercial.customer')
    next(c for c in customer['columns'] if c['name']=='closed_at').pop('description')
    churn = next(t for t in commercial_schema['tables'] if t['name']=='analytics.churn_event')
    churn['description'] = 'Customers and services that left, with type and reason.'
    for column in churn['columns']:
        if column['name'] in {'churn_event_id','customer_id','customer_facing_service_id','churn_date'}:
            column.pop('description')
    proposed_columns = {'proposed_product_offering_id','proposed_quantity','proposed_quantity_unit',
                        'proposed_unit_monthly_amount','proposed_unit_one_time_amount'}
    quote = next(t for t in commercial_schema['tables'] if t['name']=='commercial.quote')
    assert {c['name'] for c in quote['columns']} >= proposed_columns
    quote['columns'] = [c for c in quote['columns'] if c['name'] not in proposed_columns]
    quote['foreign_keys'] = [f for f in quote['foreign_keys'] if not set(f['columns']) & proposed_columns]
    alteration = next(t for t in commercial_schema['tables'] if t['name']=='commercial.product_price_alteration')
    alteration['columns'] = [c for c in alteration['columns'] if c['name']!='originating_product_order_id']
    alteration['foreign_keys'] = [f for f in alteration['foreign_keys'] if f['columns']!=['originating_product_order_id']]
    assert alteration.pop('completion_independent_of')==['commercial.product_order']
    benefit_order_objects = json.loads((root/'tests/fixtures/sid_telco/benefit_order_checks.json').read_text())['checks']
    benefit_order_ids = {c['check_id'] for c in benefit_order_objects}
    assert len(benefit_order_objects)==len(benefit_order_ids)==3 and all(c['severity']=='hard' for c in benefit_order_objects)
    proposal_objects = json.loads((root/'tests/fixtures/sid_telco/proposed_deal_checks.json').read_text())
    proposal_ids = {c['check_id'] for c in proposal_objects}
    assert len(proposal_objects)==len(proposal_ids)==7 and all(c['severity']=='hard' for c in proposal_objects)
    schema_checks = compile_checks(after,ref,binding=after_binding)
    repair_ids = {
        'fk:operations.nps_survey.trouble_ticket_id->operations.trouble_ticket',
        'after_parent:operations.nps_survey.responded_at>=operations.trouble_ticket.created_at',
        'repair_feedback:post_completion:operations.nps_survey',
        'repair_feedback:repair_evidence:operations.nps_survey',
    }
    repair_checks = [check for check in schema_checks if check['check_id'] in repair_ids]
    assert len(repair_checks)==4 and all(check['severity']=='hard' for check in repair_checks)
    term_checks = [check for check in schema_checks if check['kind']=='contract_terms']
    assert len(term_checks)==2 and {check['check_id'] for check in term_checks} == {
        'contract_terms:commercial.agreement:shape','contract_terms:commercial.agreement:calendar'}
    values={'schema_without_generation':{k:v for k,v in commercial_schema.items() if k!='generation'},
            'schema_checks':[check for check in schema_checks if check['kind']!='contract_terms' and check['check_id'] not in repair_ids | proposal_ids | credit_ids | benefit_order_ids],
            'concept_checks':compile_concept_checks(after,after_binding,ref),
            'benchmarks':compile_benchmarks(after,after_binding,ref)}
    for key,value in values.items():
        assert len(value)==expected[key]['count']
        assert hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()==expected[key]['sha256']
    _,world,_=fixture();base=CommercialPromotions(after,after_binding,world,KeyedRandom(world.seed))
    f=CommercialFunnel(after,after_binding,world,KeyedRandom(world.seed),base)
    order=dependency_order(after,binding_edges(after_binding)+behavior_edges(after_binding)+lookup_edges(after_binding)
                           +identity_edges(after,after_binding)+base.edges+f.edges)
    f.check_order(order)
    assert after['generation']['volumes']['commercial.quote']['mean']==0
    assert 'scale_by' not in after['generation']['volumes']['commercial.quote']



def test_independent_order_and_item_skeletons_cannot_create_unbacked_completed_purchases():
    spec,world,binding,data=source_data();base=CommercialPromotions(spec,binding,world,KeyedRandom(world.seed))
    f=CommercialFunnel(spec,binding,world,KeyedRandom(world.seed),base)
    data['outreach.quote']=published(f.prepare('outreach.quote',[],data,None))
    orphan={'__parent':data['people.person'][0],'__start':datetime(2026,2,1),'__end':None,'__i':'unbacked'}
    anchor={'references_table':'people.person'}
    orders=base.prepare_skeletons('sales.purchase',[orphan],data,anchor)
    data['sales.purchase']=published(f.prepare('sales.purchase',orders,data,anchor))
    assert len(data['sales.purchase'])==3
    anchor={'references_table':'sales.purchase'}
    items=base.prepare_skeletons('sales.item',[{**orphan,'__parent':data['sales.purchase'][-1]}],data,anchor)
    data['sales.item']=published(f.prepare('sales.item',items,data,anchor))
    assert len(data['sales.item'])==3


def test_independent_legacy_conversion_effect_is_rejected_before_generation():
    spec,world,binding=fixture()
    binding['effects'].append({'type':'follow_up','from':'outreach.quote','to':'sales.purchase','share':1})
    base=CommercialPromotions(spec,binding,world,KeyedRandom(world.seed))
    with pytest.raises(ValueError,match='independent'):
        CommercialFunnel(spec,binding,world,KeyedRandom(world.seed),base)


def test_inactive_legacy_effects_can_retain_their_keyed_positions():
    spec,world,binding=fixture()
    effects=[{'type':'follow_up','from':'outreach.quote','to':'sales.purchase','share':0},
             {'type':'follow_up','from':'sales.purchase','to':'outreach.contact','share':0}]
    binding['effects'].extend(effects)
    before=deepcopy(binding['effects'])
    base=CommercialPromotions(spec,binding,world,KeyedRandom(world.seed))
    assert CommercialFunnel(spec,binding,world,KeyedRandom(world.seed),base).enabled
    assert binding['effects']==before



def test_generic_offsets_keep_their_behavior_except_explicitly_owned_fields():
    from telco_synthetic_data_framework.generate import apply_offsets
    spec,world,binding=fixture();table=next(t for t in spec['tables'] if t['name']=='outreach.quote')
    next(c for c in table['columns'] if c['name']=='expires')['offset']={'from':'created','days':[14,14]}
    created=datetime(2026,1,1);original={'created':created,'expires':datetime(2026,3,1)}
    generic=dict(original);owned=dict(original)
    apply_offsets(table,generic,KeyedRandom(4),('quote','one'),world.end_ts)
    apply_offsets(table,owned,KeyedRandom(4),('quote','one'),world.end_ts,protected={'expires'})
    assert generic['expires']==(created+timedelta(days=14)).date()
    assert owned==original


def test_paid_purchase_waits_for_effective_core_and_mandatory_customer_account(monkeypatch):
    original_uniform=KeyedRandom.uniform
    def early_opportunity(self,*parts):
        return .99 if parts and parts[0]=='funnel-attach-time' else original_uniform(self,*parts)
    monkeypatch.setattr(KeyedRandom,'uniform',early_opportunity)
    spec,world,binding=fixture();world.customers=8
    world.volumes['people.person'].update(rows=8,age_days=[0,0])
    account=complete_spec(spec_from_ddl('''CREATE TABLE finance.customer_account (
        key STRING PRIMARY KEY, person STRING NOT NULL REFERENCES people.person(key),
        opened TIMESTAMP NOT NULL, closed TIMESTAMP);''',name='late-account'))['tables'][0]
    for column in account['columns']:
        if column['name']=='opened':column['role']='start_time'
        if column['name']=='closed':column['role']='end_time'
    spec['tables'].append(account)
    source=next(t for t in spec['tables'] if t['name']=='holdings.product')
    source['columns'].append({'name':'account','type':'string','nullable':False,'role':'foreign_key'})
    source['foreign_keys'].append({'columns':['account'],'references_table':account['name'],'references_columns':['key']})
    binding['behaviors'].append({'kind':'records','table':account['name'],'parent':'people.person',
        'fields':{},'needs':['people.person'],'after_hours':[45*24,45*24]})
    world.volumes[account['name']]={'per':'people.person','via':['person'],'mean':0}
    binding['parameters']['single_line_offering_where']={'family':['mobile']}
    binding['parameters']['commercial_funnel']['attachments']['annual_hazard']=10
    baseline=deepcopy(binding);baseline['parameters']['commercial_funnel']['attachments']['annual_hazard']=0
    original=generate(spec,world,baseline)
    result=generate(spec,world,binding)
    added=[r for r in result['holdings.product'] if r['key'].startswith('CF-P-')]
    assert added
    assert [r for r in result['holdings.product'] if not r['key'].startswith('CF-P-')]==original['holdings.product']
    accounts={r['key']:r for r in result[account['name']]}
    offerings={r['key']:r for r in result['catalog.plan']}
    cores={r['owner']:r for r in result['holdings.product'] if offerings[r['plan_id']]['family']=='mobile'}
    orders={r['key']:r for r in result['sales.purchase']}
    for product in added:
        core=cores[product['owner']];billing=accounts[product['account']]
        assert product['account']==core['account'] and billing['person']==product['owner']
        assert billing['opened']==core['began']>=datetime(2026,2,15)
        assert product['began']>=core['began']
        items=[r for r in result['sales.item'] if r['product_id']==product['key']]
        assert len(items)==1 and orders[items[0]['purchase_id']]['completed']==product['began']


def test_quotes_and_contacts_end_with_referenced_party_without_discarding_purchases():
    spec,world,binding,data=source_data()
    # The customer's public relationship and the referenced party have distinct intervals.
    spec['tables'].append(complete_spec(spec_from_ddl('''CREATE TABLE people.party (
        key STRING PRIMARY KEY, created TIMESTAMP NOT NULL);''',name='party-interval'))['tables'][0])
    person=next(t for t in spec['tables'] if t['name']=='people.person')
    person['columns'].append({'name':'party','type':'string','nullable':False,'role':'foreign_key'})
    person['foreign_keys']=[{'columns':['party'],'references_table':'people.party','references_columns':['key']}]
    for table_name,column in [('outreach.quote','person'),('outreach.contact','person')]:
        table=next(t for t in spec['tables'] if t['name']==table_name)
        next(fk for fk in table['foreign_keys'] if fk['columns']==[column])['references_table']='people.party'
    binding['parameters']['commercial_funnel']['party_path']='party'
    binding['parameters']['commercial_funnel'].update(quotes_per_customer_year=365,contacts_per_customer_year=365)
    low=datetime(2026,1,1);closed=datetime(2026,1,10)
    data['people.person'][0]['party']='PUBLIC-PARTY'
    data['people.party']=[row('PUBLIC-PARTY',low,created=low,__end=closed)]
    base=CommercialPromotions(spec,binding,world,KeyedRandom(world.seed))
    funnel=CommercialFunnel(spec,binding,world,KeyedRandom(world.seed),base)
    funnel.plan(data)
    assert funnel.events and any(e['created']>=closed for e in funnel.events.values())
    assert all(funnel.quotes.get(e['order_id']) is None for e in funnel.events.values() if e['created']>=closed)
    quotes=published(funnel.quote_rows(data))
    assert quotes and all(low<=q['created']<closed for q in quotes)
    data['outreach.quote']=quotes
    anchor={'references_table':'people.person'}
    data['sales.purchase']=published(funnel.prepare('sales.purchase',base.prepare_skeletons('sales.purchase',[],data,anchor),data,anchor))
    anchor={'references_table':'sales.purchase'}
    data['sales.item']=published(funnel.prepare('sales.item',base.prepare_skeletons('sales.item',[],data,anchor),data,anchor))
    contacts=published(funnel.response_rows(data))
    assert contacts and all(low<=r['observed']<closed for r in contacts)
    assert len(data['sales.purchase'])==len(funnel.events)


def test_campaign_date_eligibility_also_requires_actual_parent_interval():
    spec,world,binding,data=source_data()
    campaign=next(r for r in data['outreach.campaign'] if r['kind']=='upsell')
    actual_start=datetime(2026,1,1);actual_end=datetime(2026,1,31,1,39,36)
    campaign.update(began=actual_start,ended=actual_end.date(),__start=actual_start,__end=actual_end)
    when=datetime(2026,1,31,14,26,6)
    product=next(r for r in data['holdings.product'] if r['key']=='AP')
    product.update(began=when,__start=when)
    history=next(r for r in data['holdings.version'] if r['key']=='AH')
    history.update(began=when,__start=when)
    base=CommercialPromotions(spec,binding,world,KeyedRandom(world.seed))
    funnel=CommercialFunnel(spec,binding,world,KeyedRandom(world.seed),base)
    owner=data['people.person'][0]
    assert campaign in funnel.eligible_campaigns(data,owner,actual_end-timedelta(microseconds=1),['upsell'])
    assert not funnel.eligible_campaigns(data,owner,actual_start-timedelta(microseconds=1),['upsell'])
    assert not funnel.eligible_campaigns(data,owner,actual_end,['upsell'])
    assert not funnel.eligible_campaigns(data,owner,when,['upsell'])
    assert campaign['ended']==actual_end.date()
    funnel.plan(data)
    attachment=next(e for e in funnel.events.values() if e['kind']=='attachment')
    data['outreach.quote']=published(funnel.quote_rows(data))
    anchor={'references_table':'people.person'}
    data['sales.purchase']=published(funnel.prepare('sales.purchase',base.prepare_skeletons('sales.purchase',[],data,anchor),data,anchor))
    anchor={'references_table':'sales.purchase'}
    data['sales.item']=published(funnel.prepare('sales.item',base.prepare_skeletons('sales.item',[],data,anchor),data,anchor))
    contacts=published(funnel.response_rows(data))
    assert not any(r['purchase']==attachment['order_id'] for r in contacts)
    assert all(r['observed']<actual_end for r in contacts if r['campaign']==campaign['key'])


def quote_order_field_case(*, linked=True, mapping=True, nullable=False):
    spec,world,binding,data=source_data()
    for name,column in [('outreach.quote','proposal_route'),('sales.purchase','purchase_route')]:
        table=next(t for t in spec['tables'] if t['name']==name)
        table['columns'].append({'name':column,'type':'string','nullable':nullable})
    cfg=binding['parameters']['commercial_funnel']
    if mapping:cfg['quote_order_fields']={'purchase_route':'proposal_route'}
    if not linked:cfg['quote_segments']=['business']
    binding['parameters']['commercial_promotions']['order'].setdefault('preset',{})['purchase_route']='independent'
    base=CommercialPromotions(spec,binding,world,KeyedRandom(world.seed))
    funnel=CommercialFunnel(spec,binding,world,KeyedRandom(world.seed),base)
    data['outreach.quote']=published(funnel.prepare('outreach.quote',[],data,None))
    for index,quote in enumerate(data['outreach.quote']):
        quote['proposal_route']=None if nullable else ['web','store'][index%2]
    anchor={'references_table':'people.person'}
    skeletons=base.prepare_skeletons('sales.purchase',[],data,anchor)
    for skeleton in skeletons:skeleton.setdefault('__preset',{})['purchase_route']='independent'
    return spec,world,binding,data,base,funnel,skeletons,anchor


@pytest.mark.parametrize('linked',[True,False])
def test_mapped_quote_fields_are_carried_only_to_linked_orders(linked):
    _,_,_,data,_,funnel,skeletons,anchor=quote_order_field_case(linked=linked)
    orders=published(funnel.prepare('sales.purchase',skeletons,data,anchor))
    assert {event['kind'] for event in funnel.events.values()}=={'activation','upgrade','attachment'}
    assert len(orders)==3
    quotes={quote['key']:quote for quote in data['outreach.quote']}
    for order in orders:
        if linked:
            assert order['proposal'] in quotes
            assert order['purchase_route']==quotes[order['proposal']]['proposal_route']
        else:
            assert order.get('proposal') is None
            assert order['purchase_route']=='independent'


@pytest.mark.parametrize('explicit_empty',[False,True])
def test_absent_or_empty_quote_field_mapping_preserves_independent_order_fields(explicit_empty):
    _,_,binding,data,_,funnel,skeletons,anchor=quote_order_field_case(mapping=False)
    if explicit_empty:binding['parameters']['commercial_funnel']['quote_order_fields']={}
    orders=published(funnel.prepare('sales.purchase',skeletons,data,anchor))
    assert orders and all(order.get('proposal') for order in orders)
    assert all(order['purchase_route']=='independent' for order in orders)


def test_mapped_nullable_quote_value_is_copied_without_resampling():
    _,_,_,data,_,funnel,skeletons,anchor=quote_order_field_case(nullable=True)
    orders=published(funnel.prepare('sales.purchase',skeletons,data,anchor))
    assert orders and all(order.get('proposal') for order in orders)
    assert all(order['purchase_route'] is None for order in orders)


@pytest.mark.parametrize('damage',['not_object','missing_source','missing_target','wrong_type','owned_target','nullable_required'])
def test_quote_order_field_mapping_rejects_incompatible_configuration(damage):
    spec,world,binding,_,base,_,_,_=quote_order_field_case()
    cfg=binding['parameters']['commercial_funnel']
    if damage=='not_object':cfg['quote_order_fields']=[]
    elif damage=='missing_source':cfg['quote_order_fields']={'purchase_route':'absent'}
    elif damage=='missing_target':cfg['quote_order_fields']={'absent':'proposal_route'}
    elif damage=='owned_target':cfg['quote_order_fields']={'proposal':'proposal_route'}
    else:
        quote=next(t for t in spec['tables'] if t['name']=='outreach.quote')
        column=next(c for c in quote['columns'] if c['name']=='proposal_route')
        if damage=='wrong_type':column['type']='long'
        else:column['nullable']=True
    with pytest.raises(ValueError,match='quote_order_fields'):
        CommercialFunnel(spec,binding,world,KeyedRandom(world.seed),base)


def test_mapped_quote_field_missing_from_generated_row_is_not_fabricated():
    _,_,_,data,_,funnel,skeletons,anchor=quote_order_field_case()
    for quote in data['outreach.quote']:del quote['proposal_route']
    with pytest.raises(KeyError,match='proposal_route'):
        funnel.prepare('sales.purchase',skeletons,data,anchor)


@pytest.mark.parametrize('seed',[3,11])
def test_native_funnel_keeps_linked_quote_and_order_fields_together(seed):
    spec,world,binding=fixture();world.seed=seed;world.customers=8
    world.volumes['people.person'].update(rows=8,age_days=[0,0])
    world.volumes['outreach.campaign']={'rows':0,'age_days':[3650,3650],'catalog_entries':[
        {'key':'CAMPAIGN','kind':'acquisition','segment':'consumer'}]}
    for name,column in [('outreach.quote','proposal_route'),('sales.purchase','purchase_route')]:
        table=next(t for t in spec['tables'] if t['name']==name)
        table['columns'].append({'name':column,'type':'string','nullable':False,'allowed_values':['web','store']})
    quote=next(t for t in spec['tables'] if t['name']=='outreach.quote')
    next(c for c in quote['columns'] if c['name']=='expires')['offset']={'from':'created','days':[14,45]}
    binding['parameters']['commercial_funnel']['quote_order_fields']={'purchase_route':'proposal_route'}
    data=generate(spec,world,binding)
    quotes={quote['key']:quote for quote in data['outreach.quote']}
    linked=[order for order in data['sales.purchase'] if order.get('proposal') is not None]
    assert linked
    assert all(order['purchase_route']==quotes[order['proposal']]['proposal_route'] for order in linked)
