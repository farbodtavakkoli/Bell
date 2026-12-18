"""Concepts found by structure and role, for schemas whose names the drafter does not know."""

from __future__ import annotations

from datetime import date

from telco_synthetic_data_framework.generate import World, draft_volumes, generate, public_rows
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.packs import draft_binding
from telco_synthetic_data_framework.spec import complete_spec

DDL = """
CREATE TABLE party.org (org_id VARCHAR(10) PRIMARY KEY, joined_on DATE NOT NULL, left_on DATE);
CREATE TABLE commercial.deal (deal_id VARCHAR(10) PRIMARY KEY, org_id VARCHAR(10) NOT NULL REFERENCES party.org(org_id),
  term_months INT NOT NULL CHECK (term_months IN (12, 24, 36)), signed_on DATE NOT NULL, expires_on DATE NOT NULL,
  deal_status VARCHAR(10) NOT NULL CHECK (deal_status IN ('active', 'expired', 'terminated')));
CREATE TABLE catalog.offer (offer_code VARCHAR(8) PRIMARY KEY, monthly_charge DECIMAL(10,2) NOT NULL);
CREATE TABLE inventory.link (link_id VARCHAR(12) PRIMARY KEY, deal_id VARCHAR(10) NOT NULL REFERENCES commercial.deal(deal_id),
  offer_code VARCHAR(8) NOT NULL REFERENCES catalog.offer(offer_code), in_service_on DATE NOT NULL, ceased_on DATE,
  link_state VARCHAR(12) NOT NULL CHECK (link_state IN ('provisioning', 'in_service', 'ceased')));
CREATE TABLE network.edge_router (router_id VARCHAR(8) PRIMARY KEY, installed_on DATE NOT NULL);
CREATE TABLE network.event (event_id VARCHAR(10) PRIMARY KEY, router_id VARCHAR(8) NOT NULL REFERENCES network.edge_router(router_id),
  detected_at TIMESTAMP NOT NULL, restored_at TIMESTAMP);
CREATE TABLE perf.link_daily (link_id VARCHAR(12) NOT NULL REFERENCES inventory.link(link_id), day DATE NOT NULL,
  availability_pct DOUBLE NOT NULL CHECK (availability_pct BETWEEN 0 AND 100), traffic_gb DOUBLE NOT NULL, PRIMARY KEY (link_id, day));
CREATE TABLE billing.statement (statement_no VARCHAR(12) PRIMARY KEY, deal_id VARCHAR(10) NOT NULL REFERENCES commercial.deal(deal_id),
  issued_on DATE NOT NULL, due_on DATE NOT NULL, net_amount DECIMAL(12,2) NOT NULL, tax_amount DECIMAL(12,2) NOT NULL,
  gross_amount DECIMAL(12,2) NOT NULL);
CREATE TABLE billing.statement_line (line_no VARCHAR(14) PRIMARY KEY, statement_no VARCHAR(12) NOT NULL REFERENCES billing.statement(statement_no),
  link_id VARCHAR(12) REFERENCES inventory.link(link_id), amount DECIMAL(12,2) NOT NULL);
CREATE TABLE billing.receipt (receipt_id VARCHAR(12) PRIMARY KEY, statement_no VARCHAR(12) NOT NULL REFERENCES billing.statement(statement_no),
  received_at TIMESTAMP NOT NULL, amount DECIMAL(12,2) NOT NULL);
"""


def _spec():
    return complete_spec(spec_from_ddl(DDL, name="structure"))


def test_roles_and_concepts_by_structure():
    spec = _spec()
    roles = {(t["name"], c["name"]): c["role"] for t in spec["tables"] for c in t["columns"]}
    assert roles[("commercial.deal", "expires_on")] == "planned_end"
    assert roles[("inventory.link", "in_service_on")] == "start_time" and roles[("inventory.link", "ceased_on")] == "end_time"
    assert roles[("billing.receipt", "received_at")] == "created_at"
    concepts = {k: v["table"] for k, v in draft_binding(spec)["concepts"].items()}
    assert concepts["customer"] == "party.org"
    assert concepts["billing_account"] == "commercial.deal"
    assert concepts["subscription"] == "inventory.link"
    assert concepts["payment"] == "billing.receipt"
    assert concepts["usage_event"] == "perf.link_daily"
    assert concepts["network_element"] == "network.edge_router" and concepts["outage"] == "network.event"


def test_planned_end_tax_and_percent_generation():
    spec = _spec()
    world = World(seed=3, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=150, volumes=draft_volumes(spec, 150))
    assert world.volumes["network.edge_router"]["rows"] <= 10
    data = generate(spec, world, draft_binding(spec))
    deals = public_rows(data["commercial.deal"])
    assert all(abs((d["expires_on"] - d["signed_on"]).days - 30.44 * d["term_months"]) <= 2 for d in deals)
    assert any(d["deal_status"] == "expired" for d in deals)
    assert len(data["billing.receipt"]) > 0.6 * len(data["billing.statement"])  # bills under a planned end still get paid
    statements = public_rows(data["billing.statement"])
    assert all(abs(float(s["gross_amount"]) - float(s["net_amount"]) - float(s["tax_amount"])) < 0.011 for s in statements)
    assert any(float(s["tax_amount"]) > 0 for s in statements)
    availability = sorted(r["availability_pct"] for r in public_rows(data["perf.link_daily"]))
    assert availability and availability[len(availability) // 2] > 99.0


def test_satellite_elements_tickets_and_unbound_values():
    """A network element with a parent (a beam under a gateway) is found by structure, customers
    are on the element their service runs on, and unbound firm and year columns look real."""
    import json
    from pathlib import Path

    from telco_synthetic_data_framework.packs import Packs

    spec = json.loads((Path(__file__).resolve().parents[1] / "examples/satellite_operator/schema_spec.json").read_text())
    binding = draft_binding(spec)
    concepts = binding["concepts"]
    assert concepts["network_element"]["table"] == "network.beam"
    assert concepts["outage"]["table"] == "network.beam_degradation"
    assert concepts["invoice"]["columns"]["issued"] == "produced_on"
    assert concepts["payment"]["columns"]["paid_at"] == "settled_at"
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 2, 28), customers=300, volumes=draft_volumes(spec, 300))
    assert world.volumes["network.gateway"]["rows"] < 50
    data = generate(spec, world, binding)
    packs = Packs(binding, spec)
    clients = data["core.client"]
    on_beam = [packs.element_of(data, c, "core.client") for c in clients]
    assert sum(e is not None for e in on_beam) > len(clients) * 0.8
    firms = {r["installer_company"] for r in data["field.install_job"]}
    assert 1 < len(firms) <= 8
    years = [r["built_year"] for r in data["network.gateway"]]
    assert len(set(years)) > 1 and all(1980 <= y <= 2026 for y in years)
    plans = data["plans.service_plan"]
    assert {p["priority_data_gb"] for p in plans} <= {50, 100, 200, 500, 1000}


def test_holdouts_reach_the_release_minimum_in_the_first_bank():
    from telco_synthetic_data_framework.evaluate.questions import pick_holdouts

    ids = [f"BQ-{i:04d}" for i in range(40)]
    first = pick_holdouts(ids, 0, 0, 0.2, 15)
    assert len(first) == 15
    assert pick_holdouts(ids, 0, 0, 0.2, 15) == first  # stable
    # An older bank with few hold-outs catches up; a full one adds about the share.
    assert len(pick_holdouts(ids[:15], 40, 4, 0.2, 15)) == 11
    assert len(pick_holdouts(ids[:15], 40, 20, 0.2, 15)) <= 5
