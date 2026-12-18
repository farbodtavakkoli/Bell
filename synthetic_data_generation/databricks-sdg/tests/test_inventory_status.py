"""Inventory operating states and provisioning outcomes share words, not lifecycles."""
from collections import Counter
from copy import deepcopy
from datetime import date, datetime
import sqlite3

import pytest

from telco_synthetic_data_framework.controls import compile_checks
from telco_synthetic_data_framework.generate import KeyedRandom, World, finish_row, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec, is_final


def asset_spec(state):
    spec = complete_spec(spec_from_ddl(
        "CREATE TABLE arbitrary.units (unit_key STRING PRIMARY KEY, "
        f"phase STRING NOT NULL CHECK (phase IN ('warehouse','{state}','retired')), "
        "commissioned_at TIMESTAMP NOT NULL, retired_at TIMESTAMP);", name="inventory_lifecycle"))
    for column in spec["tables"][0]["columns"]:
        if column["name"] == "phase":
            column["role"] = "status"
    return spec


def status_violations(spec, data):
    table = spec["tables"][0]
    columns = [column["name"] for column in table["columns"]]
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE units (" + ",".join('"' + column + '"' for column in columns) + ")")
    connection.executemany("INSERT INTO units VALUES (" + ",".join("?" for _ in columns) + ")",
                           [[value.isoformat() if isinstance(value, (date, datetime)) else value
                             for value in (row[column] for column in columns)] for row in data])
    checks = [check for check in compile_checks(spec, lambda _: "units") if check["kind"] == "status_end"]
    assert checks
    return [connection.execute(check["sql"]).fetchone()[0] for check in checks]


@pytest.mark.parametrize("state", ["installed", "deployed", "in_service"])
def test_renamed_inventory_is_operating_until_retirement(state):
    spec = asset_spec(state)
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=100,
                  churn_share=.4, volumes={"arbitrary.units": {"rows": 100, "age_days": [365, 365]}})
    rows = generate(spec, world)["arbitrary.units"]
    ongoing = [row for row in rows if row["retired_at"] is None]
    retired = [row for row in rows if row["retired_at"] is not None]
    assert ongoing and retired
    assert Counter(row["phase"] for row in ongoing)[state] / len(ongoing) > .7
    assert all(row["phase"] != "retired" for row in ongoing)
    assert all(row["phase"] == "retired" for row in retired)
    assert status_violations(spec, rows) == [0, 0]
    broken = deepcopy(rows)
    next(row for row in broken if row["retired_at"] is not None)["retired_at"] = None
    assert max(status_violations(spec, broken)) > 0
    assert rows == generate(spec, world)["arbitrary.units"]


@pytest.mark.parametrize("outcome", ["installed", "deployed"])
@pytest.mark.parametrize("table_name", ["provisioning_event", "rollout"])
def test_successful_provisioning_event_keeps_its_completion(outcome, table_name):
    spec = complete_spec(spec_from_ddl(
        f"CREATE TABLE arbitrary.{table_name} (event_key STRING PRIMARY KEY, "
        f"phase STRING NOT NULL CHECK (phase IN ('pending','{outcome}','failed')), "
        "started_at TIMESTAMP NOT NULL, completed_at TIMESTAMP);", name="installation_event"))
    table = spec["tables"][0]
    table["end_share"] = 1.0
    next(column for column in table["columns"] if column["name"] == "phase")["role"] = "status"
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=100,
                  volumes={table["name"]: {"rows": 100, "age_days": [365, 365]}})
    rows = generate(spec, world)[table["name"]]
    assert sum(row["phase"] == outcome for row in rows) > 70
    assert all(row["completed_at"] is not None for row in rows if row["phase"] == outcome)
    assert status_violations(spec, rows) == [0, 0]
    assert is_final(outcome, table=table)


def test_inventory_with_no_retirement_column_can_be_installed():
    table = asset_spec("installed")["tables"][0]
    table["columns"] = [column for column in table["columns"] if column["name"] != "retired_at"]
    table["temporal_order"] = []
    states = []
    for index in range(100):
        row = finish_row(table, {}, start=datetime(2025, 1, 1), ended=None, limit=datetime(2026, 3, 31),
                         snapshot=datetime(2026, 3, 31), key=(table["name"], index), index=index, rng=KeyedRandom(5))
        states.append(row["phase"])
        assert row["__end"] is None
    assert states.count("installed") > 70
    assert "retired" not in states


def test_retirement_metadata_disambiguates_arbitrarily_named_records():
    table = asset_spec("installed")["tables"][0]
    table["name"] = "arbitrary.item_record"
    assert not is_final("installed", table=table)
    assert is_final("retired", table=table)
    # The public vocabulary-only call keeps installation outcomes final.
    assert is_final("installed")
    assert is_final("completed")
    assert not is_final("suspended")


def test_standard_active_closed_lifecycle_is_unchanged():
    table = asset_spec("active")["tables"][0]
    status = next(column for column in table["columns"] if column["name"] == "phase")
    status["allowed_values"] = ["pending", "active", "suspended", "retired"]
    for ended in (None, datetime(2026, 2, 1)):
        for index in range(20):
            row = finish_row(table, {}, start=datetime(2025, 1, 1), ended=ended, limit=datetime(2026, 3, 31),
                             key=(table["name"], index), index=index, rng=KeyedRandom(11))
            assert (row["phase"] == "retired") == (ended is not None)
            assert row["retired_at"] == ended
