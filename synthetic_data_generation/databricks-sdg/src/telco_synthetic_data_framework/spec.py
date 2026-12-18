"""Load, validate and complete a schema spec.

Every intake path (DDL, catalog, description) produces the same spec. ``complete_spec`` fills
in what can be inferred safely: column roles from names and types, foreign keys from name
matching, and temporal order between paired time columns. Inferred items are marked so a
reviewer can see what was declared and what was guessed.
"""

from __future__ import annotations

import copy
from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Any

import jsonschema


SPEC_SCHEMA_PATH = Path(__file__).resolve().parent / "schema_spec.schema.json"

# Name patterns for role inference, checked in order. The first match wins.
_ROLE_PATTERNS: list[tuple[str, str]] = [
    # Pipeline times (when a record was ingested or loaded) are not business events.
    (r"(^|_)(ingest|ingested|loaded|load|processed|snapshot|extracted)(_at|_ts|_time|_date)?$", "ingested_at"),
    (r"(^|_)(created|creation|opened|registered|registration|signup|joined|issued|placed|submitted|submission|ordered|requested|raised|logged|reported|signed|received)(_at|_ts|_time|_date|_on)$", "created_at"),
    (r"(^|_)(start|started|activated|activation|begin|began|launched|commissioned|commissioning|installed|installation|arrived|arrival|connected|connection|onboarded|provisioned|in_service|live|detected|effective_from|valid_from|available_from|first_contract|contract_start|since|sold_from|offered_from)(_at|_ts|_time|_date|_on)?$", "start_time"),
    (r"(^|_)(end|ended|closed|closure|resolved|resolution|terminated|termination|cancelled|canceled|cancellation|retired|retirement|decommissioned|decommissioning|completed|completion|finished|restored|restoration|cleared|returned|fulfilled|fulfilment|fulfillment|disconnected|disconnection|deactivated|deactivation|offboarded|ceased|churned|delivered|effective_to|valid_to|available_to|valid_until|available_until|sold_until|offered_until|withdrawn|discontinued|expires?|expired|expiry|expiration)(_at|_ts|_time|_date|_on)?$", "end_time"),
    (r"(_at|_ts|_time|_timestamp)$", "event_time"),
    (r"(_date|^date)$", "event_date"),
    (r"(amount|price|charge|cost|balance|revenue|fee|credit|arpu|value)(_[a-z]+)?$", "amount"),
    (r"(^|_)(qty|quantity|units|count|volume)$", "quantity"),
    (r"(_rate|_pct|_percent|_share|_ratio)$", "rate"),
    (r"(duration|minutes|seconds|hours|_secs|_mins)$", "duration"),
    (r"(_gb|_mb|_kb|_bytes|_gbps|_mbps|_kbps|_ms|_dbm|_pct_util)$", "measure"),
    (r"(^|_)(status|state)$", "status"),
    (r"(^|_)(is|has)_", "flag"),
    (r"(email)", "email"),
    (r"(phone|msisdn|mobile_number)", "phone"),
    (r"(address|street|postcode|zip)", "address"),
    (r"(latitude|longitude|^lat$|^lon$|geo)", "geo"),
    (r"(^|_)(name|first_name|last_name)$", "name"),
    (r"(type|category|segment|tier|class|channel|reason|region|plan)(_code|_name)?$", "category"),
]

# (earlier, later) name stems that imply ordering within one row, beyond the role pairs.
_ORDERED_NAMES = [("period_start", "period_end"), ("issued", "due"), ("ordered", "delivered"), ("opened", "first_response"), ("requested", "completed")]

# (earlier, later) role pairs that imply ordering within one row.
_ORDERED_ROLES = [("created_at", "start_time"), ("created_at", "end_time"), ("start_time", "end_time"), ("created_at", "event_time"),
                  ("created_at", "planned_end"), ("start_time", "planned_end")]


def _type_family(column_type: str) -> str:
    if column_type in {"int", "long"}:
        return "integer"
    if column_type.startswith("decimal") or column_type == "double":
        return "number"
    return column_type


