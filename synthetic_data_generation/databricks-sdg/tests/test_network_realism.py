"""Public, causal fixtures for opt-in absolute load and duration-weighted quality."""
from copy import deepcopy
from datetime import date, datetime, timedelta
import hashlib
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.behaviors import Behaviors, validate
from telco_synthetic_data_framework.generate import KeyedRandom, World
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec
from telco_synthetic_data_framework.network_realism import bounded_lognormal, weighted_exposure
from test_performance_quality_sources import fixture as performance_fixture, build as performance_build

ROOT = Path(__file__).resolve().parents[1]


def model():
    return {'healthy_availability_pct':[100.,100.], 'healthy_latency_ms':[8.,8.],
            'healthy_drop_rate':[.001,.001], 'impact_type':'impact_type', 'types':{
                'outage':{'availability_loss':[1.,1.], 'latency_ms':[80.,80.],
                          'drop_rate':[.025,.025], 'speed_factor':[0.,0.]},
                'degradation':{'availability_loss':[.3,.3], 'latency_ms':[32.,32.],
                               'drop_rate':[.013,.013], 'speed_factor':[.5,.5]}}}


def quality_fixture():
    spec,cfg,data,world = performance_fixture(impaired_share=0)
    impacts = next(t for t in spec['tables'] if t['name']=='operations.impact')
    impacts['columns'].append(dict(name='impact_type',type='string',nullable=False,role='category',allowed_values=['outage','degradation']))
    cfg.update(quality_impairment_source='impacts', quality_exposure=model())
    return spec,cfg,data,world


def add_impact(data, identity, start, end, kind='outage', service='S'):
    data['operations.impact'].append(dict(id=identity,service_id=service,impact_type=kind,__start=start,__end=end))


def test_source_fixture_exposes_legacy_any_overlap_plateau():
    spec,cfg,data,world = quality_fixture()
    add_impact(data,'I',datetime(2026,1,2,0),datetime(2026,1,2,0,1))
    cfg.pop('quality_exposure')
    one_minute = performance_build(spec,cfg,data,world)
    data['operations.impact'][0]['__end']=datetime(2026,1,3)
    whole_day = performance_build(spec,cfg,data,world)
    assert [r for r in one_minute if r['day']==date(2026,1,2) and r['service_id']=='S']==[r for r in whole_day if r['day']==date(2026,1,2) and r['service_id']=='S']


def test_duration_proportion_drives_every_incident_quality_measure():
    spec,cfg,data,world=quality_fixture()
    add_impact(data,'I',datetime(2026,1,2),datetime(2026,1,2,6))
    rows=performance_build(spec,cfg,data,world)
    observed=next(r for r in rows if r['service_id']=='S' and r['day']==date(2026,1,2))
    healthy=next(r for r in rows if r['service_id']=='OTHER' and r['day']==date(2026,1,2))
    assert (observed['availability'],observed['latency'],observed['drop_rate'])==(75.,26.,.007)
    without=deepcopy(data);without['operations.impact']=[]
    unimpacted=next(r for r in performance_build(spec,cfg,without,world) if r['service_id']=='S' and r['day']==date(2026,1,2))
    assert observed['speed']==pytest.approx(unimpacted['speed']*.75)
    assert (healthy['availability'],healthy['latency'],healthy['drop_rate'])==(100.,8.,.001)
    assert rows==performance_build(spec,cfg,data,world)


def test_exposure_union_clipping_boundaries_and_order():
    start=datetime(2026,1,1);end=start+timedelta(days=1)
    intervals=[(start-timedelta(hours=1),start+timedelta(hours=6),{'loss':1}),
               (start+timedelta(hours=3),start+timedelta(hours=12),{'loss':.3}),
               (end,None,{'loss':1}), (start,start,{'loss':1}),
               (end,start,{'loss':1})]
    assert weighted_exposure(intervals,start,end)['loss']==pytest.approx((6+6*.3)/24)
    assert weighted_exposure(intervals*2,start,end)==weighted_exposure(list(reversed(intervals)),start,end)
    assert weighted_exposure([(start,None,{'loss':1})],start,end)=={'loss':1.}
    assert weighted_exposure(intervals,start,start)=={}


