from __future__ import annotations

from datetime import date, timedelta
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.controls import compile_checks, run_checks, summarize
from telco_synthetic_data_framework.generate import World, draft_volumes, generate, public_rows
from telco_synthetic_data_framework.packs import draft_binding


ROOT = Path(__file__).resolve().parents[1]


def _world(spec, customers=200, seed=11):
    return World(seed=seed, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=customers,
                 volumes=draft_volumes(spec, customers))


def _example_binding(spec):
    return draft_binding(spec) if spec.get('generation', {}).get('binding') else None


@pytest.mark.parametrize("example", ["mobile_operator", "cable_operator", "fibre_operator", "sid_convergent_operator", "satellite_operator", "sid_telco_template"])
def test_generated_world_passes_every_compiled_check(example, new_engine):
    spec = json.loads((ROOT / "examples" / example / "schema_spec.json").read_text())
    data = generate(spec, _world(spec), _example_binding(spec))
    engine = new_engine()
    engine.write(spec, data)
    results = run_checks(compile_checks(spec, engine.table_ref), engine.scalar, engine.scalars)
    failing = [(r["check_id"], r["violations"], r["error"]) for r in results if r["status"] != "PASS"]
    assert failing == []
    assert summarize(results)["release_passed"]


def test_same_seed_same_world_and_new_seed_differs():
    spec = json.loads((ROOT / "examples" / "mobile_operator" / "schema_spec.json").read_text())
    first = generate(spec, _world(spec))
    again = generate(spec, _world(spec))
    other = generate(spec, _world(spec, seed=12))
    assert all(public_rows(first[t]) == public_rows(again[t]) for t in first)
    assert public_rows(first["billing.bill"]) != public_rows(other["billing.bill"])


def test_primary_entity_gets_the_customer_count():
    spec = json.loads((ROOT / "examples" / "cable_operator" / "schema_spec.json").read_text())
    data = generate(spec, _world(spec, customers=150))
    assert 120 <= len(data["crm.household"]) <= 180


def test_reusable_volume_ratios_scale_and_catalogue_ages_precede_history():
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    from telco_synthetic_data_framework.spec import complete_spec
    spec=complete_spec(spec_from_ddl('CREATE TABLE model.family (id STRING PRIMARY KEY, valid_from TIMESTAMP); '
        'CREATE TABLE model.member (id STRING PRIMARY KEY, family STRING NOT NULL REFERENCES model.family(id));',name='ratios'))
    spec['generation']={'volumes':{'model.family':{'per_customer':.5,'age_days':[2500,3000]},
        'model.member':{'per':'model.family','per_customer':1.5,'exact':True}}}
    assert draft_volumes(spec,80)['model.member']['total']==120
    world=_world(spec,customers=40)
    assert world.volumes['model.family']['rows']==20
    assert world.volumes['model.member']['total']==60
    data=generate(spec,world)
    assert len(data['model.member'])==60
    assert all(2500 <= (world.start_ts-r['__start']).days+1 <= 3001 for r in data['model.family'])
    assert data==generate(spec,world)
    spec['generation']['volumes']['model.family']['per_customer']=-1
    with pytest.raises(ValueError,match='per_customer'):draft_volumes(spec,40)
    world.volumes['model.family']['age_days']=[1]
    with pytest.raises(ValueError,match='age_days'):generate(spec,world)


@pytest.mark.parametrize('count', [0, 17, 83])
def test_exact_child_totals_are_deterministic_and_distributed(count):
    from collections import Counter
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    from telco_synthetic_data_framework.spec import complete_spec
    spec = complete_spec(spec_from_ddl('CREATE TABLE model.parent (id STRING PRIMARY KEY); '
        'CREATE TABLE model.child (id STRING PRIMARY KEY, owner_id STRING NOT NULL REFERENCES model.parent(id));', name='exact'))
    world = _world(spec, customers=30)
    world.volumes = {'model.parent': {'rows': 30}, 'model.child': {'per': 'model.parent', 'total': count, 'exact': True}}
    first = generate(spec, world)
    again = generate(spec, world)
    assert first == again
    assert len(first['model.child']) == count
    counts = Counter(row['owner_id'] for row in first['model.child'])
    assert len(counts) == min(count, 30)
    assert max(counts.values(), default=0) - min(counts.values(), default=0) <= 1


