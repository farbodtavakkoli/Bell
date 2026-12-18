from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date, timedelta
import importlib.util
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.behaviors import validate, live
from telco_synthetic_data_framework.generate import World, draft_volumes, generate, public_rows
from telco_synthetic_data_framework.packs import draft_binding
from telco_synthetic_data_framework.text2sql import dataset_fingerprint, equal_results, evaluate

ROOT=Path(__file__).resolve().parents[1]


def _assert_declared_service_filters(spec):
    tables = {table['name']: table for table in spec['tables']}
    service_types = set(next(column['allowed_values'] for column in
                            tables['service.service_specification']['columns']
                            if column['name'] == 'service_type'))

    def check_filters(value, container=None):
        if isinstance(value, dict):
            for key, item in value.items():
                if key.endswith('service_specification_id.service_type'):
                    if container == 'choice_matches':
                        assert isinstance(item, str), 'choice_matches values must be paths'
                    else:
                        assert container in {'where', 'parent_where', 'choice_where', 'among'}
                        assert isinstance(item, list) and item, 'service filters require nonempty literal lists'
                        assert set(item) <= service_types, 'service filter contains an undeclared literal'
                check_filters(item, key)
        elif isinstance(value, list):
            for item in value:
                check_filters(item, container)

    check_filters(spec['generation'])
    errors = validate(spec, draft_binding(spec))
    assert not errors, f'behavior paths or configuration are invalid: {errors}'


def test_template_has_complete_roles_and_declared_service_filters():
    spec = json.loads((ROOT/'examples/sid_telco_template/schema_spec.json').read_text())
    tables = {table['name']: table for table in spec['tables']}
    assert all(column.get('role') for table in tables.values() for column in table['columns'])
    for name in ('network.port', 'network.link',
                 'intent.intent', 'policy.policy'):
        roles = {column['name']: column['role'] for column in tables[name]['columns']}
        assert roles['valid_from'] == 'start_time'
        assert roles['valid_to'] == 'end_time'
        assert ['valid_from', 'valid_to'] in tables[name]['temporal_order']
    _assert_declared_service_filters(spec)


@pytest.mark.parametrize('value', [['unknown_service'], 'mobile_data', None, []])
def test_service_type_filter_contract_rejects_invalid_literals_and_scalars(value):
    spec = json.loads((ROOT/'examples/sid_telco_template/schema_spec.json').read_text())
    spec['generation']['volumes']['usage.roaming_usage_record']['where']['service_specification_id.service_type'] = value
    with pytest.raises(AssertionError, match='service filter'):
        _assert_declared_service_filters(spec)


@pytest.mark.parametrize('side', ['choice', 'parent'])
def test_service_type_choice_matches_contract_rejects_invalid_paths(side):
    spec = json.loads((ROOT/'examples/sid_telco_template/schema_spec.json').read_text())
    cfg = next(c for c in spec['generation']['binding']['behaviors']
               if 'service_specification_id.service_type' in c.get('choice_matches', {}))
    valid = 'service_specification_id.service_type'
    invalid = 'service_specification_id.unknown_service_type'
    cfg['choice_matches'] = {invalid if side == 'choice' else valid: invalid if side == 'parent' else valid}
    with pytest.raises(AssertionError, match='behavior paths'):
        _assert_declared_service_filters(spec)


@pytest.fixture(scope='module')
def operational():
    spec=json.loads((ROOT/'examples/sid_telco_template/schema_spec.json').read_text())
    binding=draft_binding(spec)
    # Source imperfections are optional; exercise them without changing canonical usage.
    source=next(c for c in binding['behaviors'] if c['kind']=='observations')
    source.update(duplicate_share=.2,max_delay_hours=48)
    # Exercise all field outcomes reliably in the small fixture.
    visits=next(c for c in binding['behaviors'] if c['kind']=='visits')
    visits.update(cancel_share=.25,repeat_share=.5)
    # Guarantee repair-path coverage in this small fixture. The production
    # reference recipe retains its calibrated dispatch rate.
    for effect in binding['effects']:
        if effect.get('from')=='operations.trouble_ticket' and effect.get('to')=='operations.work_order':
            effect['share']=1.0
    # Include both billed and deliberately omitted items in this small fixture.
    charges=next(c for c in binding['behaviors'] if c['kind']=='charge_lines')
    charges['missing_share']=.35
    world=World(seed=5,start=date(2026,1,1),end=date(2026,3,31),customers=80,volumes=draft_volumes(spec,80))
    return spec,binding,world,generate(spec,world,binding)


def test_rating_arithmetic_allowance_boundaries_and_provenance(operational):
    _,_,_,data=operational
    tariffs={r['usage_tariff_id']:r for r in data['charging.usage_tariff']}
    consumed=defaultdict(float)
    limits=defaultdict(float)
    keys=set()
    for r in sorted(data['charging.rating_event'],key=lambda r:(r['usage_start'],r['source_kind'],r['rated_usage_id'])):
        t=tariffs[r['usage_tariff_id']]
        assert live(t,r['usage_start'])
        refs=[r['mobile_usage_id'],r['roaming_usage_id'],r['fixed_voice_usage_id'],r['broadband_service_id']]
        assert sum(v is not None for v in refs)==1
        identity=(r['source_kind'],next(v for v in refs if v is not None),r['broadband_usage_date'])
        assert identity not in keys;keys.add(identity)
        assert abs(r['expected_amount']-round(r['chargeable_quantity']*float(t['unit_rate']),2)) <= .011
        if r['rating_reason']!='rejected':
            assert abs(r['included_quantity']+r['chargeable_quantity']-r['quantity'])<.001
        bucket=(r['product_id'],t['usage_kind'],r['allowance_month'])
        consumed[bucket]+=r['included_quantity']
        limits[bucket]=max(limits[bucket],t['monthly_allowance'])
    assert any(r['source_kind']=='roaming' and r['expected_amount']>0 for r in data['charging.rating_event'])
    assert any(r['rating_reason']=='included' for r in data['charging.rating_event'])
    # Allowance resets monthly, shared by all records of the product and category.
    assert all(quantity <= limits[bucket]+.001 for bucket,quantity in consumed.items())
    assert len({month for _,_,month in consumed})>1