def test_quality_uses_live_parent_exposure_and_stable_healthy_identity():
    spec,cfg,data,world=quality_fixture()
    data['inventory.service'][0]['__start']=datetime(2026,1,2,6)
    add_impact(data,'I',datetime(2026,1,2),datetime(2026,1,2,12))
    cfg['quality_exposure']['healthy_latency_ms']=[6.,10.]
    cfg['quality_exposure']['types']['outage']['latency_ms']=[80.,100.]
    first=performance_build(spec,cfg,data,world)
    observed=next(r for r in first if r['service_id']=='S' and r['day']==date(2026,1,2))
    assert observed['availability']==pytest.approx(100.*(1.-6./18.))
    data['inventory.service'].reverse()
    second=performance_build(spec,cfg,data,world)
    for row in first:
        other=next(r for r in second if (r['service_id'],r['day'])==(row['service_id'],row['day']))
        assert [row[k] for k in ('availability','latency','drop_rate')]==[other[k] for k in ('availability','latency','drop_rate')]


@pytest.mark.parametrize('edit', [lambda c:c.update(quality_impairment_source='throughput'),
    lambda c:c['quality_exposure'].update(impact_type='missing'),
    lambda c:c['quality_exposure']['types'].pop('outage'),
    lambda c:c['quality_exposure'].update(healthy_drop_rate=[0,2]),
    lambda c:c['quality_exposure']['types']['outage'].update(latency_ms=[1,2]),
    lambda c:c['quality_exposure'].update(healthy_latency_ms=[True,10]),
    lambda c:c['quality_exposure'].update(healthy_latency_ms=[0,float('inf')])])
def test_invalid_exposure_controls_fail_early(edit):
    spec,cfg,_,_=quality_fixture();edit(cfg)
    assert validate(spec,{'behaviors':[cfg]})


def load_fixture():
    spec=complete_spec(spec_from_ddl('''
      CREATE TABLE n.resource (id STRING PRIMARY KEY, capacity DOUBLE, technology STRING NOT NULL);
      CREATE TABLE n.usage (id STRING PRIMARY KEY, resource STRING REFERENCES n.resource(id), at TIMESTAMP NOT NULL, mb DOUBLE, seconds DOUBLE, kind STRING);
      CREATE TABLE n.incident (id STRING PRIMARY KEY, start TIMESTAMP NOT NULL, stop TIMESTAMP, kind STRING NOT NULL);
      CREATE TABLE n.alarm (id STRING PRIMARY KEY, resource STRING REFERENCES n.resource(id), incident STRING REFERENCES n.incident(id));
      CREATE TABLE n.daily (resource STRING NOT NULL REFERENCES n.resource(id), day DATE NOT NULL,
       traffic DOUBLE NOT NULL, voice DOUBLE, util DOUBLE, availability DOUBLE, drops DOUBLE, throughput DOUBLE, PRIMARY KEY(resource,day));
    ''', name='absolute-load'))
    table={t['name']:t for t in spec['tables']}
    next(c for c in table['n.resource']['columns'] if c['name']=='technology')['allowed_values']=['old','new']
    next(c for c in table['n.incident']['columns'] if c['name']=='kind')['allowed_values']=['outage','degradation']
    cfg={'kind':'network_load','table':'n.daily','parent':'n.resource','parent_column':'resource',
         'needs':['n.resource','n.usage','n.incident','n.alarm'],
         'fields':dict(day='day',traffic_gb='traffic',voice_minutes='voice',utilization='util',availability='availability',drop_rate='drops',throughput='throughput'),
         'capacity':'capacity','technology':'technology','peak_factors':{'old':4.,'new':2.},
         'background_demand':{'median_mbps':10.,'spread':0.,'bounds_mbps':[10.,10.],'weekend_factor':1.,'day_factor':[1.,1.]},
         'traffic':[{'table':'n.usage','resource':'resource','time':'at','quantities':[
            {'column':'mb','to_mbit':8.,'to_voice_minutes':0.,'where':{}},
            {'column':'seconds','to_mbit':.064,'to_voice_minutes':1./60.,'where':{'kind':['voice']}}]}],
         'incidents':{'table':'n.incident','links':'n.alarm','resource':'resource','incident':'incident','start':'start','end':'stop','type':'kind','loss_fractions':{'outage':1.,'degradation':.3}},
         'healthy_availability_pct':[100.,100.],'healthy_drop_rate':[.003,.003],
         'congestion_drop_rate':.011,'throughput_fraction':.25,'congestion_penalty':.8}
    start=datetime(2025,1,1)
    data={'n.resource':[dict(id='A',capacity=100.,technology='old',__start=start,__end=None)],'n.usage':[],'n.incident':[],'n.alarm':[]}
    world=World(5,date(2026,1,1),date(2026,1,1),1,{})
    return spec,cfg,data,world