def test_exact_totals_reject_missing_eligible_parents():
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    from telco_synthetic_data_framework.spec import complete_spec
    spec = complete_spec(spec_from_ddl('CREATE TABLE model.parent (id STRING PRIMARY KEY); '
        'CREATE TABLE model.child (id STRING PRIMARY KEY, owner_id STRING NOT NULL REFERENCES model.parent(id));', name='exact'))
    world = _world(spec, customers=30)
    world.volumes = {'model.parent': {'rows': 0}, 'model.child': {'per': 'model.parent', 'total': 17, 'exact': True}}
    with pytest.raises(ValueError, match='no eligible parents'):
        generate(spec, world)


DAILY_DDL = """
CREATE TABLE crm.household (household_id VARCHAR(14) PRIMARY KEY, created_at TIMESTAMP NOT NULL, closed_at TIMESTAMP);
CREATE TABLE product.service (
  service_id VARCHAR(16) PRIMARY KEY, household_id VARCHAR(14) NOT NULL REFERENCES crm.household(household_id),
  activated_at TIMESTAMP NOT NULL, cancelled_at TIMESTAMP);
CREATE TABLE usage.daily_usage (
  service_id VARCHAR(16) NOT NULL REFERENCES product.service(service_id), usage_date DATE NOT NULL,
  download_gb DOUBLE NOT NULL, peak_mbps DOUBLE, PRIMARY KEY (service_id, usage_date));
"""


@pytest.mark.parametrize("with_binding", [False, True])
@pytest.mark.parametrize('lookback', [0, 31])
def test_daily_table_gets_one_row_per_parent_per_day(with_binding, lookback):
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    from telco_synthetic_data_framework.packs import draft_binding
    from telco_synthetic_data_framework.spec import complete_spec

    spec = complete_spec(spec_from_ddl(DAILY_DDL, name="daily"))
    usage = next(t for t in spec["tables"] if t["name"] == "usage.daily_usage")
    assert next(c for c in usage["columns"] if c["name"] == "usage_date")["role"] == "event_date"
    binding = draft_binding(spec) if with_binding else None
    if binding:
        assert binding["concepts"]["usage_event"]["columns"]["volume"] == "download_gb"
    world = _world(spec, customers=60)
    world.volumes['usage.daily_usage']['lookback_days'] = lookback
    data = generate(spec, world, binding)
    services = {s["service_id"]: s for s in data["product.service"]}
    rows = public_rows(data["usage.daily_usage"])
    keys = [(r["service_id"], r["usage_date"]) for r in rows]
    assert len(rows) > 10 * len(services)
    assert len(set(keys)) == len(keys)
    for r in rows:
        assert isinstance(r["usage_date"], date) and world.start - timedelta(days=lookback) <= r["usage_date"] <= world.end
        service = services[r["service_id"]]
        assert service["activated_at"].date() <= r["usage_date"]
        assert service["cancelled_at"] is None or r["usage_date"] <= service["cancelled_at"].date()
    if lookback:
        assert any(r['usage_date'] < world.start for r in rows)


@pytest.mark.parametrize("name, role", [
    ("completed_at", "end_time"), ("restored_at", "end_time"), ("finished_at", "end_time"), ("returned_at", "end_time"),
    ("started_at", "start_time"), ("installed_at", "start_time"), ("arrived_at", "start_time"),
    ("ordered_at", "created_at"), ("opened_at", "created_at"), ("ingested_at", "ingested_at"),
])
def test_lifecycle_words_get_lifecycle_roles(name, role):
    from telco_synthetic_data_framework.spec import infer_role
    assert infer_role(name, "timestamp") == role


