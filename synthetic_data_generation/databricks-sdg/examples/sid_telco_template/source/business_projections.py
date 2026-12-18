"""Commercial, service, operations and charging extensions of the SID inventory.

Operational projections retain their source keys. They neither create another
charge base nor replace the dated Product -> CFS -> RFS -> Resource bridges.
"""

TABLES = []
SETTINGS = {}
VOLUMES = {}
DERIVED = {}
COLUMNS = {}
BEHAVIORS = []
EFFECTS = []


def _add(name, description, columns, sql, temporal=()):
    TABLES.append((name, description, columns))
    roles = {}
    for index, column in enumerate(columns):
        body = column.split('|', 1)[0]
        key = body.split()[0]
        role = ('identifier' if index == 0 else 'foreign_key' if '->' in body
                else 'status' if key.endswith('_status') else 'category' if 'in(' in body
                else 'amount' if 'amount' in key or 'cost' in key
                else 'other')
        roles[key] = {'role': role}
    SETTINGS[name] = {'table': {'temporal_order': list(temporal)}, 'columns': roles}
    first_parent = next(column.split('->', 1)[1].split()[0] for column in columns if '->' in column)
    VOLUMES[name] = {'per': first_parent, 'mean': 0}
    DERIVED[name] = sql.strip()


_add('commercial.lead', 'A party-level sales lead with quote and customer lineage, including unquoted cross-sell leads.', [
    'lead_id STRING nn | Sales lead identifier',
    'party_id STRING nn -> commercial.party | Prospect or existing customer party',
    'customer_id STRING -> commercial.customer | Existing customer for a cross-sell lead',
    'sales_channel_id STRING -> commercial.sales_channel | Channel of the earliest quote',
    'lead_type STRING nn in(new_business,cross_sell) | Prospect acquisition or existing-customer opportunity',
    'lead_status STRING nn in(open,qualified,converted,disqualified) | Current funnel state',
    'created_at TIMESTAMP nn | Lead created before its first quote',
    'qualified_at TIMESTAMP | Earliest quote supporting qualification',
    'source_system STRING nn in(crm) | System holding the sales lead',
], """
WITH customers AS (
 SELECT r.party_id, min(c.customer_id) customer_id, min(c.customer_since) customer_since
 FROM {commercial.customer} c JOIN {commercial.party_role} r USING (party_role_id) GROUP BY r.party_id
), quotes AS (
 SELECT party_id, min(created_at) first_quote_at, min_by(sales_channel_id, concat(cast(created_at AS STRING), quote_id)) sales_channel_id,
 max(CASE WHEN quote_status='accepted' THEN 1 ELSE 0 END) accepted,
 max(CASE WHEN quote_status IN ('approved','pending','in_progress') THEN 1 ELSE 0 END) live_quote
 FROM {commercial.quote} GROUP BY party_id
)
SELECT concat('LEAD-', p.party_id) lead_id, p.party_id, c.customer_id, q.sales_channel_id,
 CASE WHEN c.customer_id IS NULL THEN 'new_business' ELSE 'cross_sell' END lead_type,
 CASE WHEN q.accepted=1 THEN 'converted' WHEN q.live_quote=1 THEN 'qualified'
      WHEN q.first_quote_at IS NOT NULL THEN 'disqualified' ELSE 'open' END lead_status,
 coalesce(q.first_quote_at-interval 14 days, cast(c.customer_since AS TIMESTAMP)) created_at,
 q.first_quote_at qualified_at, 'crm' source_system
FROM {commercial.party} p LEFT JOIN customers c USING (party_id) LEFT JOIN quotes q USING (party_id)
WHERE q.first_quote_at IS NOT NULL OR (c.customer_id IS NOT NULL AND pmod(hash(p.party_id,'lead'),5)=0)
""", [('created_at', 'qualified_at')])

_add('commercial.opportunity', 'A quoted sales opportunity linked to its lead and actual order conversion.', [
    'opportunity_id STRING nn | Opportunity identifier',
    'lead_id STRING nn -> commercial.lead | Originating sales lead',
    'quote_id STRING nn -> commercial.quote | Commercial proposal',
    'product_order_id STRING -> commercial.product_order | First accepted conversion order, when present',
    'opportunity_stage STRING nn in(discovery,proposal,negotiation,won,lost) | Sales stage derived from proposal and order state',
    'expected_monthly_amount DECIMAL(12,2) nn range(0,100000000) | Quoted recurring value',
    'expected_one_time_amount DECIMAL(12,2) nn range(0,100000000) | Quoted one-time value',
    'win_probability DOUBLE nn range(0,1) | Reference scenario probability for the current stage',
    'opened_at TIMESTAMP nn | Proposal creation',
    'expected_close_date DATE | Quote expiry or requested order completion',
    'closed_at TIMESTAMP | Observed successful order time or quote-expiry loss',
], """
WITH orders AS (
 SELECT quote_id, min_by(product_order_id,concat(cast(order_date AS STRING),product_order_id)) product_order_id,
 min(order_date) order_date, min(requested_completion_date) requested_completion_date
 FROM {commercial.product_order} WHERE quote_id IS NOT NULL AND order_status NOT IN ('rejected','cancelled','failed') GROUP BY quote_id
)
SELECT concat('OPP-',q.quote_id) opportunity_id, concat('LEAD-',q.party_id) lead_id, q.quote_id, o.product_order_id,
 CASE WHEN o.product_order_id IS NOT NULL OR q.quote_status='accepted' THEN 'won'
      WHEN q.quote_status IN ('rejected','cancelled','expired') THEN 'lost'
      WHEN q.quote_status='approved' THEN 'negotiation' WHEN q.quote_status='in_progress' THEN 'discovery' ELSE 'proposal' END opportunity_stage,
 coalesce(q.total_monthly_amount,0) expected_monthly_amount, coalesce(q.total_one_time_amount,0) expected_one_time_amount,
 CASE WHEN o.product_order_id IS NOT NULL OR q.quote_status='accepted' THEN 1.0
      WHEN q.quote_status IN ('rejected','cancelled','expired') THEN 0.0 WHEN q.quote_status='approved' THEN 0.75
      WHEN q.quote_status='in_progress' THEN 0.2 ELSE 0.5 END win_probability,
 q.created_at opened_at, coalesce(cast(o.requested_completion_date AS DATE),q.valid_until) expected_close_date,
 CASE WHEN o.order_date IS NOT NULL THEN greatest(q.created_at,o.order_date)
      WHEN q.quote_status='expired' THEN greatest(q.created_at,cast(q.valid_until AS TIMESTAMP)) END closed_at
FROM {commercial.quote} q LEFT JOIN orders o USING (quote_id)
""", [('opened_at', 'closed_at')])