def test_allocation_and_reconciliation_use_actual_billing(operational):
    _,_,world,d=operational
    amounts=defaultdict(float);counts=Counter();by_rating=defaultdict(float)
    ratings={r['rated_usage_id']:r for r in d['charging.rating_event']}
    for a in d['revenue_assurance.usage_charge_allocation']:
        amounts[a['applied_customer_billing_rate_id']]+=a['allocated_amount'];counts[a['applied_customer_billing_rate_id']]+=1
        by_rating[a['rated_usage_id']]+=a['allocated_amount']
        assert a['allocated_at'] >= ratings[a['rated_usage_id']]['rated_at']
    lines={r['applied_customer_billing_rate_id']:r for r in d['billing.bill_item']}
    assert max(counts.values())>1
    assert all(abs(total-lines[key]['amount'])<.011 for key,total in amounts.items())
    states=Counter(r['reconciliation_status'] for r in d['revenue_assurance.reconciliation_result'])
    assert {'included','zero_charge','billed','pending','missing_charge'} <= states.keys()
    for rec in d['revenue_assurance.reconciliation_result']:
        r=ratings[rec['rated_usage_id']]
        assert abs(rec['billed_amount']-by_rating[rec['rated_usage_id']])<.011
        if rec['reconciliation_status']=='missing_charge':
            assert r['billing_deadline'] <= world.end_ts and rec['unbilled_amount']>0
        if rec['reconciliation_status']=='pending':assert r['billing_deadline']>world.end_ts


def test_histories_are_contiguous_and_mobile_events_follow_serving_cell(operational):
    _,_,_,d=operational
    for table,key in [('commercial.product_offering_history','product_id'),('service.service_location_history','customer_facing_service_id'),('service.service_equipment_history','customer_facing_service_id'),('service.mobile_serving_association','customer_facing_service_id'),('service.resource_access_history','resource_facing_service_id')]:
        groups=defaultdict(list)
        for row in d[table]:groups[row[key]].append(row)
        assert groups
        for history in groups.values():
            history.sort(key=lambda r:r['valid_from'])
            assert all(a['valid_to']==b['valid_from'] for a,b in zip(history,history[1:]))
    products={r['product_id']:r for r in d['commercial.product']}
    first={}
    for row in d['commercial.product_offering_history']:
        first[row['product_id']]=min(first.get(row['product_id'],row['valid_from']),row['valid_from'])
    assert all(start==products[key]['start_date'] for key,start in first.items())
    associations=defaultdict(list)
    for row in d['service.mobile_serving_association']:associations[row['customer_facing_service_id']].append(row)
    for usage in d['usage.mobile_usage_record']:
        active=[h for h in associations[usage['customer_facing_service_id']] if live(h,usage['usage_start'])]
        assert len(active)==1 and usage['radio_cell_id']==active[0]['radio_cell_id']


def test_visits_and_work_orders_have_consistent_actual_outcomes(operational):
    _,_,_,d=operational
    jobs={r['work_order_id']:r for r in d['operations.work_order']}
    states=Counter(r['appointment_status'] for r in d['operations.appointment'])
    assert {'completed','cancelled','failed'} <= states.keys()
    assert {'install','repair'} <= {w['work_order_type'] for w in jobs.values()}
    for a in d['operations.appointment']:
        if a['appointment_status']=='cancelled':assert a['arrived_at'] is None
        else:assert a['slot_start']<=a['arrived_at']<=a['slot_end']
        j=jobs[a['work_order_id']]
        assert j['created_at']<=a['slot_start']
        if j['completed_at']:assert a['arrived_at'] is None or a['arrived_at']<=j['completed_at']


def test_source_envelopes_and_authorized_simulations(operational):
    _,_,_,d=operational
    obs=d['usage.source_observation'];assert any(r['is_duplicate'] for r in obs)
    assert all(r['event_time']<=r['arrival_time']<=r['processed_time'] for r in obs)
    seq=sorted(obs,key=lambda r:r['arrival_time']);assert any(a['event_time']>b['event_time'] for a,b in zip(seq,seq[1:]))
    available={}
    for row in obs:
        available[row['usage_id']]=min(available.get(row['usage_id'],row['processed_time']),row['processed_time'])
    mobile=[r for r in d['charging.rating_event'] if r['source_kind']=='mobile']
    assert mobile
    assert all(r['rated_at']>=available[r['mobile_usage_id']] for r in mobile)
    recs={r['remediation_recommendation_id']:r for r in d['ai.recommendation']}
    policies={r['automation_policy_id']:r for r in d['policy.policy']}
    rules={r['policy_rule_id']:r for r in d['policy.policy_rule']}
    decisions=defaultdict(list)
    for decision in d['policy.policy_decision']:
        decisions[decision['remediation_recommendation_id']].append(decision)
    assert set(decisions)==set(recs)
    exceptions=defaultdict(list)
    for exception in d['policy.policy_exception']:
        exceptions[exception['policy_decision_id']].append(exception)
    denied=set()
    for key,rec in recs.items():
        assert len(decisions[key])==1
        decision=decisions[key][0]
        rule=rules[decision['policy_rule_id']]
        policy=policies[rec['automation_policy_id']]
        assert rule['automation_policy_id']==rec['automation_policy_id']
        assert decision['network_incident_id']==rec['network_incident_id']
        assert decision['evaluated_at']>=rec['recommended_at']
        expected={'observe':('deny','observation_only'),
                  'recommend':('recommend','recommendation_only'),
                  'execute':('permit','execution_allowed')}[policy['policy_mode']]
        if policy['policy_mode']!='observe' and rec['confidence']<rule['minimum_confidence']:
            expected=('deny','confidence_below_threshold')
        assert (decision['decision'],decision['reason_code'])==expected
        if decision['decision']=='deny':
            denied.add(decision['policy_decision_id'])
            assert len(exceptions[decision['policy_decision_id']])==1
            assert exceptions[decision['policy_decision_id']][0]['raised_at']>decision['evaluated_at']
    assert set(exceptions)==denied
    executions=d['automation.automation_action'];assert {'succeeded','failed'} <= {r['execution_status'] for r in executions}
    for e in executions:
        rec=recs[e['remediation_recommendation_id']]
        p=policies[rec['automation_policy_id']]
        decision=decisions[rec['remediation_recommendation_id']][0]
        assert p['policy_mode']=='execute' and p['allowed_action']==e['action_type']
        assert decision['decision']=='permit'
        assert rec['confidence']>=rules[decision['policy_rule_id']]['minimum_confidence']
        assert e['executed_at']>=decision['evaluated_at']