ORDER_DDL = """
CREATE TABLE crm.household (household_id VARCHAR(14) PRIMARY KEY, created_at TIMESTAMP NOT NULL);
CREATE TABLE field.install_order (
  order_id VARCHAR(16) PRIMARY KEY, household_id VARCHAR(14) NOT NULL REFERENCES crm.household(household_id),
  install_type VARCHAR(16) NOT NULL CHECK (install_type IN ('self_install', 'technician')),
  ordered_at TIMESTAMP NOT NULL, completed_at TIMESTAMP,
  status VARCHAR(12) NOT NULL CHECK (status IN ('scheduled', 'completed', 'cancelled')));
"""


def test_end_times_follow_start_and_value_weights_set_the_mix():
    from collections import Counter
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    from telco_synthetic_data_framework.spec import complete_spec

    spec = complete_spec(spec_from_ddl(ORDER_DDL, name="orders"))
    orders = next(t for t in spec["tables"] if t["name"] == "field.install_order")
    next(c for c in orders["columns"] if c["name"] == "install_type")["value_weights"] = {"self_install": 1, "technician": 9}
    rows = public_rows(generate(spec, _world(spec, customers=300))["field.install_order"])
    done = [r for r in rows if r["completed_at"] is not None]
    assert done and all(r["completed_at"] > r["ordered_at"] for r in done)
    assert all(r["status"] != "scheduled" for r in done)
    mix = Counter(r["install_type"] for r in rows)
    assert mix["technician"] > 4 * mix["self_install"]


FOLLOW_UP_DDL = """
CREATE TABLE crm.household (household_id VARCHAR(14) PRIMARY KEY, created_at TIMESTAMP NOT NULL, closed_at TIMESTAMP);
CREATE TABLE field.install_order (
  order_id VARCHAR(16) PRIMARY KEY, household_id VARCHAR(14) NOT NULL REFERENCES crm.household(household_id),
  ordered_at TIMESTAMP NOT NULL, completed_at TIMESTAMP);
CREATE TABLE care.ticket (
  ticket_id VARCHAR(16) PRIMARY KEY, household_id VARCHAR(14) NOT NULL REFERENCES crm.household(household_id),
  order_id VARCHAR(16) REFERENCES field.install_order(order_id),
  opened_at TIMESTAMP NOT NULL, resolved_at TIMESTAMP);
"""


def test_extra_skeletons_add_rows_inside_parent_lifetimes(monkeypatch):
    from datetime import timedelta
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    from telco_synthetic_data_framework.packs import Packs, draft_binding
    from telco_synthetic_data_framework.spec import complete_spec

    spec = complete_spec(spec_from_ddl(FOLLOW_UP_DDL, name="follow_up"))
    binding = draft_binding(spec)
    world = _world(spec, customers=300)
    before = len(generate(spec, world, binding)["care.ticket"])

    def follow_ups(self, name, data, world, rng):
        if name != "care.ticket":
            return []
        homes = {h["household_id"]: h for h in data["crm.household"]}
        # Linked to the household only: a ticket preset to a completed order would start after
        # that order's lifetime ends, so the generator drops it (its lifecycle check would fail).
        return [{"__parent": homes[o["household_id"]], "__start": o["completed_at"] + timedelta(days=3)}
                for o in data["field.install_order"] if o["completed_at"] is not None]

    monkeypatch.setattr(Packs, "extra_skeletons", follow_ups)
    data = generate(spec, world, binding)
    homes = {h["household_id"]: h for h in public_rows(data["crm.household"])}
    tickets = public_rows(data["care.ticket"])
    assert len(tickets) > before + 20
    keys = [t["ticket_id"] for t in tickets]
    assert len(set(keys)) == len(keys)
    for t in tickets:
        home = homes[t["household_id"]]
        assert home["created_at"] <= t["opened_at"]
        assert home["closed_at"] is None or t["opened_at"] <= home["closed_at"]


