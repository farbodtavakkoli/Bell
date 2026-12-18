from __future__ import annotations

from datetime import date
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.benchmarks import compile_benchmarks, compile_concept_checks, run_benchmarks
from telco_synthetic_data_framework.controls import compile_checks, run_checks
from telco_synthetic_data_framework.generate import World, draft_volumes, generate, public_rows
from telco_synthetic_data_framework.packs import draft_binding


ROOT = Path(__file__).resolve().parents[1]


def test_plan_history_follows_activation_when_another_relationship_moves_it():
    from datetime import datetime
    from telco_synthetic_data_framework.packs import Packs
    spec = json.loads((ROOT / 'examples/mobile_operator/schema_spec.json').read_text())
    packs = Packs(draft_binding(spec), spec)
    old = datetime(2025, 1, 1)
    retired = datetime(2025, 3, 10)
    activated = datetime(2025, 4, 2)
    change = datetime(2026, 1, 18)
    offers = [dict(plan_id='retired', __start=old, __end=retired),
              dict(plan_id='current', __start=old, __end=None)]
    row = dict(subscription_id='s', plan_id='current', __start=activated, __end=None,
               __meta={'plan_history': [(old, 'retired'), (change, 'current')]})
    data = {'product.tariff_plan': offers, 'product.subscription': [row]}
    packs._align_plan_histories(data)
    assert row['__meta']['plan_history'] == [(activated, 'current')]
    assert packs.offering_at(row, activated, 'plan_id') == 'current'
    # An older plan still on sale at activation remains valid until the scheduled change.
    offers[0]['__end'] = datetime(2025, 5, 1)
    row['__meta']['plan_history'] = [(old, 'retired'), (change, 'current')]
    packs._align_plan_histories(data)
    assert row['__meta']['plan_history'] == [(activated, 'retired'), (change, 'current')]
    row['__start'] = datetime(2026, 2, 1)
    packs._align_plan_histories(data)
    assert row['__meta']['plan_history'] == [(row['__start'], 'current')]


def test_binding_finds_the_telco_concepts_in_both_examples():
    mobile = draft_binding(json.loads((ROOT / "examples/mobile_operator/schema_spec.json").read_text()))["concepts"]
    cable = draft_binding(json.loads((ROOT / "examples/cable_operator/schema_spec.json").read_text()))["concepts"]
    assert {k: v["table"] for k, v in mobile.items() if k in {"customer", "invoice", "payment", "usage_event"}} == {
        "customer": "crm.subscriber", "invoice": "billing.bill", "payment": "billing.payment", "usage_event": "usage.usage_event"}
    assert cable["billing_account"]["table"] == "billing.account"
    assert cable["invoice"]["columns"]["total"] == "total_amount"
    assert cable["payment_allocation"]["table"] == "billing.payment_allocation"
    assert cable["outage"]["columns"]["element"] == "node_id"


@pytest.mark.parametrize("example", ["mobile_operator", "cable_operator", "fibre_operator", "sid_convergent_operator", "satellite_operator", "sid_telco_template"])
def test_packed_world_passes_every_check_and_benchmark(example, build_world):
    spec, binding, _, engine = build_world(example, customers=150 if example == "mobile_operator" else 500)
    checks = compile_checks(spec, engine.table_ref) + compile_concept_checks(spec, binding, engine.table_ref)
    failing = [(r["check_id"], r["violations"], r["error"]) for r in run_checks(checks, engine.scalar, engine.scalars) if r["status"] != "PASS"]
    assert failing == []
    if example == "sid_telco_template":
        return  # a reference data model: consistency is tested; business rates are not tuned for it
    results = run_benchmarks(compile_benchmarks(spec, binding, engine.table_ref), engine.scalar)
    # A small world can have too few outage hours to measure the lift; that is NO_DATA, not a pass or a fail.
    assert [(r["benchmark_id"], r["value"]) for r in results if r["status"] in {"FAIL", "ERROR"}
            or (r["status"] == "NO_DATA" and r["benchmark_id"] != "outage_ticket_lift")] == []