def load(spec,cfg,data,world):
    assert validate(spec,{'behaviors':[cfg]})==[]
    before=deepcopy(data)
    rows=Behaviors(spec,{'behaviors':[cfg]},None).build('n.daily',data,world,KeyedRandom(5))
    assert data==before
    return [r['__preset'] for r in rows]


def test_absolute_traffic_capacity_technology_causality_without_population_rank():
    spec,cfg,data,world=load_fixture();original=load(spec,cfg,data,world)[0]
    assert original['traffic']==10.*86400./8000.
    assert original['util']==40.
    data['n.resource'][0]['capacity']=200.
    larger=load(spec,cfg,data,world)[0]
    assert larger['util']==20. and larger['traffic']==original['traffic']
    assert larger['drops']<original['drops'] and larger['throughput']>original['throughput']
    data['n.resource'][0].update(capacity=100.,technology='new')
    assert load(spec,cfg,data,world)[0]['util']==20.
    data['n.resource'][0]['technology']='old'
    data['n.usage']=[dict(id='U',resource='A',at=datetime(2026,1,1,12),mb=108000.,seconds=0.,kind='data')]
    more=load(spec,cfg,data,world)[0]
    assert more['util']==80. and more['traffic']==2.*original['traffic']
    assert more['drops']>original['drops'] and more['throughput']<original['throughput']
    data['n.resource'].append(dict(id='B',capacity=1.,technology='new',__start=datetime(2025,1,1),__end=None))
    assert load(spec,cfg,data,world)[0]==more


def test_network_incident_union_deduplicates_links_and_preserves_exact_resource_ownership():
    spec,cfg,data,world=load_fixture()
    data['n.incident']=[dict(id='I',start=datetime(2026,1,1),stop=datetime(2026,1,1,6),kind='outage'),
                        dict(id='D',start=datetime(2026,1,1,3),stop=datetime(2026,1,1,12),kind='degradation')]
    data['n.alarm']=[dict(id='A1',resource='A',incident='I'),dict(id='A2',resource='A',incident='I'),dict(id='A3',resource='A',incident='D')]
    row=load(spec,cfg,data,world)[0]
    assert row['availability']==pytest.approx(100.*(1.-(6.+6.*.3)/24.))
    data['n.alarm'].reverse();assert load(spec,cfg,data,world)[0]==row
    for alarm in data['n.alarm']:alarm['resource']='OTHER'
    assert load(spec,cfg,data,world)[0]['availability']==100.


def test_traffic_half_open_window_parent_lifetime_voice_and_missing_capacity():
    spec,cfg,data,world=load_fixture()
    data['n.resource'][0].update(__start=datetime(2026,1,1,6),__end=datetime(2026,1,1,18),capacity=None)
    data['n.usage']=[dict(id=str(i),resource='A',at=datetime(2026,1,1,h),mb=1024.,seconds=60.,kind='voice') for i,h in enumerate((0,6,12,18))]
    row=load(spec,cfg,data,world)[0]
    assert row['voice']==2.
    assert row['traffic']==pytest.approx((10.*43200.+2.*(8192.+3.84))/8000.)
    assert row['util'] is row['drops'] is row['throughput'] is None
    assert row['availability']==100.


@pytest.mark.parametrize('edit',[lambda c:c.update(capacity='missing'),lambda c:c.update(peak_factors={'old':4.}),
 lambda c:c['background_demand'].update(bounds_mbps=[20.,10.]),lambda c:c.update(healthy_drop_rate=[0.,float('nan')]),
 lambda c:c['traffic'][0].update(resource='id'),lambda c:c['incidents'].update(resource='id'),
 lambda c:c.update(needs=['n.resource']),lambda c:c.update(throughput_fraction=True)])
