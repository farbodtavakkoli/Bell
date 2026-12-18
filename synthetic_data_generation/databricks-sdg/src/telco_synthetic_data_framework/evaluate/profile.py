"""Static realism profile for any schema spec, computed in SQL on any engine.

Statistics are gathered with Spark SQL and fed to the detectors in
``detectors.py``: attribute dependencies, constant and empty columns, uniform time of day,
patterned identifiers, whole-number amounts, simulator words in values, too few rows. The
profile configuration is derived from the spec, so a new schema needs no hand-written config;
a project can still override thresholds, accept findings or defer them with reasons.
"""

from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor
import os
import re
from typing import Any, Callable

from ..spec import FINAL_WORDS, end_group, is_final, table_index
from .detectors import apply_triage, column_findings, consolidate, dependency_findings, lifecycle_findings, related_by_name, release_status

DEFAULT_CONFIG: dict[str, Any] = {
    "detectors": {
        "minimum_rows_for_analysis": 200,
        "mostly_null_share": 0.95,
        "low_cardinality_max": 30,
        "minimum_rows_per_group": 10,
        "max_pair_columns_per_object": 10,
        "determination_lift_threshold": 0.98,
        "entity_association_lift_threshold": 0.75,
        "dominant_value_share_ignored": 0.9,
        "modal_time_share_threshold": 0.8,
        "integer_share_threshold": 0.98,
        "sequential_id_share_threshold": 0.95,
        "referential_coverage_threshold": 0.95,
        "minimum_history_days": 365,
        "simulator_vocabulary_pattern": "(?i)(scenario|baseline|counterfactual|simulat|synthetic)",
    },
    "implementation_column_patterns": ["^world_id$", "^world_branch$", "_contract_hash$", "_module_version$"],
    "signed_column_patterns": ["^days_", "variance", "^nps$", "^net_", "_change", "delta", "score", "discount", "credit", "adjustment",
                               "latitude", "longitude", "^lat$", "^lon$", "^lng$"],
    "consolidated_detectors": ["sequential_ids", "uniform_time_of_day", "implementation_columns", "whole_number_amounts",
                               "mostly_null", "constant_column", "all_null"],
    "accepted_findings": [],
    "deferred_findings": [],
    "release_criteria": {"max_open_high": 0, "max_open_medium": 0},
}

PATTERNED_ID = r"^[A-Z][A-Z0-9]*(-[A-Za-z0-9]+)*-[A-Z]?[0-9]{3,}$"


def placeholder_pattern(column: str) -> str:
    """Values the generator writes when no setting describes a column: ``characteristic_value-123``
    for free text, ``speed_1`` for a category without allowed values."""
    from ..generate import _stem
    return f"^({re.escape(column)}-[0-9]{{3}}|{re.escape(_stem(column))}_[0-9])$"


