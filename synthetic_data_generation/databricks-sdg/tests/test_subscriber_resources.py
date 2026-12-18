"""Native ownership, technology, reservation and public-readback tests."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path

import pytest

from subscriber_resource_fixture import fixture, public_fixture
from telco_synthetic_data_framework.generate import KeyedRandom, generate
from telco_synthetic_data_framework.subscriber_resources import SubscriberResources


def ready():
    spec, world, binding, data = fixture()
    planner = SubscriberResources(spec,binding,world,KeyedRandom(world.seed))
    return spec, world, binding, public_fixture(planner,data), planner


def test_line_owned_sim_profiles_share_only_between_components_of_the_same_line():
    _,_,_,data,p = ready()
    p.validate_readback(data)
    owners = {row['key']:row['owner'] for row in data['inventory.sim']}
    assert {owner for owner in owners.values() if owner is not None} == {'P0','P1'}
    assert all(row['device'] is None for row in data['inventory.sim'])
    assert sum(row['owner'] is None for row in data['inventory.sim']) == 3
    assert {row['kind'] for row in data['inventory.sim']} == {'physical','esim'}
    by_component = {row['realization']:row['component'] for row in data['net.bridge']}
    used = {}
    for row in data['net.assignment']:
        if row['sim']:
            used.setdefault(by_component[row['realization']],set()).add(row['sim'])
    assert used['V'] == used['D']
    assert not used['V'] & used['M']


def test_repeated_swaps_use_one_public_chronological_chain_per_owner():
    _,_,_,data,p = ready()
    sims = {row['key']:row for row in data['inventory.sim']}
    by_owner = {}
    for event in data['security.change']:
        old,new = sims[event['old']],sims[event['new']]
        assert old['owner'] == new['owner']
        assert old['status'] == 'swapped'
        assert new['began'] == event['occurred']
        by_owner.setdefault(old['owner'],[]).append(event)
    assert len(by_owner['P0']) == 4
    assert len(by_owner['P1']) == 2
    for events in by_owner.values():
        events.sort(key=lambda row:row['occurred'])
        assert all(first['new']==second['old'] for first,second in zip(events,events[1:]))
    p.audit_public(data)


def test_usage_resolves_effective_sim_without_changing_event_identity_or_time():
    _,_,_,data,p = ready()
    component = next(row for row in data['net.component'] if row['key']=='D')
    changes = sorted([row for row in data['security.change'] if row['component'] in {'V','D'}],key=lambda row:row['occurred'])
    at = changes[0]['occurred']
    times = [at-timedelta(microseconds=1),at,at+timedelta(microseconds=1)]
    skeletons = [{'__parent':component,'__start':when,'__i':'event'+str(i)} for i,when in enumerate(times)]
    result = p.prepare('activity.event',skeletons,data)
    assert [row['__i'] for row in result] == ['event0','event1','event2']
    assert [row['__start'] for row in result] == times
    assert [row['__preset']['sim'] for row in result] == [changes[0]['old'],changes[0]['new'],changes[0]['new']]
    data['activity.event'] = [{'key':'event'+str(i),'component':'D','occurred':when,'sim':row['__preset']['sim']}
                              for i,(when,row) in enumerate(zip(times,result))]
    # Public reconstruction does not read the planner's private reservations.
    p.reservations = {}
    p.audit_public(data)


@pytest.mark.parametrize('kind,equipment,access',[('F','ONT','Agpon'),('L','ROUTER','Avdsl2'),
                                              ('W','GATEWAY','Aethernet'),('E','ROUTER','Aethernet')])
def test_nonmobile_realizations_use_technology_compatible_resources(kind,equipment,access):
    _,_,_,data,p = ready()
    ids = {row['realization'] for row in data['net.bridge'] if row['component']==kind}
    rows = [row for row in data['net.assignment'] if row['realization'] in ids]
    assert rows and all(row['sim'] is None and row['equipment']==equipment and row['access']==access for row in rows)
    p.audit_public(data)


def test_actual_equipment_and_location_boundaries_split_subscriber_realizations():
    spec,world,binding,data = fixture()
    split = datetime(2026,2,1)
    first = next(row for row in data['net.location_history'] if row['component']=='F')
    first['ended']=split
    data['net.location_history'].append({**first,'key':'LOC-F-LATER','began':split,'ended':None,'area':'NEW'})
    data['net.access'].append({'key':'NEW-GPON','technology':'gpon','area':'NEW','began':split,'__start':split,'__end':None})
    p=SubscriberResources(spec,binding,world,KeyedRandom(world.seed));public_fixture(p,data)
    rows=sorted([row for row in data['net.realization'] if row['component']=='F'],key=lambda row:row['began'])
    assert len(rows)==2 and rows[0]['ended']==rows[1]['began']==split
    assert rows[0]['access']=='Agpon' and rows[1]['access']=='NEW-GPON'
    p.validate_readback(data)


@pytest.mark.parametrize('damage',['cross_owner','wired_sim','wrong_equipment','wrong_access','wrong_spec',
                                  'assignment_gap','assignment_overlap','swap_old','usage_stale','missing_sim','owner_fk'])
def test_public_reconstruction_rejects_ownership_technology_and_clock_corruption(damage):
    _,_,_,data,p=ready()
    component_by_real={row['realization']:row['component'] for row in data['net.bridge']}
    mobile=next(row for row in data['net.assignment'] if component_by_real[row['realization']]=='M')
    fixed=next(row for row in data['net.assignment'] if component_by_real[row['realization']]=='F')
    if damage=='cross_owner':mobile['sim']=next(row['sim'] for row in data['net.assignment'] if component_by_real[row['realization']]=='D')
    elif damage=='wired_sim':fixed['sim']=mobile['sim']
    elif damage=='wrong_equipment':fixed['equipment']='GATEWAY'
    elif damage=='wrong_access':fixed['access']='Avdsl2'
    elif damage=='wrong_spec':next(row for row in data['net.realization'] if row['component']=='M')['spec']='Rfiber'
    elif damage=='assignment_gap':mobile['began']+=timedelta(seconds=1)
    elif damage=='assignment_overlap':data['net.assignment'].append({**mobile,'key':'DUPLICATE'})
    elif damage=='swap_old':data['security.change'][0]['old']=next(row['key'] for row in data['inventory.sim'] if row['owner']=='P1')
    elif damage=='usage_stale':
        changes=sorted([row for row in data['security.change'] if row['component']=='M'],key=lambda row:row['occurred'])
        data['activity.event']=[{'key':'BAD','component':'M','sim':changes[0]['old'],'occurred':changes[-1]['occurred']+timedelta(seconds=1)}]
    elif damage=='missing_sim':data['inventory.sim']=[row for row in data['inventory.sim'] if row['key']!=mobile['sim']]
    elif damage=='owner_fk':next(row for row in data['inventory.sim'] if row['key']==mobile['sim'])['owner']='P0'
    with pytest.raises(ValueError,match='subscriber_resources'):
        p.audit_public(data)


@pytest.mark.parametrize('damage',['equipment_gap','equipment_overlap','missing_access','incompatible_spec','capacity'])
def test_planning_fails_closed_on_unavailable_or_ambiguous_resources(damage):
    spec,world,binding,data=fixture()
    if damage=='equipment_gap':data['net.equipment_history']=[row for row in data['net.equipment_history'] if row['component']!='F']
    elif damage=='equipment_overlap':data['net.equipment_history'].append({**data['net.equipment_history'][0],'key':'OTHER'})
    elif damage=='missing_access':data['net.access']=[row for row in data['net.access'] if row['technology']!='gpon']
    elif damage=='incompatible_spec':data['catalog.service']=[row for row in data['catalog.service'] if row['key']!='Rvoice']
    elif damage=='capacity':binding['parameters']['subscriber_resources']['capacity']=1
    p=SubscriberResources(spec,binding,world,KeyedRandom(world.seed))
    with pytest.raises(ValueError,match='subscriber_resources'):
        p.plan(data)


def test_terminated_line_releases_assignments_and_retires_its_last_sim():
    spec,world,binding,data=fixture();ended=datetime(2026,2,15)
    owner=next(row for row in data['buyers.line'] if row['key']=='P1');owner['ended']=ended
    component=next(row for row in data['net.component'] if row['key']=='M');component['ended']=ended
    p=SubscriberResources(spec,binding,world,KeyedRandom(world.seed));public_fixture(p,data)
    sims=[row for row in data['inventory.sim'] if row['owner']=='P1']
    assert max(sims,key=lambda row:row['began'])['status']=='retired'
    ids={row['realization'] for row in data['net.bridge'] if row['component']=='M'}
    assert all(row['ended']<=ended for row in data['net.assignment'] if row['realization'] in ids)
    p.validate_readback(data)


def test_public_suspension_and_reactivation_prevent_usage_during_suspension():
    spec,world,binding,data=fixture();low=datetime(2026,1,15);high=datetime(2026,2,15)
    cfg=binding['parameters']['subscriber_resources'];cfg['availability']={'table':'buyers.availability',
        'owner':'owner','start':'began','end':'ended','status':'status','active_values':['active']}
    for owner in data['buyers.line']:
        data['buyers.availability'] += [{'key':owner['key']+str(i),'owner':owner['key'],'began':begin,'ended':end,'status':state}
            for i,(begin,end,state) in enumerate([(owner['began'],low,'active'),(low,high,'suspended'),(high,None,'active')])]
    p=SubscriberResources(spec,binding,world,KeyedRandom(world.seed));public_fixture(p,data)
    component=next(row for row in data['net.component'] if row['key']=='M')
    with pytest.raises(ValueError,match='active subscriber'):
        p.prepare('activity.event',[{'__parent':component,'__start':low+timedelta(days=1)}],data)
    rows=p.prepare('activity.event',[{'__parent':component,'__start':high}],data)
    assert rows[0]['__preset']['sim']


def test_current_suspension_has_public_sim_and_realization_states():
    spec,world,binding,data=fixture();low=datetime(2026,2,15)
    cfg=binding['parameters']['subscriber_resources'];cfg['swap_share']=0
    cfg['availability']={'table':'buyers.availability','owner':'owner','start':'began','end':'ended',
                         'status':'status','active_values':['active']}
    for owner in data['buyers.line']:
        data['buyers.availability'] += [{'key':owner['key']+str(i),'owner':owner['key'],'began':begin,'ended':end,'status':state}
            for i,(begin,end,state) in enumerate([(owner['began'],low,'active'),(low,None,'suspended')])]
    p=SubscriberResources(spec,binding,world,KeyedRandom(world.seed));public_fixture(p,data)
    assert {r['status'] for r in data['inventory.sim'] if r['owner'] is not None}=={'suspended'}
    mobile={r['key'] for r in data['net.component'] if r['spec'] in ['Cvoice','Cdata']}
    assert {r['status'] for r in data['net.realization'] if r['component'] in mobile}=={'inactive'}
    p.expected.clear();p.audit_public(data)
    next(r for r in data['net.realization'] if r['component'] in mobile)['status']='active'
    with pytest.raises(ValueError,match='realization state'):
        p.audit_public(data)


@pytest.mark.parametrize('damage',['unknown','path','fk','timestamp','duplicate_rule','capacity','probability','mobile_wired'])
def test_invalid_mappings_are_rejected_before_generation(damage):
    spec,world,binding,_=fixture();c=binding['parameters']['subscriber_resources']
    if damage=='unknown':c['unknown']=True
    elif damage=='path':c['component']['kind']='missing.kind'
    elif damage=='fk':c['resource']['owner']='device'
    elif damage=='timestamp':next(t for t in spec['tables'] if t['name']=='net.component')['columns'][3]['type']='date'
    elif damage=='duplicate_rule':c['rules'].append(deepcopy(c['rules'][0]))
    elif damage=='capacity':c['capacity']=True
    elif damage=='probability':c['swap_share']=float('nan')
    elif damage=='mobile_wired':c['rules'][0]['access']=['ethernet']
    with pytest.raises(ValueError,match='subscriber_resources'):
        SubscriberResources(spec,binding,world,KeyedRandom(world.seed))


def test_default_absence_and_null_leave_existing_generation_identical():
    from test_roaming_trips import fixture as roaming_fixture
    spec,world,binding=roaming_fixture();before=generate(spec,world,binding)
    binding['parameters']['subscriber_resources']=None
    assert generate(spec,world,binding)==before


def test_public_readback_rejects_any_final_planned_value_change_without_repair():
    _,_,_,data,p=ready();data['inventory.sim'][0]['device']='invented'
    original=deepcopy(data)
    with pytest.raises(ValueError,match='final public'):
        p.validate_readback(data)
    assert data==original


def test_required_edges_are_rejected_if_cycle_resolution_drops_one():
    spec,world,binding,_=fixture();p=SubscriberResources(spec,binding,world,KeyedRandom(world.seed))
    with pytest.raises(ValueError,match='dependency'):
        p.check_order(list(reversed([t['name'] for t in spec['tables']])))


def test_ordinary_generator_emits_public_ownership_and_effective_usage_from_skeletons():
    spec,world,binding,_=fixture()
    cfg=binding['parameters']['subscriber_resources'];cfg['rules']=[cfg['rules'][1]]
    cfg['stock']=1;cfg['swap_share']=1;cfg['swap_max']=2
    world.volumes={table['name']:{'rows':0} for table in spec['tables']}
    world.volumes.update({
        'buyers.line':{'rows':0,'catalog_entries':[{'key':'P0','customer':'C0'},{'key':'P1','customer':'C1'}],
                       'age_days':[1000,1000]},
        'catalog.service':{'rows':0,'catalog_entries':[{'key':'DATA','kind':'data','role':'resource_facing'}],
                           'age_days':[2000,2000]},
        'catalog.resource':{'rows':0,'catalog_entries':[{'key':'PHYSICAL','kind':'sim'},{'key':'ESIM','kind':'profile'}],
                            'age_days':[2000,2000]},
        'net.component':{'per':'buyers.line','via':['owner'],'mean':1},
        'activity.event':{'per':'net.component','via':['component'],'mean':5,'in_window':True},
    })
    first=generate(spec,world,binding)
    assert first==generate(spec,world,binding)
    assert len(first['net.component'])==2
    assert len(first['inventory.sim'])==7
    assert len(first['security.change'])==4
    assert first['activity.event']
    planner=SubscriberResources(spec,binding,world,KeyedRandom(world.seed))
    # Independent audit starts with no private plan at all.
    planner.audit_public(first)


def test_shared_realizations_remain_separate_and_cannot_reassign_owned_access_history():
    _,_,_,data,p=ready()
    shared={'__parent':None,'__start':datetime(2020,1,1),'__end':None,'__i':'SHARED',
            '__preset':{'key':'SHARED','spec':'Rfiber','access':'Agpon'}}
    result=p.prepare('net.realization',[deepcopy(shared)],data)
    assert result[0]['__preset']=={**shared['__preset'],'component':None}
    original=deepcopy(data['net.realization'])
    data['net.realization'].append({'key':'SHARED','component':None,'spec':'Rfiber','began':datetime(2020,1,1),
                                    'ended':None,'access':'Agpon','status':'active'})
    view=p.behavior_data('net.access_history',data)
    assert [row['key'] for row in view['net.realization']]==['SHARED']
    assert data['net.realization'][:-1]==original
    p.audit_public(data)


@pytest.mark.parametrize('damage',['missing_bridge','extra_realization','wrong_location','wrong_access_history',
                                  'wrong_resource_spec','swap_boundary','component_owner_lifetime'])
def test_independent_public_audit_checks_complete_provenance(damage):
    _,_,_,data,p=ready()
    if damage=='missing_bridge':data['net.bridge'].pop()
    elif damage=='extra_realization':data['net.realization'].append({**data['net.realization'][0],'key':'UNLINKED'})
    elif damage=='wrong_location':next(row for row in data['net.location_history'] if row['component']=='F')['area']='OTHER'
    elif damage=='wrong_access_history':data['net.access_history'][0]['access']='Avdsl2'
    elif damage=='wrong_resource_spec':data['inventory.sim'][0]['spec']='MISSING'
    elif damage=='component_owner_lifetime':data['buyers.line'][0]['began']=datetime(2026,1,1)
    elif damage=='swap_boundary':
        event=data['security.change'][0];event['occurred']+=timedelta(seconds=1)
        next(row for row in data['inventory.sim'] if row['key']==event['new'])['began']=event['occurred']
    p.reservations={};p.expected={}
    with pytest.raises(ValueError,match='subscriber_resources'):
        p.audit_public(data)


@pytest.mark.parametrize('conflict',[False,True])
def test_planned_field_matches_validate_constraints_without_reselecting(conflict):
    from telco_synthetic_data_framework.effects import apply_matches
    from telco_synthetic_data_framework.packs import Packs
    spec,world,binding,data,p=ready()
    binding['effects']=[{'type':'match','table':'inventory.sim','column':'spec','attribute':'kind',
        'by':'inventory.sim.kind','map':{'physical':['profile' if conflict else 'sim'],
                                       'esim':['sim' if conflict else 'profile']}}]
    for row in data['inventory.sim']:row['__meta']={'subscriber_resource':True}
    packs=Packs(binding,spec);packs.subscriber_resources=p;before=deepcopy(data)
    if conflict:
        with pytest.raises(ValueError,match='match conflicts with planned field'):
            apply_matches(packs,data,KeyedRandom(world.seed))
    else:
        apply_matches(packs,data,KeyedRandom(world.seed));p.validate_readback(data)
    assert data==before


def test_unrelated_scalar_and_historical_matches_run_on_marked_usage_and_validate_readback():
    from telco_synthetic_data_framework.effects import apply_matches,validate_history_match_readback,validate_effects
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    from telco_synthetic_data_framework.spec import complete_spec
    from telco_synthetic_data_framework.packs import Packs
    spec,world,binding,data,p=ready()
    tables=complete_spec(spec_from_ddl('''
        CREATE TABLE policy.catalog (key STRING PRIMARY KEY, category STRING NOT NULL,
            began TIMESTAMP NOT NULL, ended TIMESTAMP);
        CREATE TABLE policy.history (key STRING PRIMARY KEY,
            component STRING NOT NULL REFERENCES net.component(key), category STRING NOT NULL,
            began TIMESTAMP NOT NULL, ended TIMESTAMP);
    ''',name='usage-policy'))['tables']
    spec['tables'].extend(tables)
    event=next(t for t in spec['tables'] if t['name']=='activity.event')
    event['columns'] += [{'name':'tag','type':'string','nullable':False},
                         {'name':'label','type':'string','nullable':True},
                         {'name':'policy','type':'string','nullable':True}]
    event['foreign_keys'].append({'columns':['policy'],'references_table':'policy.catalog','references_columns':['key']})
    data['policy.catalog']=[{'key':key,'category':kind,'began':datetime(2020,1,1),'ended':None}
                            for key,kind in [('OLD','old'),('NEW','new')]]
    data['policy.history']=[{'key':'H','component':'M','category':'new','began':datetime(2020,1,1),'ended':None}]
    parent=next(row for row in data['net.component'] if row['key']=='M')
    prepared=p.prepare('activity.event',[{'__parent':parent,'__start':datetime(2026,3,1)}],data)[0]
    row={'key':'U','component':'M','occurred':datetime(2026,3,1),'tag':'mobile','label':'wrong',
         'policy':'OLD','__meta':prepared['__meta'],**prepared['__preset']}
    data['activity.event']=[row];original_sim=row['sim']
    binding['effects']=[{'type':'match','table':'activity.event','column':'label','by':'activity.event.tag',
                         'map':{'mobile':['mobile-label']}},
        {'type':'match','table':'activity.event','column':'policy','attribute':'category',
         'by':'policy.history.category','same_value':True,'history_match':{
             'source':'component','entity':'component','start':'began','end':'ended','time_column':'occurred',
             'target_interval':{'start':'began','end':'ended'}}}]
    assert not validate_effects(spec,binding)
    packs=Packs(binding,spec);packs.subscriber_resources=p
    apply_matches(packs,data,KeyedRandom(world.seed))
    assert row['label']=='mobile-label' and row['policy']=='NEW' and row['sim']==original_sim
    validate_history_match_readback(packs,data);p.validate_readback(data)
    row['policy']='OLD'
    with pytest.raises(ValueError,match='final reference is not eligible'):
        validate_history_match_readback(packs,data)


@pytest.mark.parametrize('policy',['null','error'])
def test_planned_field_conflicting_missing_match_policy_is_not_ignored(policy):
    from telco_synthetic_data_framework.effects import apply_matches
    from telco_synthetic_data_framework.packs import Packs
    spec,world,binding,data,p=ready()
    binding['effects']=[{'type':'match','table':'inventory.sim','column':'spec','attribute':'kind',
        'by':'inventory.sim.kind','map':{},'on_missing':policy}]
    for row in data['inventory.sim']:row['__meta']={'subscriber_resource':True}
    packs=Packs(binding,spec);packs.subscriber_resources=p;before=deepcopy(data)
    with pytest.raises(ValueError,match='conflicts with planned field|no compatible reference'):
        apply_matches(packs,data,KeyedRandom(world.seed))
    assert data==before


@pytest.mark.parametrize('conflict',[False,True])
def test_planned_usage_history_constraint_is_checked_and_saved_for_final_readback(conflict):
    from telco_synthetic_data_framework.effects import apply_matches,validate_history_match_readback
    from telco_synthetic_data_framework.packs import Packs
    spec,world,binding,data,p=ready()
    resource=next(t for t in spec['tables'] if t['name']=='inventory.sim')
    resource['columns'].append({'name':'ended','type':'timestamp','nullable':True})
    for sim in data['inventory.sim']:sim['ended']=None
    parent=next(row for row in data['net.component'] if row['key']=='M')
    prepared=p.prepare('activity.event',[{'__parent':parent,'__start':datetime(2026,3,1)}],data)[0]
    event={'key':'U','component':'M','occurred':datetime(2026,3,1),'__meta':prepared['__meta'],**prepared['__preset']}
    data['activity.event']=[event]
    sim=next(row for row in data['inventory.sim'] if row['key']==event['sim'])
    kind=sim['kind'];wanted=next(k for k in ['physical','esim'] if k!=kind) if conflict else kind
    data['buyers.availability']=[{'key':'H','owner':'P1','began':datetime(2020,1,1),'ended':None,'status':wanted}]
    binding['effects']=[{'type':'match','table':'activity.event','column':'sim','attribute':'kind',
        'by':'buyers.availability.status','same_value':True,'history_match':{
            'source':'component.owner','entity':'owner','start':'began','end':'ended','time_column':'occurred',
            'target_interval':{'start':'began','end':'ended'}}}]
    packs=Packs(binding,spec);packs.subscriber_resources=p;before=deepcopy(data)
    if conflict:
        with pytest.raises(ValueError,match='history_match conflicts with planned field'):
            apply_matches(packs,data,KeyedRandom(world.seed))
        assert data==before
    else:
        apply_matches(packs,data,KeyedRandom(world.seed));assert data==before
        validate_history_match_readback(packs,data)
        event['occurred']+=timedelta(seconds=1)
        with pytest.raises(ValueError,match='final event source or time changed'):
            validate_history_match_readback(packs,data)
