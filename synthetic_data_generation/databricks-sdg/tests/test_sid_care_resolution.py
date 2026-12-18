"""Care outcomes follow the exact service and actual resolution mechanism."""
from collections import Counter
from copy import deepcopy
from datetime import datetime,timedelta
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.effects import validate_effects
from telco_synthetic_data_framework.generate import KeyedRandom,apply_durations,apply_ranges,status_histories
from telco_synthetic_data_framework.spec import validate_spec

ROOT=Path(__file__).resolve().parents[1]
SPEC=json.loads((ROOT/'examples/sid_telco_template/schema_spec.json').read_text())
TABLES={t['name']:t for t in SPEC['tables']}
TICKET=TABLES['operations.trouble_ticket']
HISTORY=TABLES['operations.trouble_ticket_status_history']


def fixture(kind='mobile_voice',reason='technical'):
    start=datetime(2026,1,10,10)
    row={'trouble_ticket_id':'ticket','customer_facing_service_id':'cfs-exact',
      'ticket_type':reason,'resolution_code':'technician_dispatched','ticket_status':'resolved',
      'created_at':start,'resolved_at':start+timedelta(hours=12),'closed_at':start+timedelta(hours=13),
      '__start':start,'__end':start+timedelta(hours=12)}
    data={'service.customer_facing_service':[{'customer_facing_service_id':'cfs-exact','service_specification_id':'spec-exact'},
      {'customer_facing_service_id':'unrelated','service_specification_id':'spec-other'}],
      'service.service_specification':[{'service_specification_id':'spec-exact','service_type':kind},
        {'service_specification_id':'spec-other','service_type':'fiber_broadband'}]}
    builder=Behaviors(SPEC,{},None)
    resolve=lambda path:builder.path_value(data,'operations.trouble_ticket',row,path)
    return row,resolve


def test_built_recipe_validates_with_explicit_care_settings():
    assert validate_spec(SPEC)==[]
    assert validate_effects(SPEC,SPEC['generation']['binding'])==[]
    assert HISTORY['reopen_share']==0.05
    assert SPEC['generation']['volumes']['operations.trouble_ticket_status_history']['mean']==5.0
    setting=next(c for c in TICKET['columns'] if c['name']=='resolution_code')['weights_by']
    assert setting['by']==['ticket_type','customer_facing_service_id.service_specification_id.service_type']


@pytest.mark.parametrize('kind',['mobile_voice','mobile_data','messaging'])
def test_mobile_technical_tickets_use_their_exact_cfs_for_remote_outcomes(kind):
    seen=Counter()
    for key in range(100):
        row,resolve=fixture(kind)
        apply_ranges(TICKET,row,{},KeyedRandom(7),('care',key),resolve)
        seen[row['resolution_code']]+=1
    assert set(seen)=={'fixed_remotely','no_fault_found','customer_education'}


@pytest.mark.parametrize('kind',['fiber_broadband','fixed_wireless','dsl_broadband'])
def test_fixed_technical_tickets_retain_dispatch_scenarios(kind):
    seen=set()
    for key in range(100):
        row,resolve=fixture(kind)
        apply_ranges(TICKET,row,{},KeyedRandom(7),('care',key),resolve)
        seen.add(row['resolution_code'])
    assert 'technician_dispatched' in seen and 'fixed_remotely' in seen


@pytest.mark.parametrize('reason,allowed',[
  ('billing',{'credit_issued','fixed_remotely','customer_education'}),
  ('order',{'fixed_remotely','customer_education','no_fault_found'}),
  ('general',{'customer_education','fixed_remotely','no_fault_found'}),
  ('device',{'device_replaced','fixed_remotely','no_fault_found'}),
])
def test_nontechnical_outcomes_preserve_their_business_meaning(reason,allowed):
    for key in range(100):
        row,resolve=fixture('mobile_voice',reason)
        apply_ranges(TICKET,row,{},KeyedRandom(7),('care',key),resolve)
        assert row['resolution_code'] in allowed


