from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
import json
from pathlib import Path
from statistics import mean

import pytest

from telco_synthetic_data_framework.effects import validate_effects
from telco_synthetic_data_framework.generate import World, draft_volumes, generate, public_rows
from telco_synthetic_data_framework.packs import draft_binding
from sid_primitive import primitive_spec

ROOT = Path(__file__).resolve().parents[1]


def _sid_spec():
    """Keep primitive-effect fixtures independent of the optional example recipe."""
    return primitive_spec()


def _fibre(effects, customers=400):
    spec = json.loads((ROOT / "examples" / "fibre_operator" / "schema_spec.json").read_text())
    plan = next(t for t in spec["tables"] if t["name"] == "product.broadband_plan")
    next(c for c in plan["columns"] if c["name"] == "download_mbps")["allowed_values"] = [100, 300, 500, 1000, 2000]
    binding = {**draft_binding(spec), "effects": effects}
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=customers, volumes=draft_volumes(spec, customers))
    return spec, binding, world


def test_validation_names_bad_tables_columns_and_values():
    spec, _, _ = _fibre([])
    problems = validate_effects(spec, {"effects": [
        {"type": "follow_up", "from": "care.tickets", "to": "field.field_visit"},
        {"type": "follow_up", "from": "care.ticket", "to": "field.field_visit", "where": {"kind": "x"}, "share": 2},
        {"type": "scale", "table": "usage.daily_usage", "column": "download_gb", "by": "plan.speed"},
        {"type": "boost"},
    ]})
    assert any("care.tickets" in p for p in problems) and any("'kind'" in p for p in problems)
    assert any("share" in p for p in problems) and any("plan.speed" in p for p in problems) and any("boost" in p for p in problems)
    with pytest.raises(ValueError, match="binding effects"):
        generate(spec, _fibre([])[2], {"concepts": {}, "effects": [{"type": "boost"}]})


def test_follow_ups_link_to_their_source_and_fan_out_to_affected_parents():
    spec, binding, world = _fibre([
        {"type": "follow_up", "from": "care.ticket", "to": "field.field_visit", "where": {"category": ["no_service", "slow_speed"]},
         "share": 1.0, "after_hours": [2, 48], "preset": {"visit_type": "repair"}},
        {"type": "follow_up", "from": "network.outage", "to": "care.ticket", "share": 0.05, "after_hours": [0, 12],
         "preset": {"category": "no_service"}},
    ])
    data = generate(spec, world, binding)
    tickets = {t["ticket_id"]: t for t in public_rows(data["care.ticket"])}
    repairs = [v for v in public_rows(data["field.field_visit"]) if v["ticket_id"] in tickets and v["visit_type"] == "repair"]
    faults = [t for t in tickets.values() if t["category"] in {"no_service", "slow_speed"}]
    assert len(repairs) >= 0.6 * len(faults)
    for visit in repairs:
        ticket = tickets[visit["ticket_id"]]
        assert ticket["opened_at"] <= visit["arrived_at"]
        assert ticket["resolved_at"] is None or visit["arrived_at"] <= ticket["resolved_at"]
    # Outage contacts come from households on the outage's cabinet, soon after it starts.
    premises = {p["premises_id"]: p["cabinet_id"] for p in public_rows(data["crm.premises"])}
    homes = {h["household_id"]: premises[h["premises_id"]] for h in public_rows(data["crm.household"])}
    outages = defaultdict(list)
    for o in public_rows(data["network.outage"]):
        outages[o["cabinet_id"]].append(o["started_at"])
    near = sum(1 for t in tickets.values() if t["category"] == "no_service"
               and any(s <= t["opened_at"] <= s + timedelta(hours=12) for s in outages.get(homes[t["household_id"]], [])))
    assert near > 0


def test_scale_makes_usage_grow_with_plan_speed():
    spec, binding, world = _fibre([{"type": "scale", "table": "usage.daily_usage", "column": "download_gb",
                                    "by": "product.broadband_plan.download_mbps", "exponent": 0.6}], customers=250)
    data = generate(spec, world, binding)
    plans = {p["plan_id"]: p["download_mbps"] for p in public_rows(data["product.broadband_plan"])}
    services = {s["service_id"]: plans.get(s["plan_id"]) for s in public_rows(data["product.service"])}
    by_speed = defaultdict(list)
    for row in public_rows(data["usage.daily_usage"]):
        if services.get(row["service_id"]):
            by_speed[services[row["service_id"]]].append(row["download_gb"])
    means = [mean(by_speed[s]) for s in sorted(by_speed)]
    assert len(means) >= 3 and means[-1] > 2 * means[0]
    assert generate(spec, world, binding)["usage.daily_usage"][:5] == data["usage.daily_usage"][:5]  # deterministic


def test_every_parameter_is_documented():
    import re
    from telco_synthetic_data_framework.packs import DEFAULT_PARAMETERS
    from telco_synthetic_data_framework.parameter_help import PARAMETER_HELP
    assert set(PARAMETER_HELP) == set(DEFAULT_PARAMETERS)
    doc = (ROOT / "docs" / "reference.md").read_text()
    section = doc[doc.index("## Behaviour parameters"):doc.index("## Benchmarks")]
    assert set(re.findall(r"^\| `([a-z_]+)`", section, re.M)) | set(re.findall(r", `([a-z_]+)`", section)) >= set(DEFAULT_PARAMETERS)


def test_settings_proposal_is_validated_and_applied():
    from telco_synthetic_data_framework.settings import apply_settings, draft_settings

    spec, binding, world = _fibre([])
    reply = json.dumps({
        "parameters": {"offering_price_tiers": [30, 45, 60, 80], "segment_mix": "lots of business", "no_such": 1},
        "world": {"churn_share": 0.03, "history_years": 99},
        "benchmark_ranges": {"average_invoice_total": [30, 150], "monthly_churn_rate": [0.05, 0.01]},
        "columns": {"product.service.service_type": {"value_weights": {"broadband": 6, "tv": 3, "home_phone": 1, "radio": 2}},
                    "product.broadband_plan.download_mbps": {"allowed_values": [100, 300, 500, 1000, 2000]},
                    "crm.household.email": {"allowed_values": ["a@b.c"]}},
        "effects": [{"type": "follow_up", "from": "care.ticket", "to": "field.field_visit", "share": 0.3},
                    {"type": "follow_up", "from": "care.tickets", "to": "field.field_visit"}],
        "reasons": {"parameters.offering_price_tiers": "Fibre plans cost 30 to 80 a month."}})
    result = draft_settings(spec, binding, world.to_dict(), lambda messages, max_tokens=4000: reply)
    proposal, dropped = result["proposal"], result["dropped"]
    assert proposal["parameters"] == {"offering_price_tiers": [30, 45, 60, 80]}
    assert proposal["world"] == {"churn_share": 0.03} and any("history_years" in d for d in dropped)
    assert proposal["benchmark_ranges"] == {"average_invoice_total": [30, 150]}
    assert set(proposal["columns"]) == {"product.service.service_type", "product.broadband_plan.download_mbps"}
    assert "radio" not in proposal["columns"]["product.service.service_type"]["value_weights"]
    assert len(proposal["effects"]) == 1
    assert any("segment_mix" in d for d in dropped) and any("no_such" in d for d in dropped) and any("email" in d for d in dropped)
    new_spec, new_binding, _ = apply_settings(spec, binding, proposal)
    service = next(t for t in new_spec["tables"] if t["name"] == "product.service")
    assert next(c for c in service["columns"] if c["name"] == "service_type")["value_weights"]["broadband"] == 6
    assert new_binding["parameters"]["offering_price_tiers"] == [30, 45, 60, 80]
    assert new_binding["effects"][0]["to"] == "field.field_visit"
    generate(new_spec, world, new_binding)  # the applied settings generate


def test_live_statuses_sit_mostly_in_the_steady_state():
    from telco_synthetic_data_framework.generate import KeyedRandom, _status_value
    column = {"name": "product_status", "allowed_values": ["created", "pending_active", "active", "suspended", "pending_terminate",
                                                           "terminated", "cancelled"]}
    rng = KeyedRandom(3)
    live = [_status_value(column, False, rng, "row", i) for i in range(600)]
    assert live.count("active") / len(live) > 0.75
    assert {_status_value(column, True, rng, "row", i) for i in range(200)} <= {"terminated", "cancelled"}