def test_calendars_subtypes_and_self_references():
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    spec = spec_from_ddl("""
        CREATE TABLE ref.calendar_date (calendar_date DATE PRIMARY KEY, is_weekend BOOLEAN NOT NULL);
        CREATE TABLE party.party (party_id VARCHAR(20) PRIMARY KEY, party_type VARCHAR(12) NOT NULL, created_at TIMESTAMP NOT NULL);
        CREATE TABLE party.individual (party_id VARCHAR(20) PRIMARY KEY REFERENCES party.party(party_id), given_name VARCHAR(40) NOT NULL);
        CREATE TABLE product.product (product_id VARCHAR(20) PRIMARY KEY, party_id VARCHAR(20) NOT NULL REFERENCES party.party(party_id),
                                      parent_product_id VARCHAR(20) REFERENCES product.product(product_id), start_date TIMESTAMP NOT NULL);
    """, name="shapes")
    world = World(seed=3, start=date(2026, 1, 1), end=date(2026, 1, 31), customers=200, volumes=draft_volumes(spec, 200))
    data = generate(spec, world)
    days = [r["calendar_date"] for r in data["ref.calendar_date"]]
    assert sorted(days) == [date(2026, 1, d) for d in range(1, 32)]  # one row per day of the window
    individuals = [r["party_id"] for r in data["party.individual"]]
    assert individuals and len(individuals) == len(set(individuals))  # at most one subtype row per party
    products = {r["product_id"]: r for r in data["product.product"]}
    parents = [r["parent_product_id"] for r in products.values() if r["parent_product_id"] is not None]
    assert parents and all(p in products for p in parents)  # self-references point at real rows
    assert all(products[r["parent_product_id"]]["__start"] <= r["__start"] for r in products.values() if r["parent_product_id"])


def test_expiry_tracks_planned_deadline_and_preserves_decisions():
    from datetime import datetime, timedelta
    from copy import deepcopy
    from telco_synthetic_data_framework.generate import apply_expiry, KeyedRandom
    from telco_synthetic_data_framework.spec import complete_spec, validate_spec
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    spec=complete_spec(spec_from_ddl("CREATE TABLE sales.proposal (id STRING PRIMARY KEY, created_at TIMESTAMP, valid_until DATE, state STRING CHECK(state IN ('draft','proposed','accepted','rejected','cancelled','expired')));",name='expiry'))
    table=spec['tables'][0]
    table['expiry']={'at':'valid_until','status':'state','expired':'expired','open_values':['draft','proposed']}
    assert not validate_spec(spec)
    snapshot=datetime(2026,3,31,23,59,59)
    for deadline in [date(2026,3,30),date(2026,3,31),date(2026,4,1)]:
        for state in ['draft','proposed','accepted','rejected','cancelled','expired']:
            row={'valid_until':deadline,'state':state}
            apply_expiry(table,row,snapshot,KeyedRandom(5),('row',1))
            if state in ['accepted','rejected','cancelled']:assert row['state']==state
            elif deadline<snapshot.date():assert row['state']=='expired'
            else:assert row['state'] in ['draft','proposed']
    bad=deepcopy(spec);bad['tables'][0]['expiry']['open_values']=['unknown']
    assert validate_spec(bad)
    bad=deepcopy(spec);bad['tables'][0]['expiry']['at']='id'
    assert validate_spec(bad)
    table.pop('expiry');row={'valid_until':date(2026,1,1),'state':'draft'}
    apply_expiry(table,row,snapshot,KeyedRandom(5),('row',1));assert row['state']=='draft'


