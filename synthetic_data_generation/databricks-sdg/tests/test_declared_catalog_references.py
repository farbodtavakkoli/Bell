from datetime import date

from telco_synthetic_data_framework.generate import World,generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


def fixture():
    spec=spec_from_ddl("""CREATE TABLE care.ticket_specification(id TEXT PRIMARY KEY,name TEXT);
    CREATE TABLE care.ticket(id TEXT PRIMARY KEY, opened TIMESTAMP,
      specification_id TEXT REFERENCES care.ticket_specification(id));""", name='care-catalog')
    spec.pop('generation',None)
    ticket=next(t for t in spec['tables'] if t['name']=='care.ticket')
    next(c for c in ticket['columns'] if c['name']=='opened')['role']='created_at'
    world=World(seed=17,start=date(2026,8,1),end=date(2026,10,31),customers=100,
        volumes={'care.ticket':{'rows':100,'in_window':True},
                 'care.ticket_specification':{'rows':0,'age_days':[2600,3000],
                      'catalog_entries':[{'id':'outage','name':'Service outage'},
                                         {'id':'billing','name':'Billing issue'}]}})
    return spec,world


def test_declared_definitions_with_event_words_remain_optional_reference_supply():
    spec,world=fixture();a=generate(spec,world,{'concepts':{}})
    assert a==generate(spec,world,{'concepts':{}})
    assert len(a['care.ticket'])==100
    assert {r['specification_id'] for r in a['care.ticket']}=={'outage','billing'}
    definitions={r['id']:r for r in a['care.ticket_specification']}
    assert all(definitions[r['specification_id']]['__start']<=r['opened'] for r in a['care.ticket'])


def test_ordinary_optional_event_references_keep_recent_related_event_policy():
    spec,world=fixture()
    world.volumes['care.ticket_specification']={'rows':2,'age_days':[2600,3000]}
    rows=generate(spec,world,{'concepts':{}})['care.ticket']
    assert len(rows)==100 and all(r['specification_id'] is None for r in rows)
