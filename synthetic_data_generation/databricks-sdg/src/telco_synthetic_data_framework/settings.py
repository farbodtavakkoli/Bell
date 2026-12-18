"""Settings fitted to the operator, drafted by an LLM from the description, reviewed before use.

The defaults are sized for a consumer operator. ``draft_settings`` asks a chat model to propose,
from the operator description and the schema, the settings that fit this operator instead:
behaviour parameters, benchmark ranges, column values, weights and limits, and effects. Every
item carries a reason. ``validate_proposal`` drops what does not fit the spec, the binding or the
parameter it names; ``apply_settings`` writes a reviewed proposal into the spec and binding.
Nothing is applied without that step.
"""

from __future__ import annotations

import copy
import json
from typing import Any

from .benchmarks import DEFAULT_RANGES
from .effects import validate_effects
from .llm import ChatModel, parse_json
from .packs import DEFAULT_PARAMETERS
from .parameter_help import PARAMETER_HELP
from .spec import table_index

SYSTEM = ("You are a senior telecom data designer. You fit a synthetic data generator to a specific operator so its "
          "data looks like that operator's real data. Return JSON only.")

WORLD_HELP = {
    "churn_share": (0.06, 0.0, 1.0, "share of customers who leave per 90 days, before segment and tenure multipliers"),
    "net_growth_share": (0.01, -0.2, 0.5, "customers added per 90 days beyond replacing those who leave"),
    "history_years": (6.0, 0.5, 20.0, "years of history before the window for long-lived entities"),
}

EFFECTS_HELP = """Effects (cause and effect between tables):
- follow_up: {"type": "follow_up", "from": table, "to": table, "where": {column: [values]}, "share": 0-1,
  "after_hours": [low, high], "preset": {column: value}}. Rows of `from` cause rows in `to` (a fault ticket leads to a
  field visit). If `to` references `from`, the new row links to its source; otherwise it goes to the parent rows related
  to the source (an outage reaches each customer on the element, `share` per customer, typically 0.01-0.05).
  Optional "via": ["table.foreign_key_column", ...] traces an explicit connected path in either direction,
  including bridge tables. It must end at the target's parent (its world volume's per). Only relationships
  valid at the source event time count; each distinct endpoint is sampled once, and an unmatched path adds no rows.
- scale: {"type": "scale", "table": t, "column": c, "by": "other_table.column", "exponent": 0.3-1}. A numeric column
  grows with a related row's number (usage with plan speed)."""


def _by_ok(by: Any) -> bool:
    """A ranges or weights_by category: a column or path, or two of them."""
    return isinstance(by, str) or (isinstance(by, list) and len(by) == 2 and all(isinstance(b, str) for b in by))


COLUMN_SETTING_KEYS = ("allowed_values", "value_weights", "minimum", "maximum", "null_share", "null_when", "ranges",
                       "weights_by", "offset", "set_when", "target_when")


def characteristic_tables(spec: dict[str, Any]) -> list[str]:
    """Definition tables of name/value characteristics: a name column and a value type or allowed
    values column, under a specification (product_spec_characteristic)."""
    found = []
    for table in spec["tables"]:
        names = {c["name"].lower() for c in table["columns"]}
        has_name = any(c.get("role") == "name" for c in table["columns"]) or "name" in names
        describes = "value_type" in names or "allowed_values" in names or "characteristic" in table["name"].lower()
        under_spec = any("spec" in fk["references_table"].split(".")[-1] for fk in table.get("foreign_keys", []))
        if has_name and describes and under_spec:
            found.append(table["name"])
    return found


