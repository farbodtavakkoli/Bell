"""Collections respect debt age and completed-case lifecycle semantics in a user schema."""

from copy import deepcopy
from datetime import date, datetime, timedelta

import pytest

from telco_synthetic_data_framework.generate import KeyedRandom, World
from telco_synthetic_data_framework.packs import Packs


STAGES = ["reminder", "soft_suspend", "hard_suspend", "agency", "written_off", "resolved"]
OUTCOMES = ["paid", "payment_arrangement", "written_off", "open"]


def _fixture(*, stages=None, outcomes=None, date_type="timestamp", weights=None):
    def column(name, kind="string", **extra):
        return {"name": name, "type": kind, **extra}

    def table(name, columns, foreign_keys=()):
        return {"name": name, "primary_key": ["key"], "columns": [column("key"), *columns],
                "foreign_keys": list(foreign_keys)}

    def account_fk():
        return {"columns": ["account_key"], "references_table": "finance.account", "references_columns": ["key"]}

    outcome = column("result", allowed_values=OUTCOMES if outcomes is None else outcomes)
    if weights is not None:
        outcome["value_weights"] = weights
    spec = {"tables": [
        table("finance.account", [column("state", role="status", allowed_values=["active", "in_collections"])]),
        table("finance.invoice", [column("account_key"), column("due_on", "timestamp"),
                                  column("state"), column("balance", "double")], [account_fk()]),
        table("finance.collection_case", [column("account_key"), column("balance", "double", role="amount"),
                                         column("step", allowed_values=STAGES if stages is None else stages), outcome,
                                         column("opened_on", date_type, role="created_at"),
                                         column("closed_on", date_type, role="end_time")], [account_fk()]),
    ]}
    binding = {"concepts": {
        "billing_account": {"table": "finance.account", "columns": {}},
        "invoice": {"table": "finance.invoice", "columns": {
            "account": "account_key", "due": "due_on", "status": "state", "total": "balance"}},
    }}
    packs = Packs(binding, spec)
    packs._world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1, volumes={})
    data = {"finance.account": [{"key": "a", "state": "in_collections",
                                 "__start": datetime(2024, 1, 1), "__end": None}],
            "finance.invoice": [], "finance.collection_case": []}
    return packs, data


def _case(identity="c", *, opened=datetime(2025, 8, 1), closed=None, stage="reminder", outcome="open"):
    return {"key": identity, "account_key": "a", "balance": 10.0, "step": stage, "result": outcome,
            "opened_on": opened, "closed_on": closed, "__start": opened, "__end": closed}


def _invoice(packs, *, age=90, state="overdue", balance=123.45, account="a"):
    return {"key": "i", "account_key": account, "due_on": packs._world.end_ts - timedelta(days=age),
            "state": state, "balance": balance}


@pytest.mark.parametrize("age,expected", [
    (31, "reminder"), (44, "reminder"), (45, "soft_suspend"), (74, "soft_suspend"),
    (75, "hard_suspend"), (104, "hard_suspend"), (105, "agency"), (180, "agency"),
])
@pytest.mark.parametrize("reverse_stages", [False, True])
@pytest.mark.parametrize("invoice_state", ["overdue", "unpaid"])
def test_active_stage_follows_debt_age_independent_of_enum_order(age, expected, reverse_stages, invoice_state):
    packs, data = _fixture(stages=list(reversed(STAGES)) if reverse_stages else STAGES)
    data["finance.invoice"] = [_invoice(packs, age=age, state=invoice_state)]
    case = _case(closed=datetime(2025, 9, 1), stage="written_off", outcome="paid")
    data["finance.collection_case"] = [case]
    packs._collections_follow_unpaid(data, KeyedRandom(5))
    assert case["step"] == expected
    assert case["result"] == "open" and case["closed_on"] is None and case["__end"] is None
    assert case["balance"] == 123.45 and case["account_key"] == "a"
    assert data["finance.account"][0]["__start"] <= case["opened_on"] <= packs._world.end_ts
    assert data["finance.account"][0]["state"] == "in_collections"