_add('service.service', 'Service inventory supertype. Each row identifies exactly one CFS or RFS without changing subtype grain.', [
    'service_id STRING nn | Namespaced service identity',
    'customer_facing_service_id STRING -> service.customer_facing_service | CFS subtype source, mutually exclusive with RFS',
    'resource_facing_service_id STRING -> service.resource_facing_service | RFS subtype source, mutually exclusive with CFS',
    'service_specification_id STRING nn -> service.service_specification | Declared service specification',
    'service_layer STRING nn in(customer_facing,resource_facing) | Inventory subtype',
    'service_status STRING nn in(feasibility_checked,designed,reserved,inactive,active,terminated) | Source service lifecycle',
    'valid_from TIMESTAMP nn | Service became effective',
    'valid_to TIMESTAMP | Service ceased being effective',
], """
SELECT concat('CFS-',customer_facing_service_id) service_id, customer_facing_service_id,
 cast(NULL AS STRING) resource_facing_service_id, service_specification_id, 'customer_facing' service_layer,
 service_status, start_date valid_from, end_date valid_to FROM {service.customer_facing_service}
UNION ALL
SELECT concat('RFS-',resource_facing_service_id), cast(NULL AS STRING), resource_facing_service_id,
 service_specification_id, 'resource_facing', service_status, start_date, end_date FROM {service.resource_facing_service}
""", [('valid_from', 'valid_to')])

_add('service.service_relationship', 'Effective-dated service realization relationships preserving the explicit CFS/RFS source bridge.', [
    'service_relationship_id STRING nn | Relationship identifier',
    'source_service_id STRING nn -> service.service | Customer-facing service being realized',
    'target_service_id STRING nn -> service.service | Supporting resource-facing service',
    'cfs_rfs_relationship_id STRING nn -> service.cfs_rfs_relationship | Original many-to-many bridge',
    'relationship_type STRING nn in(realized_by) | Directed realization semantics',
    'valid_from TIMESTAMP nn | Relationship effective start',
    'valid_to TIMESTAMP | Relationship effective end',
], """
SELECT concat('REL-',cfs_rfs_relationship_id) service_relationship_id,
 concat('CFS-',customer_facing_service_id) source_service_id, concat('RFS-',resource_facing_service_id) target_service_id,
 cfs_rfs_relationship_id, 'realized_by' relationship_type, valid_from, valid_to FROM {service.cfs_rfs_relationship}
""", [('valid_from', 'valid_to')])

_add('service.service_hierarchy', 'Service decomposition edges. Customer-facing parents are realized by resource-facing children.', [
    'service_hierarchy_id STRING nn | Decomposition edge identifier',
    'parent_service_id STRING nn -> service.service | Parent CFS',
    'child_service_id STRING nn -> service.service | Child RFS',
    'service_relationship_id STRING nn -> service.service_relationship | Realization edge',
    'hierarchy_type STRING nn in(realization) | Hierarchy semantics',
    'hierarchy_depth INT nn range(1,100) | One explicit decomposition step',
    'valid_from TIMESTAMP nn | Edge effective start',
    'valid_to TIMESTAMP | Edge effective end',
], """
SELECT concat('HIER-',service_relationship_id) service_hierarchy_id, source_service_id parent_service_id,
 target_service_id child_service_id, service_relationship_id, 'realization' hierarchy_type, 1 hierarchy_depth,
 valid_from, valid_to FROM {service.service_relationship}
""", [('valid_from', 'valid_to')])

_add('service.service_dependency', 'Dated dependency edges for impact propagation from a supporting RFS to dependent CFSs.', [
    'service_dependency_id STRING nn | Dependency identifier',
    'dependent_service_id STRING nn -> service.service | Service whose delivery depends on the supporting service',
    'supporting_service_id STRING nn -> service.service | Required resource-facing service',
    'service_relationship_id STRING nn -> service.service_relationship | Canonical realization bridge',
    'dependency_type STRING nn in(required_for_delivery) | Direction and business meaning',
    'is_mandatory BOOLEAN nn | Required dependency rather than optional relationship',
    'valid_from TIMESTAMP nn | Dependency effective start',
    'valid_to TIMESTAMP | Dependency effective end',
], """
SELECT concat('DEP-',service_relationship_id) service_dependency_id, source_service_id dependent_service_id,
 target_service_id supporting_service_id, service_relationship_id, 'required_for_delivery' dependency_type,
 true is_mandatory, valid_from, valid_to FROM {service.service_relationship}
""", [('valid_from', 'valid_to')])

