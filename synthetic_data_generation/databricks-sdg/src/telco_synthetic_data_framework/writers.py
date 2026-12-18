"""Write generated rows as Delta tables, typed from the spec."""

from __future__ import annotations

from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import os
import re
from typing import Any, Callable
from threading import Lock
from time import monotonic

from .generate import public_rows
from .spec import table_index

# Rows per batch sent to the session. Databricks Connect ships local rows to the server in a
# message of limited size; batches keep large tables (usage records) within it.
BATCH_ROWS = 50_000


class _PublicationProgress:
    """Serialize optional worker notifications without changing publication scheduling."""
    def __init__(self, callback, kind, table_count):
        self.callback, self.kind, self.table_count = callback, kind, table_count
        self.started, self.completed, self.rows = monotonic(), 0, 0
        self.lock = Lock()
        callback({"phase": kind + "_publication_started", "table_count": table_count,
                  "elapsed_seconds": 0.0})

    def table_complete(self, name, row_count):
        with self.lock:
            self.completed += 1
            self.rows += row_count
            self.callback({"phase": self.kind + "_table_published", "table": name,
                           "table_index": self.completed, "table_count": self.table_count,
                           "row_count": row_count, "elapsed_seconds": monotonic() - self.started})

    def complete(self):
        self.callback({"phase": self.kind + "_publication_complete", "table_count": self.table_count,
                       "row_count": self.rows, "elapsed_seconds": monotonic() - self.started})


def write_spark(spark, spec: dict[str, Any], data: dict[str, list[dict[str, Any]]], table_ref: Callable[[str], str], *,
                location: Callable[[str], str] | None = None, batch_rows: int = BATCH_ROWS,
                parallelism: int | None = None,
                progress: Callable[[dict[str, Any]], None] | None = None) -> None:
    """Overwrite one Delta table per spec table.

    With ``location`` (open source), each table is a Delta folder at ``location(name)``;
    without it (Databricks), a managed table named ``table_ref(name)``.
    """
    from pyspark.sql import types as T

    simple = {"string": T.StringType(), "int": T.IntegerType(), "long": T.LongType(), "double": T.DoubleType(),
              "boolean": T.BooleanType(), "date": T.DateType(), "timestamp": T.TimestampType()}
    workers = int(os.environ.get('TELCO_SYNTHETIC_DATA_WRITE_PARALLELISM', '1')) if parallelism is None else parallelism
    if not isinstance(workers, int) or isinstance(workers, bool) or workers < 1:
        raise ValueError('write parallelism must be a positive integer')

    def write_table(item):
        name, table = item
        columns = table["columns"]
        # Decimals travel as doubles and are cast in Spark, so plain floats need no conversion.
        schema = T.StructType([T.StructField(c["name"], simple.get(c["type"], T.DoubleType()), True) for c in columns])
        casts = [f"CAST(`{c['name']}` AS {c['type'].upper()}) AS `{c['name']}`" if c["type"].startswith("decimal")
                 else f"`{c['name']}`" for c in columns]
        # Generated times are wall-clock times in UTC; mark them so no local time zone shifts them.
        stamps = [i for i, c in enumerate(columns) if c["type"] == "timestamp"]
        rows = []
        for r in public_rows(data.get(name, [])):
            values = [r.get(c["name"]) for c in columns]
            for i in stamps:
                if isinstance(values[i], datetime) and values[i].tzinfo is None:
                    values[i] = values[i].replace(tzinfo=timezone.utc)
            rows.append(tuple(values))
        batches = [rows[i:i + batch_rows] for i in range(0, len(rows), batch_rows)] or [[]]
        for index, batch in enumerate(batches):
            frame = spark.createDataFrame(batch, schema).selectExpr(*casts)
            writer = frame.write.format("delta").mode("overwrite" if index == 0 else "append")
            if index == 0:
                writer = writer.option("overwriteSchema", "true")
            if location:
                writer.save(location(name))
            else:
                writer.saveAsTable(table_ref(name))
        if observer is not None:
            observer.table_complete(name, len(rows))

    items = list(table_index(spec).items())
    observer = _PublicationProgress(progress, "base", len(items)) if progress is not None else None
    if workers == 1:
        for item in items:
            write_table(item)
    else:
        # Distinct tables can publish concurrently; a table's batches stay in order.
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(write_table, items))
    if observer is not None:
        observer.complete()


PLACEHOLDER = re.compile(r"\{([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)?)\}")