def test_sid_usage_goes_through_the_service_and_services_match_the_product():
    spec = _sid_spec()
    binding = draft_binding(spec)
    usage = binding["concepts"]["usage_event"]
    assert usage["table"] == "usage.mobile_usage_record" and usage["through"] == "service.customer_facing_service"
    match = {"type": "match", "table": "service.customer_facing_service", "column": "service_specification_id",
             "attribute": "service_type", "by": "commercial.product_specification.product_line",
             "map": {"mobility": ["mobile_voice", "mobile_data", "messaging"], "home_internet": ["fiber_broadband", "fixed_wireless", "dsl_broadband"]},
             "among": {"specification_type": ["customer_facing"]}}
    binding = {**binding, "effects": [match],
               "parameters": {"usage_lines": {"by": "commercial.product_specification.product_line", "values": ["mobility"]}}}
    assert validate_effects(spec, binding) == []
    for t in spec["tables"]:
        for c in t["columns"]:
            if t["name"] == "commercial.product_specification" and c["name"] == "product_line":
                c["value_weights"] = {"mobility": 0.5, "home_internet": 0.5}
    volumes = draft_volumes(spec, 60)
    volumes["commercial.product_specification"] = {"rows": 12}
    volumes["service.service_specification"] = {"rows": 40}
    world = World(seed=9, start=date(2026, 1, 1), end=date(2026, 1, 31), customers=60, volumes=volumes)
    data = generate(spec, world, binding)
    rows = {name: public_rows(data[name]) for name in data}
    specs = {s["product_specification_id"]: s["product_line"] for s in rows["commercial.product_specification"]}
    offers = {o["product_offering_id"]: specs.get(o["product_specification_id"]) for o in rows["commercial.product_offering"]}
    line_of = {p["product_id"]: offers.get(p["product_offering_id"]) for p in rows["commercial.product"]}
    service_type = {s["service_specification_id"]: s["service_type"] for s in rows["service.service_specification"]}
    cfs_line = {c["customer_facing_service_id"]: line_of.get(c["product_id"]) for c in rows["service.customer_facing_service"]}
    assert rows["usage.mobile_usage_record"]
    assert {cfs_line[u["customer_facing_service_id"]] for u in rows["usage.mobile_usage_record"]} == {"mobility"}
    # A monthly summary is one row per customer per month, dated the first of the month.
    months = rows["analytics.customer_month_summary"]
    assert months and {m["month_start"] for m in months} == {date(2026, 1, 1)}
    assert len({m["customer_id"] for m in months}) == len(months)
    for c in rows["service.customer_facing_service"]:
        if cfs_line[c["customer_facing_service_id"]] in match["map"]:
            assert service_type[c["service_specification_id"]] in match["map"][cfs_line[c["customer_facing_service_id"]]]


def test_derived_sql_names_engine_tables_and_rejects_referenced_tables():
    from telco_synthetic_data_framework.writers import render_derived_sql, validate_derived
    spec = _sid_spec()
    sql = "SELECT * FROM {billing.customer_bill} WHERE bill_date BETWEEN {start} AND {end}"
    out = render_derived_sql(sql, lambda n: f"cat.{n}", {"start": "2026-01-01", "end": "2026-03-31"}, {t["name"] for t in spec["tables"]})
    assert out == "SELECT * FROM cat.billing.customer_bill WHERE bill_date BETWEEN DATE'2026-01-01' AND DATE'2026-03-31'"
    assert validate_derived(spec, {"analytics.churn_event": sql}) == []
    problems = validate_derived(spec, {"commercial.customer": sql, "analytics.churn_event": "SELECT * FROM {no.such}"})
    assert any("referenced by other tables" in p for p in problems) and any("'no.such'" in p for p in problems)


def test_empty_data_is_a_data_gap_not_unanswerable():
    from telco_synthetic_data_framework.evaluate.questions import combine_verdicts, is_regression
    gap = {"answerable": True, "severity": "high", "red_flag": "", "data_gap": "sla_violation has no rows in Q1"}
    schema_gap = {"answerable": False, "severity": "medium", "red_flag": "", "data_gap": ""}
    assert combine_verdicts([gap, dict(gap)])["status"] == "data_gap"
    assert combine_verdicts([gap, dict(gap)])["red_flag"] == "sla_violation has no rows in Q1"
    assert combine_verdicts([schema_gap, dict(schema_gap)])["status"] == "unanswerable"
    assert is_regression("plausible", "data_gap")


def test_null_when_empties_a_column_in_some_states():
    from telco_synthetic_data_framework.spec import validate_spec
    spec = _sid_spec()
    appt = next(t for t in spec["tables"] if t["name"] == "operations.appointment")
    next(c for c in appt["columns"] if c["name"] == "arrived_at")["null_when"] = {"appointment_status": ["failed", "cancelled"]}
    assert validate_spec(spec) == []
    world = World(seed=4, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=80, volumes=draft_volumes(spec, 80))
    rows = public_rows(generate(spec, world, draft_binding(spec))["operations.appointment"])
    assert rows and all(r["arrived_at"] is None for r in rows if r["appointment_status"] in ("failed", "cancelled"))
    assert any(r["arrived_at"] is not None for r in rows if r["appointment_status"] == "completed")


def _sid_world(spec, customers=80, **volumes):
    found = draft_volumes(spec, customers)
    found.update(volumes)
    return World(seed=5, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=customers, volumes=found)


def test_characteristics_one_row_per_characteristic_and_ordered_by_price():
    from telco_synthetic_data_framework.generate import placeholder_columns
    spec = _sid_spec()
    tables = {t["name"]: t for t in spec["tables"]}
    next(c for c in tables["commercial.product_specification"]["columns"] if c["name"] == "product_line")["value_weights"] = \
        {"mobility": 0.5, "home_internet": 0.5}
    tables["commercial.product_spec_characteristic"]["characteristics"] = {"by": "product_line", "items": [
        {"name": "download_speed_mbps", "for": ["home_internet"], "values": ["100", "500", "1000"], "ordered": True},
        {"name": "data_allowance_gb", "for": ["mobility"], "values": ["5", "unlimited"], "weights": [0.3, 0.7]}]}
    world = _sid_world(spec, **{"commercial.product_specification": {"rows": 10}})
    data = generate(spec, world, draft_binding(spec))
    rows = {n: public_rows(v) for n, v in data.items()}
    line = {s["product_specification_id"]: s["product_line"] for s in rows["commercial.product_specification"]}
    defs = rows["commercial.product_spec_characteristic"]
    assert {(line[d["product_specification_id"]], d["name"]) for d in defs} <= {("home_internet", "download_speed_mbps"), ("mobility", "data_allowance_gb")}
    assert sum(line[d["product_specification_id"]] == "home_internet" for d in defs) == sum(v == "home_internet" for v in line.values())
    values = rows["commercial.product_characteristic"]
    assert values and all(v["characteristic_value"] in {"100", "500", "1000", "5", "unlimited"} for v in values)
    # Products on one plan share the value; faster plans cost more.
    offer = {p["product_id"]: p["product_offering_id"] for p in rows["commercial.product"]}
    by_offer = {}
    for v in values:
        by_offer.setdefault(offer[v["product_id"]], set()).add(v["characteristic_value"])
    assert all(len(s) == 1 for s in by_offer.values())
    names = {d["product_spec_characteristic_id"]: d["name"] for d in defs}
    assert not [p for p in placeholder_columns(spec, data) if p[0] == "commercial.product_characteristic"]
    price = {}
    for p in rows["commercial.product_offering_price"]:
        price.setdefault(p["product_offering_id"], []).append(float(p["amount"]))
    speeds = {}
    for v in values:
        if names[v["product_spec_characteristic_id"]] == "download_speed_mbps":
            speeds[offer[v["product_id"]]] = int(v["characteristic_value"])
    ranked = sorted(speeds, key=lambda o: sum(price[o]) / len(price[o]))
    assert [speeds[o] for o in ranked] == sorted(speeds[o] for o in ranked)