_add('service.service_activation_task', 'Three sequenced fulfillment tasks per real service-order item, including incomplete and failed provisioning.', [
    'service_activation_task_id STRING nn | Fulfillment task identifier',
    'service_order_item_id STRING nn -> service.service_order_item | Service-order line being fulfilled',
    'service_id STRING -> service.service | Service created or changed, when identified',
    'task_type STRING nn in(validate,provision,verify) | Fulfillment step',
    'task_sequence INT nn range(1,3) | Step sequence within the item',
    'task_status STRING nn in(pending,in_progress,completed,failed,cancelled) | State consistent with order completion',
    'started_at TIMESTAMP | Step began',
    'completed_at TIMESTAMP | Step ended, when complete or failed',
    'source_event_time TIMESTAMP nn | Order event used to reconstruct task state',
    'ingested_at TIMESTAMP nn | Fulfillment event ingestion',
    'processed_at TIMESTAMP nn | Fulfillment event processing',
], """
WITH base AS (
 SELECT i.service_order_item_id,i.customer_facing_service_id,i.item_status, o.requested_at, greatest(o.requested_at,coalesce(i.completed_at,o.completed_at,o.requested_at)) terminal_at,
 step.task_type, step.task_sequence
 FROM {service.service_order_item} i JOIN {service.service_order} o USING (service_order_id)
 CROSS JOIN (SELECT 'validate' task_type,1 task_sequence UNION ALL SELECT 'provision',2 UNION ALL SELECT 'verify',3) step
), states AS (
 SELECT *, CASE WHEN item_status='completed' THEN 'completed' WHEN item_status='cancelled' THEN 'cancelled'
 WHEN item_status IN ('failed','rejected') THEN CASE WHEN task_sequence=1 THEN 'completed' WHEN task_sequence=2 THEN 'failed' ELSE 'pending' END
 WHEN task_sequence=1 AND item_status IN ('in_progress','partial') THEN 'completed'
 WHEN task_sequence=2 AND item_status='in_progress' THEN 'in_progress' ELSE 'pending' END task_status
 FROM base
), times AS (
 SELECT *, CASE WHEN task_status IN ('completed','failed','in_progress') THEN
 timestamp_micros(unix_micros(requested_at)+cast((unix_micros(terminal_at)-unix_micros(requested_at))*(task_sequence-1)/3 AS BIGINT)) END started_at,
 CASE WHEN task_status IN ('completed','failed') THEN
 timestamp_micros(unix_micros(requested_at)+cast((unix_micros(terminal_at)-unix_micros(requested_at))*task_sequence/3 AS BIGINT)) END completed_at FROM states
)
SELECT concat('TASK-',service_order_item_id,'-',cast(task_sequence AS STRING)) service_activation_task_id,
 service_order_item_id, CASE WHEN customer_facing_service_id IS NOT NULL THEN concat('CFS-',customer_facing_service_id) END service_id,
 task_type, task_sequence, task_status, started_at, completed_at,
 coalesce(completed_at,started_at,requested_at) source_event_time,
 coalesce(completed_at,started_at,requested_at)+interval 1 minute ingested_at,
 coalesce(completed_at,started_at,requested_at)+interval 2 minutes processed_at FROM times
""", [('started_at', 'completed_at'), ('source_event_time', 'ingested_at'), ('ingested_at', 'processed_at')])

_add('service.service_quality_measurement', 'Daily service metrics unpivoted from measured performance, retaining the original service/day grain.', [
    'service_quality_measurement_id STRING nn | Metric observation identifier',
    'service_id STRING nn -> service.service | Observed CFS',
    'customer_facing_service_id STRING nn -> service.customer_facing_service | Original measured service',
    'measure_date DATE nn | Source measurement day',
    'metric_name STRING nn in(download_throughput,latency,availability,dropped_call_rate) | Observed metric',
    'metric_value DOUBLE nn range(0,10000) | Measured value in the declared unit',
    'unit_of_measure STRING nn in(mbps,millisecond,percent,ratio) | Metric unit',
    'threshold_value DOUBLE nn range(0,10000) | Reference service-quality threshold',
    'breach_direction STRING nn in(below,above) | Which direction violates the threshold',
    'is_breached BOOLEAN nn | Measurement crosses its declared threshold',
    'window_start TIMESTAMP nn | Observation window start',
    'window_end TIMESTAMP nn | Observation window end',
    'event_time TIMESTAMP nn | Aggregate window completed',
    'ingested_at TIMESTAMP nn | Telemetry aggregate ingestion',
    'processed_at TIMESTAMP nn | Telemetry aggregate processing',
], """
WITH metrics AS (
 SELECT p.customer_facing_service_id,p.measure_date,metric.*
 FROM {service.service_performance_daily} p
 LATERAL VIEW inline(array(
 named_struct('metric_name','download_throughput','metric_value',cast(p.avg_download_mbps AS DOUBLE),'unit_of_measure','mbps',
              'threshold_value',cast(p.sold_download_mbps*0.7 AS DOUBLE),'breach_direction','below'),
 named_struct('metric_name','latency','metric_value',cast(p.avg_latency_ms AS DOUBLE),'unit_of_measure','millisecond',
              'threshold_value',cast(100 AS DOUBLE),'breach_direction','above'),
 named_struct('metric_name','availability','metric_value',cast(p.availability_pct AS DOUBLE),'unit_of_measure','percent',
              'threshold_value',cast(99 AS DOUBLE),'breach_direction','below'),
 named_struct('metric_name','dropped_call_rate','metric_value',cast(p.dropped_call_rate AS DOUBLE),'unit_of_measure','ratio',
              'threshold_value',cast(0.02 AS DOUBLE),'breach_direction','above')
 )) metric
)
SELECT concat('QUALITY-',customer_facing_service_id,'-',cast(measure_date AS STRING),'-',metric_name) service_quality_measurement_id,
 concat('CFS-',customer_facing_service_id) service_id,customer_facing_service_id,measure_date,metric_name,metric_value,unit_of_measure,
 threshold_value,breach_direction,CASE WHEN breach_direction='below' THEN metric_value<threshold_value ELSE metric_value>threshold_value END is_breached,
 cast(measure_date AS TIMESTAMP) window_start,cast(measure_date+1 AS TIMESTAMP) window_end,
 cast(measure_date+1 AS TIMESTAMP) event_time,cast(measure_date+1 AS TIMESTAMP)+interval 5 minutes ingested_at,
 cast(measure_date+1 AS TIMESTAMP)+interval 10 minutes processed_at
FROM metrics WHERE metric_value IS NOT NULL AND threshold_value IS NOT NULL
""", [('window_start', 'window_end'), ('event_time', 'ingested_at'), ('ingested_at', 'processed_at')])