def align_foreign_key_types(spec: dict[str, Any]) -> dict[str, Any]:
    """Give each foreign key column the type of the key it references (for drafted specs)."""
    aligned = copy.deepcopy(spec)
    tables = {t["name"]: t for t in aligned["tables"]}
    for table in aligned["tables"]:
        columns = {c["name"]: c for c in table["columns"]}
        for fk in table.get("foreign_keys", []):
            target = tables.get(fk["references_table"])
            if not target:
                continue
            parent = {c["name"]: c for c in target["columns"]}
            for child, key in zip(fk["columns"], fk["references_columns"]):
                if child in columns and key in parent:
                    columns[child]["type"] = parent[key]["type"]
    return aligned


def load_spec(path: str | Path) -> dict[str, Any]:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def validate_spec(spec: dict[str, Any]) -> list[str]:
    """Structural (JSON Schema) and referential problems, as readable messages."""
    schema = json.loads(SPEC_SCHEMA_PATH.read_text(encoding="utf-8"))
    errors = [
        f"{'/'.join(str(p) for p in error.absolute_path) or '(root)'}: {error.message}"
        for error in jsonschema.Draft202012Validator(schema).iter_errors(spec)
    ]
    if errors:
        return errors
    tables = {table["name"]: table for table in spec["tables"]}
    for table in spec["tables"]:
        columns = {column["name"] for column in table["columns"]}
        if len(columns) != len(table["columns"]):
            errors.append(f"{table['name']}: duplicate column names")
        single_fks = {f['columns'][0]: f for f in table.get('foreign_keys', []) if len(f['columns']) == 1}
        for column in table['columns']:
            other = column.get('different_from')
            if other is None:
                continue
            own, target = single_fks.get(column['name']), single_fks.get(other)
            if (own is None or target is None or other == column['name'] or
                own['references_table'] != target['references_table'] or own['references_columns'] != target['references_columns']):
                errors.append(f"{table['name']}.{column['name']}: different_from must name another single-column reference to the same key")
        for key in table.get("primary_key", []):
            if key not in columns:
                errors.append(f"{table['name']}: primary key column {key} does not exist")
        for unique in table.get("unique_keys", []):
            if len(set(unique)) != len(unique):
                errors.append(f"{table['name']}: unique key repeats a column")
            for key in unique:
                if key not in columns:
                    errors.append(f"{table['name']}: unique key column {key} does not exist")
        for fk in table.get("foreign_keys", []):
            missing = [c for c in fk["columns"] if c not in columns]
            if missing:
                errors.append(f"{table['name']}: foreign key columns {missing} do not exist")
            target = tables.get(fk["references_table"])
            if target is None:
                errors.append(f"{table['name']}: references unknown table {fk['references_table']}")
                continue
            target_columns = {c["name"] for c in target["columns"]}
            missing_target = [c for c in fk["references_columns"] if c not in target_columns]
            if missing_target:
                errors.append(f"{table['name']}: referenced columns {missing_target} do not exist in {fk['references_table']}")
            if len(fk["columns"]) != len(fk["references_columns"]):
                errors.append(f"{table['name']}: foreign key column counts differ")
            child_types = {c["name"]: c["type"] for c in table["columns"]}
            parent_types = {c["name"]: c["type"] for c in target["columns"]}
            for child, parent in zip(fk["columns"], fk["references_columns"]):
                a, b = child_types.get(child), parent_types.get(parent)
                if a and b and _type_family(a) != _type_family(b):
                    errors.append(f"{table['name']}: {child} is {a} but {fk['references_table']}.{parent} is {b}")
        for pair in table.get("temporal_order", []):
            for column in pair:
                if column not in columns:
                    errors.append(f"{table['name']}: temporal_order column {column} does not exist")
        referenced = {fk['references_table'] for fk in table.get('foreign_keys', [])}
        for target in table.get('completion_independent_of', []):
            if target not in referenced:
                errors.append(f"{table['name']}: completion_independent_of must name a referenced table, got {target}")
        expiry = table.get('expiry')
        lifecycle = table.get('lifecycle_states')
        if lifecycle is not None:
            statuses = [c for c in table['columns'] if c.get('role') == 'status']
            values = set(lifecycle['done']) | set(lifecycle['abandoned'])
            if len(statuses) != 1 or not values <= set(statuses[0].get('allowed_values', [])):
                errors.append(f"{table['name']}: lifecycle_states requires one status column and declared status values")
            if set(lifecycle['done']) & set(lifecycle['abandoned']):
                errors.append(f"{table['name']}: lifecycle_states done and abandoned must be disjoint")
        if expiry:
            by_name = {column['name']: column for column in table['columns']}
            if by_name.get(expiry.get('at'), {}).get('type') not in {'date', 'timestamp'}:
                errors.append(f"{table['name']}: expiry.at must name a date or timestamp column")
            status = by_name.get(expiry.get('status'), {})
            states = status.get('allowed_values', [])
            if not expiry.get('open_values') or expiry.get('expired') not in states or any(v not in states for v in expiry.get('open_values', [])):
                errors.append(f"{table['name']}: expiry states must name declared status values")
            if expiry.get('expired') in expiry.get('open_values', []):
                errors.append(f"{table['name']}: expiry.expired cannot be an open value")
    from .reporting_intervals import validate as validate_reporting
    errors.extend(validate_reporting(spec))
    from .contract_terms import validate as validate_contract_terms
    errors.extend(validate_contract_terms(spec, spec.get('generation', {}).get('binding', {})))
    from .identity_profiles import validate as validate_identity_profiles
    errors.extend(validate_identity_profiles(spec, spec.get('generation', {}).get('binding', {})))
    return errors


