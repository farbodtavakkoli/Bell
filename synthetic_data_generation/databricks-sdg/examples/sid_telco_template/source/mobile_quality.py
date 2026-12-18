"""Serving-cell evidence and explicitly scoped mobile quality proxies."""
from business_projections import DERIVED as BUSINESS_SQL

TABLES = []
SETTINGS = {}
VOLUMES = {}
DERIVED = {}


def _add(name, description, columns, sql):
    TABLES.append((name, description, columns))
    SETTINGS[name] = {'table': {'temporal_order': [['window_start', 'window_end']]},
                      'columns': {column.split()[0]: {'role':
                          'identifier' if i == 0 else 'foreign_key' if '->' in column else
                          'event_date' if column.startswith('measure_date ') else 'other'}
                                  for i, column in enumerate(columns)}}
    VOLUMES[name] = {'rows': 0}
    DERIVED[name] = sql.strip()


_add('service.mobile_quality_sample',
     'Observed serving-cell exposure clipped to one service/day; cell-day metrics remain resource-level evidence.', [
    'mobile_quality_sample_id STRING nn | Association/day evidence identity',
    'mobile_serving_association_id STRING nn -> service.mobile_serving_association | Exact observed association',
    'customer_facing_service_id STRING nn -> service.customer_facing_service | Associated mobile service',
    'radio_cell_id STRING nn -> network.radio_cell | Exact observed serving cell',
    'measure_date DATE nn | Exact radio performance day',
    'window_start TIMESTAMP nn | Association, service and radio-day intersection start',
    'window_end TIMESTAMP nn | Exclusive intersection end',
    'observed_seconds DOUBLE nn range(0,86400) | Microsecond-preserving exposure duration',
], '''
WITH clipped AS (
 SELECT a.mobile_serving_association_id,a.customer_facing_service_id,a.radio_cell_id,p.measure_date,
 greatest(a.valid_from,c.start_date,cast(p.measure_date AS TIMESTAMP)) window_start,
 least(coalesce(a.valid_to,cast(date_add({end},1) AS TIMESTAMP)),
       coalesce(c.end_date,cast(date_add({end},1) AS TIMESTAMP)),
       cast(date_add(p.measure_date,1) AS TIMESTAMP)) window_end
 FROM {service.mobile_serving_association} a
 JOIN {service.customer_facing_service} c ON c.customer_facing_service_id=a.customer_facing_service_id
 JOIN {service.service_specification} s ON s.service_specification_id=c.service_specification_id
 JOIN {network.radio_cell_performance_daily} p ON p.radio_cell_id=a.radio_cell_id
 AND a.valid_from<cast(date_add(p.measure_date,1) AS TIMESTAMP)
 AND coalesce(a.valid_to,cast(date_add({end},1) AS TIMESTAMP))>cast(p.measure_date AS TIMESTAMP)
 WHERE s.service_type IN ('mobile_data','mobile_voice') AND p.measure_date BETWEEN {start} AND {end}
), ordered AS (
 SELECT *,max(window_end) OVER (PARTITION BY customer_facing_service_id,measure_date
 ORDER BY window_start,window_end,mobile_serving_association_id
 ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) previous_stop
 FROM clipped WHERE window_end>window_start
), ambiguous AS (
 SELECT DISTINCT customer_facing_service_id,measure_date FROM ordered WHERE window_start<previous_stop
)
SELECT concat('MOBILE-SAMPLE-',o.mobile_serving_association_id,'-',cast(o.measure_date AS STRING)) mobile_quality_sample_id,
 o.mobile_serving_association_id,o.customer_facing_service_id,o.radio_cell_id,o.measure_date,o.window_start,o.window_end,
 cast(unix_micros(o.window_end)-unix_micros(o.window_start) AS DOUBLE)/1000000.0 observed_seconds
FROM ordered o WHERE NOT EXISTS (SELECT 1 FROM ambiguous a
 WHERE a.customer_facing_service_id=o.customer_facing_service_id AND a.measure_date=o.measure_date)
''')

