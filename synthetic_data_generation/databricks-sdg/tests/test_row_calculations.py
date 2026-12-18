from copy import deepcopy
from datetime import date
import hashlib
import pytest
from telco_synthetic_data_framework.generate import generate, World, KeyedRandom, _key_value
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.row_calculations import RowCalculations


def fixture():
    spec = spec_from_ddl('CREATE TABLE finance.bill (id TEXT PRIMARY KEY, issued TIMESTAMP, state TEXT, net DECIMAL(12,2), gross DECIMAL(12,2), due DECIMAL(12,2), remaining DECIMAL(12,2));',name='calculated-bills')
    columns = {c['name']:c for c in spec['tables'][0]['columns']}
    columns['issued']['role']='created_at'
    columns['state'].update(role='category',allowed_values=['settled','partiallyPaid','sent'])
    columns['net'].update(minimum=20,maximum=120)
    rules=[{'column':'remaining','terms':{'due':1},'cases':[
        {'where':{'state':['settled']},'terms':{},'offset':0},
        {'where':{'state':['partiallyPaid']},'terms':{'due':0.4}}]},
        {'column':'due','terms':{'gross':1}},
        {'column':'gross','terms':{'net':1.075}}]
    binding={'concepts':{},'row_calculations':{'finance.bill':rules}}
    world=World(seed=73,start=date(2026,8,1),end=date(2026,10,31),customers=100,
        volumes={'finance.bill':{'rows':90,'in_window':True}})
    return spec,binding,world


def test_calculations_follow_dependencies_and_status_before_publication():
    spec,binding,world=fixture()
    data=generate(spec,world,binding)
    rows=data['finance.bill']
    assert len(rows)==90 and data==generate(spec,world,binding)
    assert {r['state'] for r in rows}=={'settled','partiallyPaid','sent'}
    for r in rows:
        assert date(2026,8,1)<=r['issued'].date()<=date(2026,10,31)
        assert r['gross']==round(r['net']*1.075,2)
        assert r['due']==r['gross']
        factor={'settled':0,'partiallyPaid':0.4,'sent':1}[r['state']]
        assert r['remaining']==round(r['due']*factor,2)


def test_no_option_retains_root_history_and_uncalculated_amounts():
    spec,binding,world=fixture()
    world.volumes['finance.bill'].pop('in_window')
    plain=generate(spec,world,{'concepts':{}})['finance.bill']
    assert any(r['issued'].date()<world.start for r in plain)
    assert any(r['due']!=r['gross'] for r in plain)


@pytest.mark.parametrize('mutation',[
    lambda r:r.append({'column':'net','terms':{'remaining':1}}),
    lambda r:r.append({'column':'id','terms':{}}),
    lambda r:r.append({'column':'missing','terms':{}}),
    lambda r:r[0].update(terms={'unknown':1}),
    lambda r:r[0].update(terms={'state':1}),
    lambda r:r[0].update(terms={'due':float('nan')}),
    lambda r:r[0].update(offset=float('inf')),
])
def test_invalid_calculations_fail_before_generation(mutation):
    spec,binding,world=fixture()
    mutation(binding['row_calculations']['finance.bill'])
    with pytest.raises(ValueError,match='row_calculations'):
        generate(spec,world,binding)


def test_readback_detects_later_changes_without_repair():
    spec,binding,world=fixture();data=generate(spec,world,binding)
    row=data['finance.bill'][0];row['gross']+=0.01
    before=deepcopy(data)
    with pytest.raises(ValueError,match='calculation changed'):
        RowCalculations(spec,binding).validate_readback(data)
    assert data==before


def test_overlapping_cases_fail_instead_of_selecting_arbitrarily():
    spec,binding,world=fixture()
    binding['row_calculations']['finance.bill'][0]['cases'].append({'where':{'state':['sent','settled','partiallyPaid']},'terms':{}})
    with pytest.raises(ValueError,match='overlapping cases'):
        generate(spec,world,binding)


def test_bounds_are_not_clipped_to_hide_invalid_model():
    spec,binding,world=fixture()
    next(c for c in spec['tables'][0]['columns'] if c['name']=='gross')['maximum']=1
    with pytest.raises(ValueError,match='outside declared bounds'):
        generate(spec,world,binding)


def test_null_inputs_propagate_and_required_results_fail():
    spec,binding,world=fixture();calc=RowCalculations(spec,binding)
    row={'net':None,'state':'sent'};calc.apply('finance.bill',[row])
    assert row['gross'] is row['due'] is row['remaining'] is None
    calc.columns['finance.bill']['gross']['nullable']=False
    with pytest.raises(ValueError,match='null input'):
        calc.apply('finance.bill',[{'net':None,'state':'sent'}])


