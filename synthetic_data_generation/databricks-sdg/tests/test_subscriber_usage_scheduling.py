"""Resolve owned resources after ordinary effective serving-history admission."""
from copy import deepcopy
from datetime import datetime,timedelta

import pytest

from subscriber_resource_fixture import fixture
from telco_synthetic_data_framework.generate import KeyedRandom,generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.packs import Packs
from telco_synthetic_data_framework.spec import complete_spec
from telco_synthetic_data_framework.subscriber_resources import SubscriberResources


def scheduled_fixture(monkeypatch):
    spec,world,binding,source=fixture();cfg=binding['parameters']['subscriber_resources']
    low,high,ended=datetime(2026,1,15),datetime(2026,2,15),datetime(2026,3,31)
    cfg['availability']={'table':'buyers.availability','owner':'owner','start':'began','end':'ended',
                         'status':'status','active_values':['active']}
    owner=next(r for r in source['buyers.line'] if r['key']=='P1');owner['ended']=owner['__end']=ended
    component=next(r for r in source['net.component'] if r['key']=='M');component['ended']=component['__end']=ended
    for owner in source['buyers.line']:
        intervals=[(owner['began'],None,'active')] if owner['key']!='P1' else [
            (owner['began'],low,'active'),(low,high,'suspended'),(high,ended,'active')]
        for i,(begin,end,state) in enumerate(intervals):
            source['buyers.availability'].append({'key':owner['key']+str(i),'owner':owner['key'],
                'began':begin,'ended':end,'status':state,'__start':begin,'__end':end})
    history=complete_spec(spec_from_ddl('''CREATE TABLE net.mobile_history (
        key STRING PRIMARY KEY, component STRING NOT NULL REFERENCES net.component(key),
        cell STRING NOT NULL, began TIMESTAMP NOT NULL, ended TIMESTAMP);''',name='serving-history'))['tables'][0]
    for column in history['columns']:
        if column['name']=='began':column['role']='start_time'
        elif column['name']=='ended':column['role']='end_time'
    spec['tables'].append(history)
    event=next(t for t in spec['tables'] if t['name']=='activity.event')
    next(c for c in event['columns'] if c['name']=='occurred')['role']='start_time'
    event['columns'].append({'name':'cell','type':'string','nullable':True})
    source['net.mobile_history']=[{'key':'H'+str(i),'component':'M','cell':'CELL',
        'began':begin,'ended':end,'__start':begin,'__end':end}
        for i,(begin,end) in enumerate([(component['began'],low),(high,ended)])]
    binding['temporal_references']=[{'table':'activity.event','column':'cell','source_column':'component',
        'history':'net.mobile_history','entity':'component','value':'cell','time_column':'occurred'}]
    candidates={'before_suspend':low-timedelta(microseconds=1),'suspend_boundary':low,
        'during_suspend':low+timedelta(microseconds=1),'before_reactivate':high-timedelta(microseconds=1),
        'reactivate_boundary':high,'after_reactivate':high+timedelta(microseconds=1),
        'before_termination':ended-timedelta(microseconds=1),'termination_boundary':ended}
    world.volumes={t['name']:{'rows':0} for t in spec['tables']}
    world.volumes['activity.event']={'per':'net.component','via':['component'],'mean':6}
    original=Packs.skeletons_for
    managed={cfg[n]['table'] for n in ['resource','realization','bridge','assignment','swap','access_history']}
    def fixture_inputs(packs,name,data,world,rng):
        if name in managed:return original(packs,name,data,world,rng)
        if name=='activity.event':
            components={r['key']:r for r in data['net.component']}
            return [{'__parent':components['M'],'__start':when,'__end':None,'__i':key,
                     '__preset':{'key':key,'occurred':when}} for key,when in candidates.items()]+[
                {'__parent':components['F'],'__start':low-timedelta(microseconds=1),'__end':None,
                 '__i':'fixed_without_serving_history','__preset':{'key':'fixed_without_serving_history',
                     'occurred':low-timedelta(microseconds=1)}}]
        return [{'__parent':None,'__start':r.get('__start',datetime(2020,1,1)),
                 '__end':r.get('__end'),'__i':r['key'],'__fixed_start':True,
                 '__records_addition':True,
                 '__preset':{k:v for k,v in r.items() if not k.startswith('__')}} for r in source.get(name,[])]
    monkeypatch.setattr(Packs,'skeletons_for',fixture_inputs)
    monkeypatch.setattr(Packs,'parent_table',lambda packs,name:'net.component' if name=='activity.event' else name)
    return spec,world,binding,candidates


def test_full_generation_resolves_only_temporally_admitted_events_without_moving_clocks(monkeypatch):
    spec,world,binding,candidates=scheduled_fixture(monkeypatch)
    admitted=[];original=SubscriberResources.prepare
    def observe(planner,name,skeletons,data):
        if name==planner.usage_table:admitted.append({s['__preset']['key'] for s in skeletons})
        return original(planner,name,skeletons,data)
    monkeypatch.setattr(SubscriberResources,'prepare',observe)
    data=generate(spec,world,binding)
    events={r['key']:r for r in data['activity.event']}
    assert set(events)=={'before_suspend','reactivate_boundary','after_reactivate','before_termination'}
    assert admitted==[set(events)]
    assignments=data['net.assignment'];profiles={r['key']:r for r in data['inventory.sim']}
    bridge={r['realization']:r['component'] for r in data['net.bridge']}
    for key,event in events.items():
        assert event['occurred']==event['__start']==candidates[key] and event['cell']=='CELL'
        effective=[r for r in assignments if bridge[r['realization']]=='M' and r['began']<=event['occurred']
                   and (r['ended'] is None or event['occurred']<r['ended'])]
        assert len(effective)==1 and event['sim']==effective[0]['sim'] and profiles[event['sim']]['owner']=='P1'
    planner=SubscriberResources(spec,binding,world,KeyedRandom(world.seed));planner.audit_public(data)
    assert data==generate(spec,world,binding)


def test_admitted_event_with_missing_owner_reservation_still_fails_closed(monkeypatch):
    spec,world,binding,_=scheduled_fixture(monkeypatch)
    original=SubscriberResources.prepare
    def missing_reservation(planner,name,skeletons,data):
        if name==planner.usage_table:
            planner.plan(data);planner.reservations['P1']=[]
        return original(planner,name,skeletons,data)
    monkeypatch.setattr(SubscriberResources,'prepare',missing_reservation)
    with pytest.raises(ValueError,match='no unique active subscriber reservation'):
        generate(spec,world,binding)