def free_text_columns(spec: dict[str, Any]) -> list[str]:
    """Text columns the generator has no rule for: they get placeholders (notes-123) unless a
    setting describes them."""
    from .generate import VOCABULARY, _is_dependent_text, _stem, _text_value
    from datetime import datetime
    from .generate import KeyedRandom
    rng, out = KeyedRandom(0), []
    definitions = set(characteristic_tables(spec))
    for table in spec["tables"]:
        keys = set(table.get("primary_key", [])) | {c for fk in table.get("foreign_keys", []) for c in fk["columns"]}
        values_of_definition = any(fk["references_table"] in definitions for fk in table.get("foreign_keys", []))
        for c in table["columns"]:
            if c["type"] != "string" or c["name"] in keys or c.get("allowed_values") or c.get("role", "other") != "other":
                continue
            stem = _stem(c["name"])
            if VOCABULARY.get(stem) or VOCABULARY.get(stem.split("_")[-1]) or _is_dependent_text(c["name"]) \
                    or _text_value(c["name"], datetime(2026, 1, 1), rng, "probe") is not None:
                continue
            if table["name"] in definitions or values_of_definition:
                continue  # set through the table's characteristics
            found = f"{table['name']}.{c['name']}"
            out.append(found)
    return out


def _schema_summary(spec: dict[str, Any], binding: dict[str, Any] | None) -> str:
    concepts = {v["table"]: k for k, v in (binding or {}).get("concepts", {}).items()}
    lines = []
    for table in spec["tables"]:
        head = f"{table['name']}" + (f" [{concepts[table['name']]}]" if table["name"] in concepts else "")
        if table.get("description") or table.get("grain"):
            head += f": {table.get('grain') or table.get('description')}"
        lines.append(head)
        for c in table["columns"]:
            extra = []
            if c.get("allowed_values"):
                extra.append(f"values {c['allowed_values']}")
            if "minimum" in c or "maximum" in c:
                extra.append(f"range {c.get('minimum', '')}..{c.get('maximum', '')}")
            lines.append(f"  {c['name']} {c['type']} {c.get('role', '')}" + (f" ({'; '.join(extra)})" if extra else ""))
    return "\n".join(lines)