_add('service.service_degradation_event', 'Recorded quality breaches and source service problems, with optional measured and incident evidence.', [
    'service_degradation_event_id STRING nn | Degradation event identifier',
    'service_id STRING nn -> service.service | Affected customer-facing service',
    'customer_facing_service_id STRING nn -> service.customer_facing_service | Service source identity',
    'service_quality_measurement_id STRING -> service.service_quality_measurement | Breached measurement, when observed',
    'service_problem_id STRING -> service.service_problem | Correlated source service problem',
    'network_incident_id STRING -> operations.incident | Underlying incident, when known',
    'event_type STRING nn in(measured_threshold,service_problem) | Source of the degradation',
    'impact_level STRING nn in(critical,major,minor) | Observed or source impact',
    'detected_at TIMESTAMP nn | Detection event time',
    'resolved_at TIMESTAMP | Resolution or end of the observed daily breach window',
    'ingested_at TIMESTAMP nn | Event arrival',
    'processed_at TIMESTAMP nn | Event processing',
], """
WITH problem_day AS (
 SELECT customer_facing_service_id,cast(detected_at AS DATE) measure_date,
 min_by(service_problem_id,concat(cast(detected_at AS STRING),service_problem_id)) service_problem_id
 FROM {service.service_problem} WHERE customer_facing_service_id IS NOT NULL GROUP BY 1,2
), breaches AS (
 SELECT q.*,p.service_problem_id,p.network_incident_id,p.impact_level,p.resolved_at
 FROM {service.service_quality_measurement} q LEFT JOIN problem_day d
 ON q.customer_facing_service_id=d.customer_facing_service_id AND q.measure_date=d.measure_date
 LEFT JOIN {service.service_problem} p ON p.service_problem_id=d.service_problem_id WHERE q.is_breached
)
SELECT concat('DEG-',service_quality_measurement_id) service_degradation_event_id,service_id,customer_facing_service_id,
 service_quality_measurement_id,service_problem_id,network_incident_id,'measured_threshold' event_type,
 coalesce(impact_level,CASE WHEN metric_name='availability' AND metric_value<90 THEN 'critical'
 WHEN metric_name='download_throughput' AND metric_value<threshold_value/2 THEN 'major' ELSE 'minor' END) impact_level,
 event_time detected_at,CASE WHEN resolved_at>=event_time THEN resolved_at ELSE window_end END resolved_at,
 ingested_at,processed_at FROM breaches
UNION ALL
SELECT concat('DEG-PROBLEM-',p.service_problem_id),concat('CFS-',p.customer_facing_service_id),p.customer_facing_service_id,
 cast(NULL AS STRING),p.service_problem_id,p.network_incident_id,'service_problem',p.impact_level,p.detected_at,p.resolved_at,
 p.detected_at+interval 2 minutes,p.detected_at+interval 3 minutes FROM {service.service_problem} p
WHERE p.customer_facing_service_id IS NOT NULL AND NOT EXISTS (
 SELECT 1 FROM {service.service_quality_measurement} q WHERE q.customer_facing_service_id=p.customer_facing_service_id
 AND q.measure_date=cast(p.detected_at AS DATE) AND q.is_breached)
""", [('detected_at', 'resolved_at'), ('detected_at', 'ingested_at'), ('ingested_at', 'processed_at')])

_add('operations.major_incident', 'Major-incident management overlay for severity-one/two incidents and large customer-impact events.', [
    'major_incident_id STRING nn | Major-incident management identifier',
    'network_incident_id STRING nn -> operations.incident | Managed network incident',
    'major_incident_status STRING nn in(in_progress,resolved) | Response state',
    'declared_at TIMESTAMP nn | Incident declared major',
    'resolved_at TIMESTAMP | Incident resolved',
    'customers_affected INT nn range(0,100000000) | Source impact estimate',
    'communications_priority STRING nn in(urgent,high) | Operational communication priority',
], """
SELECT concat('MAJOR-',network_incident_id) major_incident_id,network_incident_id,
 CASE WHEN resolved_at IS NULL THEN 'in_progress' ELSE 'resolved' END major_incident_status,
 started_at declared_at,resolved_at,coalesce(customers_affected,0) customers_affected,
 CASE WHEN severity='sev1' THEN 'urgent' ELSE 'high' END communications_priority
FROM {operations.incident} WHERE severity IN ('sev1','sev2') OR customers_affected>=100
""", [('declared_at', 'resolved_at')])

_add('operations.root_cause', 'Root-cause assessments retaining incident category and the date evidence became available.', [
    'root_cause_id STRING nn | Root-cause assessment identifier',
    'network_incident_id STRING nn -> operations.incident | Incident investigated',
    'root_cause_category STRING nn in(power,fiber_cut,equipment,software,weather,third_party) | Recorded cause category',
    'assessment_status STRING nn in(suspected,confirmed) | Confirmation follows incident resolution',
    'identified_at TIMESTAMP nn | Assessment event time',
    'evidence_reference STRING nn | Source record supporting the assessment',
], """
SELECT concat('CAUSE-',network_incident_id) root_cause_id,network_incident_id,root_cause_category,
 CASE WHEN resolved_at IS NULL THEN 'suspected' ELSE 'confirmed' END assessment_status,
 coalesce(resolved_at,started_at) identified_at,concat('operations.incident/',network_incident_id) evidence_reference
FROM {operations.incident} WHERE root_cause_category IS NOT NULL
""")