def test_bills_add_up_and_payments_follow_bills(build_world):
    spec, binding, data, _ = build_world("mobile_operator")
    lines = {}
    for line in data["billing.bill_line"]:
        lines[line["bill_id"]] = lines.get(line["bill_id"], 0.0) + float(line["line_amount"])
    bills = {b["bill_id"]: b for b in data["billing.bill"]}
    assert all(abs(float(b["total_amount"]) - lines.get(i, 0.0)) < 0.011 for i, b in bills.items())
    for payment in data["billing.payment"]:
        bill = bills[payment["bill_id"]]
        assert payment["paid_at"].date() >= bill["issued_date"]
        assert float(payment["paid_amount"]) <= float(bill["total_amount"]) + 0.01


def test_usage_amounts_follow_the_event_type(build_world):
    _, _, data, _ = build_world("mobile_operator", customers=40)
    for event in data["usage.usage_event"]:
        # A measure that does not apply is empty, as in real usage records.
        if event["event_type"] == "sms":
            assert event["duration_seconds"] is None and event["data_mb"] is None
        if event["event_type"] == "voice":
            assert event["duration_seconds"] >= 0 and event["data_mb"] is None
    voice = [e for e in data["usage.usage_event"] if e["event_type"] == "voice"]
    assert sum(e["duration_seconds"] == 0 for e in voice) < 0.1 * len(voice)  # failed calls are few


def test_packs_are_deterministic(build_world):
    _, _, first, _ = build_world("cable_operator", customers=60)
    _, _, again, _ = build_world("cable_operator", customers=60)
    assert all(public_rows(first[t]) == public_rows(again[t]) for t in first)


def test_plan_changes_stay_within_the_configured_offering_family():
    spec=json.loads((ROOT/'examples/mobile_operator/schema_spec.json').read_text())
    binding=draft_binding(spec)
    name=binding['concepts']['offering']['table']
    table=next(t for t in spec['tables'] if t['name']==name)
    table['columns'].append({'name':'family','type':'string','role':'category','nullable':False,
        'allowed_values':['mobile','fixed'],'value_weights':{'mobile':.5,'fixed':.5}})
    binding['parameters'].update(plan_change_share_per_quarter=1,plan_change_group=name+'.family')
    w=World(seed=5,start=date(2026,1,1),end=date(2026,3,31),customers=80,volumes=draft_volumes(spec,80))
    data=generate(spec,w,binding)
    key=binding['concepts']['offering']['columns']['id']
    families={r[key]:r['family'] for r in data[name]}
    changes=[r['__meta']['plan_history'] for r in data[binding['concepts']['subscription']['table']]
             if r.get('__meta',{}).get('plan_history')]
    assert changes
    assert all(len({families[v] for _,v in history})==1 for history in changes)
    binding['parameters']['plan_change_group']='missing.column'
    with pytest.raises(ValueError,match='plan_change_group'):generate(spec,w,binding)


def test_segments_payment_methods_and_catalog_behave_like_an_operator(build_world):
    _, _, _, engine = build_world("mobile_operator", customers=400)
    arpu = dict(engine.tuples("SELECT s.segment, sum(b.total_amount) / count(DISTINCT s.subscriber_id) FROM billing.bill b "
                            "JOIN crm.subscriber s USING (subscriber_id) GROUP BY 1"))
    assert arpu["enterprise"] > 2 * arpu["consumer"]
    late = dict(engine.tuples("SELECT p.method, avg(CASE WHEN CAST(p.paid_at AS DATE) > b.due_date THEN 1.0 ELSE 0 END) "
                            "FROM billing.payment p JOIN billing.bill b USING (bill_id) GROUP BY 1"))
    assert late["direct_debit"] < late["card"] < late.get("voucher", late.get("bank_transfer"))
    plans = engine.tuples("SELECT plan_name, monthly_fee, data_allowance_gb FROM product.tariff_plan ORDER BY monthly_fee")
    assert all("GB" in name for name, _, _ in plans)
    assert [gb for _, _, gb in plans] == sorted(gb for _, _, gb in plans)
    regions = {r for (r,) in engine.tuples("SELECT DISTINCT home_region FROM crm.subscriber")}
    assert regions & {r for (r,) in engine.tuples("SELECT DISTINCT region FROM network.cell_site")}


