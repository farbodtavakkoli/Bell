"""Optional inventory value settings retain physical capacity and angular bounds."""
from datetime import date

import pytest

from telco_synthetic_data_framework.behavior_records import validate_records
from telco_synthetic_data_framework.behaviors import validate
from telco_synthetic_data_framework.generate import World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


def fixture():
    spec = spec_from_ddl('''
      CREATE TABLE sample.chassis (id STRING NOT NULL PRIMARY KEY, rating DOUBLE NOT NULL);
      CREATE TABLE sample.port (id STRING NOT NULL PRIMARY KEY,
        chassis_id STRING NOT NULL REFERENCES sample.chassis(id), capacity DOUBLE NOT NULL,
        angle INT, tilt DOUBLE);
      CREATE TABLE sample.link (id STRING NOT NULL PRIMARY KEY,
        a_id STRING NOT NULL REFERENCES sample.port(id),
        z_id STRING NOT NULL REFERENCES sample.port(id), capacity DOUBLE NOT NULL);
    ''', name='inventory-values')
    next(column for table in spec['tables'] if table['name']=='sample.port'
         for column in table['columns'] if column['name']=='angle').update(minimum=0,maximum=359)
    records = dict(kind='records', table='sample.port', parent='sample.chassis',
                   fields={}, needs=['sample.chassis'], source_paths={'capacity':'rating'})
    links = dict(kind='links', table='sample.link', parent='sample.port', parent_column='a_id',
                 node_table='sample.chassis', port_node='chassis_id',
                 needs=['sample.chassis','sample.port'], fields={'other_port':'z_id','speed':'capacity'})
    world = World(seed=11, start=date(2026,1,1), end=date(2026,1,3), customers=1,
        volumes={'sample.chassis':{'rows':0, 'catalog_entries':[
            {'id':'a','rating':10000.}, {'id':'b','rating':25000.}, {'id':'c','rating':100000.}]},
            'sample.port':{'per':'sample.chassis','mean':0}, 'sample.link':{'per':'sample.port','mean':0}})
    return spec, records, links, world


def test_per_variant_ranges_keep_integer_windows_and_repeatable_values():
    spec, records, _, world = fixture()
    records.update(variants=[{},{}], numeric_ranges={'tilt':[2.,10.]},
                   variant_numeric_ranges=[{'angle':[0,29]},{'angle':[60,89]}])
    assert not validate_records(spec, {}, records, 'cfg')
    binding={'concepts':{},'behaviors':[records]}
    data=generate(spec,world,binding)
    assert data==generate(spec,world,binding)
    for index,row in enumerate(data['sample.port']):
        assert type(row['angle']) is int
        assert (0<=row['angle']<=29) if index%2==0 else (60<=row['angle']<=89)
        assert 2<=row['tilt']<=10


@pytest.mark.parametrize('ranges,expected',[
    ({},'must match'), ([], 'must match'), ([{},{}], 'must match'),
    ([None], 'must be an object'), ([{'angle':[1.5,2]}], 'integral endpoints'),
    ([{'angle':[3,2]}], 'finite ordered bounds'), ([{'angle':[-1,1]}], 'exceed column bounds'), ([{'angle':[0,float('nan')]}], 'finite ordered bounds'),
    ([{'unknown':[0,1]}], 'unknown records output'), ([{'id':[0,1]}], 'numeric columns'),
])
def test_variant_ranges_fail_validation_before_generation(ranges,expected):
    spec,records,_,world=fixture();records['variant_numeric_ranges']=ranges
    assert any(expected in error for error in validate_records(spec,{},records,'cfg'))
    with pytest.raises(ValueError,match=expected):
        generate(spec,world,{'concepts':{},'behaviors':[records]})


@pytest.mark.parametrize('cap,expected',[(None,[10000.,25000.,10000.]),(15000.,[10000.,15000.,10000.])])
def test_link_rating_uses_both_endpoint_capacities_and_optional_provisioned_cap(cap,expected):
    spec,records,links,world=fixture();links['port_capacity']='capacity'
    if cap is not None: links['speed']=cap
    binding={'concepts':{},'behaviors':[records,links]}
    assert not validate(spec,binding)
    data=generate(spec,world,binding)
    assert [row['capacity'] for row in data['sample.link']]==expected
    ports={row['id']:row for row in data['sample.port']}
    assert all(row['capacity']<=min(ports[row['a_id']]['capacity'],ports[row['z_id']]['capacity'])
               for row in data['sample.link'])


def test_omitting_capacity_mapping_retains_legacy_fixed_speed():
    spec,records,links,world=fixture()
    data=generate(spec,world,{'concepts':{},'behaviors':[records,links]})
    assert {row['capacity'] for row in data['sample.link']}=={10000}


@pytest.mark.parametrize('mapped',['missing','id','chassis_id',None,[],{}])
def test_capacity_mapping_rejects_unknown_or_nonnumeric_columns(mapped):
    spec,records,links,_=fixture();links['port_capacity']=mapped
    assert any('port_capacity' in error or 'unknown mapped' in error
               for error in validate(spec,{'behaviors':[records,links]}))


@pytest.mark.parametrize('value',[0.,-1.,None,float('nan'),float('inf'),True])
def test_invalid_actual_endpoint_capacity_fails_instead_of_inventing_a_rating(value):
    spec,records,links,world=fixture();links['port_capacity']='capacity'
    from telco_synthetic_data_framework.behaviors import Behaviors
    builder=Behaviors(spec,{'behaviors':[]},None)
    nodes=[{'id':'a'},{'id':'b'}]
    from datetime import datetime
    ports=[{'id':'p1','chassis_id':'a','capacity':value,'__start':datetime(2020,1,1),'__end':None},
           {'id':'p2','chassis_id':'b','capacity':10000.,'__start':datetime(2020,1,1),'__end':None}]
    with pytest.raises(ValueError,match='endpoint capacity must be finite and positive'):
        builder._links(links,{'sample.chassis':nodes,'sample.port':ports},world,None)


@pytest.mark.parametrize('speed',[0.,-1.,float('nan'),float('inf'),True,'fast'])
def test_mapped_link_ceiling_must_be_finite_and_positive(speed):
    spec,records,links,_=fixture();links.update(port_capacity='capacity',speed=speed)
    assert any('capacity ceiling' in error for error in validate(spec,{'behaviors':[records,links]}))


def test_mapped_link_output_type_must_preserve_the_source_capacity_precision():
    spec,records,links,_=fixture();links['port_capacity']='capacity'
    next(column for table in spec['tables'] if table['name']=='sample.link'
         for column in table['columns'] if column['name']=='capacity')['type']='int'
    assert any('same type' in error for error in validate(spec,{'behaviors':[records,links]}))