def test_linked_process_can_outlive_initiating_event_without_moving_its_start():
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    from telco_synthetic_data_framework.spec import complete_spec
    from datetime import datetime
    spec=complete_spec(spec_from_ddl('''
    CREATE TABLE crm.person (id STRING PRIMARY KEY, created_at TIMESTAMP NOT NULL);
    CREATE TABLE care.interaction (id STRING PRIMARY KEY, person STRING REFERENCES crm.person(id),
      started_at TIMESTAMP NOT NULL, ended_at TIMESTAMP);
    CREATE TABLE care.case_record (id STRING PRIMARY KEY, person STRING REFERENCES crm.person(id),
      conversation STRING REFERENCES care.interaction(id), created_at TIMESTAMP NOT NULL, resolved_at TIMESTAMP);
    ''',name='linked'))
    tables={t['name']:t for t in spec['tables']}
    tables['care.case_record']['completion_independent_of']=['care.interaction']
    world=World(seed=5,start=date(2026,1,1),end=date(2026,3,31),customers=100,volumes={
      'crm.person':{'rows':100},'care.interaction':{'per':'crm.person','mean':3,'in_window':True},
      'care.case_record':{'per':'crm.person','mean':1,'in_window':True}})
    binding={'concepts':{},'effects':[{'type':'follow_up','from':'care.interaction','to':'care.case_record','share':1,'after_hours':[0,0]}]}
    data=generate(spec,world,binding)
    calls={r['id']:r for r in data['care.interaction']}
    cases=[r for r in data['care.case_record'] if r['conversation'] and r['resolved_at']]
    assert cases
    assert all(calls[r['conversation']]['started_at'] <= r['created_at'] <= calls[r['conversation']]['ended_at'] for r in cases)
    assert any(r['resolved_at'] > calls[r['conversation']]['ended_at'] for r in cases)


def test_job_completion_respects_actual_visit_event_and_slot_end():
    from datetime import datetime
    from telco_synthetic_data_framework.generate import finish_at_last_visit, KeyedRandom
    tables={'field.job':{'columns':[{'name':'finished','type':'timestamp','role':'end_time'},
            {'name':'state','role':'status'}]},
       'field.visit':{'columns':[{'name':'begin','type':'timestamp','role':'start_time'},
         {'name':'close','type':'timestamp','role':'planned_end'},
         {'name':'actual','type':'timestamp','role':'event_time'},
         {'name':'state','role':'status','allowed_values':['completed']}],
         'foreign_keys':[{'columns':['job'],'references_table':'field.job','references_columns':['id']}]}}
    start=datetime(2026,1,1,10);close=start+timedelta(hours=2)
    data={'field.job':[{'id':'j','state':'completed','finished':close,'__end':close}],
          'field.visit':[{'job':'j','begin':start,'close':close,'actual':close-timedelta(seconds=1),'state':'completed'}]}
    finish_at_last_visit(tables,data,KeyedRandom(5))
    assert data['field.visit'][0]['actual']<=data['field.job'][0]['finished']<=close


@pytest.mark.parametrize('exact', [False, True])
def test_explicit_in_window_applies_to_entity_children(exact):
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    from telco_synthetic_data_framework.spec import complete_spec
    spec=complete_spec(spec_from_ddl('''
      CREATE TABLE org.owner (id STRING PRIMARY KEY, created_at TIMESTAMP NOT NULL);
      CREATE TABLE assets.item (id STRING PRIMARY KEY, owner STRING REFERENCES org.owner(id),
        activated_at TIMESTAMP NOT NULL);
    ''', name='window'))
    volume={'per':'org.owner','via':['owner'],'in_window':True}
    volume.update({'total':8,'exact':True} if exact else {'mean':4})
    world=World(seed=5,start=date(2026,1,1),end=date(2026,3,31),customers=2,
        volumes={'org.owner':{'rows':2,'age_days':[2000,2000]},'assets.item':volume})
    data=generate(spec,world,{'concepts':{}})
    assert data['assets.item']
    assert all(world.start_ts<=r['activated_at']<=world.end_ts for r in data['assets.item'])
    if exact:assert len(data['assets.item'])==8