def settings_messages(spec: dict[str, Any], binding: dict[str, Any] | None, world: dict[str, Any] | None) -> list[dict[str, str]]:
    parameters = "\n".join(f"- {name} = {json.dumps(DEFAULT_PARAMETERS[name])}: {PARAMETER_HELP.get(name, '')}"
                           for name in sorted(DEFAULT_PARAMETERS))
    ranges = "\n".join(f"- {name}: {low} to {high}" for name, (low, high) in DEFAULT_RANGES.items())
    world_lines = "\n".join(f"- {name} = {default} ({low} to {high}): {meaning}" for name, (default, low, high, meaning) in WORLD_HELP.items())
    scale = ""
    if world:
        scale = f"The generated world holds {world.get('customers')} customers from {world.get('start')} to {world.get('end')}; " \
                "it is a sample of the operator, so fit rates, prices and mixes, not totals.\n"
    user = f"""Operator description:
{spec.get('description') or spec['name']}
{scale}
Schema (table [bound concept]: grain; columns: name type role (allowed values; range)):
{_schema_summary(spec, binding)}

Behaviour parameters with their defaults (sized for a consumer mobile operator):
{parameters}

Benchmark ranges (defaults, consumer operator):
{ranges}

World settings (world.json) with defaults:
{world_lines}

{EFFECTS_HELP}

Characteristic tables (name/value pairs per specification). Give each a "characteristics" list, or the products
and services on it get no characteristics: {characteristic_tables(spec)}
Text columns with no rule (they would be filled with placeholders such as notes-123); give each allowed_values with
weights: {free_text_columns(spec)}

Column settings besides values and weights:
- null_share: share of rows where an optional column or reference is empty (a trade-in on a third of device plans: 0.65).
- null_when: {{column: [values]}}; empty on rows in those states (no arrival time on a failed visit).
- ranges: {{"by": column or "fk_column.column", "values": {{category: [low, high]}}}}; a number's range by category
  (SLA target by metric; a violation's measured value by its SLA's metric).
- weights_by: {{"by": column or "fk_column.column", "values": {{category: {{value: weight}}}}}}; value weights by category
  (a survey score's scale by survey type; a radio cell's band by technology). Not for status columns.
- offset: {{"from": time column, "minutes" | "hours" | "days": [low, high], "tail": {{"share": x, "minutes": [low, high]}}}};
  a time relative to another time of the row (an arrival around the slot start, some late).
- set_when / target_when on a reference to the same table: which rows have one and which they point at
  ({{"product_offering_id.offering_type": ["add_on"]}}).

Propose the settings that make this operator's data realistic. Change only what the description or common practice
for this kind of operator calls for; leave the rest at its default. Return JSON:
{{"parameters": {{name: value}},
 "world": {{churn_share | net_growth_share | history_years: value}},
 "benchmark_ranges": {{benchmark: [low, high]}},
 "columns": {{"schema.table.column": {{"allowed_values": [...], "value_weights": {{value: weight}}, "minimum": x, "maximum": y,
   "null_share": x, "null_when": {{...}}, "ranges": {{...}}, "weights_by": {{...}}, "offset": {{...}}, "set_when": {{...}},
   "target_when": {{...}}}}}},
 "characteristics": {{"schema.table": {{"by": "column of the specification", "items": [{{"name": n, "for": [by values],
   "value_type": t, "unit": u, "values": [...], "weights": [...], "ordered": true if values rise with price,
   "per_instance": true if each product picks its own}}]}}}},
 "effects": [...],
 "reasons": {{"parameters.name" | "benchmark_ranges.name" | "columns.schema.table.column" | "effects.0": "why, in one sentence"}}}}

Rules:
- A parameter value has the same shape as its default (a number, a list, or an object with the same keys).
- value_weights only for columns with allowed values (existing or proposed); weights are relative.
- allowed_values only for category or status columns, numeric columns that come in fixed tiers (speeds, terms), or
  code columns the description limits (the countries or regions served, the firms named); keep the column's type
  and length (two-letter country codes for CHAR(2)).
- Never change keys, types or relationships. Effects use the tables and columns above.
- Keep proposed benchmark ranges consistent with the parameters and world settings you propose (churn ranges with
  churn_share and the segment churn multipliers, bill ranges with prices and lines per customer).
- Every proposed item has a reason."""
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def _same_shape(default: Any, value: Any) -> bool:
    if isinstance(default, bool) or isinstance(value, bool):
        return isinstance(default, bool) and isinstance(value, bool)
    if isinstance(default, (int, float)):
        return isinstance(value, (int, float))
    if isinstance(default, list):
        return isinstance(value, list) and all(isinstance(v, (int, float)) == isinstance(default[0], (int, float)) for v in value) \
            if default else isinstance(value, list)
    if isinstance(default, dict):
        return isinstance(value, dict) and set(value) <= set(default) and all(_same_shape(default[k], v) for k, v in value.items())
    return type(default) is type(value)