def _generic_id(name: str) -> bool:
    lowered = name.lower()
    return lowered.startswith(("source_", "latest_", "parent_", "previous_", "external_")) or lowered.endswith(
        ("_record_id", "_event_id", "_delivery_id", "_run_id", "_batch_id")
    )


def _names_its_table(column: str, table: str) -> bool:
    """A date named after its own table (product_order.order_date, customer_bill.bill_date)."""
    stem = re.sub(r"(_at|_ts|_time|_date|_on)$", "", column.lower())
    short = table.split(".")[-1].lower()
    return bool(stem) and stem != column.lower() and (short == stem or short.endswith("_" + stem) or short.rstrip("s") == stem)


def infer_role(name: str, column_type: str) -> str:
    lowered = name.lower()
    if lowered.endswith("_id") or lowered == "id":
        return "identifier"
    # A billing or service period says what a record covers, not when it was created or ended.
    if "period" in lowered and column_type in {"date", "timestamp"}:
        return "event_date" if column_type == "date" else "event_time"
    for pattern, role in _ROLE_PATTERNS:
        if re.search(pattern, lowered):
            if role in {'category', 'status', 'name', 'address', 'phone', 'email'} and column_type != 'string':
                continue
            if role in {"created_at", "start_time", "end_time", "event_time", "ingested_at"} and column_type not in {"timestamp", "date"}:
                continue
            if role == "event_date" and column_type != "date":
                continue
            if role in {"amount", "quantity", "rate", "duration", "measure"} and not (
                column_type in {"int", "long", "double"} or column_type.startswith("decimal")
            ):
                continue
            if role == "flag" and column_type != "boolean":
                continue
            return role
    if column_type == "boolean":
        return "flag"
    if column_type in {"timestamp"}:
        return "event_time"
    if column_type == "date":
        return "event_date"
    return "other"


