"""Retain source predicates beyond the importer's column range hints."""
import json
import sqlite3

import pytest
import sqlglot
from sqlglot import exp

from telco_synthetic_data_framework import cli
from telco_synthetic_data_framework.controls import compile_checks
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import validate_spec


DDL = """CREATE TABLE item (
    id INTEGER PRIMARY KEY,
    amount INTEGER CHECK (amount > 0),
    reserved INTEGER,
    status TEXT,
    CHECK (reserved <= amount),
    CONSTRAINT allowed CHECK (status IN ('open', 'closed'))
);
"""


def test_source_predicate_preservation_is_opt_in():
    default = spec_from_ddl(DDL, name="checks", dialect="sqlite")
    explicit = spec_from_ddl(DDL, name="checks", dialect="sqlite", preserve_checks=False)
    retained = spec_from_ddl(DDL, name="checks", dialect="sqlite", preserve_checks=True)
    assert default == explicit
    assert default["rules"] == []
    assert default["tables"] == retained["tables"]
    assert len(retained["rules"]) == 3
    assert validate_spec(retained) == []


def test_source_rules_enforce_strict_cross_column_and_sql_null_semantics():
    spec = spec_from_ddl(DDL, name="checks", dialect="sqlite", preserve_checks=True)
    database = sqlite3.connect(":memory:")
    # Deliberately omit constraints in the replay table so invalid rows can be probed.
    database.execute("CREATE TABLE item (id INTEGER, amount INTEGER, reserved INTEGER, status TEXT)")
    database.executemany("INSERT INTO item VALUES (?,?,?,?)", [
        (1, 0, 0, "open"), (2, 10, 11, "open"), (3, 10, 5, "unknown"),
        (4, 10, 5, "closed"), (5, None, None, None),
    ])
    violations = []
    compiled = compile_checks(spec, lambda name: name)
    for rule in spec["rules"]:
        assert rule["approved"] is True and rule["severity"] == "hard"
        assert any(check["check_id"] == f"rule:{rule['rule_id']}" for check in compiled)
        sql = rule["sql"].replace("{table:item}", "item")
        violations.append([row[0] for row in database.execute(sql)])
    assert violations == [[1], [2], [3]]


def test_alter_checks_are_retained_after_inline_checks_with_stable_ids():
    ddl = DDL + """
        ALTER TABLE item ADD CONSTRAINT bounded CHECK (amount < 100);
        ALTER TABLE item ADD CONSTRAINT closed_reservation CHECK (status <> 'closed' OR reserved IS NOT NULL);
    """
    spec = spec_from_ddl(ddl, name="checks", dialect="postgres", preserve_checks=True)
    assert len(spec["rules"]) == 5
    assert [r["rule_id"] for r in spec["rules"]] == [f"source_check.item.{i}" for i in range(5)]
    assert "amount < 100" in spec["rules"][3]["sql"]
    assert "reserved IS NOT NULL" in spec["rules"][4]["sql"]


@pytest.mark.parametrize("dialect", ["postgres", "sqlite", "databricks"])
def test_quoted_names_and_case_predicates_use_target_sql_dialect(dialect):
    ddl = '''CREATE TABLE "billing"."line" (
        "id" INTEGER PRIMARY KEY, "type" TEXT, "value" INTEGER,
        CHECK (CASE WHEN "type" = 'credit' THEN "value" <= 0 ELSE "value" >= 0 END)
    );'''
    if dialect == "databricks":
        ddl = ddl.replace('"', '`')
    spec = spec_from_ddl(ddl, name="checks", dialect=dialect, preserve_checks=True)
    rule = spec["rules"][0]
    assert rule["rule_id"] == "source_check.billing.line.0"
    assert "{table:billing.line}" in rule["sql"]
    assert "`type`" in rule["sql"]
    query = sqlglot.parse_one(rule["sql"].replace("{table:billing.line}", "billing.line"), read="spark")
    assert len(list(query.find_all(exp.Case))) == 1


def test_constraints_are_scoped_to_their_own_tables():
    spec = spec_from_ddl("""
        CREATE TABLE a (id INTEGER, CHECK (id > 0));
        CREATE TABLE b (id INTEGER, CHECK (id < 0));
        ALTER TABLE a ADD CONSTRAINT bounded CHECK (id < 10);
    """, name="checks", preserve_checks=True)
    assert [r["rule_id"] for r in spec["rules"]] == [
        "source_check.a.0", "source_check.a.1", "source_check.b.0"]
    assert all("{table:a}" in r["sql"] for r in spec["rules"][:2])
    assert "{table:b}" in spec["rules"][2]["sql"]


def test_cli_preserves_checks_only_when_requested(tmp_path):
    source = tmp_path / "schema.sql"
    source.write_text(DDL)
    output = tmp_path / "spec.json"
    args = ["intake-ddl", str(source), "--name", "checks", "--dialect", "sqlite", "-o", str(output)]
    assert cli.main(args) == 0
    assert json.loads(output.read_text())["rules"] == []
    assert cli.main(args + ["--preserve-checks"]) == 0
    assert len(json.loads(output.read_text())["rules"]) == 3


def test_unparsed_alter_cannot_silently_drop_source_checks():
    ddl = DDL + "ALTER TABLE item ADD CHECK (amount < 100);"
    with pytest.raises(ValueError, match="Cannot preserve CHECK constraints"):
        spec_from_ddl(ddl, name="checks", dialect="postgres", preserve_checks=True)
