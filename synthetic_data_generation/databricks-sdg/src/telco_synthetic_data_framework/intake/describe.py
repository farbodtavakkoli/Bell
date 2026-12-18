"""Build a schema spec from a plain-English description, with any chat model.

Two steps keep each reply small, so large schemas work and slow endpoints do not time out:
1. an outline: tables, grain, primary keys and relationships;
2. one call per table for its columns (run in parallel).
Roles and in-row ordering are left to ``complete_spec``. The assembled spec is validated;
tables with problems are redrafted with the errors, up to three attempts. A person reviews
the result before generation.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from typing import Any

from ..llm import ChatModel, parse_json
from ..spec import align_foreign_key_types, complete_spec, validate_spec


SYSTEM = (
    "You are a telecom data architect designing the operational data model of a telecom operator. "
    "Use realistic table and column names, as a real OSS/BSS estate would. Return JSON only."
)


def _outline_messages(description: str, errors: list[str] | None) -> list[dict[str, str]]:
    user = f"""Description of the operator and its data:
{description}

List the tables this operator's systems would hold. Return JSON:
{{"tables": [{{"name": "domain.table", "description": "...", "grain": "one row per ...",
  "primary_key": ["..."], "references": [{{"column": "...", "table": "domain.table", "table_column": "..."}}]}}]}}

Rules: names are lower_snake_case and schema-qualified (crm.household, billing.invoice). Every table has a
primary key. Every relationship between tables appears in "references", and each referenced table is in the list."""
    if errors:
        user += "\n\nFix these problems from your previous outline:\n- " + "\n- ".join(errors[:30])
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def _columns_messages(description: str, outline: dict[str, Any], table: dict[str, Any], errors: list[str] | None) -> list[dict[str, str]]:
    others = "\n".join(f"- {t['name']}: {t.get('grain', '')} (key {', '.join(t['primary_key'])})" for t in outline["tables"])
    needed = sorted(set(table["primary_key"]) | {r["column"] for r in table.get("references", [])})
    user = f"""Operator: {description}

All tables:
{others}

Write the columns of {table['name']} ({table.get('grain', '')}). It must include these columns: {', '.join(needed)}.
Return JSON: {{"columns": [{{"name": "...", "type": "string|int|long|double|boolean|date|timestamp|decimal(p,s)",
  "nullable": true|false, "description": "...", "allowed_values": [...] (only for status/type/channel/reason columns),
  "minimum": n (optional), "unit": "USD|GB|minutes|..." (optional)}}]}}

Include the timestamps a real system records (created, start, end, resolved), amounts with decimal types,
and status columns with their allowed values. 6 to 18 columns."""
    if errors:
        user += "\n\nFix these problems from your previous columns:\n- " + "\n- ".join(errors[:20])
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def _outline_errors(outline: Any) -> list[str]:
    if not isinstance(outline, dict) or not isinstance(outline.get("tables"), list) or not outline["tables"]:
        return ["return an object with a non-empty 'tables' list"]
    names = {t.get("name") for t in outline["tables"]}
    errors = []
    for t in outline["tables"]:
        if not t.get("name") or not t.get("primary_key"):
            errors.append(f"table {t.get('name')!r} needs a name and a primary key")
        for r in t.get("references", []):
            if r.get("table") not in names:
                errors.append(f"{t.get('name')} references {r.get('table')}, which is not in the list")
    return errors


def spec_from_description(description: str, *, name: str, chat: ChatModel, attempts: int = 3, parallelism: int = 6) -> dict[str, Any]:
    errors: list[str] | None = None
    outline: dict[str, Any] = {}
    for _ in range(attempts):
        try:
            outline = parse_json(chat(_outline_messages(description, errors), max_tokens=6000))
        except Exception as failure:  # noqa: BLE001
            errors = [f"reply was not valid JSON: {failure}"]
            continue
        errors = _outline_errors(outline)
        if not errors:
            break
    if errors:
        raise ValueError("Could not produce a valid outline: " + json.dumps(errors))

    def draft(table: dict[str, Any], table_errors: list[str] | None = None) -> list[dict[str, Any]]:
        reply = parse_json(chat(_columns_messages(description, outline, table, table_errors), max_tokens=4000))
        return reply["columns"] if isinstance(reply, dict) else reply

    with ThreadPoolExecutor(max_workers=parallelism) as pool:
        columns = list(pool.map(draft, outline["tables"]))

    def assemble() -> dict[str, Any]:
        tables = []
        for table, cols in zip(outline["tables"], columns):
            entry = {
                "name": table["name"],
                "description": table.get("description", ""),
                "grain": table.get("grain", ""),
                "primary_key": table["primary_key"],
                "columns": [{k: v for k, v in c.items() if k in {"name", "type", "nullable", "description", "allowed_values", "minimum", "maximum", "unit"}} for c in cols],
            }
            fks = [{"columns": [r["column"]], "references_table": r["table"], "references_columns": [r.get("table_column") or r["column"]]}
                   for r in table.get("references", [])]
            if fks:
                entry["foreign_keys"] = fks
            tables.append(entry)
        return {"spec_version": "1.0", "name": name, "description": description.strip()[:2000],
                "source": {"kind": "description", "reference": description.strip()[:200]}, "tables": tables, "rules": []}

    for _ in range(attempts):
        # The model invents column types; a reference takes its key's type.
        spec = align_foreign_key_types(assemble())
        problems = validate_spec(spec)
        if not problems:
            completed = complete_spec(spec)
            problems = validate_spec(completed)
            if not problems:
                return completed
        bad = {i for i, table in enumerate(outline["tables"]) if any(p.startswith(table["name"]) or f"tables/{i}/" in p for p in problems)}
        if not bad:
            break
        for i in bad:
            table_problems = [p for p in problems if p.startswith(outline["tables"][i]["name"]) or f"tables/{i}/" in p]
            columns[i] = draft(outline["tables"][i], table_problems)
    raise ValueError("Could not produce a valid spec: " + json.dumps(problems[:20]))