_add('operations.problem', 'Problem-management investigation tied to incident and explicit root-cause evidence.', [
    'problem_id STRING nn | Problem-management identifier',
    'network_incident_id STRING nn -> operations.incident | Incident triggering investigation',
    'major_incident_id STRING -> operations.major_incident | Major response process, when applicable',
    'root_cause_id STRING nn -> operations.root_cause | Current cause assessment',
    'problem_status STRING nn in(investigating,known_error,resolved) | Investigation state',
    'opened_at TIMESTAMP nn | Investigation opened',
    'resolved_at TIMESTAMP | Network recovery recorded',
    'permanent_fix_required BOOLEAN nn | Equipment, software or fiber defects require follow-up',
], """
SELECT concat('PROBLEM-',i.network_incident_id) problem_id,i.network_incident_id,m.major_incident_id,c.root_cause_id,
 CASE WHEN i.resolved_at IS NULL THEN 'investigating'
 WHEN i.root_cause_category IN ('equipment','software','fiber_cut') THEN 'known_error' ELSE 'resolved' END problem_status,
 i.started_at opened_at,i.resolved_at,i.root_cause_category IN ('equipment','software','fiber_cut') permanent_fix_required
FROM {operations.incident} i JOIN {operations.root_cause} c USING (network_incident_id)
LEFT JOIN {operations.major_incident} m USING (network_incident_id)
""", [('opened_at', 'resolved_at')])

_add('operations.field_visit', 'Actual technician attendance linked to an appointment and work order. Unattended appointments are excluded.', [
    'field_visit_id STRING nn | Attendance event identifier',
    'appointment_id STRING nn -> operations.appointment | Appointment attended',
    'work_order_id STRING nn -> operations.work_order | Field work performed',
    'technician_id STRING -> operations.technician | Attending technician, when recorded',
    'customer_facing_service_id STRING -> service.customer_facing_service | Service receiving field work',
    'geographic_address_id STRING -> reference.geographic_address | Customer premises visited',
    'cell_site_id STRING -> network.site | Network location visited',
    'visit_type STRING nn in(install,repair,disconnect,equipment_swap,site_maintenance) | Source work classification',
    'visit_outcome STRING nn in(completed,repeat_required,no_access,parts_missing,incomplete) | Attendance outcome',
    'arrived_at TIMESTAMP nn | Recorded actual arrival',
    'departed_at TIMESTAMP | Scenario attendance end inferred from labor duration',
    'labor_minutes INT nn range(0,1440) | Scenario attendance duration for costing',
    'dispatch_cost DECIMAL(12,2) nn range(0,100000) | Dispatch cost in USD',
    'labor_cost DECIMAL(12,2) nn range(0,100000) | Labor cost in USD at the reference hourly rate',
    'source_event_time TIMESTAMP nn | Attendance source event',
    'ingested_at TIMESTAMP nn | Attendance arrival in operations',
    'processed_at TIMESTAMP nn | Attendance processed',
], """
WITH attended AS (
 SELECT a.*,w.customer_facing_service_id,w.geographic_address_id,w.cell_site_id,w.work_order_type,w.outcome_code,
 CASE WHEN a.appointment_status='completed' THEN 45+pmod(hash(a.appointment_id,'labor'),91) ELSE 15+pmod(hash(a.appointment_id,'labor'),31) END labor_minutes
 FROM {operations.appointment} a JOIN {operations.work_order} w USING (work_order_id) WHERE a.arrived_at IS NOT NULL
)
SELECT concat('VISIT-',appointment_id) field_visit_id,appointment_id,work_order_id,technician_id,
 customer_facing_service_id,geographic_address_id,cell_site_id,work_order_type visit_type,
 CASE WHEN appointment_status='completed' THEN 'completed'
 WHEN outcome_code IN ('customer_not_home','access_denied') THEN 'no_access'
 WHEN outcome_code='parts_missing' THEN 'parts_missing'
 WHEN appointment_status='failed' AND outcome_code='repeat_visit_needed' THEN 'repeat_required' ELSE 'incomplete' END visit_outcome,
 arrived_at,CASE WHEN appointment_status='completed' THEN timestamp_seconds(unix_timestamp(arrived_at)+labor_minutes*60) END departed_at,
 labor_minutes,cast(95 AS DECIMAL(12,2)) dispatch_cost,cast(round(labor_minutes*65.0/60,2) AS DECIMAL(12,2)) labor_cost,
 arrived_at source_event_time,arrived_at+interval 5 minutes ingested_at,arrived_at+interval 7 minutes processed_at FROM attended
""", [('arrived_at', 'departed_at'), ('source_event_time', 'ingested_at'), ('ingested_at', 'processed_at')])

