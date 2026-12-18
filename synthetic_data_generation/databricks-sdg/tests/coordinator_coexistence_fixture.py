"""Small shared-product schema for three optional generation coordinators."""
from copy import deepcopy
from promotion_fixture import fixture as commercial_fixture
from subscriber_resource_fixture import fixture as resource_fixture
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec


def fixture(seed=34):
    spec, world, binding = commercial_fixture()
    resource_spec, _, resource_binding, _ = resource_fixture()
    cfg = deepcopy(resource_binding['parameters']['subscriber_resources'])
    cfg['owner'] = {'table':'holdings.product','start':'began','end':'ended','customer':'owner'}
    cfg['resource_kinds'] = {'physical':['sim']}
    for table in resource_spec['tables']:
        if table['name'] == 'buyers.line':
            continue
        for fk in table.get('foreign_keys', []):
            if fk['references_table'] == 'buyers.line':
                fk['references_table'] = 'holdings.product'
        spec['tables'].append(table)
    abroad = complete_spec(spec_from_ddl('''CREATE TABLE activity.abroad (
      key STRING PRIMARY KEY, line STRING NOT NULL REFERENCES net.component(key),
      occurred TIMESTAMP NOT NULL);''', name='shared-product-travel'))['tables'][0]
    next(c for c in abroad['columns'] if c['name'] == 'occurred')['role'] = 'start_time'
    spec['tables'].append(abroad)
    binding['parameters']['subscriber_resources'] = cfg
    binding['parameters']['roaming_trips'] = {
        'table':'activity.abroad','parent':'net.component','customer_path':'owner.owner',
        'time':'occurred','traveller_share':1.,'duration_days':[1,2],
        'segment_column':'segment','segment_factors':{'consumer':1.,'business':1.}}
    commercial = binding['parameters']['commercial_promotions']
    commercial['rules'][2]['concession']['catalog_id'] = 'NEGOTIATED-BUSINESS'
    commercial['catalog_offers'].append({'key':'NEGOTIATED-BUSINESS','plan_id':None,
        'available':'2020-01-01T00:00:00','withdrawn':None,'amount':None,'percentage':15,'months':6})
    binding['effects'].append({'type':'match','table':'sales.alteration','column':'offer_id',
        'attribute':'plan_id','by':'holdings.version.plan_id','same_value':True,
        'history_match':{'source':'product_id','entity':'product_id','start':'began','end':'ended',
            'time_column':'began','target_interval':{'start':'available','end':'withdrawn'},
            'allow_null_attribute':True,'unmatched':'null'}})
    binding['behaviors'].append({'kind':'records','table':'net.component','parent':'holdings.product',
        'parent_column':'owner','fields':{'start':'began','end':'ended'},'lifetime':'inherit',
        'needs':['holdings.product','catalog.service'],'preset':{'spec':'Cdata'}})
    original = deepcopy(world.volumes)
    world.seed = seed
    world.volumes = {table['name']:{'rows':0} for table in spec['tables']}
    world.volumes.update(original)
    world.volumes['people.person']['age_days'] = [5,10]
    world.volumes.update({
        'catalog.service':{'rows':0,'catalog_entries':[
            {'key':prefix+kind,'kind':kind,'role':role}
            for kind in ['voice','data'] for prefix,role in [('C','customer_facing'),('R','resource_facing')]]},
        'catalog.resource':{'rows':0,'catalog_entries':[{'key':'PHYSICAL','kind':'sim'}]},
        'net.component':{'per':'holdings.product','via':['owner'],'mean':1},
        'activity.event':{'per':'net.component','via':['component'],'mean':4,'in_window':True},
        'activity.abroad':{'per':'net.component','via':['line'],'mean':4,'in_window':True}})
    return spec, world, binding
