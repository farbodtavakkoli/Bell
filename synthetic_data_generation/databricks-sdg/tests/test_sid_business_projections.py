"""Source-to-projection invariants for the complete operational SID example."""
from datetime import date, datetime, timedelta
from decimal import Decimal
import importlib.util
import json
from pathlib import Path
import re
import sys

import pytest

from telco_synthetic_data_framework.writers import render_derived_sql

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'examples/sid_telco_template/source'


def load(name):
    module_spec = importlib.util.spec_from_file_location(name, SOURCE / f'{name}.py')
    module = importlib.util.module_from_spec(module_spec)
    sys.path.insert(0, str(SOURCE))
    try:
        module_spec.loader.exec_module(module)
    finally:
        sys.path.pop(0)
    return module


EXT = load('business_projections')
T = datetime(2026, 1, 12, 9)


def test_business_extension_declares_populated_connected_projections():
    expected = {
        'commercial.lead', 'commercial.opportunity', 'service.service',
        'service.service_relationship', 'service.service_hierarchy', 'service.service_dependency',
        'service.service_activation_task', 'service.service_quality_measurement', 'service.service_degradation_event',
        'operations.major_incident', 'operations.problem', 'operations.root_cause', 'operations.field_visit',
        'usage.usage_record', 'usage.data_session', 'usage.voice_call_detail', 'usage.message_detail', 'usage.roaming_event',
        'charging.balance_transaction', 'revenue_assurance.leakage_case',
    }
    assert {t[0] for t in EXT.TABLES} == expected == set(EXT.DERIVED)
    assert set(EXT.SETTINGS) == expected
    assert set(EXT.VOLUMES) == expected | {'commercial.account_relationship', 'commercial.customer_account'}
    assert EXT.VOLUMES['commercial.customer_account'] == {
        'per': 'commercial.customer', 'via': ['customer_id'], 'mean': 1.2,
        'scale_by': {'by': 'customer_segment', 'factors': {
            'consumer': 1.0, 'small_business': 2.0, 'enterprise': 4.0,
            'government': 3.0, 'wholesale': 1.0}}}
    assert all(EXT.VOLUMES[name]['mean'] == 0 and EXT.VOLUMES[name]['per'] for name in expected)
    assert EXT.VOLUMES['commercial.account_relationship'] == {
        'per': 'commercial.customer_account', 'via': ['child_customer_account_id'], 'mean': 0}
    for name, description, columns in EXT.TABLES:
        assert description and len(columns) >= 6
        assert any('->' in column for column in columns)
        assert all(column.split()[0] in EXT.SETTINGS[name]['columns'] for column in columns)
        assert re.search(r'\{[a-z_]+\.[a-z_]+\}', EXT.DERIVED[name])


def test_activation_tasks_preserve_subsecond_request_and_terminal_boundaries(spark):
    requested = T.replace(microsecond=936430)
    scenarios = [
        ('in_progress', None), ('partial', None), ('failed', None), ('rejected', None),
        ('completed', requested + timedelta(microseconds=1)),
        ('completed', requested + timedelta(seconds=7, microseconds=123456)),
        ('completed', requested - timedelta(seconds=1)), ('cancelled', None), ('pending', None),
    ]
    orders = [(f'SO{i}', requested, None) for i in range(len(scenarios))]
    items = [(f'I{i}', f'SO{i}', None, state, completed)
             for i, (state, completed) in enumerate(scenarios)]
    refs = {
        'service.service_order': 'activation_precision_orders',
        'service.service_order_item': 'activation_precision_items',
    }
    spark.createDataFrame(orders, 'service_order_id STRING, requested_at TIMESTAMP, completed_at TIMESTAMP').createOrReplaceTempView(refs['service.service_order'])
    spark.createDataFrame(items, 'service_order_item_id STRING, service_order_id STRING, customer_facing_service_id STRING, item_status STRING, completed_at TIMESTAMP').createOrReplaceTempView(refs['service.service_order_item'])
    sql = render_derived_sql(EXT.DERIVED['service.service_activation_task'], refs.__getitem__,
                             {'start': '2026-01-01', 'end': '2026-03-31'}, set(refs))
    rows = [row.asDict() for row in spark.sql(sql).collect()]
    assert len(rows) == 3 * len(scenarios)
    for i, (state, completed) in enumerate(scenarios):
        tasks = sorted((row for row in rows if row['service_order_item_id'] == f'I{i}'), key=lambda row: row['task_sequence'])
        terminal = max(requested, completed or requested)
        for task in tasks:
            assert requested <= task['source_event_time'] <= terminal
            for field in ('started_at', 'completed_at'):
                assert task[field] is None or requested <= task[field] <= terminal
            assert task['started_at'] is None or task['completed_at'] is None or task['started_at'] <= task['completed_at']
            assert task['ingested_at'] == task['source_event_time'] + timedelta(minutes=1)
            assert task['processed_at'] == task['source_event_time'] + timedelta(minutes=2)
        if state == 'completed':
            assert tasks[0]['started_at'] == requested
            assert tasks[-1]['completed_at'] == terminal
            assert all(left['completed_at'] == right['started_at'] for left, right in zip(tasks, tasks[1:]))


