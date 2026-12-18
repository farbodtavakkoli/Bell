"""Where the data lives and how SQL runs: one Spark engine, two ways to get a session.

- Databricks: a serverless session through Databricks Connect (from a laptop), or the job's own
  session (inside a Databricks job). Tables are Unity Catalog Delta tables,
  ``catalog.domain.table`` or ``catalog.schema.domain__table``.
- Open source: PySpark with Delta Lake. Tables are Delta folders under a warehouse path
  (``<path>/<domain>/<table>``), registered in the session as ``domain.table``.

Everything else (checks, profile, benchmarks, business questions) is the same Spark SQL on
either path.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import sys
import threading
from typing import Any, Callable

from .naming import databricks_ref, schemas_to_create
from .spec import table_index


class SparkEngine:
    """Runs SQL and writes tables on a SparkSession. Safe to call from several threads."""

    def __init__(self, spark, table_ref: Callable[[str], str], *, warehouse: str | None = None,
                 schemas: Callable[[dict[str, Any]], list[str]] | None = None):
        self.spark = spark
        self.table_ref = table_ref
        self.warehouse = warehouse  # set for the open-source path: Delta folders under this path
        self._schemas = schemas
        self._lock = threading.Lock()

    # SQL ----------------------------------------------------------------------------------

    def rows(self, sql: str) -> list[dict[str, Any]]:
        return [row.asDict(recursive=True) for row in self.spark.sql(sql).collect()]

    def scalar(self, sql: str) -> Any:
        first = self.spark.sql(sql).first()
        return None if first is None else first[0]

    def scalars(self, sqls: list[str], batch: int | None = None) -> list[Any]:
        """Many one-number queries, evaluated a batch at a time in a single Spark query."""
        from concurrent.futures import ThreadPoolExecutor

        batch = batch if batch is not None else int(os.environ.get('TELCO_SYNTHETIC_DATA_SQL_BATCH_SIZE', '40'))
        parallelism = int(os.environ.get('TELCO_SYNTHETIC_DATA_SQL_PARALLELISM', '1'))
        if batch < 1 or parallelism < 1:
            raise ValueError('SQL batch size and parallelism must be positive integers')

        def evaluate(group):
            # Nesting correlated existence checks inside scalar SELECT expressions
            # can fail native SQL compilation. Run the original statements directly.
            if any(re.search(r'\bEXISTS\s*\(', query, re.IGNORECASE) for query in group):
                return [self.scalar(query) for query in group]
            try:
                row = self.spark.sql("SELECT " + ", ".join(f"({q}) AS c{i}" for i, q in enumerate(group))).first()
                return [row[i] for i in range(len(group))]
            except Exception as error:
                if len(group) == 1:
                    if 'PHOTON_EXPR_COMPILATION_FAILED' in str(error):
                        return [self.scalar(group[0])]
                    raise
                # A compiler can reject a large combined expression even when every query is
                # valid. Split only that batch, retaining order and the caller's concurrency.
                middle = len(group) // 2
                return evaluate(group[:middle]) + evaluate(group[middle:])

        coalescing = os.environ.get('TELCO_SYNTHETIC_DATA_SQL_COUNT_COALESCE', '0')
        if coalescing not in {'0', '1'}:
            raise ValueError('SQL count coalescing must be 0 or 1')
        if coalescing == '1':
            from .count_coalescing import plan_counts
            width = int(os.environ.get('TELCO_SYNTHETIC_DATA_SQL_COUNT_COLUMNS', '16'))
            combined, untouched = plan_counts(sqls, max_columns=width)
            units = [(group.indices, group.sql) for group in combined]
            units += [(tuple(untouched[start:start + batch]), None) for start in range(0, len(untouched), batch)]
            units.sort(key=lambda item: item[0][0])

            def execute(unit):
                indices, combined_sql = unit
                if combined_sql is None:
                    return indices, evaluate([sqls[index] for index in indices])
                try:
                    row = self.spark.sql(combined_sql).first()
                    return indices, [row[i] for i in range(len(indices))]
                except Exception:
                    # Preserve each original SQL and its error behavior if a
                    # combined expression is rejected or cannot run.
                    return indices, [self.scalar(sqls[index]) for index in indices]

            values = [None] * len(sqls)
            def store(results):
                for indices, result in results:
                    for index, value in zip(indices, result):
                        values[index] = value
            if parallelism == 1 or len(units) < 2:
                store(map(execute, units))
            else:
                with ThreadPoolExecutor(max_workers=parallelism) as pool:
                    store(pool.map(execute, units))
            return values

        groups = [sqls[start:start + batch] for start in range(0, len(sqls), batch)]
        if parallelism == 1 or len(groups) < 2:
            return [value for group in groups for value in evaluate(group)]
        with ThreadPoolExecutor(max_workers=parallelism) as pool:
            # map preserves input order even when remote batches finish out of order.
            return [value for values in pool.map(evaluate, groups) for value in values]

    def tuples(self, sql: str) -> list[tuple]:
        return [tuple(row) for row in self.spark.sql(sql).collect()]

    def columns_and_rows(self, sql: str, limit: int) -> tuple[list[str], list[list[Any]]]:
        frame = self.spark.sql(sql).limit(limit)
        return frame.columns, [list(row) for row in frame.collect()]

    # Tables -------------------------------------------------------------------------------

    def prepare(self, spec: dict[str, Any]) -> None:
        """Create the schemas (databases) a spec needs and, on the open-source path, register
        tables already written under the warehouse path."""
        with self._lock:
            for schema in (self._schemas(spec) if self._schemas else []):
                self.spark.sql(f"CREATE SCHEMA IF NOT EXISTS {schema}")
            if self.warehouse:
                for name in table_index(spec):
                    location = self.location(name)
                    if (Path(location) / "_delta_log").exists():
                        self._register(self.table_ref(name), location)

    def register_folder(self) -> list[str]:
        """Register every Delta table under the warehouse path (``<path>/<schema>/<table>``)."""
        found = []
        if not self.warehouse:
            return found
        with self._lock:
            for log in sorted(Path(self.warehouse).glob("*/*/_delta_log")):
                table_dir = log.parent
                schema, table = table_dir.parent.name, table_dir.name
                self.spark.sql(f"CREATE SCHEMA IF NOT EXISTS {schema}")
                self._register(f"{schema}.{table}", str(table_dir))
                found.append(f"{schema}.{table}")
        return found

    def _register(self, name: str, location: str) -> None:
        # Re-point the name at this warehouse; dropping a table defined by a location keeps its files.
        self.spark.sql(f"DROP TABLE IF EXISTS {name}")
        self.spark.sql(f"CREATE TABLE {name} USING DELTA LOCATION '{location}'")

    def location(self, name: str) -> str:
        domain, _, table = name.rpartition(".")
        return str(Path(self.warehouse) / (domain or "default") / table)

    def write(self, spec: dict[str, Any], data: dict[str, list[dict[str, Any]]], *,
              progress: Callable[[dict[str, Any]], None] | None = None) -> None:
        from .writers import write_spark

        self.prepare(spec)
        options = {"progress": progress} if progress is not None else {}
        write_spark(self.spark, spec, data, self.table_ref, location=self.location if self.warehouse else None, **options)
        self.prepare(spec)

    def publish_staged(self, spec, data, binding, world, *, progress=None):
        """Validate a mapped post-derived credit world before public table writes."""
        from .staged_publication import publish_staged

        self.prepare(spec)
        result = publish_staged(self.spark, spec, data, binding, self.table_ref, world,
                                location=self.location if self.warehouse else None, progress=progress)
        self.prepare(spec)
        return result

    def derive(self, spec: dict[str, Any], derived: dict[str, str], world: dict[str, Any], *,
               progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, int]:
        """Rebuild summary tables from the generated tables (see ``derived`` in the binding)."""
        from .writers import derive_spark

        options = {"progress": progress} if progress is not None else {}
        counts = derive_spark(self.spark, spec, derived, self.table_ref, world,
                              location=self.location if self.warehouse else None, **options)
        self.prepare(spec)
        return counts


# Sessions ---------------------------------------------------------------------------------


def oss_session(app: str = "telco-synthetic-data-framework", *, master: str | None = None, maven_repo: str | None = None):
    """A PySpark session with Delta Lake. Needs Java 17 and ``pip install telco-synthetic-data-framework[oss]``.

    ``maven_repo`` (or ``TELCO_SYNTHETIC_DATA_MAVEN_REPO``) points Spark at a Maven mirror when Maven
    Central is not reachable. ``master`` (or ``TELCO_SYNTHETIC_DATA_SPARK_MASTER``) defaults to local.
    """
    _utc_process()
    # Workers must run the same Python as the driver.
    os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
    os.environ.setdefault("PYSPARK_DRIVER_PYTHON", sys.executable)
    from delta import configure_spark_with_delta_pip
    from pyspark.sql import SparkSession

    master = master or os.environ.get("TELCO_SYNTHETIC_DATA_SPARK_MASTER", "local[*]")
    builder = (SparkSession.builder.appName(app).master(master)
               .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
               .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog")
               .config("spark.sql.session.timeZone", "UTC")
               .config("spark.ui.enabled", "false").config("spark.ui.showConsoleProgress", "false"))
    if master.startswith("local"):
        # Locally the driver does all the work: Spark's 1 GB default runs out over a long session,
        # and few shuffle partitions keep each query on a small world fast.
        builder = (builder.config("spark.driver.memory", os.environ.get("TELCO_SYNTHETIC_DATA_DRIVER_MEMORY", "4g"))
                   .config("spark.driver.bindAddress", "127.0.0.1").config("spark.driver.host", "127.0.0.1")
                   .config("spark.sql.shuffle.partitions", os.environ.get("TELCO_SYNTHETIC_DATA_SHUFFLE_PARTITIONS", "4"))
                   .config("spark.databricks.delta.snapshotPartitions", "2"))
    repo = maven_repo or os.environ.get("TELCO_SYNTHETIC_DATA_MAVEN_REPO")
    if repo:
        builder = builder.config("spark.jars.repositories", repo)
    spark = configure_spark_with_delta_pip(builder).getOrCreate()
    level = os.environ.get("TELCO_SYNTHETIC_DATA_SPARK_LOG_LEVEL", "ERROR")
    spark.sparkContext.setLogLevel(level)
    if level == "ERROR":
        # PySpark also logs every failed query with its Java stack trace. The error is still
        # raised to the caller (the question loop retries or records it), so keep the console quiet.
        import logging
        from pyspark.logger import PySparkLogger
        for name in ("SQLQueryContextLogger", "DataFrameQueryContextLogger"):
            PySparkLogger.getLogger(name).setLevel(logging.CRITICAL)
    return spark


def databricks_session(profile: str | None = None):
    """A serverless Databricks session through Databricks Connect (``pip install telco-synthetic-data-framework[databricks]``)."""
    from databricks.connect import DatabricksSession

    _utc_process()
    builder = DatabricksSession.builder
    if profile:
        builder = builder.profile(profile)
    spark = builder.serverless(True).getOrCreate()
    spark.conf.set("spark.sql.session.timeZone", "UTC")
    return spark


def _utc_process() -> None:
    """Generated times are UTC wall-clock times; PySpark converts timestamps through the process
    time zone, so the process uses UTC too."""
    import time

    os.environ["TZ"] = "UTC"
    if hasattr(time, "tzset"):
        time.tzset()


def oss_engine(warehouse: str | Path, *, spark=None) -> SparkEngine:
    warehouse = str(Path(warehouse).resolve())
    Path(warehouse).mkdir(parents=True, exist_ok=True)
    engine = SparkEngine(spark or oss_session(), lambda name: name if "." in name else f"default.{name}", warehouse=warehouse,
                         schemas=lambda spec: sorted({t["name"].split(".")[0] for t in spec["tables"] if "." in t["name"]}))
    engine.register_folder()
    return engine


def databricks_engine(catalog: str, schema: str = "", *, profile: str | None = None, spark=None) -> SparkEngine:
    return SparkEngine(spark or databricks_session(profile), databricks_ref(catalog, schema),
                       schemas=lambda spec: schemas_to_create(spec, catalog, schema))


def open_engine(kind: str, *, warehouse: str | None = None, catalog: str | None = None, schema: str = "",
                profile: str | None = None) -> SparkEngine:
    """``kind`` is ``databricks`` (Unity Catalog through Databricks Connect) or ``oss`` (PySpark + Delta Lake)."""
    if kind == "databricks":
        if not catalog:
            raise SystemExit("--catalog is required for the databricks engine")
        return databricks_engine(catalog, schema, profile=profile)
    if kind == "oss":
        return oss_engine(warehouse or "warehouse")
    raise SystemExit(f"unknown engine {kind!r}: use databricks or oss")