@pytest.mark.parametrize("age,state,account_end", [
    (30, "overdue", None), (5, "overdue", None), (100, "paid", None),
    (100, "settled", None), (100, "written_off", None), (100, "overdue", datetime(2026, 2, 1)),
])
def test_young_settled_or_closed_account_debt_does_not_open_a_case(age, state, account_end):
    packs, data = _fixture()
    data["finance.account"][0]["__end"] = account_end
    data["finance.invoice"] = [_invoice(packs, age=age, state=state)]
    case = _case(stage="resolved", outcome="paid", closed=datetime(2025, 9, 1))
    original = deepcopy(case)
    data["finance.collection_case"] = [case]
    packs._collections_follow_unpaid(data, KeyedRandom(5))
    assert case == original
    assert data["finance.account"][0]["state"] == "active"


def test_oldest_unpaid_bill_sets_stage_and_only_overdue_balances_are_summed():
    packs, data = _fixture()
    data["finance.invoice"] = [
        _invoice(packs, age=90, balance=100), _invoice(packs, age=40, balance=25.56),
        _invoice(packs, age=10, balance=20), _invoice(packs, age=180, state="settled", balance=900),
        _invoice(packs, age=70, state="partially_paid", balance=5),
    ]
    data["finance.collection_case"] = [_case()]
    packs._collections_follow_unpaid(data, KeyedRandom(5))
    case = data["finance.collection_case"][0]
    assert case["step"] == "hard_suspend" and case["balance"] == 130.56


@pytest.mark.parametrize("stage,outcome,expected", [
    ("reminder", "written_off", "written_off"),
    ("written_off", "paid", "resolved"),
    ("written_off", "payment_arrangement", "resolved"),
    ("soft_suspend", "paid", "resolved"),
    ("agency", "payment_arrangement", "resolved"),
])
def test_existing_terminal_outcome_controls_historical_stage(stage, outcome, expected):
    packs, data = _fixture()
    closed = datetime(2025, 10, 8, 16, 25)
    case = _case(stage=stage, outcome=outcome, closed=closed)
    data["finance.collection_case"] = [case]
    packs._collections_follow_unpaid(data, KeyedRandom(5))
    assert case["result"] == outcome and case["step"] == expected
    assert case["closed_on"] == closed and case["__end"] == closed


def test_historical_writeoff_stage_with_open_outcome_gets_writeoff_outcome_and_close():
    packs, data = _fixture()
    case = _case(stage="written_off")
    data["finance.collection_case"] = [case]
    packs._collections_follow_unpaid(data, KeyedRandom(5))
    assert case["result"] == "written_off" and case["step"] == "written_off"
    assert case["__start"] <= case["closed_on"] <= packs._world.end_ts
    assert case["__end"] == case["closed_on"]


def test_historical_open_outcome_and_existing_close_get_a_supported_terminal_result():
    packs, data = _fixture(weights={"paid": 1, "payment_arrangement": 0, "written_off": 0, "open": 9})
    closed = datetime(2025, 10, 1)
    case = _case(closed=closed)
    data["finance.collection_case"] = [case]
    packs._collections_follow_unpaid(data, KeyedRandom(5))
    assert case["result"] == "paid" and case["step"] == "resolved"
    assert case["closed_on"] == closed and case["__end"] == closed


def test_missing_historical_closures_are_keyed_deterministic_and_order_independent():
    packs, data = _fixture()
    cases = [_case(str(i), opened=datetime(2025, 7, 1) + timedelta(days=i)) for i in range(30)]
    data["finance.collection_case"] = deepcopy(cases)
    packs._collections_follow_unpaid(data, KeyedRandom(5))
    first = {c["key"]: c for c in data["finance.collection_case"]}
    assert all(c["result"] in OUTCOMES[:-1] and c["__end"] == c["closed_on"]
               and c["__start"] <= c["closed_on"] <= packs._world.end_ts for c in first.values())
    data["finance.collection_case"] = list(reversed(deepcopy(cases)))
    packs._collections_follow_unpaid(data, KeyedRandom(5))
    assert {c["key"]: c for c in data["finance.collection_case"]} == first
    assert len({c["closed_on"] - c["opened_on"] for c in first.values()}) > 1