def validate_proposal(spec: dict[str, Any], binding: dict[str, Any] | None,
                      proposal: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """The usable part of a proposal, and a message for every item dropped."""
    tables = table_index(spec)
    problems: list[str] = []
    clean: dict[str, Any] = {"parameters": {}, "world": {}, "benchmark_ranges": {}, "columns": {}, "effects": [],
                             "reasons": proposal.get("reasons", {})}
    for name, value in (proposal.get("world") or {}).items():
        if name not in WORLD_HELP:
            problems.append(f"world.{name}: not a world setting (use one of {', '.join(WORLD_HELP)})")
        elif not isinstance(value, (int, float)) or not WORLD_HELP[name][1] <= value <= WORLD_HELP[name][2]:
            problems.append(f"world.{name}: must be a number from {WORLD_HELP[name][1]} to {WORLD_HELP[name][2]}")
        else:
            clean["world"][name] = value
    for name, value in (proposal.get("parameters") or {}).items():
        if name not in DEFAULT_PARAMETERS:
            problems.append(f"parameters.{name}: not a parameter")
        elif not _same_shape(DEFAULT_PARAMETERS[name], value):
            problems.append(f"parameters.{name}: {json.dumps(value)[:80]} does not have the shape of its default {json.dumps(DEFAULT_PARAMETERS[name])[:80]}")
        else:
            clean["parameters"][name] = value
    for name, bounds in (proposal.get("benchmark_ranges") or {}).items():
        if name not in DEFAULT_RANGES:
            problems.append(f"benchmark_ranges.{name}: not a benchmark")
        elif not (isinstance(bounds, list) and len(bounds) == 2 and all(isinstance(b, (int, float)) for b in bounds) and bounds[0] < bounds[1]):
            problems.append(f"benchmark_ranges.{name}: must be [low, high] with low < high")
        else:
            clean["benchmark_ranges"][name] = bounds
    for path, settings in (proposal.get("columns") or {}).items():
        table_name, _, column_name = path.rpartition(".")
        column = next((c for c in tables.get(table_name, {}).get("columns", []) if c["name"] == column_name), None)
        if column is None:
            problems.append(f"columns.{path}: no such column")
            continue
        kept: dict[str, Any] = {}
        allowed = settings.get("allowed_values", column.get("allowed_values"))
        if "allowed_values" in settings:
            if not isinstance(settings["allowed_values"], list) or not settings["allowed_values"]:
                problems.append(f"columns.{path}.allowed_values: must be a non-empty list")
                allowed = column.get("allowed_values")
            elif column.get("role") in {"identifier", "foreign_key", "name", "email", "phone", "address", "geo", "text"}:
                problems.append(f"columns.{path}.allowed_values: not for a {column.get('role')} column")
                allowed = column.get("allowed_values")
            else:
                kept["allowed_values"] = settings["allowed_values"]
        if "value_weights" in settings:
            weights = settings["value_weights"]
            if not allowed:
                problems.append(f"columns.{path}.value_weights: the column has no allowed values")
            elif not isinstance(weights, dict) or not all(isinstance(w, (int, float)) and w >= 0 for w in weights.values()):
                problems.append(f"columns.{path}.value_weights: must map values to weights of 0 or more")
            else:
                unknown = [k for k in weights if k not in {str(v) for v in allowed}]
                if unknown:
                    problems.append(f"columns.{path}.value_weights: {unknown} are not allowed values")
                kept["value_weights"] = {k: v for k, v in weights.items() if k in {str(v) for v in allowed}}
        if "null_share" in settings:
            share = settings["null_share"]
            if isinstance(share, (int, float)) and 0 <= share <= 1 and column.get("nullable", True):
                kept["null_share"] = share
            else:
                problems.append(f"columns.{path}.null_share: a number from 0 to 1, for a nullable column")
        for key in ("null_when", "set_when", "target_when"):
            if key in settings:
                if isinstance(settings[key], dict) and all(isinstance(v, list) for v in settings[key].values()):
                    kept[key] = settings[key]
                else:
                    problems.append(f"columns.{path}.{key}: must map columns to lists of values")
        if "ranges" in settings:
            r = settings["ranges"]
            if isinstance(r, dict) and _by_ok(r.get("by")) and isinstance(r.get("values"), dict) and all(
                    isinstance(b, list) and len(b) == 2 and all(isinstance(x, (int, float)) for x in b) for b in r["values"].values()):
                kept["ranges"] = r
            else:
                problems.append(f"columns.{path}.ranges: must be {{\"by\": column, \"values\": {{category: [low, high]}}}}")
        if "weights_by" in settings:
            w = settings["weights_by"]
            if isinstance(w, dict) and _by_ok(w.get("by")) and isinstance(w.get("values"), dict) and all(
                    isinstance(m, dict) and m and all(isinstance(x, (int, float)) and x >= 0 for x in m.values()) for m in w["values"].values()):
                kept["weights_by"] = w
            else:
                problems.append(f"columns.{path}.weights_by: must be {{\"by\": column, \"values\": {{category: {{value: weight}}}}}}")
        if "offset" in settings:
            o = settings["offset"]
            units = [u for u in ("minutes", "hours", "days") if isinstance(o, dict) and u in o]
            if column["type"] in {"date", "timestamp"} and isinstance(o.get("from"), str) and len(units) == 1 and \
                    isinstance(o[units[0]], list) and len(o[units[0]]) == 2:
                kept["offset"] = o
            else:
                problems.append(f"columns.{path}.offset: must be {{\"from\": time column, \"minutes\" | \"hours\" | \"days\": [low, high]}}, for a time column")
        for bound in ("minimum", "maximum"):
            if bound in settings:
                if isinstance(settings[bound], (int, float)) and column["type"] not in {"string", "boolean", "date", "timestamp"}:
                    kept[bound] = settings[bound]
                else:
                    problems.append(f"columns.{path}.{bound}: only numbers, for numeric columns")
        if kept:
            clean["columns"][path] = kept
    clean["characteristics"] = {}
    for table_name, setting in (proposal.get("characteristics") or {}).items():
        if table_name not in tables:
            problems.append(f"characteristics.{table_name}: no such table")
        elif not isinstance(setting, dict) or not isinstance(setting.get("items"), list) or not all(
                isinstance(i, dict) and i.get("name") and isinstance(i.get("values"), list) and i["values"] for i in setting["items"]):
            problems.append(f"characteristics.{table_name}: needs items, each with a name and a list of values")
        else:
            clean["characteristics"][table_name] = setting
    trial = copy.deepcopy(binding or {"concepts": {}})
    for i, effect in enumerate(proposal.get("effects") or []):
        trial["effects"] = [effect]
        issues = validate_effects(spec, trial)
        if issues:
            problems += [f"effects.{i}: " + issue.split(": ", 1)[-1] for issue in issues]
        else:
            clean["effects"].append(effect)
    return clean, problems


def draft_settings(spec: dict[str, Any], binding: dict[str, Any] | None, world: dict[str, Any] | None,
                   chat: ChatModel) -> dict[str, Any]:
    """A validated proposal: {"proposal": {...}, "dropped": [messages]}."""
    messages = settings_messages(spec, binding, world)
    for attempt in range(3):
        reply = chat(messages, max_tokens=8000)
        try:
            proposal = parse_json(reply)
            break
        except ValueError as error:  # json.JSONDecodeError is a ValueError
            if attempt == 2:
                raise ValueError(f"the model did not return valid JSON after 3 attempts: {error}") from error
            messages = messages + [{"role": "assistant", "content": reply},
                                   {"role": "user", "content": f"That was not valid JSON ({error}). Return the whole JSON again, valid."}]
    clean, problems = validate_proposal(spec, binding, proposal)
    return {"proposal": clean, "dropped": problems}


def apply_settings(spec: dict[str, Any], binding: dict[str, Any], proposal: dict[str, Any],
                   world: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]:
    """The spec, binding and world (when given) with a reviewed proposal applied."""
    spec, binding, world = copy.deepcopy(spec), copy.deepcopy(binding), copy.deepcopy(world)
    if world is not None:
        world.update(proposal.get("world", {}))
    tables = table_index(spec)
    for path, settings in proposal.get("columns", {}).items():
        table_name, _, column_name = path.rpartition(".")
        column = next(c for c in tables[table_name]["columns"] if c["name"] == column_name)
        column.update(settings)
    for table_name, setting in proposal.get("characteristics", {}).items():
        tables[table_name]["characteristics"] = setting
    binding.setdefault("parameters", {}).update(proposal.get("parameters", {}))
    ranges = binding.setdefault("benchmark_ranges", {})
    ranges.update(proposal.get("benchmark_ranges", {}))
    effects = binding.setdefault("effects", [])
    for effect in proposal.get("effects", []):
        if effect not in effects:
            effects.append(effect)
    return spec, binding, world