_add('usage.usage_record', 'Canonical mediated usage identity across source families. Daily broadband rows remain aggregates, not invented sessions.', [
    'usage_record_id STRING nn | Source-family-qualified canonical usage identity',
    'customer_facing_service_id STRING nn -> service.customer_facing_service | Service producing usage',
    'product_id STRING nn -> commercial.product | Product realizing that service',
    'rated_usage_id STRING -> charging.rating_event | Calculation for this canonical event, null when not rated',
    'customer_id STRING nn -> commercial.customer | Owning customer',
    'source_kind STRING nn in(mobile,roaming,fixed_voice,broadband) | Operational source family',
    'source_record_key STRING nn | Native source record identifier or broadband service/day key',
    'mobile_usage_id STRING -> usage.mobile_usage_record | Canonical home-network source',
    'roaming_usage_id STRING -> usage.roaming_usage_record | Canonical roaming source',
    'fixed_voice_usage_id STRING -> usage.fixed_voice_usage_record | Canonical fixed-voice source',
    'broadband_usage_date DATE | Broadband aggregate day paired with the service key',
    'usage_type STRING nn in(voice,sms,mms,data,broadband_daily) | Usage semantics and grain',
    'usage_status STRING nn in(received,rejected,recycled,guided,rated,rerated,billed) | Mediation status',
    'duration_seconds INT nn range(0,86400) | Session or call length, zero for daily aggregates and messages',
    'data_volume_mb DOUBLE nn range(0,1000000000000) | Source volume converted to MB, including both broadband directions',
    'event_time TIMESTAMP nn | Source business event time',
    'arrival_time TIMESTAMP nn | First observed source arrival or rating availability',
    'processed_time TIMESTAMP nn | Processing after source arrival',
], """
WITH arrivals AS (
 SELECT usage_id,min(arrival_time) arrival_time,min(processed_time) processed_time FROM {usage.source_observation} GROUP BY usage_id
), ratings AS (
 SELECT source_kind,coalesce(mobile_usage_id,roaming_usage_id,fixed_voice_usage_id,
 concat(broadband_service_id,'|',cast(broadband_usage_date AS STRING))) source_record_key,min(rated_at) rated_at,
 min_by(rated_usage_id,concat(cast(rated_at AS STRING),rated_usage_id)) rated_usage_id
 FROM {charging.rating_event} GROUP BY 1,2
), source AS (
 SELECT 'mobile' source_kind,u.usage_id source_record_key,u.customer_facing_service_id,u.usage_id mobile_usage_id,
 cast(NULL AS STRING) roaming_usage_id,cast(NULL AS STRING) fixed_voice_usage_id,cast(NULL AS DATE) broadband_usage_date,
 u.usage_type,u.usage_status,coalesce(u.duration_seconds,0) duration_seconds,coalesce(u.data_volume_mb,0) data_volume_mb,
 u.usage_start event_time,a.arrival_time,a.processed_time FROM {usage.mobile_usage_record} u LEFT JOIN arrivals a USING (usage_id)
 UNION ALL
 SELECT 'roaming',usage_id,customer_facing_service_id,cast(NULL AS STRING),usage_id,cast(NULL AS STRING),cast(NULL AS DATE),
 usage_type,'rated',coalesce(duration_seconds,0),coalesce(data_volume_mb,0),usage_start,cast(NULL AS TIMESTAMP),cast(NULL AS TIMESTAMP) FROM {usage.roaming_usage_record}
 UNION ALL
 SELECT 'fixed_voice',usage_id,customer_facing_service_id,cast(NULL AS STRING),cast(NULL AS STRING),usage_id,cast(NULL AS DATE),
 'voice','rated',duration_seconds,cast(0 AS DOUBLE),usage_start,cast(NULL AS TIMESTAMP),cast(NULL AS TIMESTAMP) FROM {usage.fixed_voice_usage_record}
 UNION ALL
 SELECT 'broadband',concat(customer_facing_service_id,'|',cast(usage_date AS STRING)),customer_facing_service_id,
 cast(NULL AS STRING),cast(NULL AS STRING),cast(NULL AS STRING),usage_date,'broadband_daily','rated',0,
 (download_gb+upload_gb)*1024,cast(usage_date AS TIMESTAMP),cast(NULL AS TIMESTAMP),cast(NULL AS TIMESTAMP) FROM {usage.broadband_usage_daily}
)
SELECT concat(u.source_kind,'|',u.source_record_key) usage_record_id,u.customer_facing_service_id,s.product_id,r.rated_usage_id,p.customer_id,
 u.source_kind,u.source_record_key,u.mobile_usage_id,u.roaming_usage_id,u.fixed_voice_usage_id,u.broadband_usage_date,
 u.usage_type,u.usage_status,u.duration_seconds,u.data_volume_mb,u.event_time,
 greatest(u.event_time,coalesce(u.arrival_time,r.rated_at,u.event_time+interval 1 minute)) arrival_time,
 greatest(u.event_time,coalesce(u.arrival_time,r.rated_at,u.event_time+interval 1 minute),
 coalesce(u.processed_time,r.rated_at,u.event_time+interval 2 minutes)) processed_time
FROM source u JOIN {service.customer_facing_service} s USING (customer_facing_service_id)
JOIN {commercial.product} p USING (product_id) LEFT JOIN ratings r
 ON r.source_kind=u.source_kind AND r.source_record_key=u.source_record_key
""", [('event_time', 'arrival_time'), ('arrival_time', 'processed_time')])

_add('usage.data_session', 'Individual mobile and roaming data-session detail. Broadband daily aggregates are intentionally excluded.', [
    'data_session_id STRING nn | Data-session detail identifier',
    'usage_record_id STRING nn -> usage.usage_record | Canonical usage event',
    'radio_cell_id STRING -> network.radio_cell | Serving cell for home-network sessions',
    'sim_card_id STRING -> network.sim | SIM for home-network sessions',
    'session_start TIMESTAMP nn | Session event time',
    'session_end TIMESTAMP nn | Session end from source duration',
    'total_volume_mb DOUBLE nn range(0,1000000) | Source session volume',
    'is_roaming BOOLEAN nn | Session on a visited network',
], """
SELECT concat('DATA-',u.usage_record_id) data_session_id,u.usage_record_id,m.radio_cell_id,m.sim_card_id,
 u.event_time session_start,timestamp_micros(unix_micros(u.event_time) + CAST(u.duration_seconds AS BIGINT) * 1000000) session_end,
 u.data_volume_mb total_volume_mb,u.source_kind='roaming' is_roaming
FROM {usage.usage_record} u LEFT JOIN {usage.mobile_usage_record} m ON m.usage_id=u.mobile_usage_id
WHERE u.usage_type='data' AND u.source_kind IN ('mobile','roaming')
""", [('session_start', 'session_end')])

