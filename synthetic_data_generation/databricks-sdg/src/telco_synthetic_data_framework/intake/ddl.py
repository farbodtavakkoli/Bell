"""Build a schema spec from CREATE TABLE statements in any dialect sqlglot reads."""

from __future__ import annotations

import re
from typing import Any

import sqlglot
from sqlglot import exp


_TYPE_MAP = {
    "VARCHAR": "string", "NVARCHAR": "string", "CHAR": "string", "NCHAR": "string", "TEXT": "string",
    "STRING": "string", "UUID": "string", "ENUM": "string",
    "INT": "int", "INTEGER": "int", "SMALLINT": "int", "TINYINT": "int", "MEDIUMINT": "int",
    "BIGINT": "long", "LONG": "long",
    "DOUBLE": "double", "FLOAT": "double", "REAL": "double",
    "BOOLEAN": "boolean", "BOOL": "boolean", "BIT": "boolean",
    "DATE": "date",
    "TIMESTAMP": "timestamp", "TIMESTAMPTZ": "timestamp", "TIMESTAMP_NTZ": "timestamp",
    "TIMESTAMPLTZ": "timestamp", "DATETIME": "timestamp", "DATETIME2": "timestamp",
}


def _column_type(data_type: exp.DataType) -> str:
    name = data_type.this.name if hasattr(data_type.this, "name") else str(data_type.this)
    name = name.upper()
    if name in {"DECIMAL", "NUMERIC", "NUMBER", "MONEY", "BIGDECIMAL"}:
        params = [p.this.this if isinstance(p, exp.DataTypeParam) else p for p in data_type.expressions]
        values = [int(str(p)) for p in params if str(p).isdigit()]
        precision, scale = (values + [18, 2])[:2] if values else (18, 2)
        return f"decimal({precision},{scale})"
    return _TYPE_MAP.get(name, "string")


def _literal(node: exp.Expression) -> Any:
    if isinstance(node, exp.Literal):
        return float(node.this) if not node.is_string and "." in node.this else (int(node.this) if not node.is_string else node.this)
    if isinstance(node, exp.Boolean):
        return node.this
    if isinstance(node, exp.Neg):
        value = _literal(node.this)
        return -value if isinstance(value, (int, float)) else value
    return node.sql()


def _apply_check(check: exp.Expression, columns: dict[str, dict[str, Any]]) -> None:
    """Turn simple CHECK constraints into allowed values and ranges."""
    for node in check.find_all(exp.In):
        if isinstance(node.this, exp.Column) and node.this.name in columns:
            columns[node.this.name]["allowed_values"] = [_literal(v) for v in node.expressions]
    for node in check.find_all(exp.GTE, exp.GT, exp.LTE, exp.LT):
        left, right = node.this, node.expression
        if isinstance(left, exp.Column) and left.name in columns and isinstance(right, (exp.Literal, exp.Neg)):
            value = _literal(right)
            if isinstance(value, (int, float)):
                key = "minimum" if isinstance(node, (exp.GTE, exp.GT)) else "maximum"
                columns[left.name][key] = value
    for node in check.find_all(exp.Between):
        if isinstance(node.this, exp.Column) and node.this.name in columns:
            low, high = _literal(node.args["low"]), _literal(node.args["high"])
            if isinstance(low, (int, float)) and isinstance(high, (int, float)):
                columns[node.this.name]["minimum"], columns[node.this.name]["maximum"] = low, high


def _table_name(table: exp.Table) -> str:
    return f"{table.db}.{table.name}" if table.db else table.name


def _unique_columns(constraint: exp.UniqueColumnConstraint) -> list[str]:
    target = constraint.this
    return [column.name for column in target.expressions] if isinstance(target, exp.Schema) else []