@pytest.mark.parametrize("closed,account_end,expected", [
    (datetime(2027, 1, 1), datetime(2025, 9, 1), datetime(2025, 9, 1)),
    (datetime(2027, 1, 1), None, datetime(2026, 3, 31, 23, 59, 59)),
    (datetime(2025, 1, 1), None, datetime(2025, 8, 1)),
])
def test_historical_closure_stays_between_opening_account_end_and_snapshot(closed, account_end, expected):
    packs, data = _fixture()
    data["finance.account"][0]["__end"] = account_end
    case = _case(closed=closed, outcome="paid")
    data["finance.collection_case"] = [case]
    packs._collections_follow_unpaid(data, KeyedRandom(5))
    assert case["closed_on"] == expected and case["__end"] == expected


def test_only_current_overdue_cases_remain_open_and_use_latest_generated_slots():
    packs, data = _fixture()
    data["finance.invoice"] = [_invoice(packs)]
    data["finance.collection_case"] = [
        _case("old", outcome="written_off"),
        _case("new", opened=datetime(2026, 2, 1), outcome="paid"),
    ]
    packs._collections_follow_unpaid(data, KeyedRandom(5))
    old, new = data["finance.collection_case"]
    assert new["result"] == "open" and new["closed_on"] is None
    assert old["result"] == "written_off" and old["step"] == "written_off" and old["closed_on"] is not None


def test_alternate_lifecycle_labels_are_matched_without_inventing_enum_values():
    stages = ["dunning_notice", "soft_restriction", "hard_suspension", "external_agency", "charged_off", "closed"]
    outcomes = ["settled", "charged_off", "open"]
    packs, data = _fixture(stages=stages, outcomes=outcomes)
    case = _case(stage="dunning_notice", outcome="charged_off")
    data["finance.collection_case"] = [case]
    packs._collections_follow_unpaid(data, KeyedRandom(5))
    assert case["step"] == "charged_off" and case["result"] == "charged_off" and case["closed_on"] is not None
    for age, expected in [(31, "dunning_notice"), (45, "soft_restriction"), (75, "hard_suspension"), (105, "external_agency")]:
        data["finance.invoice"] = [_invoice(packs, age=age)]
        packs._collections_follow_unpaid(data, KeyedRandom(5))
        assert case["step"] == expected and case["step"] in stages and case["result"] in outcomes


def test_historical_date_columns_preserve_public_date_types():
    packs, data = _fixture(date_type="date")
    case = _case(stage="reminder", outcome="written_off", closed=date(2025, 9, 1))
    case["opened_on"] = case["opened_on"].date()
    case["__end"] = datetime(2025, 9, 1, 12)
    data["finance.collection_case"] = [case]
    packs._collections_follow_unpaid(data, KeyedRandom(5))
    assert case["closed_on"] == date(2025, 9, 1) and type(case["closed_on"]) is date
    assert case["__end"] == datetime(2025, 9, 1, 12) and case["step"] == "written_off"


def test_open_only_outcome_schema_does_not_gain_an_invented_historical_state():
    packs, data = _fixture(outcomes=["open"])
    case = _case()
    original = deepcopy(case)
    data["finance.collection_case"] = [case]
    packs._collections_follow_unpaid(data, KeyedRandom(5))
    assert case == original


def test_missing_writeoff_outcome_uses_an_allowed_terminal_result():
    packs, data = _fixture(outcomes=["open", "paid"])
    case = _case(stage="written_off")
    data["finance.collection_case"] = [case]
    packs._collections_follow_unpaid(data, KeyedRandom(5))
    assert case["result"] == "paid" and case["step"] == "resolved"
    assert case["closed_on"] is not None and case["__end"] == case["closed_on"]


@pytest.mark.parametrize("stages,age,expected", [
    (["reminder", "soft_suspend", "barred", "agency", "resolved"], 90, "barred"),
    (["reminder", "soft_suspend", "suspended", "agency", "resolved"], 90, "suspended"),
    (["reminder", "hard_restriction", "restricted", "agency", "resolved"], 60, "restricted"),
])
def test_shared_stage_words_cannot_select_the_opposite_suspension_level(stages, age, expected):
    packs, data = _fixture(stages=stages)
    data["finance.invoice"] = [_invoice(packs, age=age)]
    data["finance.collection_case"] = [_case()]
    packs._collections_follow_unpaid(data, KeyedRandom(5))
    assert data["finance.collection_case"][0]["step"] == expected