def test_duration_scales_by_resolution_mechanism_not_product_family():
    hours={}
    for kind in ['mobile_voice','fiber_broadband']:
        for outcome in ['fixed_remotely','technician_dispatched']:
            row,resolve=fixture(kind);row['resolution_code']=outcome
            apply_durations(TICKET,row,KeyedRandom(7),('care','same'),datetime(2026,4,1),resolve,snapshot=datetime(2026,3,31,23,59,59))
            hours[(kind,outcome)]=(row['resolved_at']-row['created_at']).total_seconds()/3600
            assert row['closed_at']-row['resolved_at']==timedelta(hours=1)
    assert hours[('mobile_voice','fixed_remotely')]==hours[('fiber_broadband','fixed_remotely')]
    assert hours[('mobile_voice','technician_dispatched')]==hours[('fiber_broadband','technician_dispatched')]
    assert hours[('mobile_voice','fixed_remotely')]==pytest.approx(.35*hours[('mobile_voice','technician_dispatched')])


def test_resolution_overrun_retains_an_open_ticket_at_snapshot():
    row,resolve=fixture();row['created_at']=row['__start']=datetime(2026,3,31,23,59)
    row['resolution_code']='technician_dispatched'
    apply_durations(TICKET,row,KeyedRandom(7),('care','tail'),datetime(2026,4,2),resolve,snapshot=datetime(2026,3,31,23,59,59))
    assert row['resolved_at'] is None and row['closed_at'] is None and row['__end'] is None
    assert row['ticket_status'] in {'acknowledged','pending','held','in_progress'}


def histories():
    start=datetime(2026,1,10,10);end=start+timedelta(hours=12)
    parents=[];children=[]
    for i in range(100):
        key=f't{i}'
        parents.append({'trouble_ticket_id':key,'ticket_status':'closed','created_at':start,'resolved_at':end,'closed_at':end+timedelta(hours=1),'__start':start,'__end':end+timedelta(hours=1)})
        for j in range(6):
            children.append({'trouble_ticket_status_change_id':f'{key}-{j}','trouble_ticket_id':key,
              'ticket_status':'pending','changed_at':start+timedelta(hours=2*j),'__start':start+timedelta(hours=2*j),'__end':None})
    return {'operations.trouble_ticket':parents,'operations.trouble_ticket_status_history':children}


def test_reopen_paths_are_keyed_within_ticket_intervals_and_end_in_parent_status():
    data=histories();first=deepcopy(data)
    status_histories(TABLES,data,KeyedRandom(7));status_histories(TABLES,first,KeyedRandom(7))
    assert data==first
    actual=[]
    for parent in data['operations.trouble_ticket']:
        key=parent['trouble_ticket_id'];rows=sorted((r for r in data['operations.trouble_ticket_status_history'] if r['trouble_ticket_id']==key),key=lambda r:r['changed_at'])
        closed=[r['changed_at'] for r in rows if r['ticket_status'] in {'resolved','closed'}]
        opened=[r['changed_at'] for r in rows if r['ticket_status']=='in_progress']
        is_reopen=max(opened)>min(closed)
        selected=KeyedRandom(7).uniform(HISTORY['name'],key,'reopen')<.05
        assert is_reopen==selected
        assert rows[-1]['ticket_status']==parent['ticket_status']
        assert all(parent['created_at']<=r['changed_at']<=parent['closed_at'] for r in rows)
        assert max(r['changed_at'] for r in rows if r['ticket_status']=='resolved')<=parent['resolved_at']
        if is_reopen:actual.append(key)
    assert actual


def test_live_tickets_do_not_fabricate_a_completed_reopen_cycle():
    data=histories()
    for r in data['operations.trouble_ticket']:r['ticket_status']='in_progress';r['resolved_at']=r['closed_at']=None
    status_histories(TABLES,data,KeyedRandom(7))
    assert not any(r['ticket_status'] in {'resolved','closed'} for r in data['operations.trouble_ticket_status_history'])


def test_followups_do_not_force_a_mobile_dispatch_or_create_nonfield_repairs():
    effects=SPEC['generation']['binding']['effects']
    escalation=next(e for e in effects if e.get('from')=='operations.customer_interaction' and e.get('to')=='operations.trouble_ticket')
    assert 'resolution_code' not in escalation['preset']
    repair=next(e for e in effects if e.get('from')=='operations.trouble_ticket' and e.get('to')=='operations.work_order')
    assert set(repair['where']['resolution_code'])=={'technician_dispatched','device_replaced'}
    assert not set(repair['parent_where']['service_specification_id.service_type'])&{'mobile_voice','mobile_data','messaging'}
