"""Where spec tables live on an engine.

A spec names tables ``domain.table``. On Databricks they go either to one schema per domain
(``catalog.domain.table``) or, when the user can only write to one schema, into that schema as
``catalog.schema.domain__table``.
"""

from __future__ import annotations

from typing import Any, Callable


def databricks_ref(catalog: str, table_schema: str = "") -> Callable[[str], str]:
    if table_schema:
        return lambda name: f"{catalog}.{table_schema}.{name.replace('.', '__')}"
    return lambda name: f"{catalog}.{name}" if "." in name else f"{catalog}.default.{name}"


def schemas_to_create(spec: dict[str, Any], catalog: str, table_schema: str = "") -> list[str]:
    if table_schema:
        return [f"{catalog}.{table_schema}"]
    return sorted({f"{catalog}.{t['name'].split('.')[0] if '.' in t['name'] else 'default'}" for t in spec["tables"]})
