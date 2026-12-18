from copy import deepcopy
from datetime import date,timedelta
import pytest
from telco_synthetic_data_framework.generate import generate,World,KeyedRandom
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.association_events import AssociationEvents


def fixture():
    s=spec_from_ddl('''
CREATE TABLE x.person (id TEXT PRIMARY KEY);
CREATE TABLE x.ticket_owner (id TEXT PRIMARY KEY, person_id TEXT REFERENCES x.person(id));
CREATE TABLE x.contact_owner (id TEXT PRIMARY KEY, person_id TEXT REFERENCES x.person(id));
CREATE TABLE x.ticket (id TEXT PRIMARY KEY, opened TIMESTAMP);
CREATE TABLE x.contact (id TEXT PRIMARY KEY, logged TIMESTAMP);
CREATE TABLE x.ticket_party (ticket_id TEXT REFERENCES x.ticket(id), owner_id TEXT REFERENCES x.ticket_owner(id), PRIMARY KEY(ticket_id,owner_id));
CREATE TABLE x.contact_party (contact_id TEXT REFERENCES x.contact(id), owner_id TEXT REFERENCES x.contact_owner(id), PRIMARY KEY(contact_id,owner_id));
''',name='association')
    ts={t['name']:t for t in s['tables']}
    for name,col in [('x.ticket','opened'),('x.contact','logged')]:next(c for c in ts[name]['columns'] if c['name']==col)['role']='created_at'
    b={'concepts':{},'behaviors':[]}
    for name in ['x.ticket_owner','x.contact_owner']:b['behaviors'].append({'kind':'records','table':name,'parent':'x.person','parent_column':'person_id','fields':{},'needs':['x.person'],'lifetime':'inherit'})
    for links,event,col,owners in [('x.ticket_party','x.ticket','ticket_id','x.ticket_owner'),('x.contact_party','x.contact','contact_id','x.contact_owner')]:b['behaviors'].append({'kind':'records','table':links,'parent':event,'parent_column':col,'fields':{},'needs':[event,owners],'lifetime':'inherit','reference_choices':{'owner_id':{'table':owners,'required':True}}})
    b['association_events']=[{'source':{'table':'x.ticket','time':'opened','links':'x.ticket_party','event':'ticket_id','owner':'owner_id','owner_key':'person_id'},'target':{'table':'x.contact','time':'logged','links':'x.contact_party','event':'contact_id','owner':'owner_id','owner_key':'person_id'},'share':0.85,'after_hours':[0.1,4]}]
    w=World(seed=931,start=date(2026,8,1),end=date(2026,10,31),customers=100,volumes={'x.person':{'rows':100,'age_days':[2000,2200],'churn_share':0},'x.ticket':{'rows':120,'in_window':True},'x.contact':{'rows':200,'in_window':True}})
    return s,b,w


def test_causal_events_use_same_party_across_distinct_wrappers():
    s,b,w=fixture();d=generate(s,w,b)
    assert d==generate(s,w,b)
    assert 280<len(d['x.contact'])<320
    src={r['ticket_id']:r['owner_id'] for r in d['x.ticket_party']};dst={r['contact_id']:r['owner_id'] for r in d['x.contact_party']}
    sp={r['id']:r['person_id'] for r in d['x.ticket_owner']};tp={r['id']:r['person_id'] for r in d['x.contact_owner']}
    tickets={r['id']:r for r in d['x.ticket']}
    for row in d['x.contact']:
        receipt=row.get('__meta',{}).get('association_event')
        if receipt:
            assert sp[src[receipt['source']]]==tp[dst[row['id']]]
            delta=(row['logged']-tickets[receipt['source']]['opened']).total_seconds()/3600
            assert 0.1<=delta<=4 and row['logged']<=w.end_ts
    plain=deepcopy(b);plain.pop('association_events');baseline=generate(s,w,plain)
    assert d['x.ticket']==baseline['x.ticket']
    assert all(row in d['x.contact'] for row in baseline['x.contact'])


@pytest.mark.parametrize('share',[float('nan'),-0.1,2,True])
def test_invalid_shares_fail_before_generation(share):
    s,b,w=fixture();b['association_events'][0]['share']=share
    with pytest.raises(ValueError,match='association_events'):generate(s,w,b)


def test_cross_identity_owner_is_rejected():
    s,b,w=fixture();table=next(t for t in s['tables'] if t['name']=='x.contact_owner');table['foreign_keys'][0]['references_table']='x.ticket'
    with pytest.raises(ValueError,match='same identity'):generate(s,w,b)


def test_late_contacts_are_not_backdated_into_the_window():
    s,b,w=fixture();b['association_events'][0]['after_hours']=[10000,10000]
    assert len(generate(s,w,b)['x.contact'])==200


def test_changed_final_clock_is_rejected():
    s,b,w=fixture();d=generate(s,w,b);plan=AssociationEvents(s,b,w,KeyedRandom(w.seed));plan.capture('x.contact',d)
    row=next(r for r in d['x.contact'] if r.get('__meta',{}).get('association_event'));row['logged']+=timedelta(microseconds=1)
    with pytest.raises(ValueError,match='time or owner changed'):plan.validate(d)