@pytest.mark.parametrize('kind,modulus',[('int',2_000_000_000),('long',10**15)])
def test_integer_keys_without_bounds_keep_legacy_draw(kind,modulus):
    digest=hashlib.blake2b(b'73|example|9',digest_size=6).digest()
    assert _key_value({'name':'id','type':kind},KeyedRandom(73),'example',9)==100000+int.from_bytes(digest,'big')%modulus


def test_root_window_and_historical_age_are_mutually_exclusive():
    spec,binding,world=fixture();world.volumes['finance.bill']['age_days']=[100,300]
    with pytest.raises(ValueError,match='cannot combine'):
        generate(spec,world,binding)


@pytest.mark.parametrize('producer',[
    {'concepts':{'invoice':{'table':'finance.bill','columns':{}}}},
    {'behaviors':[{'table':'finance.bill','kind':'events'}]},
    {'derived':{'finance.bill':'SELECT 1'}},
])
def test_competing_explicit_builders_are_rejected(producer):
    spec,binding,world=fixture();binding.update(producer)
    with pytest.raises(ValueError,match='competing builder'):
        RowCalculations(spec,binding)



def test_net_and_gross_amount_names_do_not_get_tax_component_magnitudes():
    from statistics import median
    from telco_synthetic_data_framework.generate import _amount
    rng=KeyedRandom(91)
    amounts={name:[_amount({'name':name,'type':'decimal(12,2)'},rng,'row',i) for i in range(500)]
             for name in ['net_amount','tax_excluded_amount_value','tax_included_amount_value','tax_amount']}
    assert amounts['net_amount']==amounts['tax_excluded_amount_value']==amounts['tax_included_amount_value']
    assert median(amounts['net_amount'])>4*median(amounts['tax_amount'])



def mapped_fixture():
    spec = spec_from_ddl("""CREATE TABLE billing.payment (
      id TEXT PRIMARY KEY, paid TIMESTAMP, amount DECIMAL(12,2));
    CREATE TABLE billing.refund (id TEXT PRIMARY KEY,
      payment_id TEXT REFERENCES billing.payment(id), refunded TIMESTAMP,
      net DECIMAL(12,2), tax DECIMAL(12,2), total DECIMAL(12,2));""", name='mapped-arithmetic')
    for table in spec['tables']:
        for col in table['columns']:
            if col['name'] in {'paid','refunded'}:
                col['role']='created_at'
            if col['name']=='amount':
                col.update(minimum=20,maximum=120)
    record={'kind':'records','table':'billing.refund','parent':'billing.payment',
            'parent_column':'payment_id','fields':{'start':'refunded'},'after_hours':[1,24],
            'numeric_transforms':{'net':{'baseline':{'parent_path':'amount'},
                'responses':[{'where':{},'factor':[.1,.5]}],
                'residual':[0,0],'clip':[0,1000]}}}
    binding={'concepts':{},'behaviors':[record], 'row_calculations':{'billing.refund':[
        {'column':'tax','terms':{'net':.075}},
        {'column':'total','terms':{'net':1,'tax':1}}]}}
    world=World(seed=73,start=date(2026,8,1),end=date(2026,10,31),customers=30,
                volumes={'billing.payment':{'rows':50,'in_window':True}})
    return spec,binding,world


def test_mapped_refund_amounts_reconcile_and_keep_actual_payment():
    from decimal import Decimal
    spec,binding,world=mapped_fixture()
    data=generate(spec,world,binding)
    assert data==generate(spec,world,binding)
    payments={row['id']:row for row in data['billing.payment']}
    assert len(data['billing.refund'])>40
    for row in data['billing.refund']:
        source=payments[row['payment_id']]
        assert source['paid']<row['refunded']
        assert 0<row['total']<source['amount']
        assert row['tax']==float((Decimal(str(row['net']))*Decimal('.075')).quantize(Decimal('.01')))
        assert row['total']==round(row['net']+row['tax'],2)
    data['billing.refund'][0]['total']+=.01
    with pytest.raises(ValueError,match='calculation changed'):
        RowCalculations(spec,binding).validate_readback(data)


@pytest.mark.parametrize('option',[
    {'preset':{'tax':2}}, {'source_paths':{'tax':'amount'}},
    {'numeric_ranges':{'tax':[1,2]}},
    {'numeric_transforms':{'tax':{'path':'amount','multiply':[.01,.02]}}},
    {'variants':[{'tax':2}]}, {'variant_numeric_ranges':[{'tax':[1,2]}]},
    {'rules':[{'where':{'id':['x']},'preset':{'tax':2}}]},
    {'additional_inputs':[{'preset':{'tax':2}}]},
    {'latest_available':{'copy':{'tax':'amount'}}},
])
def test_mapped_arithmetic_rejects_every_explicit_competing_output(option):
    spec,binding,world=mapped_fixture()
    binding['behaviors'][0].update(option)
    with pytest.raises(ValueError,match='competing record output'):
        RowCalculations(spec,binding)
