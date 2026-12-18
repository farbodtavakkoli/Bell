"""Build a schema spec from existing tables.

On Databricks it reads Unity Catalog's information_schema, including declared primary and
foreign keys. On open-source Spark (no information_schema) ``spec_from_spark_catalog`` lists
tables and columns through the Spark catalog API. ``run_sql(sql) -> list[dict]`` is supplied by
the caller.

Where no primary key is declared (views, lakehouse tables without constraints), a key can be
inferred from data: a single ``*_id`` column whose values are unique and never null.
"""

from __future__ import annotations

from typing import Any, Callable


_TYPE_MAP = {
    "STRING": "string", "VARCHAR": "string", "CHAR": "string", "TEXT": "string",
    "INT": "int", "INTEGER": "int", "SMALLINT": "int", "TINYINT": "int", "SHORT": "int", "BYTE": "int",
    "BIGINT": "long", "LONG": "long",
    "DOUBLE": "double", "FLOAT": "double", "REAL": "double",
    "BOOLEAN": "boolean",
    "DATE": "date",
    "TIMESTAMP": "timestamp", "TIMESTAMP_NTZ": "timestamp", "TIMESTAMP WITH TIME ZONE": "timestamp",
}


GENERIC_ID_PREFIXES = ("source_", "latest_", "parent_", "previous_", "external_")
GENERIC_ID_SUFFIXES = ("_record_id", "_event_id", "_delivery_id", "_run_id", "_batch_id")


def is_generic_id(name: str) -> bool:
    """Pipeline identifiers that never name a business entity."""
    lowered = name.lower()
    return lowered.startswith(GENERIC_ID_PREFIXES) or lowered.endswith(GENERIC_ID_SUFFIXES)


def _column_type(data_type: str, precision: Any = None, scale: Any = None) -> str:
    upper = (data_type or "").upper()
    if upper.startswith("DECIMAL") or upper.startswith("NUMERIC"):
        return f"decimal({int(precision or 18)},{int(scale or 2)})"
    return _TYPE_MAP.get(upper.split("(")[0], "string")


