"""Evidence-backed SLA breaches and unposted contractual credit accruals."""
TABLES=[]
COLUMNS={'commercial.sla_violation':[
 'service_quality_measurement_id STRING -> service.service_quality_measurement | Exact daily quality evidence, empty for repair evidence',
 'network_incident_impact_id STRING -> operations.incident_impact | Exact resolved outage evidence, empty for quality evidence',
 'evidence_type STRING nn in(service_quality_measurement,incident_repair) | Source used to evaluate this breach',
 'window_start TIMESTAMP nn | Beginning of the source observation interval',
 'window_end TIMESTAMP nn | Exclusive end of the source observation interval',
 'credit_month DATE nn | Month of the daily quality observation or completed repair',
 'credit_status STRING nn in(accrued,unpriced) | Accrued means calculated and unposted; unpriced means no observed billed basis',
 'credit_basis_amount DECIMAL(12,2) | Observed recurring product charges allocated equally among covered active services in the month',
]}
COLUMN_OVERRIDES={'commercial.sla_violation':{
 'customer_facing_service_id':'customer_facing_service_id STRING nn -> service.customer_facing_service | Exact service covered by the owning customer agreement',
 'credit_amount':'credit_amount DECIMAL(12,2) range(0,10000000) | Calculated unposted credit accrual, empty when unpriced',
 'customer_bill_adjustment_id':'customer_bill_adjustment_id STRING -> billing.adjustment | Posted adjustment reference, empty for this accrual-only recipe',
}}
TABLE_DESCRIPTIONS={'commercial.sla_violation':'One observed daily quality breach or completed outage repair breach, with source evidence and unposted contractual credit accrual.'}
TABLE_CHECKS={'commercial.sla_violation':[
 ('one_sla_evidence','(service_quality_measurement_id is not null and network_incident_impact_id is null) or (service_quality_measurement_id is null and network_incident_impact_id is not null)')
]}
SETTINGS={'commercial.sla_violation':{'table':{'temporal_order':[['period_start','period_end'],['window_start','window_end']]},'columns':{
 'service_quality_measurement_id':{'role':'foreign_key'},'network_incident_impact_id':{'role':'foreign_key'},
 'evidence_type':{'role':'category'},'window_start':{'role':'other'},'window_end':{'role':'other'},
 'credit_month':{'role':'event_date'},'credit_status':{'role':'category'},'credit_basis_amount':{'role':'amount'}}}}