# Integer microsecond sums preserve day bounds. Even the maximum allowed
# throughput-weighted day remains below 2**53, the exact-integer double limit.
_add('service.mobile_service_performance_daily',
     'Time-weighted serving-cell daily proxies. Values describe resource context, not individually measured service experience.', [
    'mobile_service_performance_daily_id STRING nn | Mobile service/day proxy identity',
    'customer_facing_service_id STRING nn -> service.customer_facing_service | Observed mobile service',
    'measure_date DATE nn | Radio observation day',
    'window_start TIMESTAMP nn | First included exposure start',
    'window_end TIMESTAMP nn | Last included exposure end, gaps remain unobserved',
    'observed_seconds DOUBLE nn range(0,86400) | Sum of nonoverlapping observed exposure, without extrapolation',
    'sample_count INT nn range(1,1000000) | Number of exact association/day samples',
    'availability_pct DOUBLE range(0,100) | Exposure-weighted serving-cell availability proxy',
    'availability_observed_seconds DOUBLE nn range(0,86400) | Exposure with known cell availability',
    'avg_user_throughput_mbps DOUBLE range(0,100000) | Known serving-cell throughput proxy for mobile data only',
    'throughput_observed_seconds DOUBLE nn range(0,86400) | Mobile-data exposure with known cell throughput',
    'dropped_call_rate DOUBLE range(0,1) | Known serving-cell drop ratio for mobile voice only',
    'drop_observed_seconds DOUBLE nn range(0,86400) | Mobile-voice exposure with known cell drop ratio',
], '''
WITH measured AS (
 SELECT o.*,unix_micros(o.window_end)-unix_micros(o.window_start) exposure_micros,
 s.service_type,p.availability_pct,p.avg_user_throughput_mbps,p.dropped_call_rate
 FROM {service.mobile_quality_sample} o
 JOIN {network.radio_cell_performance_daily} p ON p.radio_cell_id=o.radio_cell_id AND p.measure_date=o.measure_date
 JOIN {service.customer_facing_service} c ON c.customer_facing_service_id=o.customer_facing_service_id
 JOIN {service.service_specification} s ON s.service_specification_id=c.service_specification_id
), totals AS (
 SELECT customer_facing_service_id,measure_date,min(window_start) window_start,max(window_end) window_end,
 sum(exposure_micros) observed_micros,count(*) sample_count,
 sum(CASE WHEN availability_pct IS NOT NULL THEN exposure_micros*availability_pct END) availability_weight,
 sum(CASE WHEN availability_pct IS NOT NULL THEN exposure_micros ELSE 0 END) availability_micros,
 sum(CASE WHEN service_type='mobile_data' AND avg_user_throughput_mbps IS NOT NULL
          THEN exposure_micros*avg_user_throughput_mbps END) throughput_weight,
 sum(CASE WHEN service_type='mobile_data' AND avg_user_throughput_mbps IS NOT NULL THEN exposure_micros ELSE 0 END) throughput_micros,
 sum(CASE WHEN service_type='mobile_voice' AND dropped_call_rate IS NOT NULL
          THEN exposure_micros*dropped_call_rate END) drop_weight,
 sum(CASE WHEN service_type='mobile_voice' AND dropped_call_rate IS NOT NULL THEN exposure_micros ELSE 0 END) drop_micros
 FROM measured GROUP BY customer_facing_service_id,measure_date
)
SELECT concat('MOBILE-QOS-',customer_facing_service_id,'-',cast(measure_date AS STRING)) mobile_service_performance_daily_id,
 customer_facing_service_id,measure_date,window_start,window_end,
 cast(observed_micros AS DOUBLE)/1000000.0 observed_seconds,cast(sample_count AS INT) sample_count,
 availability_weight/nullif(availability_micros,0) availability_pct,
 cast(availability_micros AS DOUBLE)/1000000.0 availability_observed_seconds,
 throughput_weight/nullif(throughput_micros,0) avg_user_throughput_mbps,
 cast(throughput_micros AS DOUBLE)/1000000.0 throughput_observed_seconds,
 drop_weight/nullif(drop_micros,0) dropped_call_rate,
 cast(drop_micros AS DOUBLE)/1000000.0 drop_observed_seconds
FROM totals
''')

COLUMNS = {'service.service_quality_measurement': [
    'measurement_scope STRING nn in(service,serving_cell_proxy) | Whether evidence measures the service or its serving resource context',
    'service_performance_service_id STRING | Exact direct service/day source identity, used with measure_date',
    'mobile_service_performance_daily_id STRING -> service.mobile_service_performance_daily | Exact mobile proxy source, empty for direct service measurements',
    'observed_seconds DOUBLE range(0,86400) | Known metric exposure for a mobile proxy; unknown for fixed daily sources',
]}
SETTINGS['service.service_quality_measurement'] = {'columns': {
    'measurement_scope': {'role': 'category'}, 'service_performance_service_id': {'role': 'foreign_key'},
    'mobile_service_performance_daily_id': {'role': 'foreign_key'}, 'observed_seconds': {'role': 'other'}}}
TABLE_DESCRIPTIONS = {'service.service_quality_measurement':
    'Service-level measurements and explicitly labeled serving-cell proxies, with exact source identity and metric applicability.'}
