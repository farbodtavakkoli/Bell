"""As-of cash, assessment and statement histories in an independently named schema."""

from copy import deepcopy
from datetime import date, datetime

import pytest

from telco_synthetic_data_framework.generate import KeyedRandom, World
from telco_synthetic_data_framework.packs import Packs


def fixture(enabled=True):
    def table(name, columns, fks=()):
        return {"name": name, "primary_key": ["key"], "columns": [
            {"name": "key", "type": "string"}, *[
                {"name": n, "type": t, **extra} for n, t, extra in columns]], "foreign_keys": list(fks)}

    fk = {"columns": ["holder"], "references_table": "money.account", "references_columns": ["key"]}
    spec = {"tables": [
        table("money.account", []),
        table("money.statement", [("holder", "string", {}), ("issued", "timestamp", {}),
                                  ("due", "date", {}), ("total", "double", {}),
                                  ("paid", "double", {}), ("opening", "double", {}),
                                  ("state", "string", {"allowed_values": ["open", "overdue", "partially_paid", "paid"]})], [fk]),
        table("money.cash", [("holder", "string", {}), ("bill", "string", {}),
                             ("cash", "double", {}), ("at", "timestamp", {}),
                             ("state", "string", {})], [fk]),
        table("money.allocation", [("payment", "string", {}), ("bill", "string", {}), ("amount", "double", {})]),
        table("money.assessment", [("holder", "string", {}), ("risk", "string", {})], [fk]),
    ]}
    binding = {"concepts": {
        "customer": {"table": "money.account", "columns": {}},
        "billing_account": {"table": "money.account", "columns": {}},
        "invoice": {"table": "money.statement", "columns": {"account": "holder", "issued": "issued", "due": "due",
            "total": "total", "paid_amount": "paid", "previous_balance": "opening", "status": "state"}},
        "payment": {"table": "money.cash", "columns": {"account": "holder", "invoice": "bill", "amount": "cash", "paid_at": "at", "status": "state"}},
        "payment_allocation": {"table": "money.allocation", "columns": {"payment": "payment", "invoice": "bill", "amount": "amount"}},
    }, "parameters": {"payer_risk": {"table": "money.assessment", "column": "risk", "factors": {}}}}
    if enabled:
        binding["parameters"]["financial_timeline"] = {"history_months": 6}
    packs = Packs(binding, spec)
    packs._world = World(seed=11, customers=1, start=date(2026, 1, 1), end=date(2026, 3, 31), volumes={})
    packs._rng = KeyedRandom(11)
    data = {t["name"]: [] for t in spec["tables"]}
    data["money.account"] = [{"key": "a", "__start": datetime(2024, 1, 1), "__end": None}]
    return packs, data


def statement(identity, issued, total=100, account="a"):
    return {"key": identity, "holder": account, "issued": issued, "due": date(issued.year, issued.month, 20),
            "total": total, "paid": 0.0, "opening": 0.0, "state": "open", "__start": issued, "__end": None}


def payment(identity, bill, at, amount, state="posted"):
    return {"key": identity, "holder": "a", "bill": bill, "cash": amount, "state": state,
            "at": at, "__start": at, "__end": None}


def test_opening_debt_accumulates_and_future_cash_cannot_rewrite_earlier_statements():
    packs, data = fixture()
    bills = [statement("j", datetime(2026, 1, 1)), statement("f", datetime(2026, 2, 1)),
             statement("m", datetime(2026, 3, 1))]
    data["money.statement"] = bills
    data["money.cash"] = [payment("p1", "j", datetime(2026, 1, 15), 25),
                          payment("p2", "j", datetime(2026, 2, 15), 50),
                          payment("p3", "f", datetime(2026, 3, 15), 100)]
    expected = {"j": 0.0, "f": 75.0, "m": 125.0}
    assert packs._opening_balances(data, {r["key"]: r["total"] for r in bills}) == expected
    data["money.statement"].reverse()
    data["money.cash"].reverse()
    assert packs._opening_balances(data, {r["key"]: r["total"] for r in bills}) == expected


@pytest.mark.parametrize("state", ["failed", "declined", "returned", "reversed", "rejected"])
def test_failed_or_reversed_cash_does_not_reduce_opening_debt(state):
    packs, data = fixture()
    data["money.statement"] = [statement("j", datetime(2026, 1, 1)), statement("f", datetime(2026, 2, 1))]
    data["money.cash"] = [payment("p", "j", datetime(2026, 1, 15), 100, state)]
    assert packs._opening_balances(data, {"j": 100, "f": 100})["f"] == 100


def test_cash_is_applied_by_allocation_without_spreading_credit_to_another_bill_or_account():
    packs, data = fixture()
    data["money.statement"] = [statement("j", datetime(2026, 1, 1)), statement("j2", datetime(2026, 1, 2), 50),
        statement("other", datetime(2026, 1, 1), 900, "b"), statement("f", datetime(2026, 2, 1))]
    data["money.cash"] = [payment("p", None, datetime(2026, 1, 15), 300)]
    data["money.allocation"] = [{"payment": "p", "bill": "j", "amount": 125}, {"payment": "p", "bill": "j2", "amount": 20}]
    assert packs._opening_balances(data, {"j": 100, "j2": 50, "other": 900, "f": 100}) == {
        "j": 0.0, "j2": 100.0, "other": 0.0, "f": 30.0}