_add('usage.voice_call_detail', 'Voice call detail across mobile, fixed and roaming sources with retained source-specific destination semantics.', [
    'voice_call_detail_id STRING nn | Voice detail identifier',
    'usage_record_id STRING nn -> usage.usage_record | Canonical usage event',
    'call_start TIMESTAMP nn | Call event time',
    'call_end TIMESTAMP nn | Call end from source duration',
    'duration_seconds INT nn range(0,86400) | Call duration',
    'destination_type STRING | Original mobile destination or fixed call classification',
    'called_country_code STRING | Known destination country for fixed calls',
    'is_roaming BOOLEAN nn | Call on a visited network',
], """
SELECT concat('CALL-',u.usage_record_id) voice_call_detail_id,u.usage_record_id,u.event_time call_start,
 timestamp_micros(unix_micros(u.event_time) + CAST(u.duration_seconds AS BIGINT) * 1000000) call_end,u.duration_seconds,
 coalesce(m.destination_type,f.call_type) destination_type,f.called_country_code,u.source_kind='roaming' is_roaming
FROM {usage.usage_record} u LEFT JOIN {usage.mobile_usage_record} m ON m.usage_id=u.mobile_usage_id
LEFT JOIN {usage.fixed_voice_usage_record} f ON f.usage_id=u.fixed_voice_usage_id WHERE u.usage_type='voice'
""", [('call_start', 'call_end')])

_add('usage.message_detail', 'SMS and MMS detail with one row per canonical message record.', [
    'message_detail_id STRING nn | Message detail identifier',
    'usage_record_id STRING nn -> usage.usage_record | Canonical source usage',
    'message_type STRING nn in(sms,mms) | Message technology',
    'sent_at TIMESTAMP nn | Source message event time',
    'destination_type STRING | Source destination classification, when known',
    'message_count INT nn range(1,2) | One message per source event',
    'is_roaming BOOLEAN nn | Message on a visited network',
], """
SELECT concat('MSG-',u.usage_record_id) message_detail_id,u.usage_record_id,u.usage_type message_type,
 u.event_time sent_at,m.destination_type,1 message_count,u.source_kind='roaming' is_roaming
FROM {usage.usage_record} u LEFT JOIN {usage.mobile_usage_record} m ON m.usage_id=u.mobile_usage_id
WHERE u.usage_type IN ('sms','mms')
""")

_add('usage.roaming_event', 'Usage-level roaming events with visited operator, country and wholesale charge evidence.', [
    'roaming_event_id STRING nn | Roaming event identifier',
    'usage_record_id STRING nn -> usage.usage_record | Canonical roaming usage',
    'roaming_usage_id STRING nn -> usage.roaming_usage_record | Original roaming source',
    'visited_partner_id STRING nn -> commercial.partner | Visited operator',
    'visited_country_code STRING nn | ISO country of visited network',
    'event_type STRING nn in(voice,sms,data) | Roaming usage category',
    'event_time TIMESTAMP nn | Source usage event time',
    'wholesale_charge DECIMAL(12,2) nn range(0,100000) | Source wholesale charge in USD',
    'arrival_time TIMESTAMP nn | First mediated availability',
    'processed_time TIMESTAMP nn | Processing availability',
], """
SELECT concat('ROAM-',u.usage_record_id) roaming_event_id,u.usage_record_id,r.usage_id roaming_usage_id,
 r.visited_partner_id,r.visited_country_code,r.usage_type event_type,u.event_time,
 coalesce(r.wholesale_charge,0) wholesale_charge,u.arrival_time,u.processed_time
FROM {usage.usage_record} u JOIN {usage.roaming_usage_record} r ON r.usage_id=u.roaming_usage_id
WHERE u.source_kind='roaming'
""", [('event_time', 'arrival_time'), ('arrival_time', 'processed_time')])

_add('charging.balance_transaction', 'Prepaid credits and usage debits in native balance units, with an explicitly inferred opening entry reconciling the source snapshot.', [
    'balance_transaction_id STRING nn | Ledger transaction identifier',
    'prepay_balance_id STRING nn -> charging.balance | Balance affected',
    'balance_top_up_id STRING -> charging.balance_top_up | Confirmed credit source, when applicable',
    'rated_usage_id STRING -> charging.rating_event | Usage debit source, when applicable',
    'transaction_type STRING nn in(top_up,usage_debit,opening_reconciliation) | Ledger entry semantics',
    'signed_amount DECIMAL(18,4) nn range(-1000000000000,1000000000000) | Positive credit or negative debit in native balance units',
    'unit_of_measure STRING nn in(usd,gb,minute,message) | Native balance unit, never summed across units',
    'event_time TIMESTAMP nn | Credit, debit or inferred opening event time',
    'is_inferred BOOLEAN nn | Only opening reconciliation is inferred rather than a source transaction',
], """
WITH debit_matches AS (
 SELECT b.prepay_balance_id,b.unit_of_measure,r.rated_usage_id,r.usage_start,
 CASE WHEN b.unit_of_measure='usd' THEN r.expected_amount ELSE r.quantity END debit_amount,
 row_number() OVER (PARTITION BY r.rated_usage_id,b.balance_type ORDER BY b.valid_from DESC,b.prepay_balance_id) pick
 FROM {charging.rating_event} r JOIN {charging.usage_tariff} t USING (usage_tariff_id)
 JOIN {charging.balance} b ON b.product_id=r.product_id
 AND (b.unit_of_measure='usd' OR b.unit_of_measure=t.unit_of_measure)
 AND b.valid_from<=r.usage_start AND (b.valid_to IS NULL OR b.valid_to>r.usage_start)
 WHERE r.rating_reason<>'rejected'
), activity AS (
 SELECT concat('TOPUP-',t.balance_top_up_id) balance_transaction_id,b.prepay_balance_id,t.balance_top_up_id,
 cast(NULL AS STRING) rated_usage_id,'top_up' transaction_type,cast(t.amount AS DECIMAL(18,4)) signed_amount,
 b.unit_of_measure,t.requested_at event_time,false is_inferred
 FROM {charging.balance_top_up} t JOIN {charging.balance} b USING (prepay_balance_id)
 WHERE t.top_up_status='confirmed'
 UNION ALL
 SELECT concat('DEBIT-',prepay_balance_id,'-',rated_usage_id),prepay_balance_id,cast(NULL AS STRING),rated_usage_id,
 'usage_debit',cast(-debit_amount AS DECIMAL(18,4)),unit_of_measure,usage_start,false
 FROM debit_matches WHERE pick=1 AND debit_amount>0
), totals AS (
 SELECT prepay_balance_id,sum(signed_amount) signed_total,min(event_time) first_event_time FROM activity GROUP BY prepay_balance_id
)
SELECT * FROM activity
UNION ALL
SELECT concat('OPENING-',b.prepay_balance_id),b.prepay_balance_id,cast(NULL AS STRING),cast(NULL AS STRING),'opening_reconciliation',
 cast(b.remaining_amount-coalesce(t.signed_total,0) AS DECIMAL(18,4)),b.unit_of_measure,
 least(b.valid_from,coalesce(t.first_event_time,b.valid_from)),true
FROM {charging.balance} b LEFT JOIN totals t USING (prepay_balance_id)
""")