def test_optional_links_ranges_and_lead_price():
    spec = _sid_spec()
    tables = {t["name"]: t for t in spec["tables"]}
    plan = {c["name"]: c for c in tables["billing.payment_plan"]["columns"]}
    plan["principal_amount"]["ranges"] = {"by": "plan_type", "values": {"device_installment": [300, 1400], "payment_arrangement": [60, 450]}}
    price = {c["name"]: c for c in tables["commercial.product_offering_price"]["columns"]}
    price["price_type"]["value_weights"] = {"recurring": 0.85, "one_time": 0.15}
    # Supply customer-owned inventory for optional device links. Unowned catalogue
    # stock must not be borrowed when a customer's own inventory is empty.
    world = _sid_world(spec, **{
        "network.device": {"per": "commercial.product", "via": ["product_id"], "mean": 3},
        "billing.payment_plan": {"per": "commercial.billing_account", "via": ["billing_account_id"], "mean": 0.8},
    })
    rows = {n: public_rows(v) for n, v in generate(spec, world, draft_binding(spec)).items()}
    plans = rows["billing.payment_plan"]
    # A trade-in on some plans, never a credit without one.
    assert any(p["trade_in_device_id"] is None for p in plans) and any(p["trade_in_device_id"] is not None for p in plans)
    assert all(p["trade_in_credit_amount"] is None for p in plans if p["trade_in_device_id"] is None)
    assert all(300 <= float(p["principal_amount"]) <= 1400 for p in plans if p["plan_type"] == "device_installment")
    # Every offering has its usual (recurring) price.
    kinds = {}
    for p in rows["commercial.product_offering_price"]:
        kinds.setdefault(p["product_offering_id"], set()).add(p["price_type"])
    assert all("recurring" in k for k in kinds.values())


def test_violations_are_events_in_the_window():
    from telco_synthetic_data_framework.generate import is_entity
    assert not is_entity("commercial.sla_violation") and not is_entity("service.service_problem")
    assert not is_entity("charging.balance_top_up") and is_entity("commercial.service_level_agreement")


def test_follow_up_to_the_same_table_repeats_the_contact():
    spec = _sid_spec()
    binding = draft_binding(spec)
    binding["effects"] = binding.get("effects", []) + [
        {"type": "follow_up", "from": "operations.customer_interaction", "to": "operations.customer_interaction",
         "where": {"interaction_outcome": ["abandoned", "transferred"]}, "share": 1.0, "after_hours": [2, 48],
         "redraw": ["interaction_outcome"]}]
    assert validate_effects(spec, binding) == []
    world = _sid_world(spec, **{"operations.customer_interaction": {
        "per": "commercial.party", "via": ["party_id"], "mean": 0.5, "in_window": True}})
    rows = public_rows(generate(spec, world, binding)["operations.customer_interaction"])
    keys = [r["customer_interaction_id"] for r in rows]
    assert len(keys) == len(set(keys))
    by_party = {}
    for r in rows:
        by_party.setdefault(r["party_id"], []).append(r)
    # Every unresolved contact that fits the window has a later one from the same party about the same thing.
    def near(r, o):
        return o is not r and o["interaction_reason"] == r["interaction_reason"] and abs(o["started_at"] - r["started_at"]) <= timedelta(hours=48)
    # Sources only: a repeat (a row with an earlier one about the same thing) is not followed again.
    unresolved = [r for r in rows if r["interaction_outcome"] in ("abandoned", "transferred") and r["started_at"] < datetime(2026, 3, 20)
                  and not any(near(r, o) and o["started_at"] < r["started_at"] for o in by_party[r["party_id"]])]
    assert unresolved
    followed = [r for r in unresolved if any(o is not r and o["interaction_reason"] == r["interaction_reason"]
                                             and r["started_at"] < o["started_at"] <= r["started_at"] + timedelta(hours=48)
                                             for o in by_party[r["party_id"]])]
    assert len(followed) >= 0.8 * len(unresolved)


