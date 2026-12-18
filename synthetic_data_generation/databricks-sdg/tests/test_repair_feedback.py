"""Post-resolution responses use only known native outcomes and exact source identity."""
from copy import deepcopy
from datetime import date,datetime,timedelta
import importlib.util
import json
from pathlib import Path
import sqlite3
import subprocess
from collections import Counter

import pytest
import sqlglot

from telco_synthetic_data_framework.generate import World,KeyedRandom
from telco_synthetic_data_framework import repair_feedback as module
from telco_synthetic_data_framework.controls import compile_checks
from telco_synthetic_data_framework.packs import draft_binding

ROOT=Path(__file__).resolve().parents[1]
SPEC=json.loads((ROOT/'examples/sid_telco_template/schema_spec.json').read_text())
CFG=SPEC['generation']['binding']['repair_feedback']


def fixture():
    spec=deepcopy(SPEC);cfg=deepcopy(CFG);cfg.update(response_share=1.,delay_hours=[24,24])
    now=datetime(2026,1,10,10)
    row=lambda **values:{'__start':datetime(2025,1,1),'__end':None,**values}
    data={name:[]for name in ['operations.nps_survey','operations.trouble_ticket','operations.work_order',
                             'operations.appointment','commercial.customer']}
    data['commercial.customer']=[row(customer_id='C1'),row(customer_id='C2')]
    data['operations.trouble_ticket']=[row(trouble_ticket_id='T1',customer_id='C1',customer_facing_service_id='S1',
        customer_interaction_id='I1',ticket_status='resolved',resolution_code='technician_dispatched',
        created_at=now-timedelta(days=2),resolved_at=now)]
    data['operations.work_order']=[row(work_order_id='W1',trouble_ticket_id='T1',customer_facing_service_id='S1',
        work_order_type='repair',work_order_status='completed',completed_at=now-timedelta(hours=1))]
    data['operations.appointment']=[row(appointment_id='V1',work_order_id='W1',arrived_at=now-timedelta(hours=3))]
    world=World(seed=7,start=date(2026,1,1),end=date(2026,1,31),customers=2,volumes={})
    return spec,{'repair_feedback':cfg},data,world,KeyedRandom(world.seed)


def generated(f):
    spec,binding,data,world,rng=f
    module.append_feedback(spec,binding,data,world,rng)
    module.validate_readback(spec,binding,data,world,rng)
    return data['operations.nps_survey']


def test_known_completed_repair_preserves_exact_ticket_owner_time_and_score_evidence():
    f=fixture();assert not module.validate(f[0],f[1])
    before=deepcopy(f[2]);rows=generated(f);assert len(rows)==1
    response=rows[0]
    assert response['trouble_ticket_id']=='T1' and response['customer_id']=='C1'
    assert response['responded_at']==datetime(2026,1,11,10)
    assert response['customer_interaction_id']is None and response['survey_type']=='csat'
    assert 1<=response['score']<=5
    assert all(available<response['responded_at']for _,_,available in response['__meta']['repair_feedback']['evidence'])
    assert all(f[2][name]==rows0 for name,rows0 in before.items()if name!='operations.nps_survey')
    assert rows==generated(fixture())


@pytest.mark.parametrize('damage',[
 'open','missing_resolution','unknown_outcome','future_resolution','missing_work','unfinished_work',
 'future_work','wrong_service','no_attendance','future_attendance','unknown_owner','closed_owner',
])
def test_unknown_unavailable_or_mismatched_evidence_suppresses_feedback(damage):
    f=fixture();data=f[2];ticket=data['operations.trouble_ticket'][0];job=data['operations.work_order'][0]
    if damage=='open':ticket['ticket_status']='in_progress'
    elif damage=='missing_resolution':ticket['resolved_at']=None
    elif damage=='unknown_outcome':ticket['resolution_code']=None
    elif damage=='future_resolution':ticket['resolved_at']=datetime(2026,2,1)
    elif damage=='missing_work':data['operations.work_order']=[]
    elif damage=='unfinished_work':job['work_order_status']='pending';job['completed_at']=None
    elif damage=='future_work':job['completed_at']=datetime(2026,1,12)
    elif damage=='wrong_service':job['customer_facing_service_id']='S2'
    elif damage=='no_attendance':data['operations.appointment'][0]['arrived_at']=None
    elif damage=='future_attendance':data['operations.appointment'][0]['arrived_at']=datetime(2026,1,12)
    elif damage=='unknown_owner':ticket['customer_id']='unknown'
    elif damage=='closed_owner':data['commercial.customer'][0]['__end']=datetime(2026,1,10)
    assert generated(f)==[]


