"""Alternate public schema for subscriber resource ownership fixtures."""
from datetime import date, datetime
from telco_synthetic_data_framework.generate import World
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec


def fixture():
    spec = complete_spec(spec_from_ddl('''
      CREATE TABLE buyers.line (key STRING PRIMARY KEY, customer STRING NOT NULL,
        began TIMESTAMP NOT NULL, ended TIMESTAMP);
      CREATE TABLE catalog.service (key STRING PRIMARY KEY, kind STRING NOT NULL, role STRING NOT NULL);
      CREATE TABLE net.component (key STRING PRIMARY KEY, owner STRING NOT NULL REFERENCES buyers.line(key),
        spec STRING NOT NULL REFERENCES catalog.service(key), began TIMESTAMP NOT NULL, ended TIMESTAMP);
      CREATE TABLE catalog.resource (key STRING PRIMARY KEY, kind STRING NOT NULL);
      CREATE TABLE inventory.device (key STRING PRIMARY KEY);
      CREATE TABLE inventory.sim (key STRING PRIMARY KEY, owner STRING REFERENCES buyers.line(key),
        began TIMESTAMP NOT NULL, kind STRING NOT NULL, status STRING NOT NULL,
        spec STRING NOT NULL REFERENCES catalog.resource(key), device STRING REFERENCES inventory.device(key));
      CREATE TABLE net.access (key STRING PRIMARY KEY, technology STRING NOT NULL, area STRING NOT NULL,
        began TIMESTAMP NOT NULL);
      CREATE TABLE net.realization (key STRING PRIMARY KEY, component STRING REFERENCES net.component(key),
        spec STRING NOT NULL REFERENCES catalog.service(key), began TIMESTAMP NOT NULL, ended TIMESTAMP,
        status STRING NOT NULL, access STRING REFERENCES net.access(key));
      CREATE TABLE net.bridge (key STRING PRIMARY KEY, component STRING NOT NULL REFERENCES net.component(key),
        realization STRING NOT NULL REFERENCES net.realization(key), began TIMESTAMP NOT NULL, ended TIMESTAMP);
      CREATE TABLE inventory.cpe (key STRING PRIMARY KEY, kind STRING NOT NULL);
      CREATE TABLE net.equipment_history (key STRING PRIMARY KEY, component STRING NOT NULL REFERENCES net.component(key),
        equipment STRING NOT NULL REFERENCES inventory.cpe(key), began TIMESTAMP NOT NULL, ended TIMESTAMP);
      CREATE TABLE net.location_history (key STRING PRIMARY KEY, component STRING NOT NULL REFERENCES net.component(key),
        area STRING NOT NULL, began TIMESTAMP NOT NULL, ended TIMESTAMP);
      CREATE TABLE net.access_history (key STRING PRIMARY KEY, realization STRING NOT NULL REFERENCES net.realization(key),
        access STRING NOT NULL REFERENCES net.access(key), began TIMESTAMP NOT NULL, ended TIMESTAMP);
      CREATE TABLE net.assignment (key STRING PRIMARY KEY, realization STRING NOT NULL REFERENCES net.realization(key),
        sim STRING REFERENCES inventory.sim(key), equipment STRING REFERENCES inventory.cpe(key),
        access STRING REFERENCES net.access(key), began TIMESTAMP NOT NULL, ended TIMESTAMP);
      CREATE TABLE security.change (key STRING PRIMARY KEY, component STRING NOT NULL REFERENCES net.component(key),
        old STRING NOT NULL REFERENCES inventory.sim(key), new STRING NOT NULL REFERENCES inventory.sim(key), occurred TIMESTAMP NOT NULL);
      CREATE TABLE activity.event (key STRING PRIMARY KEY, component STRING NOT NULL REFERENCES net.component(key),
        sim STRING REFERENCES inventory.sim(key), occurred TIMESTAMP NOT NULL);
      CREATE TABLE buyers.availability (key STRING PRIMARY KEY, owner STRING NOT NULL REFERENCES buyers.line(key),
        began TIMESTAMP NOT NULL, ended TIMESTAMP, status STRING NOT NULL);
    ''', name='subscriber-resources'))
    for table in spec['tables']:
        for col in table['columns']:
            if col['name'] == 'began':
                col['role'] = 'start_time'
            if col['name'] == 'ended':
                col['role'] = 'end_time'
            if col['name'] == 'occurred':
                col['role'] = 'event_time'
    cfg = {
        'owner': {'table':'buyers.line','start':'began','end':'ended','customer':'customer'},
        'component': {'table':'net.component','owner':'owner','start':'began','end':'ended','kind':'spec.kind'},
        'resource': {'table':'inventory.sim','owner':'owner','start':'began','kind':'kind','status':'status','specification':'spec','device':'device'},
        'resource_specification': {'table':'catalog.resource','kind':'kind'},
        'realization': {'table':'net.realization','component':'component','specification':'spec','start':'began','end':'ended','status':'status','access':'access'},
        'specification': {'table':'catalog.service','kind':'kind','role':'role'},
        'bridge': {'table':'net.bridge','component':'component','realization':'realization','start':'began','end':'ended'},
        'assignment': {'table':'net.assignment','realization':'realization','resource':'sim','equipment':'equipment','access':'access','start':'began','end':'ended'},
        'swap': {'table':'security.change','component':'component','old':'old','new':'new','time':'occurred'},
        'usage': {'table':'activity.event','component':'component','resource':'sim','time':'occurred'},
        'equipment_history': {'table':'net.equipment_history','component':'component','value':'equipment','start':'began','end':'ended'},
        'equipment': {'table':'inventory.cpe','kind':'kind'},
        'location_history': {'table':'net.location_history','component':'component','area':'area','start':'began','end':'ended'},
        'access': {'table':'net.access','technology':'technology','area':'area','start':'began'},
        'access_history': {'table':'net.access_history','realization':'realization','value':'access','start':'began','end':'ended'},
        'resource_kinds': {'physical':['sim'],'esim':['profile']},'stock':3,'swap_share':1,'swap_max':2,
        'rules':[{'kind':kind,'mobile':kind in ['voice','data'],'access':access,'equipment':equipment}
                 for kind,access,equipment in [('voice',[],[]),('data',[],[]),('fiber',['gpon'],['ont']),
                    ('dsl',['vdsl2'],['router']),('fwa',['ethernet'],['gateway']),('ethernet',['ethernet'],['router'])]]}
    binding = {'parameters': {'subscriber_resources': cfg}}
    world = World(seed=77, start=date(2026,1,1), end=date(2026,3,31), customers=4, volumes={})
    early, begin = datetime(2020,1,1), datetime(2025,9,1)
    def row(key, **values):
        return {'key':key, '__start':values.get('began',early), '__end':values.get('ended'), **values}
    data = {table['name']:[] for table in spec['tables']}
    data['buyers.line'] = [row('P'+str(i), customer='C'+str(i), began=begin,ended=None) for i in range(4)]
    kinds = ['voice','data','fiber','dsl','fwa','ethernet']
    data['catalog.service'] = [row(prefix+kind,kind=kind,role=role) for kind in kinds
                              for prefix,role in [('C','customer_facing'),('R','resource_facing')]]
    components = [('V','P0','voice'),('D','P0','data'),('M','P1','data'),('F','P2','fiber'),
                  ('W','P3','fwa'),('L','P2','dsl'),('E','P3','ethernet')]
    data['net.component'] = [row(key,owner=owner,spec='C'+kind,began=begin,ended=None) for key,owner,kind in components]
    data['catalog.resource'] = [row('PHYSICAL',kind='sim'),row('ESIM',kind='profile')]
    data['inventory.cpe'] = [row('ONT',kind='ont'),row('ROUTER',kind='router'),row('GATEWAY',kind='gateway')]
    data['net.access'] = [row('A'+kind,technology=kind,area='AREA',began=early) for kind in ['gpon','vdsl2','ethernet']]
    for key,owner,kind in components:
        data['net.location_history'].append(row('LOC'+key,component=key,area='AREA',began=begin,ended=None))
        if kind not in ['voice','data']:
            equipment = 'ONT' if kind=='fiber' else 'GATEWAY' if kind=='fwa' else 'ROUTER'
            data['net.equipment_history'].append(row('EQ'+key,component=key,equipment=equipment,began=begin,ended=None))
    return spec, world, binding, data


def public_fixture(planner, data):
    """Materialize planned fixture values, without using private reservation state in audits."""
    planner.plan(data)
    for rows, name in [(planner.resource_rows,'resource'),(planner.realization_rows,'realization'),
                       (planner.bridge_rows,'bridge'),(planner.assignment_rows,'assignment'),
                       (planner.swap_rows,'swap'),(planner.access_rows,'access_history')]:
        table = planner.cfg[name]['table']
        data[table] = [dict(row['__preset']) for row in rows]
    return data