def test_same_time_statements_do_not_depend_on_input_order_and_cash_at_issue_is_known():
    packs, data = fixture()
    data["money.statement"] = [statement("j", datetime(2026, 1, 1)), statement("f1", datetime(2026, 2, 1)), statement("f2", datetime(2026, 2, 1))]
    data["money.cash"] = [payment("p", "j", datetime(2026, 2, 1), 40)]
    assert packs._opening_balances(data, {"j": 100, "f1": 100, "f2": 100}) == {"j": 0, "f1": 60, "f2": 60}


def test_money_is_accumulated_in_cents():
    packs, data = fixture()
    data["money.statement"] = [statement("j", datetime(2026, 1, 1), .3), statement("f", datetime(2026, 2, 1), .2)]
    data["money.cash"] = [payment("p", "j", datetime(2026, 1, 15), .1)]
    assert packs._opening_balances(data, {"j": .3, "f": .2})["f"] == .2


def test_risk_uses_only_latest_effective_assessment_and_respects_its_expiry():
    packs, data = fixture()
    data["money.assessment"] = [
        {"key": "first", "holder": "a", "risk": "low", "__start": datetime(2025, 1, 1), "__end": datetime(2026, 1, 31)},
        {"key": "second", "holder": "a", "risk": "high", "__start": datetime(2026, 2, 1), "__end": None}]
    customer = data["money.account"][0]
    assert packs.risk_of(data, customer, datetime(2024, 1, 1)) is None
    assert packs.risk_of(data, customer, datetime(2026, 1, 15)) == "low"
    assert packs.risk_of(data, customer, datetime(2026, 2, 15)) == "high"
    assert packs.risk_of(data, customer, datetime(2026, 1, 31, 12)) is None


def test_legacy_risk_selection_stays_unchanged_when_timeline_is_omitted():
    packs, data = fixture(enabled=False)
    data["money.assessment"] = [
        {"key": "first", "holder": "a", "risk": "low", "__start": datetime(2025, 1, 1), "__end": None},
        {"key": "second", "holder": "a", "risk": "high", "__start": datetime(2026, 2, 1), "__end": None}]
    assert packs.risk_of(data, data["money.account"][0], datetime(2026, 3, 1)) == "low"


def test_same_account_uses_the_risk_known_at_each_payment_decision():
    packs, data = fixture()
    data["money.assessment"] = [
        {"key": "first", "holder": "a", "risk": "low", "__start": datetime(2025, 1, 1), "__end": None},
        {"key": "second", "holder": "a", "risk": "high", "__start": datetime(2026, 2, 1), "__end": None}]
    packs.params["payer_mix"] = {"autopay": [1, 1, 1, 1, 2, 2], "prompt": [1, 1, 1, 1, 2, 2]}
    packs.params["payer_risk"]["factors"] = {"low": {"autopay": 0, "prompt": 1}, "high": {"autopay": 1, "prompt": 0}}
    account = data["money.account"][0]
    assert packs.payer_profile(data, account, datetime(2026, 1, 15)) == "prompt"
    assert packs.payer_profile(data, account, datetime(2026, 2, 15)) == "autopay"


def test_opening_statements_have_requested_history_without_predating_account_opening():
    packs, data = fixture()
    packs.params["bill_cycle_days"] = [1]
    generated = packs._invoice(data, packs._world, KeyedRandom(11))
    assert [r["__start"].date() for r in generated] == [date(2025, m, 1) for m in range(7, 13)] + [date(2026, m, 1) for m in range(1, 4)]
    data["money.account"][0]["__start"] = datetime(2025, 11, 15)
    generated = packs._invoice(data, packs._world, KeyedRandom(11))
    assert [r["__start"].date() for r in generated] == [date(2025, 12, 1), date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1)]


def test_snapshot_status_recognizes_debt_due_after_the_latest_statement():
    packs, data = fixture()
    data["money.statement"] = [statement("m", datetime(2026, 3, 1))]
    packs._post_body(data, KeyedRandom(11))
    assert data["money.statement"][0]["state"] == "overdue"


@pytest.mark.parametrize("config", [{}, {"history_months": 0}, {"history_months": 37}, {"history_months": True}, {"history_months": 2.5}, {"history_months": 6, "extra": True}, 6])
def test_invalid_financial_timeline_configuration_fails_before_generation(config):
    packs, _ = fixture()
    binding = deepcopy(packs.binding)
    binding["parameters"]["financial_timeline"] = config
    with pytest.raises(ValueError, match="history_months"):
        Packs(binding, {"tables": list(packs.tables.values())})


@pytest.mark.parametrize("paid,expected", [(0, 100), (60, 40), (100, None), (150, None)])
def test_collections_take_only_unpaid_debt(paid, expected):
    from test_collection_lifecycle import _fixture, _case, _invoice
    packs, data = _fixture()
    packs.params["financial_timeline"] = {"history_months": 6}
    packs.concepts["invoice"]["columns"]["paid_amount"] = "received"
    bill = _invoice(packs, age=90, state="partially_paid", balance=100)
    bill["received"] = paid
    data["finance.invoice"] = [bill]
    data["finance.collection_case"] = [_case()]
    packs._collections_follow_unpaid(data, KeyedRandom(11))
    case = data["finance.collection_case"][0]
    if expected is None:
        assert case["result"] != "open"
    else:
        assert case["balance"] == expected and case["result"] == "open"