def render_derived_sql(sql: str, table_ref: Callable[[str], str], world: dict[str, Any], tables: set[str]) -> str:
    """``{domain.table}`` becomes the engine's table name; ``{start}`` and ``{end}`` the world's dates."""
    def sub(m: re.Match) -> str:
        key = m.group(1)
        if key in ("start", "end"):
            return f"DATE'{world[key]}'"
        if key not in tables:
            raise ValueError(f"derived SQL names {key!r}, which is not a table in the spec")
        return table_ref(key)
    return PLACEHOLDER.sub(sub, sql)


def derive_spark(spark, spec: dict[str, Any], derived: dict[str, str], table_ref: Callable[[str], str], world: dict[str, Any], *,
                 location: Callable[[str], str] | None = None,
                 parallelism: int | None = None,
                 progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, int]:
    """Overwrite each derived table with the result of its SQL, cast to the spec's columns, in the
    dependency order. Independent projections may publish concurrently when explicitly enabled.
    Every dependency layer finishes, including stored row counts, before its dependents start.
    """
    tables = table_index(spec)
    problems = validate_derived(spec, derived)
    if problems:
        raise ValueError('; '.join(problems))
    workers = int(os.environ.get('TELCO_SYNTHETIC_DATA_DERIVE_PARALLELISM', '1')) if parallelism is None else parallelism
    if not isinstance(workers, int) or isinstance(workers, bool) or workers < 1:
        raise ValueError('derived parallelism must be a positive integer')
    layers = derived_layers(derived)
    observer = _PublicationProgress(progress, "derived", len(derived)) if progress is not None else None

    def publish(name):
        sql = derived[name]
        frame = spark.sql(render_derived_sql(sql, table_ref, world, set(tables)))
        missing = [c["name"] for c in tables[name]["columns"] if c["name"] not in frame.columns]
        if missing:
            raise ValueError(f"derived SQL for {name} does not return {', '.join(missing)}")
        frame = frame.selectExpr(*[f"CAST(`{c['name']}` AS {c['type'].upper()}) AS `{c['name']}`" for c in tables[name]["columns"]])
        writer = frame.write.format("delta").mode("overwrite").option("overwriteSchema", "true")
        if location:
            writer.save(location(name))
        else:
            writer.saveAsTable(table_ref(name))
        # Count the stored result so an expensive projection is not executed twice.
        stored = spark.read.format("delta").load(location(name)) if location else spark.table(table_ref(name))
        row_count = int(stored.count())
        if observer is not None:
            observer.table_complete(name, row_count)
        return name, row_count

    counts = {}
    if workers == 1:
        for layer in layers:
            counts.update(publish(name) for name in layer)
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for layer in layers:
                # Consume a whole layer before scheduling any dependent projection.
                # map preserves the sequential result order despite completion order.
                counts.update(pool.map(publish, layer))
    if observer is not None:
        observer.complete()
    return counts


def derived_order(derived: dict[str, str]) -> list[str]:
    """Order SQL projections by their declared table references before any writes."""
    return [name for layer in derived_layers(derived) for name in layer]


def derived_layers(derived: dict[str, str]) -> list[list[str]]:
    """Stable dependency layers for independent derived-table publication."""
    pending = {name: set(PLACEHOLDER.findall(sql)) & set(derived)
               for name, sql in derived.items()}
    layers = []
    while pending:
        ready = [name for name, dependencies in pending.items() if not dependencies]
        if not ready:
            raise ValueError('derived: cyclic SQL dependencies among ' + ', '.join(sorted(pending)))
        layers.append(ready)
        for name in ready:
            pending.pop(name)
        for dependencies in pending.values():
            dependencies.difference_update(ready)
    return layers


def validate_derived(spec: dict[str, Any], derived: dict[str, str]) -> list[str]:
    """Validate projection dependencies and prevent generation from unpublished parents."""
    tables = table_index(spec)
    referenced = {fk["references_table"] for t in tables.values() if t['name'] not in derived
                  for fk in t.get("foreign_keys", []) if fk["references_table"] != t["name"]}
    problems = []
    for name, sql in derived.items():
        if name not in tables:
            problems.append(f"derived: {name!r} is not a table in the spec")
            continue
        if name in referenced:
            problems.append(f"derived: {name} is referenced by other tables; generated tables cannot depend on derived parents")
        for key in PLACEHOLDER.findall(sql):
            if key not in ("start", "end") and key not in tables:
                problems.append(f"derived: SQL for {name} names {key!r}, which is not a table in the spec")
    try:
        derived_order(derived)
    except ValueError as exc:
        problems.append(str(exc))
    return problems