def test_mapping_validation_and_optional_absence(operational):
    spec,b,_,_=operational
    assert validate(spec,b)==[]
    for mutate in [lambda x:x['behaviors'].append(deepcopy(x['behaviors'][0])),lambda x:x['behaviors'][0].update(choices='missing'),lambda x:x['behaviors'][0].update(change_share=2),lambda x:x['behaviors'][0]['fields'].update(value='missing')]:
        bad=deepcopy(b);mutate(bad);assert validate(spec,bad)
    assert validate(spec,{})==[]
    small=json.loads((ROOT/'examples/mobile_operator/schema_spec.json').read_text())
    assert 'behaviors' not in draft_binding(small)


def test_renamed_schema_is_supported_and_deterministic():
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    spec=spec_from_ddl('CREATE TABLE shop.item (id STRING PRIMARY KEY, opened_at TIMESTAMP); CREATE TABLE shop.offer (id STRING PRIMARY KEY); CREATE TABLE shop.assignment (id STRING PRIMARY KEY, item STRING NOT NULL, offer STRING NOT NULL, valid_from TIMESTAMP, valid_to TIMESTAMP, FOREIGN KEY(item) REFERENCES shop.item(id), FOREIGN KEY(offer) REFERENCES shop.offer(id));',name='other')
    binding={'concepts':{},'behaviors':[{'kind':'versions','table':'shop.assignment','parent':'shop.item','fields':{'value':'offer','start':'valid_from','end':'valid_to'},'choices':'shop.offer','needs':['shop.item','shop.offer'],'change_share':1}]}
    w=World(seed=2,start=date(2026,1,1),end=date(2026,1,31),customers=4,volumes={'shop.item':{'rows':4},'shop.offer':{'rows':4}})
    a=generate(spec,w,binding);b=generate(spec,w,binding)
    assert a['shop.assignment'] and dataset_fingerprint(a)==dataset_fingerprint(b)


def test_result_comparison_preserves_duplicates_and_tolerance():
    expected={'columns':['amount'],'rows':[[1.0],[1.0],[2.0]]}
    assert equal_results(['amount'],[[2],[1.001],[1]],expected)
    assert not equal_results(['amount'],[[2],[2],[1]],expected)
    assert not equal_results(['wrong'],expected['rows'],expected)
    assert not equal_results(['amount'],[[1],[2]],expected)
    assert equal_results(['amount'], [[.004],[0]], {'columns':['amount'],'rows':[[0],[.008]]})


def test_benchmark_reference_queries_match_independent_answers(operational,new_engine):
    spec,b,w,d=operational
    module=importlib.util.spec_from_file_location('sid_oracle',ROOT/'examples/sid_telco_template/text2sql/oracle.py');oracle=importlib.util.module_from_spec(module);module.loader.exec_module(oracle)
    engine=new_engine();engine.write(spec,d)
    engine.derive(spec,b['derived'],w.to_dict())
    # Fingerprint the published release, including every dependent projection.
    published={name:public_rows(rows) for name,rows in d.items()}
    for name in b['derived']:
        published[name]=engine.rows(f"SELECT * FROM {engine.table_ref(name)}")
    suite=json.loads((ROOT/'examples/sid_telco_template/text2sql/suite.json').read_text())
    report=evaluate(spec,suite,oracle.expected_answers(published,str(w.end_ts)),engine,reference=True,data=published)
    assert report['passed']==report['total'],[(r['id'],r) for r in report['results'] if r['status']!='PASS']
    candidates={q['id']:q['reference_sql'] for q in suite['questions']}
    # Count raw dependency rows and multiply each allocation by all records of its product.
    candidates['affected_services']='SELECT network_incident_id,count(*) AS services FROM {table:operations.incident_impact} GROUP BY network_incident_id'
    candidates['billed_usage']='SELECT round(sum(a.allocated_amount),2) AS amount FROM {table:revenue_assurance.usage_charge_allocation} a CROSS JOIN {table:charging.usage_tariff} t'
    bad=evaluate(spec,suite,oracle.expected_answers(published,str(w.end_ts)),engine,candidates=candidates,data=published)
    assert {r['id']:r['status'] for r in bad['results']}['affected_services']=='FAIL'
    assert {r['id']:r['status'] for r in bad['results']}['billed_usage']=='FAIL'


def test_percentage_generation_respects_a_restricted_schema_range():
    from telco_synthetic_data_framework.generate import _number, KeyedRandom
    col={'name':'target_utilization_pct','type':'double','role':'rate','minimum':30,'maximum':80}
    values=[_number(col,KeyedRandom(5),'targets',i) for i in range(100)]
    assert min(values)>=30 and max(values)<=80


def test_cancelled_work_has_no_later_attended_visit(operational):
    from telco_synthetic_data_framework.behaviors import Behaviors
    from telco_synthetic_data_framework.generate import KeyedRandom
    spec,b,w,d=operational
    binding=deepcopy(b)
    cfg=next(c for c in binding['behaviors'] if c['kind']=='visits')
    cfg.update(cancel_share=1,repeat_share=1)
    data=dict(d);data[cfg['parent']]=deepcopy(d[cfg['parent']])
    appointments=Behaviors(spec,binding,None).build(cfg['table'],data,w,KeyedRandom(w.seed))
    assert appointments
    assert len({a['__preset']['work_order_id'] for a in appointments})==len(appointments)
    assert all(a['__preset']['appointment_status']=='cancelled' and a['__preset']['arrived_at'] is None for a in appointments)


