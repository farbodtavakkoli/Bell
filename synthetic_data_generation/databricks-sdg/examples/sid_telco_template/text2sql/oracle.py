"""Independent Python expected answers for the SID SQL correctness suite.

Reads generated public records. Does not execute reference SQL or trust reconciliation labels.
Run from a consuming project with --out outside the framework repository.
"""
from collections import defaultdict
from datetime import datetime, timedelta
import argparse
import json
from pathlib import Path

from telco_synthetic_data_framework.text2sql import dataset_fingerprint


def expected_answers(data, as_of):
    at = datetime.fromisoformat(str(as_of))
    def rows(table): return data[table]
    def index(table, key): return {r[key]: r for r in rows(table)}
    def active(r): return r['valid_from'] <= at and (r['valid_to'] is None or r['valid_to'] > at)
    answers = {}
    def result(name, columns, values): answers[name] = {'columns': columns, 'rows': values}
    def scalar(name, column, value): result(name, [column], [[value]])
    services = index('service.customer_facing_service', 'customer_facing_service_id')
    products = index('commercial.product', 'product_id')
    affected = defaultdict(set)
    for row in rows('operations.incident_impact'):
        affected[row['network_incident_id']].add(row['customer_facing_service_id'])
    result('affected_services', ['network_incident_id', 'services'], [[k, len(v)] for k, v in affected.items()])
    result('affected_customers', ['network_incident_id', 'customers'], [[k, len({products[services[s]['product_id']]['customer_id'] for s in v})] for k, v in affected.items()])
    histories = {r['product_id']: r['product_offering_id'] for r in rows('commercial.product_offering_history') if active(r)}
    prices = {}
    for row in sorted(rows('commercial.product_offering_price'), key=lambda r: (r['valid_from'], r['product_offering_price_id'])):
        if active(row) and row['price_type'] == 'recurring' and row['recurring_period'] == 'month':
            prices[row['product_offering_id']] = float(row['amount'])
    result('revenue_exposure', ['network_incident_id', 'monthly_exposure'], [[k, round(sum(prices.get(histories.get(p), 0) for p in {services[s]['product_id'] for s in v}), 2)] for k, v in affected.items()])
    problems = index('service.service_problem', 'service_problem_id')
    contacts = index('operations.customer_interaction', 'customer_interaction_id')
    degraded = set()
    for c in contacts.values():
        p = problems.get(c['service_problem_id'])
        if p and p['problem_category'] == 'slow_speed' and p['detected_at'] <= c['started_at'] <= p['detected_at']+timedelta(days=7): degraded.add(c['customer_id'])
    scalar('degradation_contacts','customers',len(degraded))
    scalar('linked_tickets','tickets',sum(t['ticket_type']=='technical' and t['customer_interaction_id'] in contacts for t in rows('operations.trouble_ticket')))
    jobs = index('operations.work_order','work_order_id'); actual = defaultdict(list)
    for a in rows('operations.appointment'):
        if a['arrived_at'] is not None and a['appointment_status'] != 'cancelled' and jobs[a['work_order_id']]['work_order_type']=='install': actual[a['work_order_id']].append(a['arrived_at'])
    scalar('installation_visits','visits',sum(map(len,actual.values())))
    scalar('repeat_installs','orders',sum(sum(t <= min(v)+timedelta(days=30) for t in v)>1 for v in actual.values()))
    scalar('cancelled_slots','appointments',sum(a['appointment_status']=='cancelled' and a['arrived_at'] is None for a in rows('operations.appointment')))
    billed = defaultdict(float); line_ratings = defaultdict(set)
    for a in rows('revenue_assurance.usage_charge_allocation'):
        billed[a['rated_usage_id']] += float(a['allocated_amount']);line_ratings[a['applied_customer_billing_rate_id']].add(a['rated_usage_id'])
    missing, pending = [], []
    for r in rows('charging.rating_event'):
        diff=float(r['expected_amount'])-billed[r['rated_usage_id']]
        if diff > .005:
            (missing if r['billing_deadline'] <= at else pending).append(diff)
    scalar('missing_charges','records',len(missing));scalar('missing_amount','amount',round(sum(missing),2));scalar('pending_charges','records',len(pending))
    scalar('included_usage','records',sum(r['rating_reason']=='included' for r in rows('charging.rating_event')))
    scalar('billed_usage','amount',round(sum(billed.values()),2));scalar('aggregated_items','items',sum(len(v)>1 for v in line_ratings.values()))
    tariffs=index('charging.usage_tariff','usage_tariff_id');allowances=defaultdict(float)
    for r in rows('charging.rating_event'): allowances[r['allowance_month'],tariffs[r['usage_tariff_id']]['usage_kind']] += float(r['included_quantity'])
    result('monthly_allowance',['allowance_month','usage_kind','included_quantity'],[[m,k,round(v,4)] for (m,k),v in allowances.items()])
    scalar('slow_broadband','service_days',sum(r['avg_download_mbps']<r['sold_download_mbps']*.8 for r in rows('service.service_performance_daily')))
    for name,table,col in [('location_changes','service.service_location_history','geographic_address_id'),('mobile_movement','service.mobile_serving_association','radio_cell_id')]:
        groups=defaultdict(set)
        for r in rows(table): groups[r['customer_facing_service_id']].add(r[col])
        scalar(name,'services',sum(len(v)>1 for v in groups.values()))
    deliveries=defaultdict(int)
    for r in rows('usage.source_observation'):deliveries[r['usage_id']]+=1
    scalar('duplicate_deliveries','deliveries',sum(v-1 for v in deliveries.values()))
    recommendations=index('ai.recommendation','remediation_recommendation_id');policies=index('policy.policy','automation_policy_id');intents=index('intent.intent','network_intent_id');executions=index('automation.automation_action','remediation_execution_id')
    def policy(e): return policies[recommendations[e['remediation_recommendation_id']]['automation_policy_id']]
    scalar('authorized_actions','actions',sum(policy(e)['policy_mode']=='execute' and policy(e)['allowed_action']==e['action_type'] for e in executions.values()))
    scalar('achieved_objectives','actions',sum(executions[o['remediation_execution_id']]['execution_status']=='succeeded' and o['after_utilization_pct']<=intents[policy(executions[o['remediation_execution_id']])['network_intent_id']]['target_utilization_pct'] for o in rows('intent.intent_outcome')))
    ports=index('network.port','resource_port_id')
    scalar('transport_links','links',sum(ports[l['a_resource_port_id']]['equipment_id'] != ports[l['z_resource_port_id']]['equipment_id'] for l in rows('network.link')))
    return {'suite':'sid_operational_v1','as_of':str(as_of),'dataset_sha256':dataset_fingerprint(data),'answers':answers}


if __name__ == '__main__':
    from telco_synthetic_data_framework.engines import open_engine
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--spec',required=True);parser.add_argument('--as-of',required=True);parser.add_argument('--out',required=True)
    parser.add_argument('--engine',choices=['oss','databricks'],required=True);parser.add_argument('--warehouse');parser.add_argument('--catalog');parser.add_argument('--schema',default='');parser.add_argument('--profile')
    args=parser.parse_args();spec=json.loads(Path(args.spec).read_text())
    engine=open_engine(args.engine,warehouse=args.warehouse,catalog=args.catalog,schema=args.schema,profile=args.profile)
    data={t['name']:engine.rows(f"SELECT * FROM {engine.table_ref(t['name'])}") for t in spec['tables']}
    Path(args.out).write_text(json.dumps(expected_answers(data,args.as_of),indent=2,default=str)+'\n')