@pytest.mark.parametrize("since,share", [(2019, 0.75), (2022, 0.4)])
def test_newest_technology_follows_the_rollout_settings(since, share):
    spec = json.loads((ROOT / "examples/mobile_operator/schema_spec.json").read_text())
    binding = draft_binding(spec)
    binding["parameters"] = {"newest_technology_since_year": since, "newest_technology_share_of_new_sites": share}
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=200,
                  volumes={**draft_volumes(spec, 200), "network.cell_site": {"rows": 300}})
    sites = generate(spec, world, binding)["network.cell_site"]
    assert all(s["technology"] == "4G" for s in sites if s["commissioned_date"].year < since)
    recent = [s for s in sites if s["commissioned_date"].year >= since]
    assert abs(sum(s["technology"] == "5G" for s in recent) / len(recent) - share) < 0.15


def test_a_retired_plan_keeps_its_subscribers():
    spec = json.loads((ROOT / "examples/mobile_operator/schema_spec.json").read_text())
    world = World(seed=3, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=300, volumes=draft_volumes(spec, 300))
    data = generate(spec, world, draft_binding(spec))
    plans = {p["plan_id"]: p for p in data["product.tariff_plan"]}
    on_retired = [s for s in data["product.subscription"] if plans[s["plan_id"]]["retired_date"]]
    assert on_retired
    # Withdrawn from sale: nobody joins after retirement, but most lines on it stay open.
    assert all(s["activated_at"].date() <= plans[s["plan_id"]]["retired_date"] for s in on_retired)
    assert sum(s["terminated_at"] is None for s in on_retired) > 0.7 * len(on_retired)
    assert all(s["terminated_at"] is not None for s in data["product.subscription"] if s["status"] == "terminated")
    assert all(s["terminated_at"] is None for s in data["product.subscription"] if s["status"] != "terminated")


def test_prepaid_data_stops_at_the_allowance():
    spec = json.loads((ROOT / "examples/mobile_operator/schema_spec.json").read_text())
    world = World(seed=8, start=date(2026, 1, 1), end=date(2026, 2, 28), customers=300, volumes=draft_volumes(spec, 300))
    data = generate(spec, world, draft_binding(spec))
    plans = {p["plan_id"]: p for p in data["product.tariff_plan"]}
    # Lines that changed plan are capped by the plan they were on at the time; check the others.
    plan_of = {s["subscription_id"]: plans[s["plan_id"]] for s in data["product.subscription"]
               if not s.get("__meta", {}).get("plan_history")}
    used = {}
    for e in data["usage.usage_event"]:
        if e["data_mb"]:
            key = (e["subscription_id"], e["started_at"].month)
            used[key] = used.get(key, 0.0) + e["data_mb"]
    prepaid = [(k, mb) for k, mb in used.items() if k[0] in plan_of and plan_of[k[0]]["plan_type"] == "prepaid"]
    assert prepaid
    assert all(mb <= plan_of[k[0]]["data_allowance_gb"] * 1024 + 1e-6 for k, mb in prepaid)


def test_regions_with_more_sites_get_more_of_the_newest_technology():
    spec = json.loads((ROOT / "examples/mobile_operator/schema_spec.json").read_text())
    for t in spec["tables"]:
        if t["name"] == "network.cell_site":
            next(c for c in t["columns"] if c["name"] == "region").update(
                allowed_values=["Capital", "North", "South"], value_weights={"Capital": 0.6, "North": 0.2, "South": 0.2})
    world = World(seed=6, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=200,
                  volumes={**draft_volumes(spec, 200), "network.cell_site": {"rows": 600}})
    sites = generate(spec, world, draft_binding(spec))["network.cell_site"]

    def share(region):
        recent = [s for s in sites if s["region"] == region and s["commissioned_date"].year >= 2019]
        return sum(s["technology"] == "5G" for s in recent) / len(recent)
    assert share("Capital") > share("North") + 0.15