@pytest.fixture(scope='module')
def projected(spark):
    from pyspark.sql.types import _parse_datatype_string, StructField, StructType

    base = load('model')
    namespace = json.loads((SOURCE / 'namespace.json').read_text())
    definitions = {namespace.get(t[0], t[0]): t[2] for t in base.TABLES}
    rows = {
        'commercial.party': [dict(party_id='P1'), dict(party_id='P2')],
        'commercial.party_role': [dict(party_role_id='PR1', party_id='P1'), dict(party_role_id='PR2', party_id='P2')],
        'commercial.customer': [dict(customer_id='C1', party_role_id='PR1', customer_since=date(2025,1,1)),
                                dict(customer_id='C2', party_role_id='PR2', customer_since=date(2025,1,1))],
        'commercial.quote': [dict(quote_id='Q1',party_id='P1',sales_channel_id='CH1',quote_status='accepted',created_at=T,
                                  total_monthly_amount=Decimal('65.00'),total_one_time_amount=Decimal('20.00'),valid_until=date(2026,2,1)),
                             dict(quote_id='Q2',party_id='P2',sales_channel_id='CH1',quote_status='rejected',created_at=T,
                                  total_monthly_amount=Decimal('45.00'),valid_until=date(2026,2,1))],
        'commercial.product_order': [dict(product_order_id='PO1',quote_id='Q1',order_status='completed',order_date=T+timedelta(hours=1))],
        'commercial.product': [dict(product_id='PROD1',customer_id='C1'),dict(product_id='PROD2',customer_id='C2')],
        'service.customer_facing_service': [dict(customer_facing_service_id='S1',product_id='PROD1',service_specification_id='SS1',
                                                service_status='active',start_date=T-timedelta(days=30)),
                                            dict(customer_facing_service_id='S2',product_id='PROD2',service_specification_id='SS2',
                                                 service_status='active',start_date=T-timedelta(days=30))],
        'service.resource_facing_service': [dict(resource_facing_service_id='R1',service_specification_id='SS1',
                                                  service_status='active',start_date=T-timedelta(days=30))],
        'service.cfs_rfs_relationship': [dict(cfs_rfs_relationship_id='BR1',customer_facing_service_id='S1',resource_facing_service_id='R1',valid_from=T),
                                       dict(cfs_rfs_relationship_id='BR2',customer_facing_service_id='S2',resource_facing_service_id='R1',valid_from=T)],
        'service.service_order': [dict(service_order_id='SO1',requested_at=T,completed_at=T+timedelta(hours=3)),
                                  dict(service_order_id='SO2',requested_at=T,completed_at=T+timedelta(hours=3))],
        'service.service_order_item': [dict(service_order_item_id='I1',service_order_id='SO1',customer_facing_service_id='S1',
                                           item_status='completed',completed_at=T+timedelta(hours=3)),
                                      dict(service_order_item_id='I2',service_order_id='SO2',customer_facing_service_id='S2',
                                           item_status='failed',completed_at=T+timedelta(hours=3))],
        'service.service_performance_daily': [dict(customer_facing_service_id='S1',measure_date=T.date(),avg_download_mbps=20.,
                                                   sold_download_mbps=100.,avg_latency_ms=120.,availability_pct=85.,dropped_call_rate=None),
                                               dict(customer_facing_service_id='S2',measure_date=T.date(),avg_download_mbps=95.,
                                                    sold_download_mbps=100.,avg_latency_ms=15.,availability_pct=99.9,dropped_call_rate=None)],
        'service.service_problem': [dict(service_problem_id='SP1',customer_facing_service_id='S1',network_incident_id='N1',
                                         detected_at=T,impact_level='critical',resolved_at=T+timedelta(hours=2)),
                                    dict(service_problem_id='SP2',customer_facing_service_id='S2',network_incident_id='N1',
                                         detected_at=T,impact_level='minor',resolved_at=T+timedelta(hours=1))],
        'operations.incident': [dict(network_incident_id='N1',root_cause_category='equipment',severity='sev1',started_at=T,
                                      resolved_at=T+timedelta(hours=2),customers_affected=120),
                                 dict(network_incident_id='N2',root_cause_category='power',severity='sev4',started_at=T,customers_affected=2)],
        'operations.work_order': [dict(work_order_id='W1',customer_facing_service_id='S1',geographic_address_id='A1',work_order_type='repair',
                                       outcome_code='repeat_visit_needed'),
                                  dict(work_order_id='W2',customer_facing_service_id='S1',geographic_address_id='A1',work_order_type='repair',
                                       outcome_code='completed_first_visit')],
        'operations.appointment': [dict(appointment_id='AP1',work_order_id='W1',technician_id='TECH1',appointment_status='failed',arrived_at=T),
                                    dict(appointment_id='AP2',work_order_id='W1',technician_id='TECH1',appointment_status='cancelled'),
                                    dict(appointment_id='AP3',work_order_id='W2',technician_id='TECH1',appointment_status='completed',arrived_at=T+timedelta(days=2))],
        'usage.mobile_usage_record': [dict(usage_id=f'U{i}',customer_facing_service_id='S1',usage_type=kind,usage_status='rated',
                                           usage_start=T,duration_seconds=60,data_volume_mb=1024. if kind=='data' else 0.,
                                           radio_cell_id='CELL1',sim_card_id='SIM1',destination_type='off_net')
                                     for i,kind in enumerate(('data','voice','sms','mms'),1)],
        'usage.roaming_usage_record': [dict(usage_id='U1',customer_facing_service_id='S1',usage_type='data',usage_start=T,
                                            duration_seconds=90,data_volume_mb=2048.,visited_partner_id='PARTNER1',
                                            visited_country_code='CA',wholesale_charge=Decimal('2.00')),
                                       dict(usage_id='RV1',customer_facing_service_id='S1',usage_type='voice',usage_start=T,
                                            duration_seconds=120,visited_partner_id='PARTNER1',visited_country_code='CA',wholesale_charge=Decimal('1.00'))],
        'usage.fixed_voice_usage_record': [dict(usage_id='FV1',customer_facing_service_id='S2',usage_start=T,duration_seconds=180,
                                                call_type='international',called_country_code='GB')],
        'usage.broadband_usage_daily': [dict(customer_facing_service_id='S2',usage_date=T.date(),download_gb=4.,upload_gb=1.)],
        'usage.source_observation': [dict(source_observation_id='OBS1',usage_id='U1',arrival_time=T+timedelta(hours=2),processed_time=T+timedelta(hours=3)),
                                     dict(source_observation_id='OBS2',usage_id='U1',arrival_time=T+timedelta(hours=4),processed_time=T+timedelta(hours=5))],
        'charging.rating_event': [dict(rated_usage_id='RATE1',source_kind='mobile',mobile_usage_id='U1',product_id='PROD1',
                                       customer_facing_service_id='S1',billing_account_id='BA1',usage_tariff_id='TAR1',
                                       usage_start=T,rated_at=T+timedelta(hours=1),quantity=1.,expected_amount=Decimal('3.00'),rating_reason='chargeable')],
        'charging.usage_tariff': [dict(usage_tariff_id='TAR1',unit_of_measure='gb')],
        'charging.balance': [dict(prepay_balance_id='B1',product_id='PROD1',balance_type='monetary',remaining_amount=Decimal('5.0000'),
                                   unit_of_measure='usd',valid_from=T-timedelta(days=10))],
        'charging.balance_top_up': [dict(balance_top_up_id='TOP1',prepay_balance_id='B1',amount=Decimal('2.00'),top_up_status='confirmed',requested_at=T),
                                    dict(balance_top_up_id='TOP2',prepay_balance_id='B1',amount=Decimal('100.00'),top_up_status='failed',requested_at=T)],
        'revenue_assurance.reconciliation_result': [dict(usage_reconciliation_id='REC1',rated_usage_id='RATE1',as_of=T+timedelta(days=20),
                                                         expected_amount=Decimal('3.00'),billed_amount=Decimal('1.00'),unbilled_amount=Decimal('2.00'),
                                                         reconciliation_status='missing_charge')],
    }
    refs = {m for sql in EXT.DERIVED.values() for m in re.findall(r'\{([a-z_]+\.[a-z_]+)\}', sql)}
    table_ref = lambda name: 'business_projections_' + name.replace('.', '_')
    for name in refs-set(EXT.DERIVED):
        fields = []
        for col in definitions[name]:
            key,dtype,*_ = col.split('|',1)[0].split()
            fields.append(StructField(key,_parse_datatype_string(dtype),True))
        schema = StructType(fields)
        entries = [tuple(row.get(field.name) for field in fields) for row in rows.get(name,[])]
        spark.createDataFrame(entries,schema).createOrReplaceTempView(table_ref(name))
    outputs = {}
    for name, sql in EXT.DERIVED.items():
        frame = spark.sql(render_derived_sql(sql,table_ref,{'start':'2026-01-01','end':'2026-03-31'},set(definitions)|set(EXT.DERIVED)))
        output = frame.collect()
        assert set(frame.columns) == {c.split()[0] for c in next(t[2] for t in EXT.TABLES if t[0]==name)}
        assert output, name
        # Materialize between projections to test each SQL boundary once.
        spark.createDataFrame(output,frame.schema).createOrReplaceTempView(table_ref(name))
        outputs[name] = [row.asDict() for row in output]
    return outputs