def test_resolved_nonrespondent_and_snapshot_censoring_produce_no_response():
    f=fixture();f[1]['repair_feedback']['response_share']=0
    assert generated(f)==[]
    f=fixture();f[1]['repair_feedback']['delay_hours']=[1000,1000]
    assert generated(f)==[]


def test_remote_resolution_needs_no_invented_technician_attendance():
    f=fixture();f[2]['operations.trouble_ticket'][0]['resolution_code']='fixed_remotely'
    f[2]['operations.work_order']=[];f[2]['operations.appointment']=[]
    assert len(generated(f))==1


def test_second_ticket_never_substitutes_for_missing_triggering_repair():
    f=fixture();data=f[2]
    other=deepcopy(data['operations.trouble_ticket'][0]);other['trouble_ticket_id']='T2'
    data['operations.trouble_ticket'].append(other)
    data['operations.work_order'][0]['trouble_ticket_id']='T2'
    rows=generated(f)
    assert [row['trouble_ticket_id']for row in rows]==['T2']


def test_repeat_attendance_can_reduce_score_without_using_dispatch_as_a_score_penalty():
    f=fixture();first=generated(f)[0]
    f=fixture();extra=deepcopy(f[2]['operations.appointment'][0]);extra['appointment_id']='V2'
    f[2]['operations.appointment'].append(extra)
    repeated=generated(f)[0]
    assert repeated['score']<=first['score']
    assert len([item for item in repeated['__meta']['repair_feedback']['evidence']if item[0].startswith('attendance:')])==2
    f=fixture();f[2]['operations.trouble_ticket'][0]['resolution_code']='fixed_remotely'
    assert generated(f)[0]['score']==first['score']


@pytest.mark.parametrize('damage',['ticket','owner','response_time','score','completion','attendance','work'])
def test_native_readback_rejects_changed_response_or_score_evidence(damage):
    f=fixture();response=generated(f)[0];data=f[2]
    if damage=='ticket':response['trouble_ticket_id']='T2'
    elif damage=='owner':response['customer_id']='C2'
    elif damage=='response_time':response['responded_at']-=timedelta(days=2)
    elif damage=='score':response['score']=0
    elif damage=='completion':data['operations.trouble_ticket'][0]['resolved_at']-=timedelta(hours=1)
    elif damage=='attendance':data['operations.appointment'][0]['arrived_at']-=timedelta(minutes=1)
    elif damage=='work':data['operations.work_order'][0]['completed_at']-=timedelta(minutes=1)
    with pytest.raises(ValueError,match='native evidence or response changed'):
        module.validate_readback(*f[:2],data,*f[3:])


def test_ordinary_contact_feedback_and_absent_option_remain_unchanged():
    f=fixture();ordinary={'customer_survey_response_id':'old','customer_id':'C1','customer_interaction_id':'I1',
        'trouble_ticket_id':None,'survey_type':'csat','score':4,'responded_at':datetime(2026,1,5)}
    f[2]['operations.nps_survey']=[deepcopy(ordinary)]
    assert generated(f)[0]==ordinary
    f=fixture();before=deepcopy(f[2]);module.append_feedback(f[0],{},*f[2:]);module.validate_readback(f[0],{},*f[2:])
    assert f[2]==before