def complete_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """Fill in roles, foreign keys and temporal order that are safe to infer."""
    completed = copy.deepcopy(spec)
    tables = completed["tables"]
    owners: dict[str, list[tuple[str, str]]] = {}
    for table in tables:
        if len(table.get("primary_key", [])) == 1:
            owners.setdefault(table["primary_key"][0].lower(), []).append((table["name"], "primary"))
        for key in table.get("unique_keys", []):
            if len(key) == 1:
                owners.setdefault(key[0].lower(), []).append((table["name"], "alternate"))
    for table in tables:
        keys = set(table.get("primary_key", []))
        for column in table["columns"]:
            column.setdefault("nullable", True)
            if "role" not in column:
                role = infer_role(column["name"], column["type"])
                if column["name"] in keys and not (len(keys) > 1 and column["type"] in {"date", "timestamp"}):
                    role = "identifier"  # a date in a composite key (one row per service per day) stays a date
                elif role == "other" and column.get("allowed_values"):
                    role = "category"
                elif role == "end_time" and not column["nullable"]:
                    # A required end (expires_on, term_end) is a planned date that every live row has,
                    # not the moment the row ended.
                    role = "planned_end"
                elif role in {"event_time", "event_date"} and column["name"] not in keys and _names_its_table(column["name"], table["name"]):
                    role = "created_at"  # order_date on an order, bill_date on a bill: when the row came to be
                column["role"] = role

    by_name = {table["name"]: table for table in tables}
    for table in tables:
        declared = {tuple(fk["columns"]) for fk in table.get("foreign_keys", [])}
        own_key = [k.lower() for k in table.get("primary_key", [])]
        for column in table["columns"]:
            name = column["name"].lower()
            candidates = [o for o in owners.get(name, []) if o[0] != table["name"]]
            primary = [o for o in candidates if o[1] == "primary"]
            # Infer a reference only when exactly one other table owns the id; a name shared
            # by several tables (source_event_id) is ambiguous and left to the reviewer.
            target = primary[0] if len(primary) == 1 else (candidates[0] if not primary and len(candidates) == 1 else None)
            own_keys = {k.lower() for k in table.get("primary_key", [])} | {k[0].lower() for k in table.get("unique_keys", []) if len(k) == 1}
            if target and (column["name"],) not in declared and name not in own_keys and not _generic_id(name):
                target_table = by_name[target[0]]
                target_column = next(c for c in [*target_table.get("primary_key", []), *(k[0] for k in target_table.get("unique_keys", []))] if c.lower() == name)
                table.setdefault("foreign_keys", []).append({
                    "columns": [column["name"]],
                    "references_table": target[0],
                    "references_columns": [target_column],
                    "inferred": True,
                })
            if any(fk["columns"] == [column["name"]] for fk in table.get("foreign_keys", [])) and column["role"] == "identifier":
                column["role"] = "foreign_key"

    for table in tables:
        columns = {c["name"]: c for c in table["columns"]}
        for fk in table.get("foreign_keys", []):
            target = by_name.get(fk["references_table"])
            if not target:
                continue
            target_columns = {c["name"]: c for c in target["columns"]}
            for child, key in zip(fk["columns"], fk["references_columns"]):
                codes = columns.get(child, {}).get("allowed_values")
                if codes and key in target_columns and not target_columns[key].get("allowed_values"):
                    target_columns[key]["allowed_values"] = list(codes)

    for table in tables:
        if "temporal_order" not in table:
            by_role: dict[str, list[str]] = {}
            for column in table["columns"]:
                by_role.setdefault(column["role"], []).append(column["name"])
            pairs = []
            for earlier, later in _ORDERED_ROLES:
                for a in by_role.get(earlier, []):
                    for b in by_role.get(later, []):
                        if a != b:
                            pairs.append([a, b])
            timed = [c["name"] for c in table["columns"] if c["type"] in {"date", "timestamp"}]
            for earlier, later in _ORDERED_NAMES:
                for a in (c for c in timed if earlier in c.lower()):
                    for b in (c for c in timed if later in c.lower()):
                        if a != b and [a, b] not in pairs:
                            pairs.append([a, b])
            if pairs:
                table["temporal_order"] = pairs
    return completed


EVENT_WORDS = ("event", "usage", "reading", "interaction", "line", "record", "cdr", "session", "log",
               "measurement", "allocation", "contact", "visit", "payment", "invoice", "bill", "ticket")
# Tables that hold things that happen (as opposed to long-lived entities such as accounts,
# addresses, subscriptions and equipment). Entities have years of history; events live briefly.
HAPPENING_WORDS = EVENT_WORDS + ("order", "appointment", "shipment", "change", "cancellation", "return", "outage",
                                 "incident", "case", "request", "alarm", "survey", "dispute", "adjustment", "transaction",
                                 "alert", "fault", "movement", "history", "audit", "assignment", "rental", "violation",
                                 "breach", "problem", "response", "top_up", "topup", "recharge", "qualification", "quote",
                                 "settlement", "claim", "complaint", "notification", "redemption", "activation")