def test_zero_priced_usage_is_distinct_from_included_usage(operational):
    from telco_synthetic_data_framework.behaviors import Behaviors
    from telco_synthetic_data_framework.generate import KeyedRandom
    spec,b,w,d=operational
    cfg=next(c for c in b['behaviors'] if c['kind']=='rated_usage')
    data=dict(d);data[cfg['tariff_table']]=deepcopy(d[cfg['tariff_table']])
    for tariff in data[cfg['tariff_table']]:
        tariff[cfg['tariff_rate']]=0
        tariff[cfg['tariff_allowance']]=0
    ratings=Behaviors(spec,b,None).build(cfg['table'],data,w,KeyedRandom(w.seed))
    positive=[r['__preset'] for r in ratings if r['__preset']['quantity']>0 and r['__preset']['rating_reason']!='rejected']
    assert positive
    assert all(r['rating_reason']=='zero_price' and r['included_quantity']==0 and r['expected_amount']==0 for r in positive)


def test_visit_timing_varies_and_preserves_history_and_reference_deadlines():
    from telco_synthetic_data_framework.behaviors import Behaviors
    from telco_synthetic_data_framework.generate import KeyedRandom
    from datetime import datetime
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    spec=spec_from_ddl('CREATE TABLE ops.service (id STRING PRIMARY KEY); '
        'CREATE TABLE ops.job (id STRING PRIMARY KEY, service STRING REFERENCES ops.service(id)); '
        'CREATE TABLE ops.visit (id STRING PRIMARY KEY, job STRING REFERENCES ops.job(id));',name='visits')
    cfg={'kind':'visits','table':'ops.visit','parent':'ops.job','fields':{'start':'start','end':'end','arrival':'arrival','state':'state'},
         'order_state':'status','order_outcome':'outcome','order_end':'finished','repeat_share':.5,'cancel_share':.1}
    binding={'behaviors':[cfg]}
    world=World(seed=7,start=date(2026,1,1),end=date(2026,3,31),customers=1,volumes={})
    start=datetime(2025,12,1,9)
    services=[{'id':'old','__start':start,'__end':None},
              {'id':'short','__start':start,'__end':start+timedelta(hours=1)}]
    jobs=[{'id':str(i),'service':'old','__start':start,'__end':None} for i in range(100)]
    jobs.append({'id':'short','service':'short','__start':start,'__end':None})
    data={'ops.service':services,'ops.job':jobs}
    built=Behaviors(spec,binding,None).build('ops.visit',data,world,KeyedRandom(7))
    values=[row['__preset'] for row in built]
    assert values and all(row['start']<world.start_ts for row in values)
    assert len({row['arrival']-row['start'] for row in values if row['arrival']})>20
    assert len({row['end']-row['start'] for row in values})>20
    assert all(row['start']<=row['arrival']<=row['end'] for row in values if row['arrival'])
    assert all(row['job']!='short' for row in values)
    again=Behaviors(spec,binding,None).build('ops.visit',data,world,KeyedRandom(7))
    assert built==again


def test_visit_timing_rules_follow_foreign_keys_and_preserve_default_and_precedence():
    from telco_synthetic_data_framework.behaviors import Behaviors
    from telco_synthetic_data_framework.generate import KeyedRandom
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    from datetime import datetime
    spec=spec_from_ddl('CREATE TABLE ops.service (id STRING PRIMARY KEY, technology STRING); '
        'CREATE TABLE ops.job (id STRING PRIMARY KEY, service STRING REFERENCES ops.service(id), '
        'kind STRING, status STRING, outcome STRING, finished TIMESTAMP); '
        'CREATE TABLE ops.visit (id STRING PRIMARY KEY, job STRING REFERENCES ops.job(id), '
        'start TIMESTAMP, finish TIMESTAMP, arrival TIMESTAMP, state STRING);',name='timing')
    cfg={'kind':'visits','table':'ops.visit','parent':'ops.job',
        'fields':{'start':'start','end':'finish','arrival':'arrival','state':'state'},
        'order_state':'status','order_outcome':'outcome','order_end':'finished',
        'repeat_share':0,'cancel_share':0,'lead_hours':[6,6],
        'timing_rules':[{'where':{'service.technology':['fiber']},'lead_hours':[72,72]},
                        {'where':{'kind':['repair']},'lead_hours':[12,12]}]}
    binding={'behaviors':[cfg]}
    assert not validate(spec,binding)
    start=datetime(2026,1,1)
    data={'ops.service':[{'id':'f','technology':'fiber','__start':start,'__end':None},
                         {'id':'w','technology':'wireless','__start':start,'__end':None}],
          'ops.job':[{'id':str(i),'service':service,'kind':kind,'__start':start,'__end':None}
                     for i,(service,kind) in enumerate([('f','install'),('w','install'),('f','repair')])]}
    world=World(seed=5,start=date(2026,1,1),end=date(2026,3,31),customers=1,volumes={})
    built=Behaviors(spec,binding,None).build('ops.visit',data,world,KeyedRandom(5))
    assert [(r['__preset']['start']-start).total_seconds()/3600 for r in built]==[72,6,12]
    assert built==Behaviors(spec,binding,None).build('ops.visit',data,world,KeyedRandom(5))
    cfg['timing_rules'][0]['lead_hours']=[72,-1]
    assert any('invalid timing_rules option' in e for e in validate(spec,binding))
    cfg['timing_rules'][0]['lead_hours']=[72,72]
    cfg['timing_rules'][0]['where']={'service.missing':['fiber']}
    assert any('unknown mapped column' in e for e in validate(spec,binding))