@pytest.mark.parametrize('damage',['mapping','nullable','weights','delay','probability','owner_fk','existing_policy'])
def test_invalid_configuration_fails_before_generation(damage):
    f=fixture();spec,binding=f[:2];cfg=binding['repair_feedback']
    if damage=='mapping':cfg['ticket']['completed']='missing'
    elif damage=='nullable':next(c for t in spec['tables']if t['name']=='operations.nps_survey'for c in t['columns']if c['name']=='trouble_ticket_id')['nullable']=False
    elif damage=='weights':cfg['score_weights']=[0,0,0,0,0]
    elif damage=='delay':cfg['delay_hours']=[0,10]
    elif damage=='probability':cfg['response_share']=2
    elif damage=='owner_fk':cfg['ticket']['customer']='customer_interaction_id'
    elif damage=='existing_policy':binding['reference_eligibility']=[{'table':'operations.nps_survey','column':'trouble_ticket_id'}]
    assert module.validate(spec,binding)


def test_sql_contracts_reject_early_wrong_owner_bad_scale_and_missing_repair():
    f=fixture();rows=generated(f);spec,binding,data=f[:3]
    db=sqlite3.connect(':memory:')
    for name in ['operations.nps_survey','operations.trouble_ticket','operations.work_order','operations.appointment']:
        table=next(t for t in spec['tables']if t['name']==name)
        columns=[c['name']for c in table['columns']]
        db.execute('CREATE TABLE '+name.replace('.','_')+' ('+','.join('"'+c+'"'for c in columns)+')')
        for row in data[name]:db.execute('INSERT INTO '+name.replace('.','_')+' VALUES ('+','.join('?'for _ in columns)+')',[str(row.get(c))if isinstance(row.get(c),datetime)else row.get(c)for c in columns])
    checks=module.compile_contracts(spec,binding,lambda name:name.replace('.','_'))
    run=lambda:[db.execute(sqlglot.transpile(c['sql'],read='spark',write='sqlite')[0]).fetchone()[0]for c in checks]
    assert run()==[0,0]
    for assignment in ["responded_at='2026-01-09 10:00:00'","customer_id='C2'","score=0","customer_interaction_id='I1'", "survey_type=NULL", "score=NULL", "responded_at=NULL"]:
        db.execute('SAVEPOINT damage');db.execute('UPDATE operations_nps_survey SET '+assignment)
        assert run()[0]==1
        db.execute('ROLLBACK TO damage');db.execute('RELEASE damage')
    db.execute('SAVEPOINT attendance')
    db.execute("UPDATE operations_appointment SET arrived_at='2026-01-10 09:30:00'")
    assert run()[1]==1
    db.execute('ROLLBACK TO attendance');db.execute('RELEASE attendance')
    db.execute('DELETE FROM operations_work_order')
    assert run()[1]==1



def test_existing_checks_remain_and_only_new_ticket_reference_uses_completion_policy():
    old=deepcopy(SPEC)
    table=next(t for t in old['tables']if t['name']=='operations.nps_survey')
    table['columns']=[c for c in table['columns']if c['name']!='trouble_ticket_id']
    table['foreign_keys']=[fk for fk in table['foreign_keys']if fk['columns']!=['trouble_ticket_id']]
    old['generation']['binding'].pop('repair_feedback')
    encode=lambda checks:Counter(json.dumps(check,sort_keys=True)for check in checks)
    before=encode(compile_checks(old,lambda name:name));after=encode(compile_checks(SPEC,lambda name:name))
    assert not(before-after)
    assert sum((after-before).values())==4
    checks=compile_checks(SPEC,lambda name:name)
    assert any(c['check_id']=='before_parent_end:operations.nps_survey.responded_at<=operations.customer_interaction.ended_at'for c in checks)
    assert not any(c['check_id']=='before_parent_end:operations.nps_survey.responded_at<=operations.trouble_ticket.resolved_at'for c in checks)