def spec_from_catalog(
    run_sql: Callable[[str], list[dict[str, Any]]],
    *,
    catalog: str,
    schemas: list[str],
    name: str,
    description: str = "",
    infer_keys_from_data: bool = True,
    identifier_quote: str = "`",
    information_schema: str | None = None,
    columns: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """``information_schema`` defaults to ``<catalog>.information_schema`` (Unity Catalog).
    Pass ``columns`` (rows shaped like information_schema.columns) when the engine has no
    information_schema; keys are then inferred from data."""
    info = information_schema or f"{catalog}.information_schema"
    schema_list = ", ".join(f"'{s}'" for s in schemas)
    given_columns = columns
    columns = given_columns if given_columns is not None else run_sql(
        f"SELECT table_schema, table_name, column_name, data_type, is_nullable, numeric_precision, numeric_scale, ordinal_position "
        f"FROM {info}.columns WHERE table_schema IN ({schema_list}) ORDER BY table_schema, table_name, ordinal_position"
    )
    tables_meta: dict[str, dict[str, Any]] = {}
    column_comments: dict[tuple[str, str], str] = {}
    if given_columns is not None:
        info = None
    try:  # comments are optional and named differently across engines
        if info is None:
            raise LookupError("no information_schema")
        tables_meta = {
            f"{r['table_schema']}.{r['table_name']}": r
            for r in run_sql(f"SELECT table_schema, table_name, comment FROM {info}.tables WHERE table_schema IN ({schema_list})")
        }
        column_comments = {
            (f"{r['table_schema']}.{r['table_name']}", r["column_name"]): r["comment"]
            for r in run_sql(f"SELECT table_schema, table_name, column_name, comment FROM {info}.columns WHERE table_schema IN ({schema_list})")
            if r.get("comment")
        }
    except Exception:  # noqa: BLE001
        pass
    try:
        if info is None:
            raise LookupError("no information_schema")
        keys = run_sql(
            f"SELECT tc.table_schema, tc.table_name, tc.constraint_name, tc.constraint_type, kcu.column_name, kcu.ordinal_position "
            f"FROM {info}.table_constraints tc "
            f"JOIN {info}.key_column_usage kcu "
            f"ON tc.constraint_catalog = kcu.constraint_catalog AND tc.constraint_schema = kcu.constraint_schema AND tc.constraint_name = kcu.constraint_name "
            f"WHERE tc.table_schema IN ({schema_list}) AND tc.constraint_type IN ('PRIMARY KEY', 'FOREIGN KEY') ORDER BY kcu.ordinal_position"
        )
        references = run_sql(
            f"SELECT rc.constraint_name, ccu.table_schema, ccu.table_name, ccu.column_name "
            f"FROM {info}.referential_constraints rc "
            f"JOIN {info}.constraint_column_usage ccu ON rc.unique_constraint_name = ccu.constraint_name "
            f"WHERE rc.constraint_schema IN ({schema_list})"
        )
    except Exception:  # noqa: BLE001 - engines without constraint metadata still yield a usable spec
        keys, references = [], []

    tables: dict[str, dict[str, Any]] = {}
    for row in columns:
        table_name = f"{row['table_schema']}.{row['table_name']}"
        table = tables.setdefault(table_name, {"name": table_name, "columns": []})
        meta = tables_meta.get(table_name, {})
        if meta.get("comment"):
            table["description"] = meta["comment"]
        column = {
            "name": row["column_name"],
            "type": _column_type(row["data_type"], row.get("numeric_precision"), row.get("numeric_scale")),
            "nullable": str(row.get("is_nullable", "YES")).upper() != "NO",
        }
        if column_comments.get((table_name, row["column_name"])):
            column["description"] = column_comments[(table_name, row["column_name"])]
        table["columns"].append(column)

    referenced = {}
    for ref in references:
        referenced.setdefault(ref["constraint_name"], []).append(ref)
    foreign: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for key in keys:
        table_name = f"{key['table_schema']}.{key['table_name']}"
        if table_name not in tables:
            continue
        if key["constraint_type"] == "PRIMARY KEY":
            tables[table_name].setdefault("primary_key", []).append(key["column_name"])
        else:
            foreign.setdefault((table_name, key["constraint_name"]), []).append(key)
    for (table_name, constraint), parts in foreign.items():
        targets = referenced.get(constraint, [])
        if targets:
            tables[table_name].setdefault("foreign_keys", []).append({
                "columns": [p["column_name"] for p in parts],
                "references_table": f"{targets[0]['table_schema']}.{targets[0]['table_name']}",
                "references_columns": [t["column_name"] for t in targets],
            })

    if infer_keys_from_data:
        q = identifier_quote

        def unique(table_name: str, column: str) -> bool:
            stats = run_sql(
                f"SELECT count(*) AS n, count(DISTINCT {q}{column}{q}) AS d, count({q}{column}{q}) AS nn FROM {catalog}.{table_name}"
            )[0]
            return int(stats["n"]) > 0 and int(stats["d"]) == int(stats["n"]) == int(stats["nn"])

        def related(column: str, table_name: str) -> bool:
            """The id names the table's own noun: resource_id for network_resource, offer_id for product_offering."""
            stem, short = column.lower()[:-3], table_name.split(".")[-1].lower()
            return bool(stem) and short.split("_")[-1].startswith(stem.split("_")[-1]) and (stem in short or "_" not in stem)

        frequency: dict[str, int] = {}
        for table in tables.values():
            for column in table["columns"]:
                frequency[column["name"]] = frequency.get(column["name"], 0) + 1

        # Pass 1: an id named after its table (invoice_id in customer_invoice).
        for table_name, table in tables.items():
            if table.get("primary_key"):
                continue
            ids = [c["name"] for c in table["columns"] if c["name"].lower().endswith("_id") and not is_generic_id(c["name"])]
            for candidate in sorted((c for c in ids if related(c, table_name)), key=lambda c: -len(c)):
                if unique(table_name, candidate):
                    table["primary_key"] = [candidate]
                    table["primary_key_inferred"] = True
                    break
        primary = {t["primary_key"][0] for t in tables.values() if len(t.get("primary_key", [])) == 1}
        row_count: dict[str, int] = {}

        def rows_in(table_name: str) -> int:
            if table_name not in row_count:
                row_count[table_name] = int(run_sql(f"SELECT count(*) AS n FROM {catalog}.{table_name}")[0]["n"])
            return row_count[table_name]

        def references_bigger_table(table_name: str, column: str) -> bool:
            """True when the column's values sit inside a larger table's unique column of the same name."""
            for other_name, other in tables.items():
                if other_name == table_name or column not in {c["name"] for c in other["columns"]}:
                    continue
                if rows_in(other_name) <= rows_in(table_name) or not unique(other_name, column):
                    continue
                share = run_sql(
                    f"SELECT avg(CASE WHEN p.{q}{column}{q} IS NULL THEN 0.0 ELSE 1.0 END) AS share "
                    f"FROM (SELECT DISTINCT {q}{column}{q} FROM {catalog}.{table_name}) c "
                    f"LEFT JOIN (SELECT DISTINCT {q}{column}{q} FROM {catalog}.{other_name}) p ON c.{q}{column}{q} = p.{q}{column}{q}"
                )[0]["share"]
                if share is not None and float(share) >= 0.9:
                    return True
            return False

        # Pass 2: a remaining table's own unique id. Ids found in a larger table are references
        # (account_id in churn events); ids that share no values are the table's own key
        # (invoice_id in opening receivables). Rarer names are tried first.
        for table_name, table in tables.items():
            if table.get("primary_key"):
                continue
            ids = [c["name"] for c in table["columns"] if c["name"].lower().endswith("_id")]
            for candidate in sorted(ids, key=lambda c: (is_generic_id(c), frequency[c], c)):
                if unique(table_name, candidate) and not references_bigger_table(table_name, candidate):
                    table["primary_key"] = [candidate]
                    table["primary_key_inferred"] = True
                    break
        # Alternate keys: an entity id that is nobody's primary key (account_id) belongs to the
        # largest table where it is unique, which is its master table.
        primary = {t["primary_key"][0] for t in tables.values() if len(t.get("primary_key", [])) == 1}
        unique_in: dict[str, list[tuple[int, str]]] = {}
        for table_name, table in tables.items():
            for column in table["columns"]:
                name_ = column["name"]
                if not name_.lower().endswith("_id") or name_ in primary or is_generic_id(name_) or name_ in table.get("primary_key", []):
                    continue
                if unique(table_name, name_):
                    unique_in.setdefault(name_, []).append((rows_in(table_name), table_name))
        for name_, owners_ in unique_in.items():
            rows, owner = max(owners_)
            tables[owner].setdefault("unique_keys", []).append([name_])

    spec_tables = []
    for table in tables.values():
        inferred = table.pop("primary_key_inferred", False)
        if inferred:
            table["description"] = (table.get("description", "") + " (primary key inferred from data)").strip()
        spec_tables.append(table)
    return {
        "spec_version": "1.0",
        "name": name,
        "description": description,
        "source": {"kind": "catalog", "reference": f"{catalog}: {', '.join(schemas)}"},
        "tables": spec_tables,
        "rules": [],
    }


def spec_from_spark_catalog(spark, run_sql: Callable[[str], list[dict[str, Any]]], *, databases: list[str], name: str,
                            description: str = "", infer_keys_from_data: bool = True) -> dict[str, Any]:
    """Spec from persistent tables and views in the requested Spark databases.

    Session temporary views can appear in every database listing but do not belong
    to those databases. Exclude them before qualifying names or inferring keys.
    """
    columns = []
    for database in databases:
        for table in spark.catalog.listTables(database):
            if table.isTemporary:
                continue
            for position, column in enumerate(spark.catalog.listColumns(f"{database}.{table.name}"), start=1):
                data_type = column.dataType.upper()
                precision = scale = None
                if data_type.startswith("DECIMAL("):
                    precision, scale = (int(x) for x in data_type[8:-1].split(","))
                    data_type = "DECIMAL"
                columns.append({"table_schema": database, "table_name": table.name, "column_name": column.name,
                                "data_type": data_type, "is_nullable": "YES" if column.nullable else "NO",
                                "numeric_precision": precision, "numeric_scale": scale, "ordinal_position": position})
    return spec_from_catalog(run_sql, catalog="spark_catalog", schemas=databases, name=name, description=description,
                             infer_keys_from_data=infer_keys_from_data, columns=columns)