def config_for(spec: dict[str, Any], overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Profile settings for a spec: defaults, reference tables from key roles, then overrides."""
    config = copy.deepcopy(DEFAULT_CONFIG)
    # Code tables (a key with a fixed list of values) may be small and constant.
    config["reference_objects"] = sorted(
        t["name"] for t in spec["tables"]
        if len(t.get("primary_key", [])) == 1 and any(c["name"] == t["primary_key"][0] and c.get("allowed_values") for c in t["columns"])
    )
    for key, value in (overrides or {}).items():
        if isinstance(value, dict) and isinstance(config.get(key), dict):
            config[key].update(value)
        elif isinstance(value, list) and isinstance(config.get(key), list):
            config[key] = config[key] + [v for v in value if v not in config[key]]
        else:
            config[key] = value
    return config


def _dialect(dialect: str) -> dict[str, Callable[[str], str]]:
    return {
        "q": lambda c: f"`{c}`",
        "hhmm": lambda c: f"date_format(`{c}`, 'HH:mm')",
        "matches": lambda c, p: f"CAST(`{c}` AS STRING) RLIKE '{p}'",
    }


def _kind(column_type: str) -> str:
    if column_type in {"double"} or column_type.startswith("decimal"):
        return "double"
    if column_type in {"int", "long"}:
        return "int"
    return column_type


def table_stats(table: dict[str, Any], rows: Callable[[str], list[dict[str, Any]]], ref: str, dialect: str,
                config: dict[str, Any], *, required_pairs_only: bool = False) -> tuple[dict[str, Any], dict[tuple[str, str], dict[tuple[str, str], int]]]:
    d = _dialect(dialect)
    q, limits = d["q"], config["detectors"]
    vocab = limits["simulator_vocabulary_pattern"].replace("(?i)", "")
    exprs = ["count(*) AS n__rows"]
    for column in table["columns"]:
        name, kind = column["name"], _kind(column["type"])
        c = q(name)
        exprs += [f"count({c}) AS {q(name + '__nn')}", f"count(DISTINCT {c}) AS {q(name + '__d')}",
                  f"min(CAST({c} AS STRING)) AS {q(name + '__sample')}"]
        if kind in {"double", "int"}:
            exprs.append(f"sum(CASE WHEN {c} < 0 THEN 1 ELSE 0 END) AS {q(name + '__neg')}")
        if kind == "double":
            exprs.append(f"sum(CASE WHEN {c} = floor({c}) THEN 1 ELSE 0 END) AS {q(name + '__int')}")
        if kind == "string":
            exprs.append(f"sum(CASE WHEN {d['matches'](name, PATTERNED_ID)} THEN 1 ELSE 0 END) AS {q(name + '__seq')}")
            exprs.append(f"sum(CASE WHEN {d['matches'](name, placeholder_pattern(name))} THEN 1 ELSE 0 END) AS {q(name + '__ph')}")
            exprs.append(f"sum(CASE WHEN lower({c}) LIKE '%scenario%' OR lower({c}) LIKE '%simulat%' OR lower({c}) LIKE '%counterfactual%' THEN 1 ELSE 0 END) AS {q(name + '__vocab')}")
    agg = rows(f"SELECT {', '.join(exprs)} FROM {ref}")[0]
    total = int(agg["n__rows"] or 0)
    columns: dict[str, dict[str, Any]] = {}
    for column in table["columns"]:
        name, kind = column["name"], _kind(column["type"])
        nn = int(agg[f"{name}__nn"] or 0)
        entry: dict[str, Any] = {"type": kind, "non_null": nn, "distinct": int(agg[f"{name}__d"] or 0), "sample_value": agg[f"{name}__sample"]}
        if kind in {"double", "int"}:
            entry["negative_count"] = int(agg[f"{name}__neg"] or 0)
        if kind == "double" and nn:
            entry["integer_share"] = int(agg[f"{name}__int"] or 0) / nn
        if kind == "string" and nn:
            if name.endswith("_id"):
                entry["sequential_id_share"] = int(agg[f"{name}__seq"] or 0) / nn
            entry["simulator_vocabulary_count"] = int(agg[f"{name}__vocab"] or 0)
            entry["placeholder_share"] = int(agg[f"{name}__ph"] or 0) / nn
            entry["simulator_vocabulary_example"] = ""
        if kind == "timestamp" and nn:
            mode = rows(f"SELECT {d['hhmm'](name)} AS t, count(*) AS n FROM {ref} WHERE {q(name)} IS NOT NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 1")
            if mode:
                entry["modal_time"], entry["modal_time_share"] = mode[0]["t"], int(mode[0]["n"]) / nn
        columns[name] = entry
    stats = {"object_name": table["name"], "row_count": total, "columns": columns}

    keys = set(table.get("primary_key", [])) | {c for fk in table.get("foreign_keys", []) for c in fk["columns"]}
    candidates = sorted(
        (c["name"] for c in table["columns"]
         if c["name"] not in keys and not c["name"].endswith("_id") and _kind(c["type"]) in {"string", "boolean", "int"}
         and 2 <= columns[c["name"]]["distinct"] <= int(limits["low_cardinality_max"])),
        key=lambda c: (columns[c]["distinct"], c),
    )[: int(limits["max_pair_columns_per_object"])]
    pairs: dict[tuple[str, str], dict[tuple[str, str], int]] = {}
    for i, a in enumerate(candidates):
        for b in candidates[i + 1:]:
            if required_pairs_only and (related_by_name(a, b) or all(
                    total / columns[name]['distinct'] < int(limits['minimum_rows_per_group'])
                    for name in (a, b))):
                # The dependency detector discards these pairs before reading
                # their counts. Keep raw table_stats complete unless opted in.
                continue
            counts = rows(f"SELECT CAST({q(a)} AS STRING) AS a, "
                          f"CAST({q(b)} AS STRING) AS b, count(*) AS n FROM {ref} GROUP BY 1, 2")
            forward = {(str(r["a"]), str(r["b"])): int(r["n"]) for r in counts}
            pairs[(a, b)] = forward
            pairs[(b, a)] = {(vb, va): n for (va, vb), n in forward.items()}
    return stats, pairs


def lifecycle_stats(table: dict[str, Any], rows: Callable[[str], list[dict[str, Any]]], ref: str, stats: dict[str, Any]) -> dict[str, Any]:
    """Counts the lifecycle detectors need, from column roles: start and end times, the status
    column, and allowed values."""
    q = _dialect("spark")["q"]
    columns = table["columns"]
    dated = [c for c in columns if c["type"] in {"date", "timestamp"}]
    start = next((c["name"] for role in ("created_at", "start_time") for c in dated if c.get("role") == role), None)
    ends = [c for c in dated if c.get("role") == "end_time"]
    status = next((c for c in columns if c.get("role") == "status" and c.get("allowed_values")), None)
    out: dict[str, Any] = {"durations": [], "statuses": [], "open_at_snapshot": [], "allowed_coverage": []}
    if start and ends:
        for end in ends:
            e, s = q(end["name"]), q(start)
            agg = rows(f"SELECT count({e}) AS ended, sum(CASE WHEN {e} IS NOT NULL AND CAST({e} AS TIMESTAMP) <= CAST({s} AS TIMESTAMP) "
                       f"THEN 1 ELSE 0 END) AS not_after FROM {ref}")[0]
            out["durations"].append({"start": start, "end": end["name"], **agg})
            if end.get("nullable", True):
                window = 14
                recent = rows(f"SELECT count(*) AS recent, sum(CASE WHEN {e} IS NULL THEN 1 ELSE 0 END) AS open "
                              f"FROM {ref} CROSS JOIN (SELECT max(CAST({s} AS TIMESTAMP)) AS mx FROM {ref}) m "
                              f"WHERE CAST({s} AS TIMESTAMP) >= m.mx - INTERVAL {window} DAYS")[0]
                out["open_at_snapshot"].append({"end": end["name"], "days": window, **recent})
    if status and ends:
        final = [v for v in status["allowed_values"] if is_final(v, table=table)]
        # An end named for one outcome (completed_at) is empty for the other (a failed order).
        group = end_group(ends[0]["name"])
        if group:
            final = [v for v in final if any(w in str(v).lower() for w in group)] or final
        if final:
            listed = ", ".join("'" + str(v).replace("'", "''") + "'" for v in final)
            st, e = q(status["name"]), q(ends[0]["name"])
            agg = rows(f"SELECT count(*) AS rows, sum(CASE WHEN {e} IS NOT NULL AND CAST({st} AS STRING) NOT IN ({listed}) THEN 1 ELSE 0 END) AS ended_live, "
                       f"sum(CASE WHEN {e} IS NULL AND CAST({st} AS STRING) IN ({listed}) THEN 1 ELSE 0 END) AS open_final FROM {ref}")[0]
            out["statuses"].append({"status": status["name"], "end": ends[0]["name"], "final_values": [str(v) for v in final], **agg})
    keys = set(table.get("primary_key", []))
    for column in columns:
        allowed = column.get("allowed_values")
        if not allowed or column["name"] in keys or stats["columns"][column["name"]]["distinct"] >= len(allowed):
            continue
        present = {str(r["v"]) for r in rows(f"SELECT DISTINCT CAST({q(column['name'])} AS STRING) AS v FROM {ref}")}
        missing = [v for v in allowed if str(v) not in present and not (isinstance(v, float) and str(int(v)) in present)]
        out["allowed_coverage"].append({"column": column["name"], "role": column.get("role"), "allowed": allowed, "missing": missing,
                                        "rows": stats["row_count"]})
    return out


def profile(spec: dict[str, Any], rows: Callable[[str], list[dict[str, Any]]], table_ref: Callable[[str], str], *,
            dialect: str = "spark", config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Findings for every table, triaged, with a release verdict."""
    config = config or config_for(spec)
    parallelism = int(os.environ.get('TELCO_SYNTHETIC_DATA_PROFILE_PARALLELISM', '1'))
    if parallelism < 1:
        raise ValueError('Profile parallelism must be a positive integer')

    def inspect_table(item):
        name, table = item
        stats, pairs = table_stats(table, rows, table_ref(name), dialect, config, required_pairs_only=True)
        found = column_findings(stats, config)
        distinct = {c: stats["columns"][c]["distinct"] for c in stats["columns"]}
        found += dependency_findings(name, stats["row_count"], distinct, pairs, config)
        if stats["row_count"]:
            found += lifecycle_findings(name, lifecycle_stats(table, rows, table_ref(name), stats), config)
        return found

    tables = list(table_index(spec).items())
    if parallelism == 1:
        findings = [finding for item in tables for finding in inspect_table(item)]
    else:
        with ThreadPoolExecutor(max_workers=parallelism) as pool:
            findings = [finding for found in pool.map(inspect_table, tables) for finding in found]
    findings = apply_triage(consolidate(findings, config), config)
    backlog = [{**f, "first_seen_run": "", "times_seen": 1} for f in findings]
    return {"findings": findings, "release": release_status(backlog, config)}