def _add_constraint(table: dict[str, Any], constraint: exp.Expression,
                    checks: list[exp.Expression] | None = None) -> None:
    """Apply a table constraint, including constraints added after CREATE TABLE."""
    if isinstance(constraint, exp.Constraint):
        for inner in constraint.expressions:
            _add_constraint(table, inner, checks)
    elif isinstance(constraint, exp.PrimaryKey):
        table["primary_key"] = [column.name for column in constraint.expressions]
        for column in table["columns"]:
            if column["name"] in table["primary_key"]:
                column["nullable"] = False
    elif isinstance(constraint, exp.UniqueColumnConstraint):
        keys = _unique_columns(constraint)
        if keys and keys not in table.setdefault("unique_keys", []):
            table["unique_keys"].append(keys)
    elif isinstance(constraint, exp.ForeignKey):
        reference = constraint.args.get("reference")
        target = reference.this if reference is not None else None
        if isinstance(target, exp.Schema):
            fk = {"columns": [column.name for column in constraint.expressions],
                  "references_table": _table_name(target.this),
                  "references_columns": [column.name for column in target.expressions]}
            if fk not in table.setdefault("foreign_keys", []):
                table["foreign_keys"].append(fk)
    elif isinstance(constraint, exp.CheckColumnConstraint):
        _apply_check(constraint.this, {column["name"]: column for column in table["columns"]})
        if checks is not None:
            checks.append(constraint.this)