_add('revenue_assurance.leakage_case', 'Detected missing-charge cases backed by reconciliation results, canonical usage and actual rating evidence.', [
    'leakage_case_id STRING nn | Revenue leakage case identifier',
    'usage_reconciliation_id STRING nn -> revenue_assurance.reconciliation_result | Independent expected-versus-billed result',
    'rated_usage_id STRING nn -> charging.rating_event | Rated source usage',
    'usage_record_id STRING nn -> usage.usage_record | Canonical mediated usage identity',
    'product_id STRING nn -> commercial.product | Revenue-bearing product',
    'billing_account_id STRING nn -> commercial.billing_account | Account exposed to missed billing',
    'leakage_type STRING nn in(missing_usage_charge) | Evidence-backed leakage category',
    'case_status STRING nn in(open) | Detected cases have no invented recovery',
    'severity STRING nn in(low,medium,high) | Financial triage based on outstanding amount',
    'expected_amount DECIMAL(12,2) nn range(0,1000000) | Rated amount expected',
    'billed_amount DECIMAL(12,2) nn range(0,1000000) | Actual amount allocated',
    'leakage_amount DECIMAL(12,2) nn range(0,1000000) | Unbilled source amount',
    'detected_at TIMESTAMP nn | Reconciliation detection snapshot',
], """
SELECT concat('LEAK-',c.usage_reconciliation_id) leakage_case_id,c.usage_reconciliation_id,r.rated_usage_id,
 concat(r.source_kind,'|',coalesce(r.mobile_usage_id,r.roaming_usage_id,r.fixed_voice_usage_id,
 concat(r.broadband_service_id,'|',cast(r.broadband_usage_date AS STRING)))) usage_record_id,
 r.product_id,r.billing_account_id,'missing_usage_charge' leakage_type,'open' case_status,
 CASE WHEN c.unbilled_amount>=100 THEN 'high' WHEN c.unbilled_amount>=10 THEN 'medium' ELSE 'low' END severity,
 c.expected_amount,c.billed_amount,c.unbilled_amount leakage_amount,c.as_of detected_at
FROM {revenue_assurance.reconciliation_result} c JOIN {charging.rating_event} r USING (rated_usage_id)
WHERE c.reconciliation_status='missing_charge' AND c.unbilled_amount>0
""")

# Composite source keys preserve observation grain and broadband source identity.
TABLE_FOREIGN_KEYS = {
    'service.service_quality_measurement': [
        (['customer_facing_service_id', 'measure_date'], 'service.service_performance_daily',
         ['customer_facing_service_id', 'measure_date'])],
    'usage.usage_record': [
        (['customer_facing_service_id', 'broadband_usage_date'], 'usage.broadband_usage_daily',
         ['customer_facing_service_id', 'usage_date'])],
}
TABLE_CHECKS = {
    'service.service': [
        ('subtype_present', 'customer_facing_service_id is not null or resource_facing_service_id is not null'),
        ('subtype_exclusive', 'customer_facing_service_id is null or resource_facing_service_id is null'),
    ],
}

# Account groups share one owner and a directed, acyclic hierarchy.
# Synthetic scenario: organizational customers may separate departments or sites into accounts.
VOLUMES["commercial.customer_account"] = {'per': 'commercial.customer', 'via': ['customer_id'], 'mean': 1.2, 'scale_by': {'by': 'customer_segment', 'factors': {'consumer': 1.0, 'small_business': 2.0, 'enterprise': 4.0, 'government': 3.0, 'wholesale': 1.0}}}
VOLUMES["commercial.account_relationship"] = {'per': 'commercial.customer_account', 'via': ['child_customer_account_id'], 'mean': 0}
BEHAVIORS.append({'kind': 'records', 'table': 'commercial.account_relationship', 'parent': 'commercial.customer_account', 'parent_column': 'child_customer_account_id', 'fields': {}, 'needs': ['commercial.customer_account', 'commercial.customer'], 'lifetime': 'inherit', 'where': {'customer_id.customer_segment': ['small_business', 'enterprise', 'government']}, 'reference_choices': {'parent_customer_account_id': {'table': 'commercial.customer_account', 'match': {'customer_id': 'customer_id'}, 'earlier_only': True, 'required': True}}})