def test_commercial_funnel_and_directed_service_dependencies(projected):
    opportunities = {r['quote_id']:r for r in projected['commercial.opportunity']}
    assert opportunities['Q1']['opportunity_stage']=='won'
    assert opportunities['Q1']['product_order_id']=='PO1'
    assert opportunities['Q2']['opportunity_stage']=='lost'
    assert len(projected['service.service'])==3
    dependency = projected['service.service_dependency']
    assert len(dependency)==2
    assert {r['dependent_service_id'] for r in dependency}=={'CFS-S1','CFS-S2'}
    assert {r['supporting_service_id'] for r in dependency}=={'RFS-R1'}
    assert all(r['valid_from']==T for r in dependency)


def test_tasks_quality_and_attendance_use_actual_sources(projected):
    tasks=projected['service.service_activation_task']
    assert len(tasks)==6
    assert [r['task_status'] for r in sorted(tasks,key=lambda r:r['task_sequence']) if r['service_order_item_id']=='I1']==['completed']*3
    assert {r['task_status'] for r in tasks if r['service_order_item_id']=='I2'}=={'completed','failed','pending'}
    assert all(r['started_at'] is None or r['completed_at'] is None or r['started_at']<=r['completed_at'] for r in tasks)
    quality=projected['service.service_quality_measurement']
    assert len(quality)==6
    assert sum(r['is_breached'] for r in quality)==3
    degradation=projected['service.service_degradation_event']
    assert len(degradation)==4  # Three actual breached metrics and one independently recorded problem.
    assert all(r['network_incident_id']=='N1' for r in degradation)
    visits=projected['operations.field_visit']
    assert {r['appointment_id'] for r in visits}=={'AP1','AP3'}
    assert any(r['visit_outcome']=='repeat_required' for r in visits)
    assert all(abs(float(r['labor_cost'])-round(r['labor_minutes']*65/60,2))<.001 for r in visits)
    assert len(projected['operations.major_incident'])==1
    assert len(projected['operations.root_cause'])==len(projected['operations.problem'])==2


