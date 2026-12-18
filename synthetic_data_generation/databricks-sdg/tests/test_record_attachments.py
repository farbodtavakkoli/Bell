from copy import deepcopy
from datetime import date, timedelta

import pytest

from telco_synthetic_data_framework.generate import generate, World
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.record_attachments import RecordAttachments


def fixture():
    spec = spec_from_ddl('''
CREATE TABLE x.account (id TEXT PRIMARY KEY);
CREATE TABLE x.offer (id TEXT PRIMARY KEY);
CREATE TABLE x.product (id TEXT PRIMARY KEY, account_id TEXT REFERENCES x.account(id), offer_id TEXT REFERENCES x.offer(id), activated TIMESTAMP, retired TIMESTAMP);
CREATE TABLE x.child (parent_id TEXT REFERENCES x.product(id), child_id TEXT REFERENCES x.product(id), PRIMARY KEY(parent_id,child_id));
''',name='attachments')
    product = next(t for t in spec['tables'] if t['name']=='x.product')
    for c in product['columns']:
        if c['name']=='activated':c['role']='start_time'
        if c['name']=='retired':c['role']='end_time'
    world = World(seed=21,start=date(2026,8,1),end=date(2026,10,31),customers=50,
                  volumes={'x.account':{'rows':50,'age_days':[1000,1200],'churn_share':0},
                           'x.offer':{'rows':0,'age_days':[2000,2200],'churn_share':0,'catalog_entries':[{'id':'MAIN'},{'id':'ADDON'}]},
                           'x.product':{'per':'x.account','via':['account_id'],'total':100,'in_window':True},
                           'x.child':{'rows':0}})
    binding={'concepts':{}}
    binding['record_attachments']=[{'table':'x.product','owner':'account_id','time':'activated','end':'retired',
        'bridge':{'table':'x.child','parent':'parent_id','child':'child_id'},
        'rules':[{'where':{'offer_id':['MAIN','ADDON']},'share':.5,'after_hours':[24,120],
                  'preset':{'offer_id':'ADDON'}}]}]
    return spec,binding,world


def test_attachments_keep_actual_parent_owner_and_lifetime():
    s,b,w=fixture();d=generate(s,w,b)
    assert d==generate(s,w,b)
    plain=deepcopy(b);plain.pop('record_attachments')
    baseline=generate(s,w,plain)
    assert all(r in d['x.product'] for r in baseline['x.product'])
    products={r['id']:r for r in d['x.product']}
    assert .25<len(d['x.child'])/len(baseline['x.product'])<.75
    assert len(products)==len(baseline['x.product'])+len(d['x.child'])
    children={r['child_id'] for r in d['x.child']}
    for link in d['x.child']:
        parent,child=products[link['parent_id']],products[link['child_id']]
        assert parent['id'] not in children
        assert parent['account_id']==child['account_id']
        assert child['offer_id']=='ADDON'
        assert 24<=(child['activated']-parent['activated']).total_seconds()/3600<=120
        assert child['retired']==parent['retired']


@pytest.mark.parametrize('share',[True,-1,2,float('nan')])
def test_invalid_share_is_rejected(share):
    s,b,w=fixture();b['record_attachments'][0]['rules'][0]['share']=share
    with pytest.raises(ValueError,match='finite fraction'):generate(s,w,b)


def test_future_attachments_are_omitted():
    s,b,w=fixture();b['record_attachments'][0]['rules'][0]['after_hours']=[100000,100000]
    d=generate(s,w,b)
    assert not d['x.child']


@pytest.mark.parametrize('column',['id','account_id','activated'])
def test_presets_cannot_replace_parent_identity_owner_or_time(column):
    s,b,w=fixture();b['record_attachments'][0]['rules'][0]['preset'][column]='OTHER'
    with pytest.raises(ValueError,match='preset cannot replace'):generate(s,w,b)


def test_missing_component_reference_is_rejected():
    s,b,w=fixture();b['record_attachments'][0]['rules'][0]['preset']['offer_id']='MISSING'
    with pytest.raises(ValueError,match='effective original owner and references'):generate(s,w,b)


def test_independent_bridge_rows_are_rejected():
    s,b,w=fixture();w.volumes['x.child']={'rows':5}
    with pytest.raises(ValueError,match='bridge volume must be zero'):generate(s,w,b)


@pytest.mark.parametrize('mutation',['owner','time','bridge','end'])
def test_final_mutations_are_rejected(monkeypatch,mutation):
    s,b,w=fixture();original=RecordAttachments.validate
    def corrupt(self,data):
        link=data['x.child'][0]
        row=next(r for r in data['x.product'] if r['id']==link['child_id'])
        if mutation=='owner':row['account_id']='OTHER'
        elif mutation=='time':row['activated']+=timedelta(microseconds=1)
        elif mutation=='end':row['retired']=w.end_ts
        else:link['parent_id']='OTHER'
        return original(self,data)
    monkeypatch.setattr(RecordAttachments,'validate',corrupt)
    with pytest.raises(ValueError,match='record_attachments:'):generate(s,w,b)
