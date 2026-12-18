from datetime import date, datetime
import pytest
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.behavior_records import build_records, validate_records
from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.generate import KeyedRandom, World, generate


def fixture():
    spec = spec_from_ddl('''CREATE TABLE p.owner(id STRING PRIMARY KEY, value DOUBLE);
    CREATE TABLE p.role(id STRING PRIMARY KEY);
    CREATE TABLE p.detail(id STRING PRIMARY KEY REFERENCES p.role(id), owner STRING NOT NULL REFERENCES p.owner(id), score DOUBLE NOT NULL);''', name='unique_choices')
    cfg={'kind':'records','table':'p.detail','parent':'p.owner','fields':{},'lifetime':'inherit',
         'needs':['p.owner','p.role'],'source_paths':{'score':'value'},
         'reference_choices':{'id':{'table':'p.role','unique':True,'required':True}}}
    def row(i, **values): return {'id':str(i),'__start':datetime(2020,1,1),'__end':None,**values}
    data={'p.owner':[row(i,value=1.) for i in range(3)],'p.role':[row(i) for i in range(3)]}
    world=World(seed=7,start=date(2026,1,1),end=date(2026,3,31),customers=100,volumes={})
    return spec,cfg,data,world


def test_unique_choices_do_not_silently_discard_duplicate_primary_keys():
    spec,cfg,data,world=fixture()
    assert not validate_records(spec,{},cfg,'cfg')
    def build(): return build_records(Behaviors(spec,{},None),cfg,data,world,KeyedRandom(7))
    first=build()
    assert first==build()
    assert len({r['__preset']['id'] for r in first})==3
    assert {r['__preset']['owner'] for r in first}=={'0','1','2'}


def test_insufficient_unique_supply_is_explicit():
    spec,cfg,data,world=fixture();data['p.role'].pop()
    with pytest.raises(ValueError,match='no unused eligible choice'):
        build_records(Behaviors(spec,{},None),cfg,data,world,KeyedRandom(7))


def test_suppressed_rows_do_not_reserve_choices():
    spec,cfg,data,world=fixture();data['p.owner'][0]['value']=None;data['p.role'].pop()
    rows=build_records(Behaviors(spec,{},None),cfg,data,world,KeyedRandom(7))
    assert len(rows)==len({r['__preset']['id'] for r in rows})==2


@pytest.mark.parametrize('change,fragment',[
    ({'unique':'yes'},'boolean'),
])
def test_invalid_unique_policy_fails_validation(change,fragment):
    spec,cfg,_,_=fixture();cfg['reference_choices']['id'].update(change)
    assert any(fragment in error for error in validate_records(spec,{},cfg,'cfg'))


def test_unique_policy_requires_a_declared_output_key():
    spec,cfg,_,_=fixture();cfg['reference_choices']={'owner':{'table':'p.owner','unique':True}}
    assert any('declared single-column' in e for e in validate_records(spec,{},cfg,'cfg'))


@pytest.mark.parametrize('dates',['',', opened_at TIMESTAMP, closed_at TIMESTAMP'])
def test_root_churn_override_preserves_open_reference_supply(dates):
    spec=spec_from_ddl('CREATE TABLE p.role(id STRING PRIMARY KEY'+dates+');',name='roles')
    def run(volume):
        return generate(spec,World(seed=7,start=date(2026,1,1),end=date(2026,3,31),customers=100,
                        churn_share=1.,volumes={'p.role':volume}),{'concepts':{}})['p.role']
    default=run({'rows':100})
    explicit=run({'rows':100,'churn_share':1.})
    living=run({'rows':100,'churn_share':0})
    if not dates:
        assert default==explicit
    assert any(r['__end'] is not None for r in default)
    assert len(living)==100 and all(r['__end'] is None for r in living)


@pytest.mark.parametrize('value',[-1,1.1,float('nan'),True,'zero'])
def test_invalid_root_churn_is_rejected(value):
    spec=spec_from_ddl('CREATE TABLE p.role(id STRING PRIMARY KEY);',name='roles')
    with pytest.raises(ValueError,match='churn_share'):
        generate(spec,World(seed=7,start=date(2026,1,1),end=date(2026,3,31),customers=100,
                 volumes={'p.role':{'rows':100,'churn_share':value}}),{'concepts':{}})