def test_version_history_resolves_old_context_without_backdating_current_choice():
    from telco_synthetic_data_framework.behaviors import Behaviors
    from telco_synthetic_data_framework.generate import KeyedRandom
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    from datetime import datetime
    spec=spec_from_ddl('CREATE TABLE ops.service (id STRING PRIMARY KEY); '
        'CREATE TABLE ops.site (id STRING PRIMARY KEY); '
        'CREATE TABLE ops.history (id STRING PRIMARY KEY, service STRING REFERENCES ops.service(id), site STRING REFERENCES ops.site(id));',name='history')
    cfg={'kind':'versions','table':'ops.history','parent':'ops.service','fields':{'value':'site','start':'from','end':'to'},
         'choices':'ops.site','current_column':'current','include_history':True}
    w=World(seed=5,start=date(2026,1,1),end=date(2026,3,31),customers=1,volumes={})
    old=datetime(2020,1,1)
    data={'ops.service':[{'id':'s','current':'future','__start':old,'__end':None}],
          'ops.site':[{'id':'old','__start':old,'__end':None},{'id':'future','__start':datetime(2027,1,1),'__end':None}]}
    first=Behaviors(spec,{'behaviors':[cfg]},None).build('ops.history',data,w,KeyedRandom(5))
    assert first[0]['__preset']['from']==old
    assert first[0]['__preset']['site']=='old'
    cfg['include_history']=False
    current=Behaviors(spec,{'behaviors':[cfg]},None).build('ops.history',data,w,KeyedRandom(5))
    assert current[0]['__preset']['from']==w.start_ts
    w.volumes['ops.history']={'lookback_days':31}
    historical=Behaviors(spec,{'behaviors':[cfg]},None).build('ops.history',data,w,KeyedRandom(5))
    assert historical[0]['__preset']['from']==datetime(2025,12,1)
    w.volumes['ops.history']['lookback_days']=-1
    with pytest.raises(ValueError,match='lookback_days'):
        Behaviors(spec,{'behaviors':[cfg]},None).build('ops.history',data,w,KeyedRandom(5))