def spec_from_ddl(ddl: str, *, name: str, dialect: str | None = None, description: str = "",
                  preserve_checks: bool = False) -> dict[str, Any]:
    """Parse tables, optionally retaining complete source CHECK predicates as hard rules."""
    tables: list[dict[str, Any]] = []
    table_checks: dict[str, list[exp.Expression]] = {}
    statements = sqlglot.parse(ddl, read=dialect)
    if preserve_checks:
        for statement in statements:
            if isinstance(statement, exp.Command) and re.match(
                    r"(?is)^\s*(?:CREATE|ALTER)\s+TABLE\b", statement.sql()):
                raise ValueError("Cannot preserve CHECK constraints from an unparsed table statement. "
                                 "Use supported CREATE TABLE or ALTER TABLE ADD CONSTRAINT syntax.")
    for statement in statements:
        if not isinstance(statement, exp.Create) or statement.args.get("kind", "").upper() != "TABLE":
            continue
        schema = statement.this
        if not isinstance(schema, exp.Schema):
            continue
        table_name = _table_name(schema.this)
        columns: dict[str, dict[str, Any]] = {}
        primary_key: list[str] = []
        foreign_keys: list[dict[str, Any]] = []
        unique_keys: list[list[str]] = []
        checks: list[exp.Expression] = []

        for item in schema.expressions:
            if isinstance(item, exp.ColumnDef):
                column = {"name": item.name, "type": _column_type(item.args["kind"]) if item.args.get("kind") else "string", "nullable": True}
                for constraint in item.args.get("constraints") or []:
                    kind = constraint.args.get("kind")
                    if isinstance(kind, exp.NotNullColumnConstraint) and not kind.args.get("allow_null"):
                        column["nullable"] = False
                    elif isinstance(kind, exp.PrimaryKeyColumnConstraint):
                        primary_key.append(item.name)
                        column["nullable"] = False
                    elif isinstance(kind, exp.UniqueColumnConstraint):
                        unique_keys.append([item.name])
                    elif isinstance(kind, exp.CommentColumnConstraint):
                        column["description"] = kind.this.this if isinstance(kind.this, exp.Literal) else kind.this.sql()
                    elif isinstance(kind, exp.CheckColumnConstraint):
                        checks.append(kind.this)
                    elif isinstance(kind, exp.Reference):
                        target = kind.this
                        if isinstance(target, exp.Schema):
                            foreign_keys.append({
                                "columns": [item.name],
                                "references_table": _table_name(target.this),
                                "references_columns": [c.name for c in target.expressions] or [item.name],
                            })
                columns[item.name] = column
            elif isinstance(item, exp.PrimaryKey):
                primary_key = [c.name for c in item.expressions]
            elif isinstance(item, exp.ForeignKey):
                reference = item.args.get("reference")
                target = reference.this if reference is not None else None
                if isinstance(target, exp.Schema):
                    foreign_keys.append({
                        "columns": [c.name for c in item.expressions],
                        "references_table": _table_name(target.this),
                        "references_columns": [c.name for c in target.expressions],
                    })
            elif isinstance(item, exp.Constraint):
                for inner in item.expressions:
                    if isinstance(inner, exp.PrimaryKey):
                        primary_key = [c.name for c in inner.expressions]
                    elif isinstance(inner, exp.ForeignKey):
                        reference = inner.args.get("reference")
                        target = reference.this if reference is not None else None
                        if isinstance(target, exp.Schema):
                            foreign_keys.append({
                                "columns": [c.name for c in inner.expressions],
                                "references_table": _table_name(target.this),
                                "references_columns": [c.name for c in target.expressions],
                            })
                    elif isinstance(inner, exp.CheckColumnConstraint):
                        checks.append(inner.this)
                    elif isinstance(inner, exp.UniqueColumnConstraint):
                        unique_keys.append(_unique_columns(inner))
            elif isinstance(item, exp.CheckColumnConstraint):
                checks.append(item.this)
            elif isinstance(item, exp.UniqueColumnConstraint):
                unique_keys.append(_unique_columns(item))

        for key in primary_key:
            if key in columns:
                columns[key]["nullable"] = False
        for check in checks:
            _apply_check(check, columns)

        table: dict[str, Any] = {"name": table_name, "columns": list(columns.values())}
        comment = next((p for p in (statement.args.get("properties") or exp.Properties()).expressions
                        if isinstance(p, exp.SchemaCommentProperty)), None)
        if comment is not None:
            table["description"] = comment.this.this if isinstance(comment.this, exp.Literal) else comment.this.sql()
        if primary_key:
            table["primary_key"] = primary_key
        if foreign_keys:
            table["foreign_keys"] = foreign_keys
        if unique_keys:
            table["unique_keys"] = [list(key) for key in dict.fromkeys(tuple(k) for k in unique_keys if k)]
        tables.append(table)
        table_checks[table_name] = checks

    if not tables:
        raise ValueError("No CREATE TABLE statements found")
    by_name = {table["name"]: table for table in tables}
    for statement in statements:
        if isinstance(statement, exp.Alter) and statement.args.get("kind", "").upper() == "TABLE":
            table = by_name.get(_table_name(statement.this))
            if table is not None:
                for action in statement.args.get("actions") or []:
                    if isinstance(action, exp.AddConstraint):
                        for constraint in action.expressions:
                            _add_constraint(table, constraint,
                                            table_checks[table["name"]] if preserve_checks else None)
        elif isinstance(statement, exp.Create) and statement.args.get("kind", "").upper() == "INDEX" and statement.args.get("unique"):
            index = statement.this
            if not isinstance(index, exp.Index):
                continue
            table = by_name.get(_table_name(index.args["table"]))
            params = index.args.get("params")
            if table is None or params is None or params.args.get("where"):
                continue  # Partial indexes are not whole-table unique keys.
            expressions = [item.this if isinstance(item, exp.Ordered) else item for item in params.args.get("columns") or []]
            if expressions and all(isinstance(item, exp.Column) for item in expressions):
                keys = [item.name for item in expressions]
                if keys not in table.setdefault("unique_keys", []):
                    table["unique_keys"].append(keys)
    rules = []
    if preserve_checks:
        for table in tables:
            for index, check in enumerate(table_checks[table["name"]]):
                predicate = check.sql(dialect="spark", unsupported_level=sqlglot.ErrorLevel.RAISE)
                rules.append({
                    "rule_id": f"source_check.{table['name']}.{index}",
                    "description": f"Source CHECK on {table['name']}: {predicate}",
                    "sql": f"SELECT * FROM {{table:{table['name']}}} WHERE NOT ({predicate})",
                    "approved": True,
                    "severity": "hard",
                })
    return {
        "spec_version": "1.0",
        "name": name,
        "description": description,
        "source": {"kind": "ddl", "reference": f"{len(tables)} CREATE TABLE statements"},
        "tables": tables,
        "rules": rules,
    }
