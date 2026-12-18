"""Repair-evidence SQL compiles and rejects bad evidence in actual Spark."""
from copy import deepcopy
from datetime import timedelta
import uuid

import pytest
from pyspark.sql import types as T

from telco_synthetic_data_framework import repair_feedback
from test_repair_feedback import fixture, generated


@pytest.mark.parametrize("damage,expected", [
    ("valid", 0), ("duplicate_attendance", 0), ("no_attendance", 1),
    ("late_attendance", 1), ("wrong_service", 1), ("wrong_ticket", 1),
    ("unfinished_work", 1), ("completion_after_resolution", 1),
])
def test_correlated_repair_evidence_runs_and_retains_all_conditions(spark, damage, expected):
    f = fixture()
    generated(f)
    spec, binding, data = f[:3]
    work = data["operations.work_order"][0]
    arrival = data["operations.appointment"][0]
    if damage == "duplicate_attendance":
        second = deepcopy(arrival)
        second["appointment_id"] = "V2"
        data["operations.appointment"].append(second)
    elif damage == "no_attendance":
        arrival["arrived_at"] = None
    elif damage == "late_attendance":
        arrival["arrived_at"] = work["completed_at"] + timedelta(minutes=1)
    elif damage == "wrong_service":
        work["customer_facing_service_id"] = "OTHER"
    elif damage == "wrong_ticket":
        work["trouble_ticket_id"] = "OTHER"
    elif damage == "unfinished_work":
        work["work_order_status"] = "pending"
    elif damage == "completion_after_resolution":
        work["completed_at"] = data["operations.trouble_ticket"][0]["resolved_at"] + timedelta(minutes=1)
    table_types = {"string": T.StringType, "int": T.IntegerType, "long": T.LongType,
                   "double": T.DoubleType, "float": T.FloatType, "timestamp": T.TimestampType,
                   "date": T.DateType, "boolean": T.BooleanType}
    refs = {}
    for table in spec["tables"]:
        name = table["name"]
        if name not in data or name == "commercial.customer":
            continue
        view = "repair_sql_" + uuid.uuid4().hex
        fields = table["columns"]
        schema = T.StructType([T.StructField(c["name"], table_types[c["type"]](), True) for c in fields])
        values = [tuple(row.get(c["name"]) for c in fields) for row in data[name]]
        spark.createDataFrame(values, schema).createOrReplaceTempView(view)
        refs[name] = view
    try:
        checks = repair_feedback.compile_contracts(spec, binding, refs.__getitem__)
        assert len(checks) == 2
        repair = next(c for c in checks if c["check_id"].startswith("repair_feedback:repair_evidence:"))
        assert spark.sql(repair["sql"]).first()[0] == expected
    finally:
        for view in refs.values():
            spark.catalog.dropTempView(view)