def test_settings_by_category_offsets_durations_and_row_defaults():
    from telco_synthetic_data_framework.generate import suspicious_columns
    spec = _sid_spec()
    tables = {t["name"]: t for t in spec["tables"]}
    cols = {n: {c["name"]: c for c in t["columns"]} for n, t in tables.items()}
    cols["operations.nps_survey"]["score"]["weights_by"] = {"by": "survey_type", "values": {
        "csat": {"1": 0.2, "2": 0.2, "3": 0.2, "4": 0.2, "5": 0.2}, "ces": {"1": 0.5, "7": 0.5}}}
    cols["operations.appointment"]["arrived_at"]["offset"] = {"from": "slot_start", "minutes": [-10, 25], "tail": {"share": 0.2, "minutes": [31, 90]}}
    tables["operations.incident"]["durations"] = {"by": "severity", "hours": {"sev1": [10, 20], "sev4": [0.5, 1]}}
    world = _sid_world(spec, **{
        "operations.nps_survey": {"per": "commercial.customer", "via": ["customer_id"], "mean": 1.0, "in_window": True},
        "operations.incident_impact": {"per": "operations.incident", "via": ["network_incident_id"], "mean": 2,
                                             "scale_by": {"by": "severity", "factors": {"sev1": 4.0, "sev4": 0.25}}}})
    binding = draft_binding(spec)
    data = generate(spec, world, binding)
    rows = {n: public_rows(v) for n, v in data.items()}
    surveys = rows["operations.nps_survey"]
    assert all(1 <= s["score"] <= 5 for s in surveys if s["survey_type"] == "csat")
    assert all(s["score"] in (1, 7) for s in surveys if s["survey_type"] == "ces")
    visits = [a for a in rows["operations.appointment"] if a["arrived_at"] is not None]
    late = [(a["arrived_at"] - a["slot_start"]).total_seconds() / 60 for a in visits]
    assert visits and all(-10 <= m <= 90 for m in late) and any(m > 30 for m in late)
    # A slot is hours long, not the months of a contract term.
    assert all(a["slot_end"] - a["slot_start"] <= timedelta(hours=8) for a in rows["operations.appointment"] if a["slot_end"])
    incidents = rows["operations.incident"]
    hours = {s: [(i["resolved_at"] - i["started_at"]).total_seconds() / 3600 for i in incidents if i["severity"] == s and i["resolved_at"]]
             for s in ("sev1", "sev4")}
    assert all(h <= 20 for h in hours["sev1"]) and all(h <= 1 for h in hours["sev4"])
    impacts = Counter(r["network_incident_id"] for r in rows["operations.incident_impact"])
    by_severity = {s: [impacts[i["network_incident_id"]] for i in incidents if i["severity"] == s] for s in ("sev1", "sev4")}
    if by_severity["sev1"] and by_severity["sev4"]:
        assert sum(by_severity["sev1"]) / len(by_severity["sev1"]) > sum(by_severity["sev4"]) / len(by_severity["sev4"])
    # Numbers stay inside their range; calendar parts come from the date.
    scores = [p["credit_score"] for p in rows["operations.credit_risk_profile"] if p["credit_score"] is not None]
    assert len(set(scores)) > 10
    for day in rows["reference.calendar_date"]:
        d = day["calendar_date"]
        assert (day["year"], day["month"], day["quarter"], day["is_weekend"]) == (d.year, d.month, (d.month - 1) // 3 + 1, d.weekday() >= 5)
    # Failed payment attempts exist and pay nothing towards a bill.
    payments = rows["billing.payment"]
    assert any(p["payment_status"] == "failed" for p in payments)
    assert not [s for s in suspicious_columns(spec, data) if "credit_score" in s or "calendar_date" in s]


def test_follow_ups_on_own_rows_carried_references_spread_and_names_by_price():
    from telco_synthetic_data_framework.packs import Packs
    spec = _sid_spec()
    world = _sid_world(spec, customers=350, **{  # enough port-outs on mobile lines that a swap fits before the line ends
        "operations.customer_interaction": {"per": "commercial.party", "via": ["party_id"], "mean": 0.6, "in_window": True, "spread": 1.2},
        "operations.sim_swap_event": {"per": "service.customer_facing_service", "via": ["customer_facing_service_id"], "mean": 0,
                                         "in_window": True, "where": {"service_specification_id.service_type": ["mobile_voice"]}}})
    binding = draft_binding(spec)
    binding["effects"] = [
        {"type": "follow_up", "from": "commercial.product", "to": "operations.sim_swap_event", "from_time": "end",
         "where": {"termination_reason": ["port_out"]}, "share": 1.0, "after_hours": [-48, -2], "link": False,
         "preset": {"verification_method": "none"}},
        {"type": "follow_up", "from": "operations.incident_impact", "to": "service.service_problem", "share": 1.0,
         "after_hours": [0, 1], "link": False, "preset": {"impact_level": "major"}},
        {"type": "scale", "table": "usage.mobile_usage_record", "column": "data_volume_mb",
         "by": "commercial.product_offering_price.amount", "among": {"price_type": ["recurring"]}, "exponent": 1.0}]
    data = generate(spec, world, binding)
    rows = {n: public_rows(v) for n, v in data.items()}
    by_id = lambda name, key: {r[key]: r for r in rows[name]}  # noqa: E731
    services, products = by_id("service.customer_facing_service", "customer_facing_service_id"), by_id("commercial.product", "product_id")
    specs = by_id("service.service_specification", "service_specification_id")
    # Every swap (the volume makes none) comes from a port-out: on that product's own mobile voice
    # line, before it left.
    made = rows["operations.sim_swap_event"]
    assert made
    for swap in made:
        line = services[swap["customer_facing_service_id"]]
        product = products[line["product_id"]]
        assert specs[line["service_specification_id"]]["service_type"] == "mobile_voice"
        assert product["termination_reason"] == "port_out" and swap["occurred_at"] <= product["termination_date"]
    # A problem raised from an impact keeps the impact's incident and service.
    impacts = {(i["network_incident_id"], i["customer_facing_service_id"]) for i in rows["operations.incident_impact"]}
    raised = [p for p in rows["service.service_problem"] if p["impact_level"] == "major" and p["network_incident_id"]]
    assert raised and sum((p["network_incident_id"], p["customer_facing_service_id"]) in impacts for p in raised) >= 0.9 * len(raised)
    # Organizations have company names, people have person names.
    from telco_synthetic_data_framework.generate import COMPANY_SUFFIXES
    parties = rows["commercial.party"]
    company = lambda name: any(name.endswith(" " + w) for w in COMPANY_SUFFIXES)  # noqa: E731
    assert all(company(p["party_name"]) for p in parties if p["party_type"] == "organization")
    assert not any(company(p["party_name"]) for p in parties if p["party_type"] == "individual")
    # A count in use stays inside its total; a top-up with no completed value ends confirmed.
    nodes = rows["network.access_node"]
    assert nodes and all(n["ports_in_use"] <= n["port_count"] for n in nodes if n["ports_in_use"] is not None)
    top_ups = Counter(t["top_up_status"] for t in rows["charging.balance_top_up"])
    assert top_ups.most_common(1)[0][0] == "confirmed"
    # A billing account that lines use does not close on its own while its customer stays, so lines
    # do not end with it (an account may close after its last line has gone); areas are named for
    # towns, not numbered.
    customers_by_id = by_id("commercial.customer", "customer_id")
    accounts = by_id("commercial.billing_account", "billing_account_id")
    for line in data["commercial.product"]:
        account = accounts.get(line.get("billing_account_id"))
        owner = customers_by_id.get(line["customer_id"])
        if account and owner and account.get("closed_at") and owner.get("closed_at") is None:
            assert line["__end"] is not None and line["__end"] <= account["closed_at"], account["billing_account_id"]
    assert not any(ch.isdigit() for a in rows["reference.geographic_area"] for ch in a["name"])
    # Counts have a tail: some parties have several interactions without any repeat effect.
    counts = Counter(r["party_id"] for r in rows["operations.customer_interaction"])
    assert max(counts.values()) >= 4
    # Within a product line, a dearer plan has a higher tier word.
    ladder = Packs.PRICE_LADDER
    prices = {}
    for rate in sorted(rows["commercial.product_offering_price"], key=lambda r: r["valid_from"]):
        if rate["price_type"] == "recurring":
            prices[rate["product_offering_id"]] = float(rate["amount"])
    line_of = {s["product_specification_id"]: s["product_line"] for s in rows["commercial.product_specification"]}
    by_line = {}
    for o in rows["commercial.product_offering"]:
        if o["product_offering_id"] in prices:
            by_line.setdefault(line_of[o["product_specification_id"]], []).append(o)
    for offerings in by_line.values():
        steps = [ladder.index(o["name"].split()[0]) for o in sorted(offerings, key=lambda o: prices[o["product_offering_id"]])]
        assert steps == sorted(steps)
    # Data use grows with the plan's price.
    offering_of = {sid: products[s["product_id"]]["product_offering_id"] for sid, s in services.items()}
    use = [(prices.get(offering_of.get(u["customer_facing_service_id"])), u["data_volume_mb"]) for u in rows["usage.mobile_usage_record"]
           if u["data_volume_mb"] and prices.get(offering_of.get(u["customer_facing_service_id"]))]
    use.sort()
    half = len(use) // 2
    assert half and sum(v for _, v in use[half:]) / (len(use) - half) > 1.3 * sum(v for _, v in use[:half]) / half


def test_one_reference_of_several_collections_follow_unpaid_bills_and_names_say_the_kind():
    spec = _sid_spec()
    tables = {t["name"]: t for t in spec["tables"]}
    tables["operations.alarm"]["one_of"] = [{"columns": ["radio_cell_id", "access_node_id"]}]
    world = _sid_world(spec, customers=200, **{
        "operations.alarm": {"per": "operations.incident", "via": ["network_incident_id"], "mean": 4},
        "billing.collection_case": {"per": "commercial.billing_account", "via": ["billing_account_id"], "total": 60}})
    data = generate(spec, world, draft_binding(spec))
    rows = {n: public_rows(v) for n, v in data.items()}
    # An alarm is on one element, and an incident's alarms are all on the same kind.
    kinds = defaultdict(set)
    for alarm in rows["operations.alarm"]:
        assert (alarm["radio_cell_id"] is None) != (alarm["access_node_id"] is None)
        kinds[alarm["network_incident_id"]].add(alarm["radio_cell_id"] is None)
    assert kinds and all(len(k) == 1 for k in kinds.values())
    # Open collection cases are on accounts that owe a bill more than 30 days past its due date.
    snapshot = world.end_ts
    owing = {b["billing_account_id"] for b in rows["billing.customer_bill"]
             if b["bill_status"] not in ("settled",) and datetime.combine(b["payment_due_date"], datetime.min.time()) + timedelta(days=30) < snapshot}
    open_cases = [c for c in rows["billing.collection_case"] if c["closed_at"] is None]
    assert open_cases and all(c["billing_account_id"] in owing and c["case_outcome"] == "open" for c in open_cases)
    in_collections = {a["billing_account_id"] for a in rows["commercial.billing_account"] if a["account_status"] == "in_collections"}
    assert in_collections <= {c["billing_account_id"] for c in open_cases}
    # A channel's name says what kind of channel it is.
    assert all(c["channel_type"].replace("_", " ").title() in c["name"] for c in rows["commercial.sales_channel"])


def test_factor_scale_reads_filtered_child_rows_before_downstream_generation():
    from telco_synthetic_data_framework.effects import apply_factor_scales, effect_edges
    from telco_synthetic_data_framework.packs import Packs
    def table(name, columns, fks=()):
        return {'name':name,'primary_key':['id'],'columns':[{'name':c} for c in ['id',*columns]],'foreign_keys':list(fks)}
    fk=lambda col,ref:{'columns':[col],'references_table':ref,'references_columns':['id']}
    spec={'tables':[table('store.offer',[]),table('store.term',['offer','kind','quota'],[fk('offer','store.offer')]),
                    table('store.asset',['offer'],[fk('offer','store.offer')]),
                    table('events.reading',['asset','quantity'],[fk('asset','store.asset')])]}
    effect={'type':'scale','table':'events.reading','column':'quantity','by':'store.term.quota',
            'among':{'kind':['data']},'factors':{'5':.5,'50':2}}
    binding={'concepts':{},'effects':[effect]}
    assert ('events.reading','store.term') in effect_edges(binding)
    at=datetime(2025,1,1)
    data={'store.offer':[{'id':'a','__start':at},{'id':'b','__start':at}],
          'store.term':[{'id':'x','offer':'a','kind':'data','quota':5,'__start':at},
                        {'id':'y','offer':'b','kind':'data','quota':50,'__start':at},
                        {'id':'z','offer':'b','kind':'voice','quota':5,'__start':at+timedelta(days=1)}],
          'store.asset':[{'id':'aa','offer':'a'},{'id':'bb','offer':'b'}],
          'events.reading':[{'id':'r1','asset':'aa','quantity':10.0},{'id':'r2','asset':'bb','quantity':10.0}]}
    apply_factor_scales(Packs(binding,spec),data,'events.reading')
    assert [r['quantity'] for r in data['events.reading']]==[5.0,20.0]
    binding['concepts']={'offering':{'table':'store.offer','columns':{}},
                         'subscription':{'table':'store.asset','columns':{'offering':'offer'}}}
    data['store.asset'][1]['__meta']={'plan_history':[(at,'a'),(at+timedelta(days=10),'b')]}
    data['events.reading']=[{'id':'early','asset':'bb','quantity':10.0,'__start':at+timedelta(days=5)},
                            {'id':'later','asset':'bb','quantity':10.0,'__start':at+timedelta(days=15)}]
    apply_factor_scales(Packs(binding,spec),data,'events.reading')
    assert [r['quantity'] for r in data['events.reading']]==[5.0,20.0]


def test_equal_value_reference_match_routes_to_related_group_and_preserves_absent_links():
    from telco_synthetic_data_framework.effects import apply_matches
    from telco_synthetic_data_framework.packs import Packs
    from telco_synthetic_data_framework.generate import KeyedRandom
    def table(name, columns, fks=()):
        return {'name':name,'primary_key':['id'],'columns':[{'name':c,'type':'string'} for c in ['id',*columns]],'foreign_keys':list(fks)}
    fk=lambda col,ref:{'columns':[col],'references_table':ref,'references_columns':['id']}
    spec={'tables':[table('map.site',['area']),table('map.cell',['site'],[fk('site','map.site')]),
                    table('ops.event',['area']),table('ops.alarm',['event','cell'],[fk('event','ops.event'),fk('cell','map.cell')])]}
    effect={'type':'match','table':'ops.alarm','column':'cell','attribute':'site.area',
            'by':'ops.event.area','same_value':True}
    binding={'concepts':{},'effects':[effect]}
    assert validate_effects(spec,binding)==[]
    data={'map.site':[{'id':'north','area':'N'},{'id':'south','area':'S'}],
          'map.cell':[{'id':'n','site':'north'},{'id':'s','site':'south'}],
          'ops.event':[{'id':'e','area':'N'}],
          'ops.alarm':[{'id':'a','event':'e','cell':'s'},{'id':'absent','event':'e','cell':None}]}
    apply_matches(Packs(binding,spec),data,KeyedRandom(5),'ops.alarm')
    assert [r['cell'] for r in data['ops.alarm']]==['n',None]
    effect['attribute']='site.missing'
    assert any('attribute' in e for e in validate_effects(spec,binding))


def test_follow_up_presets_survive_conditional_weights_and_nulls_use_final_category():
    from telco_synthetic_data_framework.generate import apply_ranges, apply_conditional_nulls, KeyedRandom
    table={'columns':[{'name':'kind','type':'string','nullable':False,
             'weights_by':{'by':'cohort','values':{'a':{'sent':1}}}},
            {'name':'link','type':'string','nullable':True,'null_when':{'kind':['sent']}}]}
    row={'kind':'converted','cohort':'a','link':'order'}
    apply_ranges(table,row,{},KeyedRandom(5),('row',1),protected={'kind','link'})
    apply_conditional_nulls(table,row)
    assert row['kind']=='converted' and row['link']=='order'
    apply_ranges(table,row,{},KeyedRandom(5),('row',1))
    apply_conditional_nulls(table,row)
    assert row['kind']=='sent' and row['link'] is None


def test_explicit_inventory_matches_survive_inferred_owner_reconciliation():
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    from telco_synthetic_data_framework.spec import complete_spec
    spec = complete_spec(spec_from_ddl('''
        CREATE TABLE crm.customer (customer_id STRING PRIMARY KEY);
        CREATE TABLE inventory.resource_specification (spec_id STRING PRIMARY KEY, kind STRING NOT NULL);
        CREATE TABLE portfolio.product (product_id STRING PRIMARY KEY,
            customer_id STRING NOT NULL REFERENCES crm.customer(customer_id));
        CREATE TABLE inventory.asset (asset_id STRING PRIMARY KEY,
            product_id STRING NOT NULL REFERENCES portfolio.product(product_id),
            spec_id STRING NOT NULL REFERENCES inventory.resource_specification(spec_id));
        CREATE TABLE inventory.profile (profile_id STRING PRIMARY KEY,
            asset_id STRING NOT NULL REFERENCES inventory.asset(asset_id),
            spec_id STRING NOT NULL REFERENCES inventory.resource_specification(spec_id),
            kind STRING NOT NULL);
    ''', name='inventory'))
    for table in spec['tables']:
        for column in table['columns']:
            if column['name'] == 'kind':
                column.update(role='category', allowed_values=['device', 'profile'],
                              value_weights={'device': 1, 'profile': 1})
    binding = {'concepts': {'customer': {'table': 'crm.customer', 'columns': {'id': 'customer_id'}},
                'subscription': {'table': 'portfolio.product',
                'columns': {'id': 'product_id', 'customer': 'customer_id'}}}, 'effects': [
        {'type': 'match', 'table': 'inventory.profile', 'column': 'spec_id',
         'attribute': 'kind', 'by': 'inventory.profile.kind',
         'map': {'device': ['device'], 'profile': ['profile']}}
    ]}
    volumes = {'crm.customer': {'rows': 8}, 'inventory.resource_specification': {'rows': 20},
               'portfolio.product': {'per': 'crm.customer', 'mean': 2},
               'inventory.asset': {'per': 'portfolio.product', 'mean': 4},
               'inventory.profile': {'per': 'inventory.asset', 'mean': 4}}
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 3, 31),
                  customers=8, volumes=volumes)
    data = generate(spec, world, binding)
    kinds = {r['spec_id']: r['kind'] for r in data['inventory.resource_specification']}
    assert len(data['inventory.profile']) > 50
    assert all(kinds[r['spec_id']] == r['kind'] for r in data['inventory.profile'])
    assert data == generate(spec, world, binding)


