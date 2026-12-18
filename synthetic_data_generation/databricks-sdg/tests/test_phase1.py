from __future__ import annotations

from pathlib import Path

from datetime import date, datetime

import pytest

from telco_synthetic_data_framework.controls import compile_checks, run_checks, summarize
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec, infer_role, table_index, validate_spec


ROOT = Path(__file__).resolve().parents[1]
MOBILE = (ROOT / "examples" / "mobile_operator" / "schema.sql").read_text()


@pytest.fixture(scope="module")
def spec():
    completed = complete_spec(spec_from_ddl(MOBILE, name="mobile_operator"))
    assert validate_spec(completed) == []
    return completed


def _rows(spec, broken: bool):
    rows = {
        "crm.subscriber": [("S1", "Ana", "Lopez", "ana@example.com", "1990-02-01", "consumer", "North", "2025-01-10 09:00", "active"),
                           ("S2", "Ben", "Okafor", None, None, "small_business", "South", "2025-03-01 10:00", "active")],
        "product.tariff_plan": [("P1", "Unlimited 5G", "postpaid", 45.0, None, "2024-01-01", None)],
        "product.subscription": [("SUB1", "S1", "P1", "15550001", "2025-01-10 09:30", None, "active"),
                                 ("SUB2", "S2", "P1", "15550002", "2025-03-01 11:00", "2026-02-01 00:00", "terminated")],
        "network.sim_card": [("ICC1", "SUB1", "310000000000001", "2025-01-10 09:31", "esim")],
        "network.cell_site": [("C1", "North", "5G", 40.1, -75.2, "2023-05-01")],
        "usage.usage_event": [("U1", "SUB1", "C1", "data", "2026-01-05 12:00", None, 512.0, False),
                              ("U2", "SUB2", "C1", "voice", "2026-01-20 08:00", 120, None, False)],
        "billing.bill": [("B1", "S1", "2026-01-01", "2026-01-31", "2026-02-01", "2026-02-21", 48.38)],
        "billing.bill_line": [("BL1", "B1", "SUB1", "recurring", 45.0), ("BL2", "B1", "SUB1", "tax", 3.38)],
        "billing.payment": [("PAY1", "B1", "2026-02-10 14:00", 48.38, "card")],
        "care.support_ticket": [("T1", "S1", "SUB1", "2026-01-06 10:00", "2026-01-07 16:00", "coverage", "app")],
    }
    if broken:
        rows["billing.bill"].append(("B2", "S9", "2026-01-01", "2026-01-31", "2026-02-01", "2026-02-21", 10.0))       # orphan subscriber
        rows["billing.payment"].append(("PAY2", "B1", "2026-01-15 09:00", 5.0, "card"))                                 # paid before bill issued
        rows["usage.usage_event"].append(("U3", "SUB2", "C1", "sms", "2026-03-01 09:00", None, None, False))             # after termination
        rows["crm.subscriber"].append(("S3", "Cy", "Ng", None, None, "consumer", "West", "2025-05-01 08:00", "dormant"))  # invalid status
        rows["product.tariff_plan"].append(("P1", "Dup", "prepaid", 10.0, None, "2024-01-01", None))                     # duplicate key
        rows["care.support_ticket"].append(("T2", "S1", None, "2026-01-09 10:00", "2026-01-08 10:00", "billing", "chat"))  # resolved before opened
        rows["product.subscription"].append(("SUB3", "S1", "P1", "15550003", "2025-04-01 09:00", None, "terminated"))   # ended with no end
        rows["product.subscription"].append(("SUB4", "S1", "P1", "15550004", "2025-01-12 09:00", "2025-02-01 00:00", "active"))  # live, ended
    # Tuples in column order become typed rows.
    tables = table_index(spec)
    data = {}
    for table, values in rows.items():
        columns = tables[table]["columns"]
        data[table] = [{c["name"]: _typed(c["type"], v) for c, v in zip(columns, row)} for row in values]
    return data


def _typed(kind, value):
    if value is None:
        return None
    if kind == "date":
        return date.fromisoformat(value)
    if kind == "timestamp":
        return datetime.fromisoformat(value)
    return value