TABLE_FOREIGN_KEYS = {
    'service.mobile_quality_sample': [
        (['radio_cell_id', 'measure_date'], 'network.radio_cell_performance_daily', ['radio_cell_id', 'measure_date'])],
    'service.service_quality_measurement': [
        (['service_performance_service_id', 'measure_date'], 'service.service_performance_daily',
         ['customer_facing_service_id', 'measure_date'])],
}
TABLE_CHECKS = {
    'service.mobile_quality_sample': [('positive_exposure', 'observed_seconds>0')],
    'service.mobile_service_performance_daily': [
        ('metric_coverage', 'observed_seconds>0 and availability_observed_seconds<=observed_seconds and throughput_observed_seconds<=observed_seconds and drop_observed_seconds<=observed_seconds')],
    'service.service_quality_measurement': [
        ('one_quality_source', "(measurement_scope='service' and service_performance_service_id is not null and service_performance_service_id=customer_facing_service_id and mobile_service_performance_daily_id is null and observed_seconds is null) or (measurement_scope='serving_cell_proxy' and service_performance_service_id is null and mobile_service_performance_daily_id is not null and observed_seconds is not null and observed_seconds>0)")],
}

DERIVED['service.service_quality_measurement'] = '''
WITH fixed AS (
 SELECT p.customer_facing_service_id,p.measure_date,s.service_type,metric.*
 FROM {service.service_performance_daily} p
 JOIN {service.customer_facing_service} c ON c.customer_facing_service_id=p.customer_facing_service_id
 JOIN {service.service_specification} s ON s.service_specification_id=c.service_specification_id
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
), mobile AS (
 SELECT p.*,metric.* FROM {service.mobile_service_performance_daily} p
 LATERAL VIEW inline(array(
 named_struct('metric_name','availability','metric_value',p.availability_pct,'unit_of_measure','percent',
              'threshold_value',cast(99 AS DOUBLE),'breach_direction','below','metric_seconds',p.availability_observed_seconds),
 named_struct('metric_name','dropped_call_rate','metric_value',p.dropped_call_rate,'unit_of_measure','ratio',
              'threshold_value',cast(0.02 AS DOUBLE),'breach_direction','above','metric_seconds',p.drop_observed_seconds)
 )) metric
)
SELECT concat('QUALITY-',customer_facing_service_id,'-',cast(measure_date AS STRING),'-',metric_name) service_quality_measurement_id,
 concat('CFS-',customer_facing_service_id) service_id,customer_facing_service_id,measure_date,metric_name,metric_value,unit_of_measure,
 threshold_value,breach_direction,CASE WHEN breach_direction='below' THEN metric_value<threshold_value ELSE metric_value>threshold_value END is_breached,
 cast(measure_date AS TIMESTAMP) window_start,cast(date_add(measure_date,1) AS TIMESTAMP) window_end,
 cast(date_add(measure_date,1) AS TIMESTAMP) event_time,cast(date_add(measure_date,1) AS TIMESTAMP)+interval 5 minutes ingested_at,
 cast(date_add(measure_date,1) AS TIMESTAMP)+interval 10 minutes processed_at,
 'service' measurement_scope,customer_facing_service_id service_performance_service_id,
 cast(NULL AS STRING) mobile_service_performance_daily_id,cast(NULL AS DOUBLE) observed_seconds
FROM fixed WHERE metric_value IS NOT NULL AND threshold_value IS NOT NULL
 AND (metric_name<>'dropped_call_rate' OR service_type IN ('mobile_voice','voip'))
UNION ALL
SELECT concat('QUALITY-PROXY-',customer_facing_service_id,'-',cast(measure_date AS STRING),'-',metric_name),
 concat('CFS-',customer_facing_service_id),customer_facing_service_id,measure_date,metric_name,metric_value,unit_of_measure,
 threshold_value,breach_direction,CASE WHEN breach_direction='below' THEN metric_value<threshold_value ELSE metric_value>threshold_value END,
 window_start,window_end,window_end,window_end+interval 5 minutes,window_end+interval 10 minutes,
 'serving_cell_proxy',cast(NULL AS STRING),mobile_service_performance_daily_id,metric_seconds
FROM mobile WHERE metric_value IS NOT NULL AND metric_seconds>0
'''.strip()

# Resource-level proxy thresholds cannot assert a service degradation or suppress
# a genuine service-problem event with its own incident evidence.
DERIVED['service.service_degradation_event'] = BUSINESS_SQL['service.service_degradation_event'].replace(
    'WHERE q.is_breached', "WHERE q.is_breached AND q.measurement_scope='service'").replace(
    'AND q.is_breached)', "AND q.is_breached AND q.measurement_scope='service')")