def test_date_durations_preserve_calendar_gaps_and_public_end_day():
    from datetime import datetime
    from telco_synthetic_data_framework.generate import apply_durations,KeyedRandom
    table={'columns':[{'name':'ended','type':'date','role':'end_time'},
                      {'name':'closed','type':'date','role':'end_time'}],
           'durations':{'by':'kind','hours':{'short':[48,48]}}}
    row={'kind':'short','__start':datetime(2026,1,1),'__end':datetime(2026,1,5,15,30),
         'ended':date(2026,1,5),'closed':date(2026,1,7)}
    limit=datetime(2026,1,31)
    apply_durations(table,row,KeyedRandom(5),('record',1),limit,row.get,snapshot=limit)
    assert row['ended']==date(2026,1,3)==row['__end'].date()
    assert row['closed']==date(2026,1,5)


def test_distinct_references_select_a_related_replacement_or_skip_when_unavailable():
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    from telco_synthetic_data_framework.spec import complete_spec, validate_spec
    spec=complete_spec(spec_from_ddl('''
      CREATE TABLE crm.customer (id STRING PRIMARY KEY);
      CREATE TABLE stock.asset (id STRING PRIMARY KEY, customer STRING REFERENCES crm.customer(id));
      CREATE TABLE ops.replacement (id STRING PRIMARY KEY, customer STRING REFERENCES crm.customer(id),
        old_asset STRING REFERENCES stock.asset(id), new_asset STRING NOT NULL REFERENCES stock.asset(id),
        occurred_at TIMESTAMP NOT NULL);
    ''',name='replacements'))
    table=next(t for t in spec['tables'] if t['name']=='ops.replacement')
    next(c for c in table['columns'] if c['name']=='new_asset')['different_from']='old_asset'
    next(c for c in table['columns'] if c['name']=='old_asset')['null_share']=0
    assert validate_spec(spec)==[]
    world=World(seed=5,start=date(2026,1,1),end=date(2026,3,31),customers=12,
        volumes={'crm.customer':{'rows':12},'stock.asset':{'per':'crm.customer','mean':2},
                 'ops.replacement':{'per':'crm.customer','mean':1,'in_window':True}})
    binding={'concepts':{'customer':{'table':'crm.customer','columns':{'id':'id'}}}}
    data=generate(spec,world,binding)
    assets={r['id']:r for r in data['stock.asset']}
    assert data['ops.replacement']
    for row in data['ops.replacement']:
        assert row['new_asset']!=row['old_asset']
        assert assets[row['new_asset']]['customer']==row['customer']
    assert public_rows(data['ops.replacement'])==public_rows(generate(spec,world,binding)['ops.replacement'])
    world.volumes['stock.asset']['mean']=1
    assert generate(spec,world,binding)['ops.replacement']==[]
    next(c for c in table['columns'] if c['name']=='new_asset')['different_from']='customer'
    assert any('different_from' in error for error in validate_spec(spec))