def test_business_customers_have_longer_tenure():
    spec = json.loads((ROOT / "examples/mobile_operator/schema_spec.json").read_text())
    world = World(seed=4, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1500,
                  volumes={"crm.subscriber": {"rows": 1500}})
    customers = generate(spec, world, draft_binding(spec))["crm.subscriber"]

    def tenure(segment):
        days = [(world.start_ts - c["created_at"]).days for c in customers if c["segment"] == segment and c["created_at"] < world.start_ts]
        return sum(days) / len(days)
    assert tenure("enterprise") > 1.2 * tenure("consumer")
    assert tenure("small_business") > 1.1 * tenure("consumer")


def test_customers_on_older_cells_raise_more_coverage_contacts():
    spec = json.loads((ROOT / "examples/mobile_operator/schema_spec.json").read_text())
    binding = draft_binding(spec)
    binding["parameters"] = {"older_technology_coverage_exponent": 4.0, "tickets_per_customer_month": 0.6}
    world = World(seed=9, start=date(2026, 1, 1), end=date(2026, 2, 28), customers=500, volumes=draft_volumes(spec, 500))
    data = generate(spec, world, binding)
    tech = {c["cell_id"]: c["technology"] for c in data["network.cell_site"]}
    owner = {s["subscription_id"]: s["subscriber_id"] for s in data["product.subscription"]}
    older, total = {}, {}
    for e in data["usage.usage_event"]:
        if e["cell_id"]:
            c = owner[e["subscription_id"]]
            total[c] = total.get(c, 0) + 1
            older[c] = older.get(c, 0) + (tech[e["cell_id"]] == "4G")
    share = {c: older[c] / n for c, n in total.items()}
    cut = sorted(share.values())[len(share) // 2]

    def coverage_share(group):
        tickets = [t for t in data["care.support_ticket"] if group(share.get(t["subscriber_id"], cut))]
        return sum(t["category"] == "coverage" for t in tickets) / len(tickets)
    assert coverage_share(lambda s: s > cut) > coverage_share(lambda s: s <= cut) + 0.03


def test_new_plans_replace_retired_plans():
    spec = json.loads((ROOT / "examples/mobile_operator/schema_spec.json").read_text())
    world = World(seed=2, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=200, volumes=draft_volumes(spec, 200))
    plans = generate(spec, world, draft_binding(spec))["product.tariff_plan"]
    pairs = [(old, new) for new in plans for old in plans if old is not new and old["retired_date"] == new["launched_date"]]
    assert pairs
    for old, new in pairs:
        assert old["data_allowance_gb"] == new["data_allowance_gb"] and old["plan_type"] == new["plan_type"]
        assert new["monthly_fee"] >= old["monthly_fee"]


def test_customers_call_before_a_line_is_cancelled():
    spec = json.loads((ROOT / "examples/mobile_operator/schema_spec.json").read_text())
    world = World(seed=12, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=800, volumes=draft_volumes(spec, 800))
    data = generate(spec, world, draft_binding(spec))
    ended = {s["subscription_id"]: s["terminated_at"] for s in data["product.subscription"]
             if s["terminated_at"] is not None and s["terminated_at"].date() >= date(2026, 1, 1)}
    live = [s["subscription_id"] for s in data["product.subscription"] if s["terminated_at"] is None]
    with_ticket = {t["subscription_id"] for t in data["care.support_ticket"] if t["subscription_id"]}
    assert ended and live
    assert sum(s in with_ticket for s in ended) / len(ended) > 1.5 * sum(s in with_ticket for s in live) / len(live)


def test_one_time_purchase_is_not_repeated_or_double_billed_with_financing():
    from datetime import datetime
    from telco_synthetic_data_framework.generate import KeyedRandom
    from telco_synthetic_data_framework.packs import Packs, binding_edges
    spec=json.loads((ROOT/'examples/sid_telco_template/schema_spec.json').read_text())
    binding=draft_binding(spec)
    binding['parameters'].update(bill_cycle_days=[21],tax_rate=0,extra_line_probability=0,promo_discount_share_new_lines=0)
    packs=Packs(binding,spec)
    data={t['name']:[] for t in spec['tables']}
    data['commercial.billing_account']=[{'billing_account_id':'a','__start':datetime(2025,1,1),'__end':None}]
    data['commercial.product_offering']=[{'product_offering_id':'offer','payment_type':'one_time','__start':datetime(2025,1,1),'__end':None}]
    data['commercial.product']=[{'product_id':'device','product_offering_id':'offer','billing_account_id':'a','__start':datetime(2026,1,15),'__end':None}]
    world=World(seed=5,start=date(2026,1,1),end=date(2026,3,31),customers=1,volumes={})
    def materialize(rows):
        return [{**r['__preset'],'billing_account_id':r['__parent']['billing_account_id'],'customer_bill_id':str(i),'__start':r['__start'],'__end':r['__end'],'__meta':r['__meta']} for i,r in enumerate(rows)]
    bills=packs._invoice(data,world,KeyedRandom(5))
    assert len(bills)==1 and bills[0]['__preset']['bill_date']==date(2026,1,21)
    data['billing.customer_bill']=materialize(bills)
    lines=packs._invoice_line(data,world,KeyedRandom(5))
    purchases=[r for r in lines if r['__preset']['rate_type']=='one_time']
    assert len(purchases)==1 and purchases[0]['__preset']['product_id']=='device'
    assert not any(r['__preset']['rate_type']=='recurring' for r in lines)
    # A financed purchase has no simultaneous upfront charge and gets later statements
    # even when the account has no recurring service subscription.
    cfg=next(c for c in binding['behaviors'] if c['kind']=='charge_lines')
    cfg['schedules']=[{'table':'billing.payment_plan','account':'billing_account_id','product':'product_id','start':'start_date','term':'number_of_installments'}]
    data['billing.payment_plan']=[{'product_id':'device','billing_account_id':'a','start_date':date(2026,1,15),'number_of_installments':24,'__end':None}]
    assert ('billing.customer_bill','billing.payment_plan') in binding_edges(binding)
    bills=packs._invoice(data,world,KeyedRandom(5))
    assert [r['__preset']['bill_date'] for r in bills]==[date(2026,2,21),date(2026,3,21)]
    data['billing.customer_bill']=materialize(bills)
    assert packs._invoice_line(data,world,KeyedRandom(5))==[]


def test_event_traffic_covers_usage_lookback_without_changing_report_period():
    from datetime import datetime
    from types import SimpleNamespace
    from telco_synthetic_data_framework.packs import _CellPlan, DEFAULT_PARAMETERS
    from telco_synthetic_data_framework.generate import KeyedRandom

    rows = [{'node_key': str(i), '__start': datetime(2020, 1, 1), '__end': None} for i in range(20)]
    packs = SimpleNamespace(params={**DEFAULT_PARAMETERS, 'cell_event_days_per_cell': 12.0},
                            tables={'radio.nodes': {'columns': []}}, table=lambda concept: None)
    def plan(lookback):
        world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1,
                      volumes={'traffic.sessions': {'lookback_days': lookback}})
        packs.table = lambda concept: 'traffic.sessions' if concept == 'usage_event' else None
        return _CellPlan(packs, {}, world, KeyedRandom(5), rows, 'radio.nodes', 'node_key', 'node')

    baseline, warmed, repeated = plan(0), plan(31), plan(31)
    start = date(2026, 1, 1)
    assert {k:v for k,v in warmed.event_days.items() if k >= start} == dict(baseline.event_days)
    history = {k:v for k,v in warmed.event_days.items() if k < start}
    assert history, 'Traffic bursts must cover the same lookback as ordinary usage'
    assert all(date(2025, 12, 1) <= k < start for k in history)
    assert sum(map(len, history.values())) >= 40
    assert dict(warmed.event_days) == dict(repeated.event_days)