def _history_match_case(seed=11):
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    from telco_synthetic_data_framework.spec import complete_spec
    spec = complete_spec(spec_from_ddl('''
        CREATE TABLE catalog.offering (offering_id STRING NOT NULL PRIMARY KEY,
            valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
        CREATE TABLE ops.product (product_id STRING NOT NULL PRIMARY KEY,
            offering_id STRING NOT NULL REFERENCES catalog.offering(offering_id),
            valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
        CREATE TABLE ops.history (history_id STRING NOT NULL PRIMARY KEY,
            product_id STRING NOT NULL REFERENCES ops.product(product_id),
            offering_id STRING NOT NULL REFERENCES catalog.offering(offering_id),
            valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
        CREATE TABLE catalog.promotion (promotion_id STRING NOT NULL PRIMARY KEY,
            offering_id STRING REFERENCES catalog.offering(offering_id),
            valid_from DATE NOT NULL, valid_to DATE);
        CREATE TABLE ops.alteration (alteration_id STRING NOT NULL PRIMARY KEY,
            product_id STRING NOT NULL REFERENCES ops.product(product_id),
            promotion_id STRING REFERENCES catalog.promotion(promotion_id),
            valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
    ''', name='history-match'))
    for table in spec['tables']:
        table['end_share'] = 0
    binding = {'concepts': {}, 'behaviors': [{
        'kind': 'versions', 'table': 'ops.history', 'parent': 'ops.product', 'parent_column': 'product_id',
        'fields': {'value': 'offering_id', 'start': 'valid_from', 'end': 'valid_to'},
        'needs': ['ops.product', 'catalog.offering'], 'choices': 'catalog.offering',
        'current_column': 'offering_id', 'include_history': True, 'interval_hours': 720,
    }]}
    volumes = {
        'catalog.offering': {'rows': 4, 'age_days': [2000, 2000]},
        'ops.product': {'per': 'catalog.offering', 'via': ['offering_id'], 'mean': 5,
                        'age_days': [1000, 1000]},
        'ops.history': {'per': 'ops.product', 'via': ['product_id'], 'mean': 0},
        'catalog.promotion': {'per': 'catalog.offering', 'via': ['offering_id'], 'mean': 8,
                              'age_days': [1800, 1800]},
        'ops.alteration': {'per': 'ops.product', 'via': ['product_id'], 'mean': 5, 'in_window': True},
    }
    effect = {
        'type': 'match', 'table': 'ops.alteration', 'column': 'promotion_id',
        'attribute': 'offering_id', 'by': 'ops.history.offering_id', 'same_value': True,
        'history_match': {
            'source': 'product_id', 'entity': 'product_id', 'start': 'valid_from', 'end': 'valid_to',
            'time_column': 'valid_from', 'target_interval': {'start': 'valid_from', 'end': 'valid_to'},
            'allow_null_attribute': True, 'unmatched': 'null',
        },
    }
    world = World(seed=seed, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1, volumes=volumes)
    return spec, binding, world, effect