# A name that ends in one of these is a long-lived thing even when it starts with an event word
# (billing_account, payment_plan, prepay_balance, service_level_agreement).
ENTITY_NOUNS = ("account", "plan", "balance", "agreement", "profile", "address", "card", "device", "equipment", "number",
                "contract", "subscription", "service", "medium")


def is_entity(name: str) -> bool:
    short = name.split(".")[-1].lower()
    if short.split("_")[-1] in ENTITY_NOUNS:
        return True
    return not any(word in short for word in HAPPENING_WORDS)


# Final statuses fall in two groups: the work was done, or it was abandoned. An end column
# named for one group (completed_at, resolved_at; cancelled_at) is set only for that group.
DONE_WORDS = ("completed", "complete", "resolved", "solved", "closed", "fulfilled", "finished", "done", "restored", "cleared",
              "returned", "paid", "delivered", "received", "installed", "deployed", "settled", "succeeded", "billed", "invoiced", "charged")
ABANDONED_WORDS = ("cancelled", "canceled", "failed", "rejected", "abandoned", "terminated", "ceased", "disconnected", "churned",
                   "written_off", "expired", "retired", "decommissioned", "inactive", "ended", "aborted", "obsolete",
                   "withdrawn", "revoked", "accelerated")
FINAL_WORDS = DONE_WORDS + ABANDONED_WORDS


@lru_cache(maxsize=4096)
def _final_vocabulary_match(normalized: str, words: tuple[str, ...]) -> bool:
    """Cache repeated status vocabulary matches without retaining row or schema data."""
    return any(re.search(rf"(?:^|[_\s-]){re.escape(w)}", normalized) for w in words)


def is_final(value: Any, words: tuple[str, ...] = FINAL_WORDS, *, table: dict[str, Any] | None = None) -> bool:
    """Whether a state ends a record's life, optionally using its lifecycle context.

    Installed and deployed inventory stays live until retirement. The same words
    describe completion on event records, including installation attempts. Without
    a table argument the original vocabulary-only classification is preserved.
    """
    normalized = str(value).lower()
    if table is not None and 'lifecycle_states' in table:
        outcomes = table['lifecycle_states']
        done = bool(set(words) & set(DONE_WORDS))
        abandoned = bool(set(words) & set(ABANDONED_WORDS))
        if done or abandoned:
            return (done and normalized in {str(v).lower() for v in outcomes['done']}
                    or abandoned and normalized in {str(v).lower() for v in outcomes['abandoned']})
    if table is not None and normalized in {"installed", "deployed", "in_service"}:
        ends = [column["name"].lower() for column in table.get("columns", [])
                if column.get("role") == "end_time" and column.get("type") in {"date", "timestamp"}]
        retirement = any(re.search(r"(?:^|_)(?:retir|decommission)", name) for name in ends)
        retired_states = any(str(state).lower() in {"retired", "decommissioned"}
                             for column in table.get("columns", []) if column.get("role") == "status"
                             for state in column.get("allowed_values", []))
        completion = any(re.search(r"(?:^|_)(?:installed|installation|deployed|deployment|completed|completion|finished)(?:_|$)", name)
                         for name in ends)
        if retirement or is_entity(table["name"]) and (retired_states or not completion):
            return False
    return _final_vocabulary_match(normalized, tuple(words))


def end_group(column_name: str | None) -> tuple[str, ...] | None:
    """DONE_WORDS or ABANDONED_WORDS when an end column is named for one outcome, else None."""
    if not column_name:
        return None
    stem = re.sub(r"(_at|_ts|_time|_date|_on)$", "", column_name.lower()).split("_")[-1]
    if stem in {"end", "ended"}:
        return None
    for group in (DONE_WORDS, ABANDONED_WORDS):
        if any(stem.startswith(w[:6]) for w in group):
            return group
    return None