def test_bad_mapped_load_inputs_fail_before_generation(edit):
    spec,cfg,_,_=load_fixture();edit(cfg)
    assert validate(spec,{'behaviors':[cfg]})


def test_stable_heterogeneity_and_bounded_extreme_draws():
    spec,cfg,data,world=load_fixture()
    cfg['background_demand'].update(spread=.8,bounds_mbps=[1.,100.])
    data['n.resource']*=1
    data['n.resource'].append(dict(data['n.resource'][0],id='B'))
    first=load(spec,cfg,data,world)
    assert first[0]['traffic']!=first[1]['traffic']
    data['n.resource'].reverse()
    assert sorted(load(spec,cfg,data,world),key=lambda r:r['resource'])==first
    for i in range(20):
        assert 1. <= bounded_lognormal(30.,1e308,[1.,300.],KeyedRandom(5),i) <= 300.


def test_sid_adopts_opt_in_models_without_changing_schema_or_proxy_lineage():
    spec=json.loads((ROOT/'examples/sid_telco_template/schema_spec.json').read_text())
    binding=spec['generation']['binding']
    assert validate(spec,binding)==[]
    radio=next(c for c in binding['behaviors'] if c['kind']=='network_load')
    assert radio['table']=='network.radio_cell_performance_daily'
    assert radio['table'] not in binding['derived']
    assert 'quality_exposure' in next(c for c in binding['behaviors'] if c['kind']=='performance')
    proxy=binding['derived']['service.mobile_service_performance_daily']
    assert 'availability_weight/nullif(availability_micros,0)' in proxy
    assert 'serving_cell_proxy' in binding['derived']['service.service_quality_measurement']


def test_native_generator_serializes_composite_day_facts_and_final_readback():
    from telco_synthetic_data_framework.generate import generate
    from telco_synthetic_data_framework.network_load import validate_readback
    spec,cfg,_,world=load_fixture()
    world.volumes={name:{'rows':2} for name in ('n.resource','n.usage','n.incident','n.alarm','n.daily')}
    binding={'behaviors':[cfg]}
    data=generate(spec,world,binding)
    assert len(data['n.daily'])==2
    assert len({(r['resource'],r['day']) for r in data['n.daily']})==2
    context=Behaviors(spec,binding,None)
    validate_readback(context,data,world,KeyedRandom(5))
    data['n.resource'][0]['capacity']*=2
    with pytest.raises(ValueError,match='final public inputs'):
        validate_readback(context,data,world,KeyedRandom(5))


@pytest.mark.parametrize('change', ['derived_ancestor','duplicate_source','duplicate_quantity','late_scale','wrong_output_nullability'])
def test_load_rejects_provisional_or_ambiguous_input_models(change):
    spec,cfg,_,_=load_fixture();binding={'behaviors':[cfg]}
    if change=='derived_ancestor':binding['derived']={'n.usage':'SELECT 1'}
    elif change=='duplicate_source':cfg['traffic']*=2
    elif change=='duplicate_quantity':cfg['traffic'][0]['quantities']*=2
    elif change=='late_scale':binding['effects']=[{'type':'scale','table':'n.usage','column':'mb','by':'n.resource.capacity'}]
    else:
        next(c for t in spec['tables'] if t['name']=='n.daily' for c in t['columns'] if c['name']=='util')['nullable']=False
    assert validate(spec,binding)


def test_invalid_public_traffic_and_output_ranges_fail_instead_of_fabricating_metrics():
    spec,cfg,data,world=load_fixture()
    data['n.usage']=[dict(id='U',resource='A',at=datetime(2026,1,1,12),mb=-1.,seconds=0.,kind='data')]
    with pytest.raises(ValueError,match='finite nonnegative'):
        load(spec,cfg,data,world)
    data['n.usage']=[]
    next(c for t in spec['tables'] if t['name']=='n.daily' for c in t['columns'] if c['name']=='traffic')['maximum']=1.
    with pytest.raises(ValueError,match='declared finite output range'):
        load(spec,cfg,data,world)