@pytest.mark.parametrize('seed', [7, 11, 29])
def test_history_match_native_generation_rematches_without_changing_events_or_volume(seed):
    from copy import deepcopy
    spec, binding, world, effect = _history_match_case(seed)
    before = generate(spec, world, binding)
    original_volumes = deepcopy(world.volumes)
    after = generate(spec, world, {**binding, 'effects': [effect]})
    assert world.volumes == original_volumes
    assert all(before[table] == rows for table, rows in after.items() if table != 'ops.alteration')
    originals = {row['alteration_id']: row for row in before['ops.alteration']}
    assert len(originals) == len(after['ops.alteration']) > 0
    promotions = {row['promotion_id']: row for row in after['catalog.promotion']}
    products = {row['product_id']: row for row in after['ops.product']}
    rematched, historical = 0, 0
    for row in after['ops.alteration']:
        old = originals[row['alteration_id']]
        assert {key: value for key, value in row.items() if key != 'promotion_id'} == {
            key: value for key, value in old.items() if key != 'promotion_id'}
        at = row['valid_from']
        active = [history for history in after['ops.history'] if history['product_id'] == row['product_id']
                  and history['valid_from'] <= at and (history['valid_to'] is None or at < history['valid_to'])]
        assert len(active) == 1
        offering = active[0]['offering_id']
        historical += offering != products[row['product_id']]['offering_id']
        promotion = promotions[row['promotion_id']]
        assert promotion['offering_id'] in {None, offering}
        assert promotion['valid_from'] <= at.date()
        assert promotion['valid_to'] is None or at.date() <= promotion['valid_to']
        if old['promotion_id'] is not None:
            wrong = promotions[old['promotion_id']]['offering_id'] not in {None, offering}
            rematched += wrong and row['promotion_id'] != old['promotion_id']
    assert rematched > 0 and historical > 0
    assert generate(spec, world, {**binding, 'effects': [effect]}) == after


def _public_history_match_case():
    spec, binding, _, effect = _history_match_case()
    binding = {**binding, 'effects': [effect]}
    data = {'ops.product': [{'product_id': 'P', 'offering_id': 'NEW'}], 'ops.history': [
        {'history_id': 'OLD-H', 'product_id': 'P', 'offering_id': 'OLD',
         'valid_from': datetime(2026, 1, 1), 'valid_to': datetime(2026, 2, 1)},
        {'history_id': 'NEW-H', 'product_id': 'P', 'offering_id': 'NEW',
         'valid_from': datetime(2026, 2, 1), 'valid_to': None}], 'catalog.promotion': [
        {'promotion_id': 'OLD-A', 'offering_id': 'OLD', 'valid_from': date(2026, 1, 1), 'valid_to': date(2026, 1, 31)},
        {'promotion_id': 'OLD-B', 'offering_id': 'OLD', 'valid_from': date(2026, 1, 1), 'valid_to': date(2026, 1, 31)},
        {'promotion_id': 'EXPIRED', 'offering_id': 'OLD', 'valid_from': date(2026, 1, 1), 'valid_to': date(2026, 1, 30)},
        {'promotion_id': 'FUTURE', 'offering_id': 'OLD', 'valid_from': date(2026, 2, 1), 'valid_to': None},
        {'promotion_id': 'NEW', 'offering_id': 'NEW', 'valid_from': date(2026, 1, 1), 'valid_to': date(2026, 2, 28)},
        {'promotion_id': 'BROAD', 'offering_id': None, 'valid_from': date(2026, 3, 1), 'valid_to': date(2026, 3, 31)}],
        'ops.alteration': [
            {'alteration_id': 'JAN', 'product_id': 'P', 'promotion_id': 'NEW', 'valid_from': datetime(2026, 1, 31, 23, 59, 59, 999999)},
            {'alteration_id': 'FEB', 'product_id': 'P', 'promotion_id': 'OLD-A', 'valid_from': datetime(2026, 2, 1)},
            {'alteration_id': 'MAR', 'product_id': 'P', 'promotion_id': 'NEW', 'valid_from': datetime(2026, 3, 31, 23, 59, 59, 999999)},
            {'alteration_id': 'APR', 'product_id': 'P', 'promotion_id': 'NEW', 'valid_from': datetime(2026, 4, 1)},
            {'alteration_id': 'VALID', 'product_id': 'P', 'promotion_id': 'OLD-A', 'valid_from': datetime(2026, 1, 31)}]}
    return spec, binding, data


def _owned_history_match_case(seed=11, nested=False):
    """Several products of one owner expose inferred current-offering reassignment."""
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    from telco_synthetic_data_framework.spec import complete_spec
    spec, binding, world, effect = _history_match_case(seed)
    owner = complete_spec(spec_from_ddl('''
        CREATE TABLE ops.customer (customer_id STRING NOT NULL PRIMARY KEY);
    ''', name='owner'))['tables'][0]
    owner['end_share'] = 0
    spec['tables'].append(owner)
    product = next(t for t in spec['tables'] if t['name'] == 'ops.product')
    product['columns'].append({'name': 'customer_id', 'type': 'string', 'nullable': False,
                               'role': 'foreign_key'})
    product['foreign_keys'].append({'columns': ['customer_id'], 'references_table': 'ops.customer',
                                    'references_columns': ['customer_id']})
    binding['concepts'] = {'customer': {'table': 'ops.customer', 'columns': {'id': 'customer_id'}}}
    binding['effects'] = [effect]
    world.volumes['ops.customer'] = {'rows': 1}
    world.volumes['ops.product'] = {'per': 'ops.customer', 'mean': 30, 'age_days': [1000, 1000]}
    if nested:
        link = complete_spec(spec_from_ddl('''
            CREATE TABLE ops.link (link_id STRING NOT NULL PRIMARY KEY,
                product_id STRING NOT NULL REFERENCES ops.product(product_id),
                promotion_id STRING REFERENCES catalog.promotion(promotion_id),
                valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
        ''', name='nested-context'))['tables'][0]
        link['end_share'] = 0
        spec['tables'].append(link)
        alteration = next(t for t in spec['tables'] if t['name'] == 'ops.alteration')
        alteration['columns'] = [c for c in alteration['columns'] if c['name'] != 'product_id']
        alteration['foreign_keys'] = [f for f in alteration['foreign_keys'] if f['columns'] != ['product_id']]
        alteration['columns'].append({'name': 'link_id', 'type': 'string', 'nullable': False,
                                      'role': 'foreign_key'})
        alteration['foreign_keys'].append({'columns': ['link_id'], 'references_table': 'ops.link',
                                           'references_columns': ['link_id']})
        world.volumes['ops.link'] = {'per': 'ops.product', 'mean': 2}
        world.volumes['ops.alteration'] = {'per': 'ops.link', 'via': ['link_id'], 'mean': 3, 'in_window': True}
        effect['history_match']['source'] = 'link_id.product_id'
    return spec, binding, world


def _historical_oracle(data, rows, nested=False):
    """Public interval join independent of the effect resolver and hidden metadata."""
    histories = public_rows(data['ops.history'])
    promotions = {row['promotion_id']: row for row in public_rows(data['catalog.promotion'])}
    links = {row['link_id']: row for row in public_rows(data.get('ops.link', []))}
    for row in public_rows(rows):
        product = links[row['link_id']]['product_id'] if nested else row['product_id']
        at = row['valid_from']
        active = [h for h in histories if h['product_id'] == product and h['valid_from'] <= at
                  and (h['valid_to'] is None or at < h['valid_to'])]
        assert len(active) == 1
        eligible = [p for p in promotions.values()
                    if p['offering_id'] in {None, active[0]['offering_id']}
                    and p['valid_from'] <= at.date()
                    and (p['valid_to'] is None or at.date() <= p['valid_to'])]
        if row['promotion_id'] is None:
            assert not eligible
        else:
            assert row['promotion_id'] in {p['promotion_id'] for p in eligible}