@pytest.fixture
def run(new_engine):
    def go(spec, broken):
        engine = new_engine()
        engine.write(spec, _rows(spec, broken))
        return run_checks(compile_checks(spec, engine.table_ref), engine.scalar, engine.scalars)
    return go


def test_roles_and_inferred_lifecycle(spec):
    tables = {t["name"]: t for t in spec["tables"]}
    assert {c["name"]: c["role"] for c in tables["network.sim_card"]["columns"]}["iccid"] == "identifier"
    assert {c["name"]: c["role"] for c in tables["usage.usage_event"]["columns"]}["data_mb"] == "measure"
    assert ["issued_date", "due_date"] in tables["billing.bill"]["temporal_order"]
    assert infer_role("launched_date", "date") == "start_time"


def test_clean_data_passes_every_check(spec, run):
    results = run(spec, broken=False)
    failing = [r for r in results if r["status"] != "PASS"]
    assert failing == [], failing
    assert summarize(results)["release_passed"]
    kinds = {r["kind"] for r in results}
    assert {"primary_key", "required", "allowed_values", "range", "foreign_key", "lifecycle", "ordering"} <= kinds


def test_each_planted_fault_is_caught(spec, run):
    failed = {r["check_id"] for r in run(spec, broken=True) if r["status"] == "FAIL"}
    expected = {
        "fk:billing.bill.subscriber_id->crm.subscriber",
        "after_parent:billing.payment.paid_at>=billing.bill.issued_date",
        "before_parent_end:usage.usage_event.started_at<=product.subscription.terminated_at",
        "allowed_values:crm.subscriber.status",
        "pk_unique:product.tariff_plan",
        "order:care.support_ticket.opened_at<=resolved_at",
        "final_has_end:product.subscription.status->terminated_at",
        "live_not_ended:product.subscription.status->terminated_at",
    }
    assert expected <= failed, expected - failed


def test_approved_rules_run_and_unapproved_do_not(spec, run):
    rule_spec = {**spec, "rules": [
        {"rule_id": "bill_total_matches_lines", "description": "A bill's total equals the sum of its lines",
         "sql": "SELECT b.bill_id FROM {table:billing.bill} b JOIN {table:billing.bill_line} l ON l.bill_id = b.bill_id GROUP BY b.bill_id, b.total_amount HAVING abs(sum(l.line_amount) - b.total_amount) > 0.01",
         "approved": True},
        {"rule_id": "draft_rule", "description": "not reviewed yet", "sql": "SELECT 1", "approved": False},
    ]}
    results = {r["check_id"]: r for r in run(rule_spec, broken=False)}
    assert results["rule:bill_total_matches_lines"]["status"] == "PASS"
    assert "rule:draft_rule" not in results


def test_checks_quote_with_backticks(spec):
    sql = compile_checks(spec, lambda n: f"main.{n}")[0]["sql"]
    assert "`" in sql and '"' not in sql


def test_accelerated_obligation_requires_an_end_and_active_obligation_stays_open():
    import sqlite3
    from telco_synthetic_data_framework.spec import is_final
    assert is_final('accelerated')
    assert not is_final('acceleration_pending')
    spec = {'name': 'obligations', 'tables': [{'name': 'obligation', 'primary_key': ['id'],
            'columns': [{'name': 'id', 'type': 'string', 'nullable': False, 'role': 'identifier'},
                        {'name': 'state', 'type': 'string', 'nullable': False, 'role': 'status',
                         'allowed_values': ['active', 'accelerated']},
                        {'name': 'opened', 'type': 'timestamp', 'role': 'start_time'},
                        {'name': 'ended', 'type': 'timestamp', 'role': 'end_time'}]}]}
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE obligation (id TEXT, state TEXT, opened TEXT, ended TEXT)')
    db.executemany('INSERT INTO obligation VALUES (?, ?, ?, ?)', [
        ('1', 'accelerated', '2026-01-01', '2026-02-01'),
        ('2', 'accelerated', '2026-01-01', None),
        ('3', 'active', '2026-01-01', '2026-02-01'),
        ('4', 'active', '2026-03-01', None)])
    checks = [c for c in compile_checks(spec, lambda name: name) if c['kind'] == 'status_end']
    assert len(checks) == 2
    assert all(db.execute(c['sql']).fetchone()[0] == 1 for c in checks)
