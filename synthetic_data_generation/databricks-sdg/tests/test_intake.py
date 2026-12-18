from __future__ import annotations

import json
from pathlib import Path


from telco_synthetic_data_framework.intake.catalog import spec_from_catalog, spec_from_spark_catalog
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.intake.describe import spec_from_description
from telco_synthetic_data_framework.rules import compile_rules
from telco_synthetic_data_framework.spec import complete_spec, validate_spec


ROOT = Path(__file__).resolve().parents[1]
MOBILE = (ROOT / "examples" / "mobile_operator" / "schema.sql").read_text()


def _information_schema(ddl_spec):
    """Answer Unity Catalog information_schema queries from a spec, as a catalog with declared keys would."""
    columns, constraints, references = [], [], []
    for table in ddl_spec["tables"]:
        schema, name = table["name"].split(".")
        for position, column in enumerate(table["columns"], start=1):
            kind = column["type"]
            data_type, precision, scale = (("DECIMAL", *[int(x) for x in kind[8:-1].split(",")]) if kind.startswith("decimal")
                                           else ({"string": "STRING", "int": "INT", "long": "BIGINT", "double": "DOUBLE", "boolean": "BOOLEAN",
                                                  "date": "DATE", "timestamp": "TIMESTAMP"}[kind], None, None))
            columns.append({"table_schema": schema, "table_name": name, "column_name": column["name"], "data_type": data_type,
                            "is_nullable": "YES" if column.get("nullable", True) else "NO", "numeric_precision": precision,
                            "numeric_scale": scale, "ordinal_position": position})
        for position, column in enumerate(table.get("primary_key", []), start=1):
            constraints.append({"table_schema": schema, "table_name": name, "constraint_name": f"pk_{name}",
                                "constraint_type": "PRIMARY KEY", "column_name": column, "ordinal_position": position})
        for index, fk in enumerate(table.get("foreign_keys", [])):
            constraint = f"fk_{name}_{index}"
            constraints.append({"table_schema": schema, "table_name": name, "constraint_name": constraint,
                                "constraint_type": "FOREIGN KEY", "column_name": fk["columns"][0], "ordinal_position": 1})
            parent_schema, parent = fk["references_table"].split(".")
            references.append({"constraint_name": constraint, "table_schema": parent_schema, "table_name": parent,
                               "column_name": fk["references_columns"][0]})

    def run(sql):
        if "referential_constraints" in sql:
            return references
        if "table_constraints" in sql:
            return constraints
        if ".columns" in sql:
            return columns
        return []
    return run


def test_catalog_intake_reads_declared_keys_from_information_schema():
    run = _information_schema(spec_from_ddl(MOBILE, name="mobile"))
    spec = complete_spec(spec_from_catalog(run, catalog="main", schemas=["crm", "billing", "product", "network", "usage", "care"],
                                           name="mobile_from_catalog", infer_keys_from_data=False))
    assert validate_spec(spec) == []
    tables = {t["name"]: t for t in spec["tables"]}
    assert tables["crm.subscriber"]["primary_key"] == ["subscriber_id"]
    fks = {(tuple(f["columns"]), f["references_table"], bool(f.get("inferred"))) for f in tables["billing.payment"].get("foreign_keys", [])}
    assert (("bill_id",), "billing.bill", False) in fks


def test_catalog_intake_infers_keys_from_data_when_none_are_declared(spark, new_engine):
    engine = new_engine()
    location = engine.warehouse
    spark.range(10).selectExpr("concat('A', id) AS account_id", "concat('C', id % 3) AS customer_id").write.format("delta").save(f"{location}/crm/account")
    spark.range(30).selectExpr("concat('I', id) AS invoice_id", "concat('A', id % 10) AS account_id").write.format("delta").save(f"{location}/crm/invoice")
    engine.register_folder()
    spec = complete_spec(spec_from_spark_catalog(spark, engine.rows, databases=["crm"], name="no_constraints"))
    tables = {t["name"]: t for t in spec["tables"]}
    assert tables["crm.account"]["primary_key"] == ["account_id"]
    assert tables["crm.invoice"]["primary_key"] == ["invoice_id"]
    inferred = tables["crm.invoice"]["foreign_keys"][0]
    assert inferred["references_table"] == "crm.account" and inferred["inferred"]


def test_description_intake_drafts_outline_then_columns_and_retries():
    outline_replies = iter([
        "not json at all",
        json.dumps({"tables": [
            {"name": "crm.household", "grain": "one row per household", "primary_key": ["household_id"], "references": []},
            {"name": "billing.invoice", "grain": "one row per invoice", "primary_key": ["invoice_id"],
             "references": [{"column": "household_id", "table": "crm.household", "table_column": "household_id"}]},
        ]}),
    ])
    columns = {
        "crm.household": [{"name": "household_id", "type": "string", "nullable": False},
                          {"name": "created_at", "type": "timestamp", "nullable": False},
                          {"name": "status", "type": "string", "nullable": False, "allowed_values": ["active", "cancelled"]}],
        "billing.invoice": [{"name": "invoice_id", "type": "string", "nullable": False},
                            {"name": "household_id", "type": "string", "nullable": False},
                            {"name": "issued_date", "type": "date", "nullable": False},
                            {"name": "due_date", "type": "date", "nullable": False},
                            {"name": "total_amount", "type": "decimal(10,2)", "nullable": False, "minimum": 0}],
    }
    prompts = []

    def chat(messages, max_tokens=4000):
        text = messages[-1]["content"]
        prompts.append(text)
        if "List the tables" in text:
            return next(outline_replies)
        table = next(name for name in columns if f"Write the columns of {name}" in text)
        return json.dumps({"columns": columns[table]})

    spec = spec_from_description("A cable operator with households and monthly invoices.", name="cable", chat=chat)
    assert validate_spec(spec) == []
    tables = {t["name"]: t for t in spec["tables"]}
    assert tables["billing.invoice"]["foreign_keys"][0]["references_table"] == "crm.household"
    assert ["issued_date", "due_date"] in tables["billing.invoice"]["temporal_order"]
    assert "not valid JSON" in prompts[1]


def test_rules_compile_unapproved_and_reject_unknown_tables():
    spec = complete_spec(spec_from_ddl(MOBILE, name="mobile"))
    spec["rules"] = [{"rule_id": "lines_sum_to_total", "description": "Bill lines add up to the bill total"}]
    replies = iter(['{"sql": "SELECT * FROM {table:billing.invoice}"}',
                    '{"sql": "SELECT b.bill_id FROM {table:billing.bill} b JOIN {table:billing.bill_line} l ON l.bill_id = b.bill_id GROUP BY b.bill_id, b.total_amount HAVING abs(sum(l.line_amount) - b.total_amount) > 0.01"}'])
    compiled = compile_rules(spec, lambda messages, max_tokens=4000: next(replies))
    rule = compiled["rules"][0]
    assert rule["approved"] is False and "{table:billing.bill_line}" in rule["sql"]