def table_index(spec: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {table["name"]: table for table in spec["tables"]}


def period_column(table: dict[str, Any]) -> str | None:
    """The date column of a table that holds one row per parent per day: its key is the
    parent's key plus one date (daily usage, daily readings, daily balances)."""
    pk = table.get("primary_key", [])
    if len(pk) < 2:
        return None
    types = {c["name"]: c["type"] for c in table["columns"]}
    dates = [c for c in pk if types.get(c) == "date"]
    fk_columns = {c for fk in table.get("foreign_keys", []) for c in fk["columns"]}
    if len(dates) == 1 and all(c in fk_columns for c in pk if c != dates[0]):
        return dates[0]
    return None


def period_is_month(table: dict[str, Any]) -> bool:
    """A periodic table whose date names a month (``month_start``, ``billing_month``): one row per
    parent per month, dated the first of the month, not one per day."""
    period = period_column(table)
    return bool(period and "month" in period.lower())


def _required(table: dict[str, Any], fk: dict[str, Any]) -> bool:
    columns = {c["name"]: c for c in table["columns"]}
    return not all(columns.get(c, {}).get("nullable", True) for c in fk["columns"])


def dependency_order(spec: dict[str, Any], extra_edges: list[tuple[str, str]] | None = None) -> list[str]:
    """Tables ordered so referenced tables come first.

    Required references always order tables. ``extra_edges`` (table, must-come-after) come
    next, for generators that read other tables (a payment pack reads invoices). Optional
    references are added only where they do not close a cycle, so cycles break on the optional
    side (a household's optional billing address does not make the household depend on the
    address). Ties sort by name.
    """
    tables = table_index(spec)
    edges: dict[str, set[str]] = {name: set() for name in tables}  # name -> tables it depends on

    def reaches(start: str, goal: str) -> bool:
        seen, stack = set(), [start]
        while stack:
            current = stack.pop()
            if current == goal:
                return True
            if current not in seen:
                seen.add(current)
                stack.extend(edges[current])
        return False

    root_words = ("household", "customer", "subscriber", "account", "party", "organization", "person", "member")

    def looks_like_root(name: str) -> bool:
        return any(word in name.split(".")[-1] for word in root_words)

    optional: list[tuple[str, str]] = []
    # Root entities' references are added last, so a cycle of required references breaks on
    # the root's side and the household stays the root.
    for name in sorted(tables, key=lambda n: (looks_like_root(n), n)):
        for fk in tables[name].get("foreign_keys", []):
            target = fk["references_table"]
            if target not in tables or target == name:
                continue
            if _required(tables[name], fk):
                if not reaches(target, name):
                    edges[name].add(target)
            else:
                optional.append((name, target))
    for name, target in extra_edges or []:
        if name in tables and target in tables and not reaches(target, name):
            edges[name].add(target)
    for name, target in optional:
        if not reaches(target, name):
            edges[name].add(target)

    order: list[str] = []
    remaining = {name: set(deps) for name, deps in edges.items()}
    while remaining:
        ready = sorted(name for name, deps in remaining.items() if not deps)
        if not ready:  # only possible with a cycle of required references; break it by name
            ready = [sorted(remaining)[0]]
        for name in ready:
            order.append(name)
            remaining.pop(name)
        for deps in remaining.values():
            deps.difference_update(ready)
    return order


_SQL_TYPES = {
    "spark": {"string": "STRING", "int": "INT", "long": "BIGINT", "double": "DOUBLE", "boolean": "BOOLEAN", "date": "DATE", "timestamp": "TIMESTAMP"},
}


def ddl_from_spec(spec: dict[str, Any], table_ref, *, dialect: str = "spark") -> list[str]:
    """CREATE TABLE statements for every table, in dependency order."""
    types = _SQL_TYPES[dialect]
    quote = "`" if dialect == "spark" else '"'
    statements = []
    tables = table_index(spec)
    for name in dependency_order(spec):
        columns = []
        for column in tables[name]["columns"]:
            sql_type = column["type"].upper() if column["type"].startswith("decimal") else types[column["type"]]
            nullable = "" if column.get("nullable", True) else " NOT NULL"
            columns.append(f"{quote}{column['name']}{quote} {sql_type}{nullable}")
        statements.append(f"CREATE TABLE IF NOT EXISTS {table_ref(name)} ({', '.join(columns)})")
    return statements