@pytest.mark.parametrize('nested', [False, True])
def test_history_match_owned_generation_preserves_context_through_reconciliation(monkeypatch, nested):
    from copy import deepcopy
    from telco_synthetic_data_framework.packs import Packs
    spec, binding, world = _owned_history_match_case(nested=nested)
    original = Packs.after_table
    captured = {}

    def capture(self, name, data, world, rng, **kwargs):
        original(self, name, data, world, rng, **kwargs)
        if name == 'ops.alteration':
            captured.update(deepcopy(data))

    monkeypatch.setattr(Packs, 'after_table', capture)
    volumes = deepcopy(world.volumes)
    final = generate(spec, world, binding)
    initial = captured['ops.alteration']
    assert final['ops.alteration'] and len(final['ops.alteration']) == len(initial)
    assert public_rows(final['ops.alteration']) == public_rows(initial)
    assert public_rows(final['ops.history']) == public_rows(captured['ops.history'])
    if nested:
        assert {r['link_id']: r['product_id'] for r in final['ops.link']} == {
            r['link_id']: r['product_id'] for r in captured['ops.link']}
    assert world.volumes == volumes
    _historical_oracle(final, final['ops.alteration'], nested)
    assert generate(spec, world, binding) == final


def test_history_match_omission_retains_ordinary_owned_reconciliation(monkeypatch):
    spec, binding, world = _owned_history_match_case()
    binding.pop('effects')
    first = generate(spec, world, binding)
    def unexpected(*args, **kwargs):
        raise AssertionError('No historical mapping was declared')
    monkeypatch.setattr('telco_synthetic_data_framework.effects._history_match_candidates', unexpected)
    assert generate(spec, world, binding) == first


@pytest.mark.parametrize('changed', ['source', 'history', 'target_interval'])
def test_history_match_final_readback_rejects_late_context_changes_without_repair(changed):
    from copy import deepcopy
    from telco_synthetic_data_framework.effects import apply_matches, validate_history_match_readback
    from telco_synthetic_data_framework.generate import KeyedRandom
    from telco_synthetic_data_framework.packs import Packs
    spec, binding, data = _public_history_match_case()
    packs = Packs(binding, spec)
    apply_matches(packs, data, KeyedRandom(11))
    if changed == 'source':
        data['ops.alteration'][0]['product_id'] = 'MISSING'
    elif changed == 'history':
        data['ops.history'][0]['offering_id'] = 'UNAVAILABLE'
    else:
        promotion = next(p for p in data['catalog.promotion']
                         if p['promotion_id'] == data['ops.alteration'][0]['promotion_id'])
        promotion['valid_to'] = date(2025, 12, 31)
    frozen = deepcopy(data)
    with pytest.raises(ValueError, match='history_match'):
        validate_history_match_readback(packs, data)
    assert data == frozen


def test_history_match_readback_accepts_public_boundaries_and_unmatched_null_without_changes():
    from copy import deepcopy
    from telco_synthetic_data_framework.effects import apply_matches, validate_history_match_readback
    from telco_synthetic_data_framework.generate import KeyedRandom
    from telco_synthetic_data_framework.packs import Packs
    spec, binding, data = _public_history_match_case()
    packs = Packs(binding, spec)
    apply_matches(packs, data, KeyedRandom(11))
    frozen = deepcopy(data)
    validate_history_match_readback(packs, data)
    assert data == frozen


def test_history_match_rejects_context_that_reads_its_matched_output():
    spec, binding, _, effect = _history_match_case()
    effect['history_match']['source'] = 'promotion_id'
    errors = validate_effects(spec, {**binding, 'effects': [effect]})
    assert any('historical context cannot read the matched output reference' in error for error in errors)


def test_history_match_generate_rejects_postprocessing_that_invalidates_a_selected_reference(monkeypatch):
    from telco_synthetic_data_framework.packs import Packs
    spec, binding, world = _owned_history_match_case()
    original = Packs.post
    def invalidate(self, data, rng):
        original(self, data, rng)
        selected = next(r['promotion_id'] for r in data['ops.alteration'] if r['promotion_id'] is not None)
        next(p for p in data['catalog.promotion'] if p['promotion_id'] == selected)['offering_id'] = 'UNAVAILABLE'
    monkeypatch.setattr(Packs, 'post', invalidate)
    with pytest.raises(ValueError, match='final reference is not eligible'):
        generate(spec, world, binding)


def test_history_match_readback_resolves_replaced_nested_source_rows(monkeypatch):
    from telco_synthetic_data_framework.packs import Packs
    spec, binding, world = _owned_history_match_case(nested=True)
    original = Packs.post
    def replace(self, data, rng):
        original(self, data, rng)
        source = data['ops.alteration'][0]['link_id']
        data['ops.link'] = [{**row, 'product_id': 'MISSING'} if row['link_id'] == source else row
                            for row in data['ops.link']]
    monkeypatch.setattr(Packs, 'post', replace)
    with pytest.raises(ValueError, match='expected one effective history'):
        generate(spec, world, binding)


@pytest.mark.parametrize('changed', ['compatible_source', 'same_interval_time', 'removed_event'])
def test_history_match_readback_preserves_saved_event_context_even_when_eligibility_can_hold(changed):
    from copy import deepcopy
    from telco_synthetic_data_framework.effects import apply_matches, validate_history_match_readback
    from telco_synthetic_data_framework.generate import KeyedRandom
    from telco_synthetic_data_framework.packs import Packs
    spec, binding, data = _public_history_match_case()
    packs = Packs(binding, spec)
    apply_matches(packs, data, KeyedRandom(11))
    expected = 'final event source or time changed'
    if changed == 'compatible_source':
        data['ops.product'].append({'product_id': 'P2', 'offering_id': 'NEW'})
        data['ops.history'].extend([{**row, 'history_id': 'P2-' + row['history_id'], 'product_id': 'P2'}
                                    for row in list(data['ops.history'])])
        data['ops.alteration'][0]['product_id'] = 'P2'
    elif changed == 'same_interval_time':
        data['ops.alteration'][0]['valid_from'] -= timedelta(hours=1)
    else:
        data['ops.alteration'].pop()
        expected = 'final event keys changed'
    frozen = deepcopy(data)
    with pytest.raises(ValueError, match=expected):
        validate_history_match_readback(packs, data)
    assert data == frozen


def test_history_match_requires_a_public_event_primary_key_before_generation():
    spec, binding, world, effect = _history_match_case()
    next(t for t in spec['tables'] if t['name'] == 'ops.alteration')['primary_key'] = []
    binding['effects'] = [effect]
    assert any('requires a nonempty public primary_key' in error for error in validate_effects(spec, binding))
    with pytest.raises(ValueError, match='requires a nonempty public primary_key'):
        generate(spec, world, binding)


@pytest.mark.parametrize('invalid', ['null', 'duplicate'])
def test_history_match_prevalidates_all_event_keys_before_changing_any_reference(invalid):
    from copy import deepcopy
    from telco_synthetic_data_framework.effects import apply_matches
    from telco_synthetic_data_framework.generate import KeyedRandom
    from telco_synthetic_data_framework.packs import Packs
    spec, binding, data = _public_history_match_case()
    data['ops.alteration'][0]['promotion_id'] = 'NEW'
    data['ops.alteration'][-1]['alteration_id'] = None if invalid == 'null' else data['ops.alteration'][0]['alteration_id']
    frozen = deepcopy(data)
    with pytest.raises(ValueError, match='event primary key'):
        apply_matches(Packs(binding, spec), data, KeyedRandom(11))
    assert data == frozen


def test_history_match_accepts_composite_event_keys_with_repeated_individual_parts():
    from copy import deepcopy
    from telco_synthetic_data_framework.effects import apply_matches, validate_history_match_readback
    from telco_synthetic_data_framework.generate import KeyedRandom
    from telco_synthetic_data_framework.packs import Packs
    spec, binding, data = _public_history_match_case()
    event = next(t for t in spec['tables'] if t['name'] == 'ops.alteration')
    event['columns'].append({'name': 'sequence', 'type': 'long', 'nullable': False, 'role': 'identifier'})
    event['primary_key'] = ['alteration_id', 'sequence']
    for sequence, row in enumerate(data['ops.alteration']):
        row.update(alteration_id='GROUP', sequence=sequence)
    assert validate_effects(spec, binding) == []
    packs = Packs(binding, spec)
    apply_matches(packs, data, KeyedRandom(11))
    _historical_oracle(data, data['ops.alteration'])
    frozen = deepcopy(data)
    validate_history_match_readback(packs, data)
    assert data == frozen and len(data['ops.alteration']) == 5