@pytest.mark.parametrize('indirect', [False, True])
@pytest.mark.parametrize('distinct', [False, True])
def test_missing_owned_inventory_never_falls_back_to_another_customer(indirect, distinct):
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    from telco_synthetic_data_framework.spec import complete_spec
    anchor_table='ops.service' if indirect else 'crm.customer'
    anchor_column='service' if indirect else 'customer'
    spec=complete_spec(spec_from_ddl('''
      CREATE TABLE crm.customer (id STRING PRIMARY KEY, kind STRING NOT NULL CHECK (kind IN ('stocked','empty')));
      CREATE TABLE sales.holding (id STRING PRIMARY KEY, customer STRING NOT NULL REFERENCES crm.customer(id));
      CREATE TABLE ops.service (id STRING PRIMARY KEY, holding STRING NOT NULL REFERENCES sales.holding(id));
      CREATE TABLE stock.device (id STRING PRIMARY KEY, holding STRING NOT NULL REFERENCES sales.holding(id));
      CREATE TABLE stock.profile (id STRING PRIMARY KEY, device STRING NOT NULL REFERENCES stock.device(id));
    '''+f'''CREATE TABLE ops.replacement (id STRING PRIMARY KEY,
      {anchor_column} STRING NOT NULL REFERENCES {anchor_table}(id),
      old_asset STRING NOT NULL REFERENCES stock.profile(id),
      new_asset STRING NOT NULL REFERENCES stock.profile(id), occurred_at TIMESTAMP NOT NULL);''',name='owned_inventory'))
    table=next(t for t in spec['tables'] if t['name']=='ops.replacement')
    if distinct:
        next(c for c in table['columns'] if c['name']=='new_asset')['different_from']='old_asset'
    volumes={'crm.customer':{'rows':12},'sales.holding':{'per':'crm.customer','mean':1},
             'ops.service':{'per':'sales.holding','mean':1},
             'stock.device':{'per':'sales.holding','mean':3,'where':{'customer.kind':['stocked']}},
             'stock.profile':{'per':'stock.device','mean':1},
             'ops.replacement':{'per':anchor_table,'mean':1,'in_window':True}}
    world=World(seed=5,start=date(2026,1,1),end=date(2026,3,31),customers=12,volumes=volumes)
    data=generate(spec,world,{'concepts':{'customer':{'table':'crm.customer','columns':{'id':'id'}}}})
    customers={r['id']:r for r in data['crm.customer']}
    holdings={r['id']:r for r in data['sales.holding']}
    services={r['id']:r for r in data['ops.service']}
    devices={r['id']:r for r in data['stock.device']}
    profiles={r['id']:r for r in data['stock.profile']}
    assert any(r['kind']=='empty' for r in customers.values()) and data['ops.replacement']
    for row in data['ops.replacement']:
        customer=holdings[services[row['service']]['holding']]['customer'] if indirect else row['customer']
        assert customers[customer]['kind']=='stocked'
        for column in ('old_asset','new_asset'):
            assert holdings[devices[profiles[row[column]]['device']]['holding']]['customer']==customer


@pytest.mark.parametrize('owner_binding', [False, True])
def test_shared_reference_keeps_vendor_resources_available_to_unrelated_parties(owner_binding):
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    from telco_synthetic_data_framework.spec import complete_spec, validate_spec
    spec=complete_spec(spec_from_ddl('''
      CREATE TABLE org.person (id STRING PRIMARY KEY);
      CREATE TABLE vendors.firm (id STRING PRIMARY KEY, person STRING NOT NULL REFERENCES org.person(id));
      CREATE TABLE vendors.outlet (id STRING PRIMARY KEY, firm STRING NOT NULL REFERENCES vendors.firm(id));
      CREATE TABLE sales.request (id STRING PRIMARY KEY, person STRING NOT NULL REFERENCES org.person(id),
        outlet STRING NOT NULL REFERENCES vendors.outlet(id), occurred_at TIMESTAMP NOT NULL);
      CREATE TABLE sales.step (id STRING PRIMARY KEY, request STRING NOT NULL REFERENCES sales.request(id),
        outlet STRING NOT NULL REFERENCES vendors.outlet(id), occurred_at TIMESTAMP NOT NULL);
    ''',name='shared_vendor_inventory'))
    outlet=next(t for t in spec['tables'] if t['name']=='vendors.outlet')
    outlet['shared_reference']=True
    assert validate_spec(spec)==[]
    world=World(seed=5,start=date(2026,1,1),end=date(2026,3,31),customers=12,
        volumes={'org.person':{'rows':12,'age_days':[2000,2000]},
                 'vendors.firm':{'per':'org.person','total':1,'exact':True},
                 'vendors.outlet':{'per':'vendors.firm','mean':1},
                 'sales.request':{'per':'org.person','mean':1,'in_window':True},
                 'sales.step':{'per':'sales.request','mean':1,'in_window':True}})
    binding={'concepts':{'customer':{'table':'org.person','columns':{'id':'id'}}} if owner_binding else {}}
    data=generate(spec,world,binding)
    requests={r['id']:r for r in data['sales.request']}
    assert len(requests)==12
    assert data['sales.step']
    assert all(row['outlet']==requests[row['request']]['outlet'] for row in data['sales.step'])
    outlet['shared_reference']=False
    assert len(generate(spec,world,binding)['sales.request'])==1
    outlet['shared_reference']='yes'
    assert validate_spec(spec)
