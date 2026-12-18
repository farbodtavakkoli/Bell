"""Delivery imperfections and explicit assurance correlation evidence."""
TABLES = []
SETTINGS = {}
VOLUMES = {}
BEHAVIORS = []
EFFECTS = []
DERIVED = {}


def envelope(name, parent, key, parent_key, event_column, delay, duplicate):
    TABLES.append((name, 'Source deliveries retain canonical identity and independent arrival order.', [
        name.split('.')[1] + '_id STRING nn | Delivery identifier',
        key + ' STRING nn -> ' + parent + ' | Canonical source record',
        'event_time TIMESTAMP nn | Original business event time',
        'arrival_time TIMESTAMP nn | Time this delivery arrived',
        'processed_time TIMESTAMP nn | Time this delivery was processed',
        'delivery_sequence INT nn range(1,2) | Source delivery attempt',
        'is_duplicate BOOLEAN nn | Repeated delivery of the same canonical source',
        'source_record_key STRING nn | Stable source-system identity',
    ]))
    SETTINGS[name] = {'table': {'temporal_order': [
        ['event_time', 'arrival_time'], ['arrival_time', 'processed_time']]},
        'columns': {column: {'role': role} for column, role in {
            'event_time': 'event_time', 'arrival_time': 'other',
            'processed_time': 'other', 'delivery_sequence': 'quantity',
            'source_record_key': 'identifier'}.items()}}
    VOLUMES[name] = {'per': parent, 'mean': 0}
    BEHAVIORS.append({'kind': 'observations', 'table': name, 'parent': parent,
        'parent_column': key, 'needs': [parent], 'event_time': event_column,
        'duplicate_share': duplicate, 'max_delay_hours': delay,
        'fields': {'event': 'event_time', 'arrival': 'arrival_time',
                   'processed': 'processed_time', 'sequence': 'delivery_sequence',
                   'duplicate': 'is_duplicate', 'source_key': 'source_record_key'}})


envelope('operations.alarm_observation', 'operations.alarm', 'resource_alarm_id',
         'resource_alarm_id', 'raised_at', 8, 0.12)
envelope('operations.lifecycle_observation', 'operations.trouble_ticket_status_history',
         'trouble_ticket_status_change_id', 'trouble_ticket_status_change_id',
         'changed_at', 48, 0.05)

TABLES.append(('operations.alarm_correlation',
    'Primary and related alarms with explicit duplicate-suppression evidence within a ten-minute source window.', [
        'alarm_correlation_id STRING nn | Correlation record identifier',
        'resource_alarm_id STRING nn -> operations.alarm | Alarm being classified',
        'parent_resource_alarm_id STRING -> operations.alarm | Earliest alarm for this incident',
        'network_incident_id STRING nn -> operations.incident | Recorded incident correlation group',
        'correlation_status STRING nn in(primary,correlated,suppressed_duplicate) | Evidence-based classification',
        'correlation_reason STRING nn in(first_incident_alarm,shared_incident,repeated_resource_cause_window) | Why the relationship was recorded',
        'correlated_at TIMESTAMP nn | Correlation event time',
        'is_suppressed BOOLEAN nn | Repeated same-resource/cause notification is suppressed from downstream counting',
    ]))
SETTINGS['operations.alarm_correlation'] = {'columns': {'correlated_at': {'role': 'other'}}}
VOLUMES['operations.alarm_correlation'] = {'per': 'operations.alarm', 'mean': 0}
DERIVED['operations.alarm_correlation'] = '''
WITH ranked AS (
 SELECT *, first_value(resource_alarm_id) OVER (
   PARTITION BY network_incident_id ORDER BY raised_at,resource_alarm_id) first_alarm,
 row_number() OVER (PARTITION BY network_incident_id,radio_cell_id,access_node_id,
   probable_cause,floor(unix_timestamp(raised_at)/600) ORDER BY raised_at,resource_alarm_id) duplicate_rank
 FROM {operations.alarm} WHERE network_incident_id IS NOT NULL
)
SELECT concat('CORR-',resource_alarm_id) alarm_correlation_id,resource_alarm_id,
 CASE WHEN first_alarm=resource_alarm_id THEN cast(NULL AS STRING) ELSE first_alarm END parent_resource_alarm_id,
 network_incident_id,
 CASE WHEN duplicate_rank>1 THEN 'suppressed_duplicate' WHEN first_alarm=resource_alarm_id
   THEN 'primary' ELSE 'correlated' END correlation_status,
 CASE WHEN duplicate_rank>1 THEN 'repeated_resource_cause_window' WHEN first_alarm=resource_alarm_id
   THEN 'first_incident_alarm' ELSE 'shared_incident' END correlation_reason,
 raised_at correlated_at,duplicate_rank>1 is_suppressed FROM ranked
'''