def test_tariff_terms_follow_latest_recurring_price_within_each_group():
    from telco_synthetic_data_framework.behaviors import Behaviors
    from telco_synthetic_data_framework.generate import KeyedRandom
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    from datetime import datetime
    spec=spec_from_ddl('CREATE TABLE catalog.offer (id STRING PRIMARY KEY); '
        'CREATE TABLE catalog.price (id STRING PRIMARY KEY, offer STRING REFERENCES catalog.offer(id)); '
        'CREATE TABLE billing.rule (id STRING PRIMARY KEY, offer STRING REFERENCES catalog.offer(id));',name='tiers')
    cfg={'kind':'tariffs','table':'billing.rule','parent':'catalog.offer',
        'fields':{'kind':'kind','allowance':'allowance','speed':'speed','start':'from','end':'to'},
        'rates':{'data':{'allowance':1,'speed':1}},
        'tiering':{'prices':'catalog.price','price_parent':'offer','price_amount':'amount',
                   'price_where':{'kind':['recurring']},'group_by':'group',
                   'terms':{'data':{'allowance':[5,15,50,1000000]}}}}
    start=datetime(2020,1,1)
    offers=[{'id':str(i),'group':i//4,'__start':start,'__end':None} for i in range(8)]
    prices=[{'id':str(i),'offer':str(i),'amount':10*(4-i%4),'kind':'recurring','__start':start,'__end':None} for i in range(8)]
    # Old and one-time amounts must not change the recurring-price ranks.
    prices.extend([{**p,'id':p['id']+'old','amount':1000,'__start':datetime(2019,1,1)} for p in prices[:8]])
    prices.extend([{**p,'id':p['id']+'once','amount':10000,'kind':'activation'} for p in prices[:8]])
    w=World(seed=5,start=date(2026,1,1),end=date(2026,3,31),customers=1,volumes={})
    built=Behaviors(spec,{'behaviors':[cfg]},None).build('billing.rule',{'catalog.offer':offers,'catalog.price':prices},w,KeyedRandom(5))
    assert {r['__preset']['offer']:r['__preset']['allowance'] for r in built}=={str(i):[1000000,50,15,5][i%4] for i in range(8)}
    cfg['tiering']['group_terms']={'1':{'data':{'allowance':[100,300],'speed':[300,1000]}}}
    grouped=Behaviors(spec,{'behaviors':[cfg]},None).build('billing.rule',{'catalog.offer':offers,'catalog.price':prices},w,KeyedRandom(5))
    assert [r['__preset']['allowance'] for r in grouped]==[1000000,50,15,5,300,300,100,100]
    assert [r['__preset']['speed'] for r in grouped]==[1,1,1,1,1000,1000,300,300]


def test_tariff_tiering_mapping_is_validated():
    spec=json.loads((ROOT/'examples/sid_telco_template/schema_spec.json').read_text())
    b=draft_binding(spec)
    c=next(c for c in b['behaviors'] if c['kind']=='tariffs')
    c['needs'].append('commercial.product_offering_price')
    c['tiering']={'prices':'commercial.product_offering_price','price_parent':'product_offering_id','price_amount':'amount',
        'group_by':'product_specification_id.product_line','price_where':{'price_type':['recurring']},
        'terms':{'data':{'allowance':[5,15,50]}}}
    assert not validate(spec,b)
    c['tiering']['terms']['data']['allowance']=[-1]
    assert any('tiering terms' in e for e in validate(spec,b))
    c['tiering']['price_parent']='missing'
    assert any('unknown mapped column' in e for e in validate(spec,b))
    c['tiering']['group_terms']={'fiber':{'broadband':{'speed':[-1]}}}
    assert any('tiering terms' in e for e in validate(spec,b))
    del c['tiering']['group_by']
    assert any('requires group_by' in e for e in validate(spec,b))


def test_template_catalogue_families_terms_and_population_are_consistent(operational):
    _,_,world,data=operational
    assert len(data['commercial.customer'])==world.customers
    specs={r['product_specification_id']:r['product_family'] for r in data['commercial.product_specification']}
    offers={r['product_offering_id']:specs[r['product_specification_id']] for r in data['commercial.product_offering']}
    products={r['product_id']:r for r in data['commercial.product']}
    service_types={r['service_specification_id']:r['service_type'] for r in data['service.service_specification']}
    for row in data['service.customer_facing_service']:
        family=offers[products[row['product_id']]['product_offering_id']]
        assert family==service_types[row['service_specification_id']] or family=='mobile' and service_types[row['service_specification_id']] in ['mobile_voice','mobile_data']
    for row in products.values():
        history=row.get('__meta',{}).get('plan_history')
        if history:assert len({offers[key] for _,key in history})==1
    definitions={r['product_spec_characteristic_id']:r['name'] for r in data['commercial.product_spec_characteristic']}
    tariffs={(r['product_offering_id'],r['usage_kind']):r for r in data['charging.usage_tariff']}
    checked=0
    for row in data['commercial.product_characteristic']:
        name=definitions[row['product_spec_characteristic_id']]
        if name not in ['data_allowance_gb','download_speed_mbps','committed_bandwidth_mbps']:continue
        kind,field=('data','monthly_allowance') if name=='data_allowance_gb' else ('broadband','sold_download_mbps')
        tariff=tariffs[(products[row['product_id']]['product_offering_id'],kind)]
        if row['characteristic_value']=='unlimited':assert tariff['unit_rate']==0
        else:assert tariff[field]==float(row['characteristic_value'])
        checked+=1
    assert checked>0


def test_installment_schedule_is_deterministic_and_settles_rounding():
    from datetime import datetime
    from telco_synthetic_data_framework.behaviors import Behaviors, month_after
    from telco_synthetic_data_framework.generate import KeyedRandom
    assert month_after(datetime(2026,1,31),1)==datetime(2026,2,28)
    def table(name,columns,fks=()):
        return {'name':name,'primary_key':['id'],'columns':[{'name':v} for v in ['id',*columns]],'foreign_keys':list(fks)}
    fk=lambda col,ref:{'columns':[col],'references_table':ref,'references_columns':['id']}
    spec={'tables':[table('shop.item',['account']),table('shop.finance',['item','account','principal','payment','months','left','state','opened','closed'],[fk('item','shop.item')]),
                    table('ledger.bill',['account','first','last']),table('ledger.rating',[]),
                    table('ledger.line',['bill','item','account','amount','plan','kind','date','first','last'],[fk('bill','ledger.bill'),fk('plan','shop.finance')])]}
    financing={'kind':'installments','table':'shop.finance','parent':'shop.item','needs':['shop.item'],
               'account_path':'account','product_path':'id','principal_range':[100,100],'terms':[3],
               'fields':dict(zip(['product','account','principal','installment','term','remaining','state','start','end'],['item','account','principal','payment','months','left','state','opened','closed']))}
    charges={'kind':'charge_lines','table':'ledger.line','parent':'ledger.bill','needs':['ledger.bill','ledger.rating','shop.finance'],
             'fields':{'bill':'bill','product':'item','account':'account','amount':'amount','date':'date','period_start':'first','period_end':'last'},
             'ratings':'ledger.rating','rating_amount':'amount','rating_time':'time','rating_available':'available','rating_account':'account','rating_product':'item',
             'bill_account':'account','bill_start':'first','bill_end':'last','preset':{'kind':'usage','plan':None},
             'schedules':[{'table':'shop.finance','account':'account','product':'item','principal':'principal','installment':'payment','term':'months','start':'opened','reference':'plan','preset':{'kind':'installment'}}]}
    binding={'behaviors':[financing,charges]}
    assert validate(spec,{'behaviors':[financing]})==[]
    for value in [[],[0],[-1],[True]]:
        bad=deepcopy(financing);bad['terms']=value
        assert any('terms must' in e for e in validate(spec,{'behaviors':[bad]}))
    for value in [[0,100],[200,100],[float('nan'),100]]:
        bad=deepcopy(financing);bad['principal_range']=value
        assert any('principal_range' in e for e in validate(spec,{'behaviors':[bad]}))
    start=datetime(2026,1,31);world=World(seed=5,start=date(2026,1,1),end=date(2026,5,31),customers=1,volumes={})
    item={'id':'device-1','account':'a','__start':start,'__end':None}
    data={'shop.item':[item],'ledger.rating':[]}
    builder=Behaviors(spec,binding,None)
    rows=builder.build('shop.finance',data,world,KeyedRandom(5))
    assert rows==Behaviors(spec,binding,None).build('shop.finance',data,world,KeyedRandom(5))
    plan={**rows[0]['__preset'],'id':'p','__start':rows[0]['__start'],'__end':rows[0]['__end']}
    assert (plan['principal'],plan['payment'],plan['months'],plan['left'],plan['state'])==(100,33.33,3,0,'paid_off')
    data['shop.finance']=[plan]
    data['ledger.bill']=[{'id':str(m),'account':'a','first':date(2026,m,1),'last':month_after(date(2026,m,1),1)-timedelta(days=1),'__start':month_after(datetime(2026,m,1),1),'__end':None} for m in [2,3,4]]
    lines=builder.build('ledger.line',data,world,KeyedRandom(5))
    assert [r['__preset']['amount'] for r in lines]==[33.33,33.33,33.34]
    assert all(r['__preset']['plan']=='p' and r['__preset']['kind']=='installment' for r in lines)
    assert sum(r['__preset']['amount'] for r in lines)==100
    # Mid-contract snapshots show the contractual installments still due.
    active=builder.build('shop.finance',data,World(seed=5,start=date(2026,1,1),end=date(2026,3,15),customers=1,volumes={}),KeyedRandom(5))[0]
    assert active['__preset']['left']==2 and active['__preset']['state']=='active' and active['__end'] is None
    # A closed parent accelerates the plan instead of leaving a live contract beyond it.
    item['__end']=datetime(2026,3,10)
    closed=builder.build('shop.finance',data,world,KeyedRandom(5))[0]
    assert closed['__preset']['state']=='accelerated' and closed['__preset']['left']==2
    # An asset can remain recorded after its billing owner closes.
    spec['tables'].append(table('shop.account',[]))
    next(t for t in spec['tables'] if t['name']=='shop.finance')['foreign_keys'].append(fk('account','shop.account'))
    item['__end']=None
    data['shop.account']=[{'id':'a','__start':datetime(2025,1,1),'__end':datetime(2026,3,10)}]
    owner_closed=Behaviors(spec,binding,None).build('shop.finance',data,world,KeyedRandom(5))[0]
    assert owner_closed['__preset']['state']=='accelerated'
    assert owner_closed['__preset']['closed']==datetime(2026,3,10)
    spec['tables'].append(table('shop.price',['item','amount']))
    financing['needs'].append('shop.price')
    financing['principal_price']={'table':'shop.price','parent':'item','amount':'amount','asset_path':'id'}
    data['shop.price']=[{'id':'current','item':'device-1','amount':123.45,'__start':datetime(2026,1,1),'__end':None},
                        {'id':'future','item':'device-1','amount':999,'__start':datetime(2026,2,1),'__end':None}]
    priced=Behaviors(spec,binding,None).build('shop.finance',data,world,KeyedRandom(5))[0]
    assert priced['__preset']['principal']==123.45 and priced['__preset']['payment']==41.15
    # Public date schedules count a due day even when closure precedes the purchase hour.
    next(col for col in spec['tables'][1]['columns'] if col['name']=='opened')['type']='date'
    item['__start']=datetime(2025,10,25,16,30)
    data['shop.account'][0]['__end']=datetime(2026,3,25,9)
    financing['terms']=[30]
    financing.pop('principal_price')
    dated=Behaviors(spec,binding,None).build('shop.finance',data,world,KeyedRandom(5))[0]
    assert dated['__preset']['left']==25


def test_version_choice_preferences_use_first_live_group_and_allow_explicit_travel():
    from datetime import datetime
    from telco_synthetic_data_framework.behaviors import Behaviors
    from telco_synthetic_data_framework.generate import KeyedRandom
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    spec=spec_from_ddl('CREATE TABLE ops.service (id STRING PRIMARY KEY, area STRING, region STRING); '
       'CREATE TABLE ops.site (id STRING PRIMARY KEY, area STRING, region STRING); '
       'CREATE TABLE ops.history (id STRING PRIMARY KEY, service STRING REFERENCES ops.service(id), site STRING REFERENCES ops.site(id));',name='groups')
    cfg={'kind':'versions','table':'ops.history','parent':'ops.service','choices':'ops.site',
         'fields':{'value':'site','start':'from','end':'to'},'interval_hours':6,
         'choice_preferences':[{'choice':'area','parent':'area'},{'choice':'region','parent':'region'}]}
    w=World(seed=5,start=date(2026,1,1),end=date(2026,1,5),customers=1,volumes={})
    at=datetime(2020,1,1)
    data={'ops.service':[{'id':'s','area':'home','region':'east','__start':at,'__end':None}],
          'ops.site':[{'id':'home','area':'home','region':'east','__start':at,'__end':datetime(2026,1,3)},
                      {'id':'regional','area':'nearby','region':'east','__start':at,'__end':None},
                      {'id':'far','area':'far','region':'west','__start':at,'__end':None}]}
    rows=Behaviors(spec,{'behaviors':[cfg]},None).build('ops.history',data,w,KeyedRandom(5))
    assert {r['__preset']['site'] for r in rows}=={'home','regional'}
    assert all(r['__preset']['site']=='regional' for r in rows if r['__start']>=datetime(2026,1,3))
    assert rows==Behaviors(spec,{'behaviors':[cfg]},None).build('ops.history',data,w,KeyedRandom(5))
    cfg['unrestricted_share']=1
    travel=Behaviors(spec,{'behaviors':[cfg]},None).build('ops.history',data,w,KeyedRandom(5))
    assert any(r['__preset']['site']=='far' for r in travel)
    cfg['choice_preferences'][0]['parent']='missing'
    assert any('unknown mapped column' in e for e in validate(spec,{'behaviors':[cfg]}))


def test_version_choice_rules_preserve_compatibility_during_unrestricted_selection():
    from datetime import datetime
    from telco_synthetic_data_framework.behaviors import Behaviors
    from telco_synthetic_data_framework.generate import KeyedRandom
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    spec=spec_from_ddl('CREATE TABLE inventory.service (id STRING PRIMARY KEY, family STRING); '
        'CREATE TABLE inventory.asset (id STRING PRIMARY KEY, kind STRING); '
        'CREATE TABLE inventory.history (id STRING PRIMARY KEY, service STRING REFERENCES inventory.service(id), '
        'asset STRING REFERENCES inventory.asset(id), started TIMESTAMP, ended TIMESTAMP);',name='compatible_assets')
    cfg={'kind':'versions','table':'inventory.history','parent':'inventory.service','choices':'inventory.asset',
         'fields':{'value':'asset','start':'started','end':'ended'},'interval_hours':6,'unrestricted_share':1,
         'choice_rules':[{'where':{'family':['optical']},'choice_where':{'kind':['optical_terminal']}},
                         {'where':{'family':['wireless']},'choice_where':{'kind':['radio_gateway']}}]}
    w=World(seed=5,start=date(2026,1,1),end=date(2026,1,5),customers=2,volumes={})
    old=datetime(2020,1,1)
    data={'inventory.service':[{'id':'o','family':'optical','__start':old,'__end':None},
                               {'id':'w','family':'wireless','__start':old,'__end':None}],
          'inventory.asset':[{'id':'ot','kind':'optical_terminal','__start':old,'__end':None},
                             {'id':'rg','kind':'radio_gateway','__start':old,'__end':None}]}
    binding={'behaviors':[cfg]}
    assert validate(spec,binding)==[]
    rows=Behaviors(spec,binding,None).build('inventory.history',data,w,KeyedRandom(5))
    assert rows and all(r['__preset']['asset']=={'o':'ot','w':'rg'}[r['__parent']['id']] for r in rows)
    assert rows==Behaviors(spec,binding,None).build('inventory.history',data,w,KeyedRandom(5))
    data['inventory.asset'][0]['__end']=datetime(2025,1,1)
    rows=Behaviors(spec,binding,None).build('inventory.history',data,w,KeyedRandom(5))
    assert rows and all(r['__parent']['id']=='w' for r in rows)
    cfg['choice_rules'][0]['choice_where']={'missing':['x']}
    assert any('unknown mapped column' in e for e in validate(spec,binding))


def test_exclusive_version_choices_allow_reuse_only_after_the_previous_interval():
    from datetime import datetime
    from telco_synthetic_data_framework.behaviors import Behaviors
    from telco_synthetic_data_framework.generate import KeyedRandom
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    spec=spec_from_ddl('CREATE TABLE ops.service (id STRING PRIMARY KEY); '
        'CREATE TABLE ops.asset (id STRING PRIMARY KEY); '
        'CREATE TABLE ops.history (id STRING PRIMARY KEY, service STRING REFERENCES ops.service(id), '
        'asset STRING REFERENCES ops.asset(id), started TIMESTAMP, ended TIMESTAMP);',name='exclusive_assets')
    cfg={'kind':'versions','table':'ops.history','parent':'ops.service','choices':'ops.asset',
         'fields':{'value':'asset','start':'started','end':'ended'},'include_history':True,
         'exclusive_choices':True}
    at=lambda day:datetime(2026,1,day)
    data={'ops.service':[{'id':'first','__start':at(1),'__end':at(3)},
                         {'id':'overlap','__start':at(2),'__end':at(4)},
                         {'id':'reuse','__start':at(3),'__end':at(5)}],
          'ops.asset':[{'id':'one','__start':datetime(2020,1,1),'__end':None}]}
    w=World(seed=5,start=date(2026,1,1),end=date(2026,1,8),customers=3,volumes={})
    binding={'behaviors':[cfg]}
    assert validate(spec,binding)==[]
    rows=Behaviors(spec,binding,None).build('ops.history',data,w,KeyedRandom(5))
    assert [r['__parent']['id'] for r in rows]==['first','reuse']
    assert rows==Behaviors(spec,binding,None).build('ops.history',data,w,KeyedRandom(5))
    cfg.pop('exclusive_choices')
    shared=Behaviors(spec,binding,None).build('ops.history',data,w,KeyedRandom(5))
    assert len(shared)==3


def test_exclusive_version_choices_handle_ongoing_and_explicit_assignments():
    from datetime import datetime
    from telco_synthetic_data_framework.behaviors import Behaviors
    from telco_synthetic_data_framework.generate import KeyedRandom
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    spec=spec_from_ddl('CREATE TABLE ops.asset (id STRING PRIMARY KEY); '
        'CREATE TABLE ops.service (id STRING PRIMARY KEY, current STRING REFERENCES ops.asset(id)); '
        'CREATE TABLE ops.history (id STRING PRIMARY KEY, service STRING REFERENCES ops.service(id), '
        'asset STRING REFERENCES ops.asset(id), started TIMESTAMP, ended TIMESTAMP);',name='ongoing_assets')
    cfg={'kind':'versions','table':'ops.history','parent':'ops.service','choices':'ops.asset',
         'fields':{'value':'asset','start':'started','end':'ended'},'current_column':'current',
         'exclusive_choices':True}
    old=datetime(2020,1,1)
    data={'ops.service':[{'id':name,'current':'one','__start':old,'__end':None} for name in ['a','b']],
          'ops.asset':[{'id':name,'__start':old,'__end':None} for name in ['one','two']]}
    w=World(seed=5,start=date(2026,1,1),end=date(2026,1,8),customers=2,volumes={})
    binding={'behaviors':[cfg]}
    rows=Behaviors(spec,binding,None).build('ops.history',data,w,KeyedRandom(5))
    assert len(rows)==2 and {r['__preset']['asset'] for r in rows}=={'one','two'}
    cfg['metadata']='assigned'
    for parent in data['ops.service']:parent['__meta']={'assigned':[(old,'one')]}
    with pytest.raises(ValueError,match='exclusive'):
        Behaviors(spec,binding,None).build('ops.history',data,w,KeyedRandom(5))
    cfg['exclusive_choices']='yes'
    assert any('exclusive_choices must be a boolean' in e for e in validate(spec,binding))


def test_version_history_initializes_an_ongoing_entity_at_the_snapshot_boundary():
    from datetime import datetime
    from telco_synthetic_data_framework.behaviors import Behaviors
    from telco_synthetic_data_framework.generate import KeyedRandom
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    spec=spec_from_ddl('CREATE TABLE fleet.holding (id STRING PRIMARY KEY); '
        'CREATE TABLE fleet.asset (id STRING PRIMARY KEY); '
        'CREATE TABLE fleet.assignment (id STRING PRIMARY KEY, holding STRING REFERENCES fleet.holding(id), '
        'asset STRING REFERENCES fleet.asset(id), started TIMESTAMP, ended TIMESTAMP);',name='snapshot_assets')
    cfg={'kind':'versions','table':'fleet.assignment','parent':'fleet.holding','choices':'fleet.asset',
         'fields':{'value':'asset','start':'started','end':'ended'},'exclusive_choices':True,'change_share':1}
    w=World(seed=5,start=date(2026,1,1),end=date(2026,1,8),customers=3,volumes={})
    at=w.end_ts
    data={'fleet.holding':[{'id':'new','__start':at,'__end':None},
                           {'id':'ended','__start':at,'__end':at},
                           {'id':'future','__start':at+timedelta(seconds=1),'__end':None}],
          'fleet.asset':[{'id':'one','__start':datetime(2020,1,1),'__end':None}]}
    rows=Behaviors(spec,{'behaviors':[cfg]},None).build('fleet.assignment',data,w,KeyedRandom(5))
    assert len(rows)==1
    assert rows[0]['__parent']['id']=='new'
    assert rows[0]['__preset']=={'holding':'new','asset':'one','started':at,'ended':None}