def test_history_match_omission_does_not_require_event_keys_for_ordinary_matches():
    from telco_synthetic_data_framework.effects import apply_matches, validate_history_match_readback
    from telco_synthetic_data_framework.generate import KeyedRandom
    from telco_synthetic_data_framework.packs import Packs
    spec, binding, data = _public_history_match_case()
    next(t for t in spec['tables'] if t['name'] == 'ops.alteration')['primary_key'] = []
    effect = binding['effects'][0]
    del effect['history_match']
    effect['by'] = 'ops.product.offering_id'
    assert validate_effects(spec, binding) == []
    packs = Packs(binding, spec)
    apply_matches(packs, data, KeyedRandom(11))
    validate_history_match_readback(packs, data)


@pytest.mark.parametrize('mapping', ['source', 'entity', 'start', 'end', 'time_column',
                                     'attribute', 'target_start', 'target_end'])
def test_history_match_rejects_each_traversed_context_path_to_an_alternate_unique_key(mapping):
    from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
    from telco_synthetic_data_framework.spec import complete_spec, validate_spec
    spec, binding, _, effect = _history_match_case()
    lookup = complete_spec(spec_from_ddl('''
        CREATE TABLE lookup.context (context_id STRING NOT NULL PRIMARY KEY,
            external_code STRING NOT NULL UNIQUE, identity STRING, stamp TIMESTAMP);
    ''', name='alternate-unique-context'))['tables'][0]
    spec['tables'].append(lookup)
    table_name = ('catalog.promotion' if mapping in {'attribute', 'target_start', 'target_end'} else
                  'ops.history' if mapping in {'entity', 'start', 'end'} else 'ops.alteration')
    table = next(t for t in spec['tables'] if t['name'] == table_name)
    table['columns'].append({'name': 'context_code', 'type': 'string', 'nullable': False, 'role': 'foreign_key'})
    table['foreign_keys'].append({'columns': ['context_code'], 'references_table': 'lookup.context',
                                   'references_columns': ['external_code']})
    field = 'identity' if mapping in {'source', 'entity', 'attribute'} else 'stamp'
    path = 'context_code.' + field
    if mapping == 'attribute':
        effect['attribute'] = path
    elif mapping.startswith('target_'):
        effect['history_match']['target_interval'][mapping.removeprefix('target_')] = path
    else:
        effect['history_match'][mapping] = path
    assert validate_spec(spec) == []
    errors = validate_effects(spec, {**binding, 'effects': [effect]})
    assert any('must traverse a reference to' in error and 'single-column primary key' in error for error in errors)


def test_history_match_direct_identity_fields_can_align_alternate_unique_values_without_lookup():
    from telco_synthetic_data_framework.effects import apply_matches, validate_history_match_readback
    from telco_synthetic_data_framework.generate import KeyedRandom
    from telco_synthetic_data_framework.packs import Packs
    from telco_synthetic_data_framework.spec import validate_spec
    spec, binding, data = _public_history_match_case()
    product = next(t for t in spec['tables'] if t['name'] == 'ops.product')
    product['columns'].append({'name': 'external_code', 'type': 'string', 'nullable': False})
    product['unique_keys'] = [['external_code']]
    data['ops.product'][0]['external_code'] = 'Q'
    for table in spec['tables']:
        if table['name'] in {'ops.alteration', 'ops.history'}:
            next(f for f in table['foreign_keys'] if f['columns'] == ['product_id'])['references_columns'] = ['external_code']
            for row in data[table['name']]:
                row['product_id'] = 'Q'
    assert validate_spec(spec) == validate_effects(spec, binding) == []
    packs = Packs(binding, spec)
    apply_matches(packs, data, KeyedRandom(11))
    _historical_oracle(data, data['ops.alteration'])
    validate_history_match_readback(packs, data)


def test_history_match_public_time_boundaries_broad_catalog_and_unavailable_catalog():
    from copy import deepcopy
    from telco_synthetic_data_framework.effects import apply_matches
    from telco_synthetic_data_framework.generate import KeyedRandom
    from telco_synthetic_data_framework.packs import Packs
    spec, binding, data = _public_history_match_case()
    original = deepcopy(data)
    apply_matches(Packs(binding, spec), data, KeyedRandom(11))
    selected = {row['alteration_id']: row['promotion_id'] for row in data['ops.alteration']}
    assert selected['JAN'] in {'OLD-A', 'OLD-B'}
    assert selected['FEB'] == 'NEW'
    assert selected['MAR'] == 'BROAD'
    assert selected['APR'] is None
    assert selected['VALID'] == 'OLD-A'
    assert all({key: value for key, value in row.items() if key != 'promotion_id'} ==
               {key: value for key, value in old.items() if key != 'promotion_id'}
               for row, old in zip(data['ops.alteration'], original['ops.alteration']))
    reordered = deepcopy(original)
    reordered['catalog.promotion'].reverse()
    reordered['ops.history'].reverse()
    apply_matches(Packs(binding, spec), reordered, KeyedRandom(11))
    assert reordered['ops.alteration'] == data['ops.alteration']
    strict = deepcopy(binding)
    strict['effects'][0]['history_match'].pop('unmatched')
    with pytest.raises(ValueError, match='no eligible reference'):
        apply_matches(Packs(strict, spec), deepcopy(original), KeyedRandom(11))
    narrow = deepcopy(binding)
    narrow['effects'][0]['history_match'].pop('allow_null_attribute')
    no_broad = deepcopy(original)
    apply_matches(Packs(narrow, spec), no_broad, KeyedRandom(11))
    assert next(row for row in no_broad['ops.alteration'] if row['alteration_id'] == 'MAR')['promotion_id'] is None


@pytest.mark.parametrize('missing', [False, True])
def test_history_match_rejects_overlapping_or_missing_public_history(missing):
    from copy import deepcopy
    from telco_synthetic_data_framework.effects import apply_matches
    from telco_synthetic_data_framework.generate import KeyedRandom
    from telco_synthetic_data_framework.packs import Packs
    spec, binding, data = _public_history_match_case()
    if missing:
        data['ops.history'].pop(0)
    else:
        data['ops.history'].append(deepcopy(data['ops.history'][0]))
    with pytest.raises(ValueError, match='expected one effective history'):
        apply_matches(Packs(binding, spec), data, KeyedRandom(11))


def test_history_match_validates_public_paths_and_explicit_nullable_unmatched():
    from copy import deepcopy
    spec, binding, _, effect = _history_match_case()
    assert validate_effects(spec, {**binding, 'effects': [effect]}) == []
    for key, value in [('time_column', 'absent'), ('entity', 'absent'), ('unmatched', 'ignore'),
                       ('allow_null_attribute', 'yes'), ('target_interval', {'start': 'valid_from'})]:
        changed = deepcopy(effect)
        changed['history_match'][key] = value
        assert validate_effects(spec, {**binding, 'effects': [changed]})
    required = deepcopy(spec)
    table = next(table for table in required['tables'] if table['name'] == 'ops.alteration')
    next(column for column in table['columns'] if column['name'] == 'promotion_id')['nullable'] = False
    assert any('nullable output' in error for error in validate_effects(required, {**binding, 'effects': [effect]}))


@pytest.mark.parametrize('override', [{}, {'by': None}, {'by': 5}, {'by': True}, {'by': []}, {'by': {}}])
def test_history_match_malformed_by_reports_configuration_errors(override):
    spec, binding, world, effect = _history_match_case()
    effect.pop('by')
    effect.update(override)
    binding['effects'] = [effect]
    assert any(': by ' in problem for problem in validate_effects(spec, binding))
    with pytest.raises(ValueError, match='binding effects:.*by'):
        generate(spec, world, binding)


def test_history_match_malformed_options_report_configuration_errors():
    from copy import deepcopy
    spec, binding, _, effect = _history_match_case()
    for value in (None, 5, True, [], ''):
        changed = {**effect, 'history_match': value}
        assert validate_effects(spec, {**binding, 'effects': [changed]})
    for key in effect['history_match']:
        for value in (None, 5, [], {}):
            changed = deepcopy(effect)
            changed['history_match'][key] = value
            assert validate_effects(spec, {**binding, 'effects': [changed]})
    for value in ({'start': [], 'end': {}}, {'start': 'valid_from', 'end': None}):
        changed = deepcopy(effect)
        changed['history_match']['target_interval'] = value
        assert validate_effects(spec, {**binding, 'effects': [changed]})