def test_usage_grain_identity_arrival_and_detail_partition(projected):
    usage=projected['usage.usage_record']
    assert len(usage)==8
    assert len({r['usage_record_id'] for r in usage})==8
    assert {'mobile|U1','roaming|U1'} <= {r['usage_record_id'] for r in usage}
    assert all(r['event_time']<=r['arrival_time']<=r['processed_time'] for r in usage)
    mobile=next(r for r in usage if r['usage_record_id']=='mobile|U1')
    assert mobile['arrival_time']==T+timedelta(hours=2)  # Earliest real delivery, not duplicate or earlier rating.
    assert mobile['processed_time']==T+timedelta(hours=3)
    assert mobile['rated_usage_id']=='RATE1'
    assert sum(r['rated_usage_id'] is not None for r in usage)==1
    assert len(projected['usage.data_session'])==2
    assert len(projected['usage.voice_call_detail'])==3
    assert len(projected['usage.message_detail'])==2
    assert len(projected['usage.roaming_event'])==2
    broadband=next(r for r in usage if r['source_kind']=='broadband')
    assert broadband['data_volume_mb']==5120
    assert broadband['usage_record_id'] not in {r['usage_record_id'] for r in projected['usage.data_session']}


def test_balance_ledger_conserves_snapshot_and_leakage_keeps_evidence(projected):
    ledger=projected['charging.balance_transaction']
    assert {r['transaction_type'] for r in ledger}=={'top_up','usage_debit','opening_reconciliation'}
    assert sum(r['signed_amount'] for r in ledger)==Decimal('5.0000')
    assert not any(r['balance_top_up_id']=='TOP2' for r in ledger)
    assert all(r['is_inferred']==(r['transaction_type']=='opening_reconciliation') for r in ledger)
    case=projected['revenue_assurance.leakage_case'][0]
    assert case['leakage_amount']==Decimal('2.00')
    assert case['usage_record_id']=='mobile|U1'
    assert case['expected_amount']-case['billed_amount']==case['leakage_amount']