VOLUMES={'commercial.sla_violation':{'rows':0}}
DERIVED={}
# Daily observations and completed repairs are separate breach events. Credits are
# accrued, never posted. Equal CFS allocation and strictest service/month cap are
# explicit scenario choices; no unavailable packet-loss evidence is synthesized.
DERIVED['commercial.sla_violation']='''
WITH months AS (
 SELECT DISTINCT trunc(calendar_date,'MM') month_start,add_months(trunc(calendar_date,'MM'),1) month_stop
 FROM {reference.calendar_date} WHERE calendar_date BETWEEN {start} AND {end}
), coverage AS (
 SELECT s.service_level_agreement_id,s.metric,s.target_value,s.credit_pct_per_breach,s.max_credit_pct_per_month,
 c.customer_facing_service_id,c.product_id,p.billing_account_id,
 greatest(s.valid_from,c.start_date,p.start_date,cast(a.start_date AS TIMESTAMP),ss.valid_from) covered_start,
 least(coalesce(s.valid_to,TIMESTAMP '9999-12-31'),coalesce(c.end_date,TIMESTAMP '9999-12-31'),
       coalesce(p.termination_date,TIMESTAMP '9999-12-31'),
       coalesce(cast(date_add(a.end_date,1) AS TIMESTAMP),TIMESTAMP '9999-12-31')) covered_stop
 FROM {commercial.service_level_agreement} s
 JOIN {commercial.agreement} a ON a.agreement_id=s.agreement_id AND a.agreement_status<>'draft'
 JOIN {service.service_specification} ss ON ss.service_specification_id=s.service_specification_id AND ss.specification_type='customer_facing'
 JOIN {service.customer_facing_service} c ON c.service_specification_id=s.service_specification_id
 AND (s.customer_facing_service_id IS NULL OR s.customer_facing_service_id=c.customer_facing_service_id)
 JOIN {commercial.product} p ON p.product_id=c.product_id AND p.customer_id=a.customer_id
), covered_months AS (
 SELECT DISTINCT c.product_id,c.customer_facing_service_id,m.month_start,m.month_stop
 FROM coverage c JOIN months m ON c.covered_start<cast(m.month_stop AS TIMESTAMP) AND c.covered_stop>cast(m.month_start AS TIMESTAMP)
), service_counts AS (
 SELECT product_id,month_start,count(*) service_count FROM covered_months GROUP BY product_id,month_start
), recurring AS (
 SELECT l.product_id,m.month_start,
 sum(cast(l.amount AS DOUBLE)*(datediff(least(l.period_end,date_sub(m.month_stop,1)),greatest(l.period_start,m.month_start))+1)
     /(datediff(l.period_end,l.period_start)+1)) billed_basis
 FROM {billing.bill_item} l JOIN {billing.customer_bill} b ON b.customer_bill_id=l.customer_bill_id AND b.billing_account_id=l.billing_account_id
 JOIN {commercial.product} p ON p.product_id=l.product_id AND p.billing_account_id=l.billing_account_id
 JOIN months m ON l.period_start<m.month_stop AND l.period_end>=m.month_start
 WHERE l.rate_type='recurring' AND l.amount>0 AND l.period_end>=l.period_start
   AND b.bill_date<date_add({end},1) AND l.charge_date<date_add({end},1)
 GROUP BY l.product_id,m.month_start
), repairs AS (
 SELECT i.*,cast(unix_micros(i.impact_end)-unix_micros(i.impact_start) AS DOUBLE)
              /cast(3600000000 AS DOUBLE) repair_hours
 FROM {operations.incident_impact} i
), observations AS (
 SELECT c.*,q.service_quality_measurement_id,cast(NULL AS STRING) network_incident_impact_id,
 'service_quality_measurement' evidence_type,q.metric_value measured_value,q.window_start,q.window_end,
 q.measure_date period_start,q.measure_date period_end,trunc(q.measure_date,'MM') credit_month,
 concat('Q-',q.service_quality_measurement_id) source_key
 FROM coverage c JOIN {service.service_quality_measurement} q ON q.customer_facing_service_id=c.customer_facing_service_id
 AND ((c.metric='availability_pct' AND q.metric_name='availability' AND q.unit_of_measure='percent')
 OR (c.metric='latency_ms' AND q.metric_name='latency' AND q.unit_of_measure='millisecond'))
 WHERE q.measurement_scope='service' AND q.window_start>=c.covered_start AND q.window_end<=c.covered_stop AND q.window_end>q.window_start
 AND q.measure_date BETWEEN {start} AND {end} AND q.processed_at<cast(date_add({end},1) AS TIMESTAMP)
 AND ((c.metric='availability_pct' AND q.metric_value<c.target_value) OR (c.metric='latency_ms' AND q.metric_value>c.target_value))
 UNION ALL
 SELECT c.*,cast(NULL AS STRING),i.network_incident_impact_id,'incident_repair',
 i.repair_hours,i.impact_start,i.impact_end,
 to_date(i.impact_start),CASE WHEN i.impact_end=cast(to_date(i.impact_end) AS TIMESTAMP) THEN date_sub(to_date(i.impact_end),1) ELSE to_date(i.impact_end) END,trunc(to_date(i.impact_end),'MM'),concat('I-',i.network_incident_impact_id)
 FROM coverage c JOIN repairs i ON i.customer_facing_service_id=c.customer_facing_service_id
 WHERE c.metric='mean_time_to_repair_hours' AND i.impact_type='outage' AND i.impact_end>i.impact_start
 AND i.impact_start>=c.covered_start AND i.impact_end<=c.covered_stop
 AND i.impact_end>=cast({start} AS TIMESTAMP) AND i.impact_end<cast(date_add({end},1) AS TIMESTAMP)
 AND i.repair_hours>c.target_value
), unambiguous AS (
 SELECT *,count(*) OVER (PARTITION BY customer_facing_service_id,metric,source_key) contract_count FROM observations
), priced AS (
 SELECT o.*,r.billed_basis/sc.service_count service_basis,
 count(*) OVER (PARTITION BY o.service_level_agreement_id,o.customer_facing_service_id,o.credit_month) breach_count
 FROM unambiguous o
 LEFT JOIN recurring r ON r.product_id=o.product_id AND r.month_start=o.credit_month
 LEFT JOIN service_counts sc ON sc.product_id=o.product_id AND sc.month_start=o.credit_month
 WHERE o.contract_count=1
), raw_credits AS (
 SELECT *,service_basis*least(coalesce(credit_pct_per_breach,0),coalesce(max_credit_pct_per_month,0)/breach_count)/100.0 raw_credit
 FROM priced
), capped AS (
 SELECT *,sum(raw_credit) OVER (PARTITION BY customer_facing_service_id,credit_month) service_raw,
 min(coalesce(max_credit_pct_per_month,0)) OVER (PARTITION BY customer_facing_service_id,credit_month) service_cap_pct
 FROM raw_credits
)
SELECT concat('SLAE-',service_level_agreement_id,'-',source_key) sla_violation_id,
 service_level_agreement_id,customer_facing_service_id,period_start,period_end,measured_value,
 cast(CASE WHEN service_basis IS NULL THEN NULL WHEN service_raw>0 THEN
 floor(raw_credit*least(1.0,service_basis*service_cap_pct/100.0/service_raw)*100)/100.0 ELSE 0 END AS DECIMAL(12,2)) credit_amount,
 cast(NULL AS STRING) customer_bill_adjustment_id,service_quality_measurement_id,network_incident_impact_id,
 evidence_type,window_start,window_end,credit_month,
 CASE WHEN service_basis IS NULL THEN 'unpriced' ELSE 'accrued' END credit_status,
 cast(service_basis AS DECIMAL(12,2)) credit_basis_amount,
 cast(NULL AS STRING) posting_status,cast(NULL AS TIMESTAMP) posted_at
FROM capped
'''
