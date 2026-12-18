"""Compile plain-English business rules into SQL checks with any chat model.

Each rule becomes a SELECT that returns the violating rows, written against the spec's
tables as {table:schema.name} placeholders so it runs on any engine. Compiled rules are
saved unapproved; a person approves each once, and only approved rules run as checks.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable

from .llm import ChatModel, parse_json


def _schema_text(spec: dict[str, Any]) -> str:
    lines = []
    for table in spec["tables"]:
        columns = ", ".join(f"{c['name']} {c['type']}" for c in table["columns"])
        lines.append(f"- {{table:{table['name']}}}: {columns}")
    return "\n".join(lines)


def compile_rule(rule: dict[str, Any], spec: dict[str, Any], chat: ChatModel, *, validate: Callable[[str], str | None] | None = None,
                 attempts: int = 3) -> dict[str, Any]:
    """Return the rule with ``sql`` filled in and ``approved`` false.

    ``validate(sql)`` may run the query (for example with LIMIT 0) and return an error message.
    """
    error = None
    sql = None
    for _ in range(attempts):
        user = (
            f"Tables (use the {{table:...}} placeholders exactly):\n{_schema_text(spec)}\n\n"
            f"Rule: {rule['description']}\n\n"
            'Write one ANSI SQL SELECT that returns the rows that VIOLATE the rule. Return JSON: {"sql": "..."}'
        )
        if error:
            user += f"\n\nYour previous SQL failed:\n{sql}\nError: {error}\nFix it."
        reply = chat([
            {"role": "system", "content": "You write precise data-quality SQL for telecom data. Return JSON only."},
            {"role": "user", "content": user},
        ], max_tokens=2000)
        try:
            sql = str(parse_json(reply)["sql"]).strip().rstrip(";")
        except Exception as failure:  # noqa: BLE001
            error = f"unparseable reply: {failure}"
            continue
        if not re.match(r"(?is)^\s*(select|with)\b", sql):
            error = "must be a single SELECT or WITH query"
            continue
        unknown = sorted(set(re.findall(r"\{table:([\w.]+)\}", sql)) - {t["name"] for t in spec["tables"]})
        if unknown:
            error = f"unknown tables {unknown}"
            continue
        error = validate(sql) if validate else None
        if error is None:
            return {**rule, "sql": sql, "approved": False}
    raise ValueError(f"Could not compile rule {rule['rule_id']}: {error}")


def compile_rules(spec: dict[str, Any], chat: ChatModel, **kwargs: Any) -> dict[str, Any]:
    """Compile every rule that has no SQL yet; leave written and approved rules alone."""
    rules = [rule if rule.get("sql") else compile_rule(rule, spec, chat, **kwargs) for rule in spec.get("rules", [])]
    return {**spec, "rules": rules}
