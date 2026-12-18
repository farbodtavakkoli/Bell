"""SLA evidence, ownership and accrued-credit conservation without a JVM."""
from copy import deepcopy
from datetime import date,datetime,timedelta
from decimal import Decimal
from pathlib import Path
import calendar
import json
import math
import re
import sqlite3

import pytest
import sqlglot
from sqlglot import exp

ROOT=Path(__file__).resolve().parents[1]

def _day(value):return date.fromisoformat(str(value)[:10])
def _add(value,days):return str(_day(value)+timedelta(days=int(days))) if value is not None else None

def _micros(value):
    if value is None:return None
    delta=datetime.fromisoformat(str(value))-datetime(1970,1,1)
    return (delta.days*86400+delta.seconds)*1000000+delta.microseconds

def run_sla(data, *, end='2026-03-31', cte=None):
    spec=json.loads((ROOT/'examples/sid_telco_template/schema_spec.json').read_text())
    query=spec['generation']['binding']['derived']['commercial.sla_violation']
    query=query.replace('{start}',"DATE '2026-01-01'").replace('{end}',"DATE '"+end+"'")
    query=re.sub(r'\{([\w.]+)\}',lambda m:m[1].replace('.','__'),query)
    tree=sqlglot.parse_one(query,read='spark')
    # Substitute only date primitives for the test backend. Joins, filters,
    # aggregation, window functions and credit expressions remain production SQL.
    def dates(node):
        if isinstance(node,exp.Cast) and str(node.args['to'].this).split('.')[-1] in {'TIMESTAMP','TIMESTAMPTZ'}:
            return exp.Anonymous(this='DATETIME',expressions=[node.this])
        if isinstance(node,exp.TsOrDsAdd):return exp.Anonymous(this='DAY_ADD',expressions=[node.this,node.expression])
        if isinstance(node,exp.DateTrunc):return exp.Anonymous(this='MONTH_START',expressions=[node.this])
        if isinstance(node,exp.StrToUnix):return exp.Anonymous(this='EPOCH',expressions=[node.this])
        return node
    for _ in range(5):tree=tree.transform(dates)
    if cte:
        tree.set('expressions',[exp.Star()]);tree.set('from_',exp.From(this=exp.to_table(cte)))
    db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row
    db.create_function('DAY_ADD',2,_add)
    db.create_function('MONTH_START',1,lambda value:str(_day(value).replace(day=1)) if value else None)
    db.create_function('ADD_MONTHS',2,lambda value,n:str(date(_day(value).year+(_day(value).month-1+int(n))//12,(_day(value).month-1+int(n))%12+1,1)) if value else None)
    db.create_function('EPOCH',1,lambda value:(datetime.fromisoformat(str(value))-datetime(1970,1,1)).total_seconds() if value else None)
    db.create_function('UNIX_MICROS',1,_micros)
    try:
        refs={m[1] for m in re.finditer(r'\{([\w.]+)\}',spec['generation']['binding']['derived']['commercial.sla_violation'])}
        for table in spec['tables']:
            if table['name'] not in refs:continue
            names=[c['name'] for c in table['columns']]
            defs=','.join('"'+c['name']+'" '+('REAL' if c['type'].startswith(('int','double','decimal','long')) else 'TEXT') for c in table['columns'])
            db.execute('CREATE TABLE '+table['name'].replace('.','__')+' ('+defs+')')
            vals=[[str(r[n]) if isinstance(r.get(n),(date,datetime)) else float(r[n]) if isinstance(r.get(n),Decimal) else r.get(n) for n in names] for r in data.get(table['name'],[])]
            if vals:db.executemany('INSERT INTO '+table['name'].replace('.','__')+' VALUES ('+','.join('?' for _ in names)+')',vals)
        return [dict(row) for row in db.execute(tree.sql(dialect='sqlite'))]
    finally:db.close()

def fixture():
    d={'reference.calendar_date':[{'calendar_date':date(2026,m,1)} for m in [1,2,3]],
       'commercial.agreement':[{'agreement_id':'A','customer_id':'C','agreement_status':'active','start_date':'2025-01-01'}],
       'service.service_specification':[{'service_specification_id':'SS','specification_type':'customer_facing','valid_from':'2020-01-01 00:00:00'}],
       'commercial.service_level_agreement':[{'service_level_agreement_id':'SLA','agreement_id':'A','service_specification_id':'SS','metric':'availability_pct','target_value':99.9,'credit_pct_per_breach':10,'max_credit_pct_per_month':25,'valid_from':'2020-01-01 00:00:00'}],
       'commercial.product':[{'product_id':'P','customer_id':'C','billing_account_id':'BA','start_date':'2020-01-01 00:00:00'}],
       'service.customer_facing_service':[{'customer_facing_service_id':'S','product_id':'P','service_specification_id':'SS','start_date':'2020-01-01 00:00:00'}],
       'billing.customer_bill':[{'customer_bill_id':'B','billing_account_id':'BA','bill_date':'2026-02-01'}],
       'billing.bill_item':[{'applied_customer_billing_rate_id':'L','product_id':'P','billing_account_id':'BA','customer_bill_id':'B','rate_type':'recurring','amount':100,'period_start':'2026-01-01','period_end':'2026-01-31','charge_date':'2026-02-01'}],
       'operations.incident_impact':[],'service.service_quality_measurement':[]}
    for i in range(4):
        day=date(2026,1,2+i)
        d['service.service_quality_measurement'].append({'service_quality_measurement_id':'Q'+str(i),'customer_facing_service_id':'S','metric_name':'availability','measurement_scope':'service','unit_of_measure':'percent','metric_value':95+i,'measure_date':str(day),'window_start':str(day)+' 00:00:00','window_end':str(day+timedelta(days=1))+' 00:00:00','processed_at':str(day+timedelta(days=1))+' 00:10:00'})
    return d

def test_observed_values_and_exact_sources_are_preserved_and_credits_capped():
    d=fixture();before=deepcopy(d);rows=run_sla(d)
    assert len(rows)==4 and {r['service_quality_measurement_id'] for r in rows}=={'Q0','Q1','Q2','Q3'}
    assert {r['measured_value'] for r in rows}=={95,96,97,98}
    assert all(r['customer_bill_adjustment_id'] is None and r['credit_status']=='accrued' for r in rows)
    assert sum(r['credit_amount'] for r in rows)==25
    assert d==before

@pytest.mark.parametrize('case',['wrong_customer','resource_spec','wrong_spec','ended_agreement','ended_service','ended_sla','wrong_unit','wrong_metric','late_evidence'])
def test_unrelated_or_unavailable_evidence_cannot_create_breaches(case):
    d=fixture()
    if case=='wrong_customer':d['commercial.product'][0]['customer_id']='OTHER'
    if case=='resource_spec':d['service.service_specification'][0]['specification_type']='resource_facing'
    if case=='wrong_spec':d['commercial.service_level_agreement'][0]['service_specification_id']='OTHER'
    if case=='ended_agreement':d['commercial.agreement'][0]['end_date']='2025-12-31'
    if case=='ended_service':d['service.customer_facing_service'][0]['end_date']='2026-01-01 00:00:00'
    if case=='ended_sla':d['commercial.service_level_agreement'][0]['valid_to']='2026-01-01 00:00:00'
    for q in d['service.service_quality_measurement']:
        if case=='wrong_unit':q['unit_of_measure']='ratio'
        if case=='wrong_metric':q['metric_name']='dropped_call_rate'
        if case=='late_evidence':q['processed_at']='2026-04-01 00:10:00'
    assert run_sla(d)==[]

def test_packet_loss_contract_does_not_relabel_other_metrics():
    d=fixture();d['commercial.service_level_agreement'][0]['metric']='packet_loss_pct'
    assert run_sla(d)==[]

def test_ambiguous_same_metric_contracts_are_not_chosen_arbitrarily():
    d=fixture();d['commercial.service_level_agreement'].append({**d['commercial.service_level_agreement'][0],'service_level_agreement_id':'OTHER'})
    assert run_sla(d)==[]

def test_no_billed_basis_is_unpriced_and_zero_entitlement_is_zero():
    d=fixture();d['billing.bill_item']=[]
    assert all(r['credit_amount'] is None and r['credit_status']=='unpriced' for r in run_sla(d))
    d=fixture();d['commercial.service_level_agreement'][0]['credit_pct_per_breach']=0
    assert all(r['credit_amount']==0 and r['credit_status']=='accrued' for r in run_sla(d))

def test_future_or_other_account_bills_do_not_supply_credit_basis():
    d=fixture();d['billing.customer_bill'][0]['bill_date']='2026-04-01'
    assert all(r['credit_status']=='unpriced' for r in run_sla(d))
    d=fixture();d['billing.bill_item'][0]['billing_account_id']='OTHER'
    assert all(r['credit_status']=='unpriced' for r in run_sla(d))

def test_multiple_services_and_metrics_share_base_and_strictest_cap():
    d=fixture();d['service.customer_facing_service'].append({**d['service.customer_facing_service'][0],'customer_facing_service_id':'T'})
    d['service.service_quality_measurement'] += [{**q,'service_quality_measurement_id':q['service_quality_measurement_id']+'T','customer_facing_service_id':'T'} for q in list(d['service.service_quality_measurement'])]
    d['commercial.service_level_agreement'].append({**d['commercial.service_level_agreement'][0],'service_level_agreement_id':'LAT','metric':'latency_ms','target_value':20,'max_credit_pct_per_month':10})
    d['service.service_quality_measurement'] += [{**q,'service_quality_measurement_id':q['service_quality_measurement_id']+'L','metric_name':'latency','unit_of_measure':'millisecond','metric_value':80} for q in list(d['service.service_quality_measurement'])]
    rows=run_sla(d);assert len(rows)==16
    assert all(r['credit_basis_amount']==50 for r in rows)
    assert sum(r['credit_amount'] for r in rows)<=10
    assert sum(r['credit_amount'] for r in rows)>9.8


def test_only_resolved_same_service_outages_supply_repair_evidence():
    d=fixture();d['commercial.service_level_agreement'][0].update(metric='mean_time_to_repair_hours',target_value=4)
    for i in range(3):d['operations.incident_impact'].append({'network_incident_impact_id':'I'+str(i),'customer_facing_service_id':'S','impact_type':'outage','impact_start':f'2026-01-{10+i:02} 00:00:00','impact_end':f'2026-01-{10+i:02} 08:00:00'})
    d['operations.incident_impact'] += [{'network_incident_impact_id':'OPEN','customer_facing_service_id':'S','impact_type':'outage','impact_start':'2026-01-01 00:00:00'}, {'network_incident_impact_id':'OTHER','customer_facing_service_id':'T','impact_type':'outage','impact_start':'2026-01-10 00:00:00','impact_end':'2026-01-12 00:00:00'}]
    rows=run_sla(d);assert len(rows)==3 and {r['network_incident_impact_id'] for r in rows}=={'I0','I1','I2'}
    assert all(r['measured_value']==8 for r in rows) and sum(r['credit_amount'] for r in rows)<=25


def repair_fixture(start,stop,*,target=0):
    data=fixture()
    data['commercial.service_level_agreement'][0].update(metric='mean_time_to_repair_hours',target_value=target)
    data['operations.incident_impact']=[dict(network_incident_impact_id='SUBSECOND',
        customer_facing_service_id='S',impact_type='outage',impact_start=start,impact_end=stop)]
    return data


@pytest.mark.parametrize('start,stop',[
    ('2026-03-29 16:39:48','2026-03-30 15:05:03.091074'),
    ('2026-02-27 22:08:02.947364','2026-02-28 06:42:05.317868'),
    ('2026-03-10 12:01:25.550882','2026-03-11 06:28:41.966071'),
    ('2026-01-10 00:00:00.999999','2026-01-10 00:00:01'),
])
def test_repair_duration_preserves_public_window_microseconds(start,stop):
    data=repair_fixture(start,stop)
    rows=run_sla(data)
    assert len(rows)==1
    delta=datetime.fromisoformat(stop)-datetime.fromisoformat(start)
    expected=((delta.days*86400+delta.seconds)*1000000+delta.microseconds)/3600000000.0
    assert math.isclose(rows[0]['measured_value'],expected,rel_tol=0,abs_tol=2*math.ulp(expected))
    audit_sla(rows,data)


@pytest.mark.parametrize('microseconds,breaches',[(-1,False),(0,False),(1,True)])
def test_repair_breach_boundary_uses_the_same_microsecond_duration(microseconds,breaches):
    start=datetime(2026,1,10,0,0,0,947364)
    stop=start+timedelta(hours=4,microseconds=microseconds)
    data=repair_fixture(str(start),str(stop),target=4)
    rows=run_sla(data)
    assert bool(rows)==breaches
    if rows:audit_sla(rows,data)


@pytest.mark.parametrize('microseconds',[-1,1])
def test_independent_repair_audit_rejects_one_microsecond_duration_corruption(microseconds):
    data=repair_fixture('2026-02-27 22:08:02.947364','2026-02-28 06:42:05.317868')
    rows=run_sla(data)
    audit_sla(rows,data)
    bad=deepcopy(rows)
    bad[0]['measured_value']+=microseconds/3600000000.0
    with pytest.raises(AssertionError):audit_sla(bad,data)
    audit_sla(rows,data)


def test_sqlite_microsecond_adapter_uses_integer_epoch_arithmetic():
    assert _micros('1970-01-01 00:00:00.000001')==1
    assert _micros('1969-12-31 23:59:59.999999')==-1
    assert _micros('2026-01-01 00:00:00.000001')-_micros('2026-01-01 00:00:00')==1
    assert _micros(None) is None


def test_repair_duration_and_boundary_on_spark(spark):
    """Exercise the production query with timestamp microseconds and DOUBLE division."""
    from pyspark.sql import types as types
    data=repair_fixture('2026-03-29 16:39:48','2026-03-30 15:05:03.091074',target=4)
    intervals=[('2026-03-29 16:39:48','2026-03-30 15:05:03.091074'),
               ('2026-02-27 22:08:02.947364','2026-02-28 06:42:05.317868'),
               ('2026-03-10 12:01:25.550882','2026-03-11 06:28:41.966071'),
               ('2026-01-10 00:00:00.999999','2026-01-10 00:00:01')]
    start=datetime(2026,1,10,0,0,0,947364)
    intervals.extend((str(start),str(start+timedelta(hours=4,microseconds=delta))) for delta in [-1,0,1])
    data['operations.incident_impact']=[dict(network_incident_impact_id='I'+str(i),
        customer_facing_service_id='S',impact_type='outage',impact_start=start,impact_end=stop)
        for i,(start,stop) in enumerate(intervals)]
    spec=json.loads((ROOT/'examples/sid_telco_template/schema_spec.json').read_text())
    query=spec['generation']['binding']['derived']['commercial.sla_violation']
    refs=set(re.findall(r'\{([\w.]+)\}',query))
    views=[]
    try:
        for table in spec['tables']:
            if table['name'] not in refs:continue
            columns=table['columns']
            schema=types.StructType([types.StructField(column['name'],types._parse_datatype_string(column['type']),True)
                                     for column in columns])
            rows=[]
            for source in data.get(table['name'],[]):
                row=[]
                for column in columns:
                    value=source.get(column['name'])
                    if value is not None:
                        if column['type']=='timestamp':value=datetime.fromisoformat(str(value))
                        elif column['type']=='date':value=_day(value)
                        elif column['type']=='double':value=float(value)
                        elif column['type'].startswith('decimal'):value=Decimal(str(value))
                    row.append(value)
                rows.append(tuple(row))
            name='sla_precision__'+table['name'].replace('.','__')
            spark.createDataFrame(rows,schema).createOrReplaceTempView(name)
            views.append(name)
        query=query.replace('{start}',"DATE '2026-01-01'").replace('{end}',"DATE '2026-03-31'")
        query=re.sub(r'\{([\w.]+)\}',lambda match:'`sla_precision__'+match[1].replace('.','__')+'`',query)
        frame=spark.sql(query)
        assert isinstance(frame.schema['measured_value'].dataType,types.DoubleType)
        rows=[row.asDict() for row in frame.collect()]
        assert {row['network_incident_impact_id'] for row in rows}=={'I0','I1','I2','I6'}
        audit_sla(rows,data)
        for row in rows:
            bad=deepcopy(rows)
            next(item for item in bad if item['sla_violation_id']==row['sla_violation_id'])['measured_value']+=1/3600000000.0
            with pytest.raises(AssertionError):audit_sla(bad,data)
    finally:
        for name in views:spark.catalog.dropTempView(name)


def test_equal_to_target_is_not_a_breach_and_order_does_not_matter():
    d=fixture();d['commercial.service_level_agreement'][0]['target_value']=95
    assert run_sla(d)==[]
    d=fixture();first=run_sla(d)
    for rows in d.values():rows.reverse()
    assert sorted(run_sla(d),key=lambda r:r['sla_violation_id'])==sorted(first,key=lambda r:r['sla_violation_id'])


def audit_sla(rows,data):
    """Independent source/ownership and upper-bound checks, without SQL reuse."""
    slas={r['service_level_agreement_id']:r for r in data['commercial.service_level_agreement']}
    agreements={r['agreement_id']:r for r in data['commercial.agreement']}
    services={r['customer_facing_service_id']:r for r in data['service.customer_facing_service']}
    products={r['product_id']:r for r in data['commercial.product']}
    specs={r['service_specification_id']:r for r in data['service.service_specification']}
    quality={r['service_quality_measurement_id']:r for r in data['service.service_quality_measurement']}
    impacts={r['network_incident_impact_id']:r for r in data['operations.incident_impact']}
    bills={r['customer_bill_id']:r for r in data['billing.customer_bill']}
    totals={};basis={}
    assert len({r['sla_violation_id'] for r in rows})==len(rows)
    for row in rows:
        sla=slas[row['service_level_agreement_id']];agreement=agreements[sla['agreement_id']]
        service=services[row['customer_facing_service_id']];product=products[service['product_id']]
        assert product['customer_id']==agreement['customer_id']
        assert service['service_specification_id']==sla['service_specification_id']
        assert sla.get('customer_facing_service_id') in {None,service['customer_facing_service_id']}
        assert specs[sla['service_specification_id']]['specification_type']=='customer_facing'
        start=datetime.fromisoformat(str(row['window_start']));stop=datetime.fromisoformat(str(row['window_end']))
        assert datetime.fromisoformat(str(specs[sla['service_specification_id']]['valid_from']))<=start
        for source,begin,end in [(sla,'valid_from','valid_to'),(service,'start_date','end_date'),(product,'start_date','termination_date')]:
            assert datetime.fromisoformat(str(source[begin]))<=start
            assert source.get(end) is None or datetime.fromisoformat(str(source[end]))>=stop
        assert _day(agreement['start_date'])<=start.date()
        assert agreement.get('end_date') is None or _day(agreement['end_date'])>= (stop-timedelta(microseconds=1)).date()
        assert row['customer_bill_adjustment_id'] is None
        if row['evidence_type']=='service_quality_measurement':
            q=quality[row['service_quality_measurement_id']]
            assert row['network_incident_impact_id'] is None
            assert q['customer_facing_service_id']==service['customer_facing_service_id']
            assert float(row['measured_value'])==float(q['metric_value'])
            assert str(q['window_start'])==str(row['window_start']) and str(q['window_end'])==str(row['window_end'])
            assert (sla['metric'],q['metric_name'],q['unit_of_measure']) in [('availability_pct','availability','percent'),('latency_ms','latency','millisecond')]
        else:
            i=impacts[row['network_incident_impact_id']]
            assert row['service_quality_measurement_id'] is None and sla['metric']=='mean_time_to_repair_hours'
            assert i['impact_type']=='outage' and i['customer_facing_service_id']==service['customer_facing_service_id']
            assert str(i['impact_start'])==str(row['window_start']) and str(i['impact_end'])==str(row['window_end'])
            duration=stop-start
            expected=((duration.days*86400+duration.seconds)*1000000+duration.microseconds)/3600000000.0
            assert math.isclose(float(row['measured_value']),expected,rel_tol=0,abs_tol=2*math.ulp(expected))
        assert (row['measured_value']<sla['target_value'] if sla['metric']=='availability_pct' else row['measured_value']>sla['target_value'])
        month=_day(row['credit_month']);last=date(month.year,month.month,calendar.monthrange(month.year,month.month)[1])
        if row['credit_status']=='unpriced':
            assert row['credit_amount'] is None and row['credit_basis_amount'] is None
            continue
        assert row['credit_status']=='accrued' and row['credit_amount'] is not None and row['credit_amount']>=0
        amount=sum(float(line['amount'])*((min(_day(line['period_end']),last)-max(_day(line['period_start']),month)).days+1)/((_day(line['period_end'])-_day(line['period_start'])).days+1)
           for line in data['billing.bill_item'] if line['product_id']==product['product_id'] and line['rate_type']=='recurring' and line['amount']>0
           and line['billing_account_id']==product['billing_account_id'] and bills[line['customer_bill_id']]['billing_account_id']==product['billing_account_id']
           and _day(line['period_start'])<=last and _day(line['period_end'])>=month
           and _day(bills[line['customer_bill_id']]['bill_date'])<=date(2026,3,31) and _day(line['charge_date'])<=date(2026,3,31))
        covered=set()
        for candidate in services.values():
            if candidate['product_id']!=product['product_id']:continue
            for promise in slas.values():
                a=agreements[promise['agreement_id']];ss=specs[promise['service_specification_id']]
                if a['customer_id']!=product['customer_id'] or promise['service_specification_id']!=candidate['service_specification_id'] or ss['specification_type']!='customer_facing' or a['agreement_status']=='draft' or promise.get('customer_facing_service_id') not in {None,candidate['customer_facing_service_id']}:continue
                starts=[_day(promise['valid_from']),_day(candidate['start_date']),_day(product['start_date']),_day(a['start_date']),_day(ss['valid_from'])]
                ends=[_day(x) for x in [promise.get('valid_to'),candidate.get('end_date'),product.get('termination_date'),a.get('end_date')] if x]
                if max(starts)<=last and (not ends or min(ends)>=month):covered.add(candidate['customer_facing_service_id'])
        service_basis=amount/len(covered)
        assert abs(float(row['credit_basis_amount'])-service_basis)<=.011
        key=(service['customer_facing_service_id'],month)
        totals[key]=totals.get(key,0)+float(row['credit_amount'])
        basis[key]=min(basis.get(key,float('inf')),service_basis*float(sla['max_credit_pct_per_month'] or 0)/100)
    assert all(total<=basis[key]+.001 for key,total in totals.items())
    return {'rows':len(rows),'evidence_and_ownership_violations':0,'credit_cap_violations':0,'posted_adjustments':0}


def test_retired_specification_does_not_end_existing_service_coverage():
    data=fixture()
    data['service.service_specification'][0]['valid_to']='2026-01-01 12:00:00'
    rows=run_sla(data)
    assert len(rows)==4
    assert all(datetime.fromisoformat(r['window_start'])>datetime(2026,1,1,12) for r in rows)
    audit_sla(rows,data)


def test_specification_publication_remains_a_coverage_start_bound():
    data=fixture()
    data['service.service_specification'][0]['valid_from']='2026-01-04 12:00:00'
    rows=run_sla(data)
    assert {r['service_quality_measurement_id'] for r in rows}=={'Q3'}
    audit_sla(rows,data)

@pytest.mark.parametrize('case',['wrong_measurement','wrong_value','unrelated_service','wrong_window','excess_credit','fabricated_posting','priced_null'])
def test_independent_audit_rejects_corrupted_derived_copies(case):
    d=fixture();rows=run_sla(d);audit_sla(rows,d);bad=deepcopy(rows)
    if case=='wrong_measurement':bad[0]['service_quality_measurement_id']='missing'
    if case=='wrong_value':bad[0]['measured_value']=12
    if case=='unrelated_service':bad[0]['customer_facing_service_id']='missing'
    if case=='wrong_window':bad[0]['window_start']='2026-01-01 00:00:00'
    if case=='excess_credit':bad[0]['credit_amount']=1000
    if case=='fabricated_posting':bad[0]['customer_bill_adjustment_id']='unrelated-adjustment'
    if case=='priced_null':bad[0]['credit_amount']=None
    with pytest.raises((AssertionError,KeyError)):audit_sla(bad,d)
    audit_sla(rows,d)


def test_partial_billing_period_is_prorated_without_copying_full_charge():
    d=fixture();d['billing.bill_item'][0].update(period_start='2025-12-16',period_end='2026-01-15',amount=310)
    rows=run_sla(d);assert all(r['credit_basis_amount']==150 for r in rows)
    assert sum(r['credit_amount'] for r in rows)==pytest.approx(37.48)
    audit_sla(rows,d)


def test_midnight_repair_end_preserves_exclusive_interval_and_completion_month():
    d=fixture();d['commercial.service_level_agreement'][0].update(metric='mean_time_to_repair_hours',target_value=4)
    d['operations.incident_impact']=[{'network_incident_impact_id':'M','customer_facing_service_id':'S','impact_type':'outage','impact_start':'2026-01-31 12:00:00','impact_end':'2026-02-01 00:00:00'}]
    row=run_sla(d)[0]
    assert row['period_start']==row['period_end']=='2026-01-31'
    assert row['credit_month']=='2026-02-01' and row['measured_value']==12
    audit_sla([row],d)


def test_explicit_cfs_scope_does_not_expand_to_sibling_service():
    d=fixture();d['commercial.service_level_agreement'][0]['customer_facing_service_id']='T'
    d['service.customer_facing_service'].append({**d['service.customer_facing_service'][0],'customer_facing_service_id':'T'})
    assert run_sla(d)==[]
    d['commercial.service_level_agreement'][0]['customer_facing_service_id']=None
    assert len(run_sla(d))==4


def test_scoped_credit_basis_excludes_uncovered_sibling_services():
    d=fixture();d['commercial.service_level_agreement'][0]['customer_facing_service_id']='S'
    d['service.customer_facing_service'].append({**d['service.customer_facing_service'][0],'customer_facing_service_id':'T'})
    rows=run_sla(d)
    assert all(r['credit_basis_amount']==100 for r in rows)
    audit_sla(rows,d)
