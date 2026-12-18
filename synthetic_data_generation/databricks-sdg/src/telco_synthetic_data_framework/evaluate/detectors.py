"""Turn business-view statistics into realism findings and keep a backlog across runs.

`profile.py` computes the statistics in SQL on any engine; everything here is plain Python so
the detectors can be tested locally. Each finding has a stable key, so the same problem seen
in a later iteration updates one backlog row instead of creating a new one.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import json
import re
from typing import Any, Iterable


REALISM_PROFILE_MODULE_VERSION = "1.0.0"

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}

# Name tokens too generic to show that two columns describe the same fact.
_GENERIC_TOKENS = frozenset(
    {"observed", "count", "type", "status", "date", "days", "time", "value", "total", "name", "code", "flag", "latest", "first"}
)


def _stems(column: str) -> set[str]:
    return {token[:4] for token in column.lower().split("_") if len(token) >= 4 and token not in _GENERIC_TOKENS}


def related_by_name(a: str, b: str) -> bool:
    """True when two columns share a word stem, e.g. escalated_observed / escalation_count."""
    return bool(_stems(a) & _stems(b))


def _finding(
    detector: str,
    severity: str,
    object_name: str,
    columns: Iterable[str],
    message: str,
    evidence: dict[str, Any],
    hint: str = "",
) -> dict[str, Any]:
    columns = list(columns)
    domain = object_name.split(".", 1)[0]
    return {
        **({"hint": hint} if hint else {}),
        "finding_key": "|".join([detector, object_name, ",".join(columns)]),
        "detector": detector,
        "severity": severity,
        "domain": domain,
        "object_name": object_name,
        "columns": ",".join(columns),
        "message": message,
        "evidence_json": json.dumps(evidence, sort_keys=True, default=str),
    }


def determination(pair_counts: dict[tuple[str, str], int]) -> tuple[float, float]:
    """How well A predicts B: (share predicted from A, share predicted without A)."""
    total = sum(pair_counts.values())
    if not total:
        return 0.0, 0.0
    best_by_a: dict[str, int] = defaultdict(int)
    count_by_b: dict[str, int] = defaultdict(int)
    for (a, b), count in pair_counts.items():
        best_by_a[a] = max(best_by_a[a], count)
        count_by_b[b] += count
    return sum(best_by_a.values()) / total, max(count_by_b.values()) / total


def column_findings(stats: dict[str, Any], contract: dict[str, Any]) -> list[dict[str, Any]]:
    """Detectors that look at one object and its columns."""
    limits = contract["detectors"]
    patterns = [re.compile(p) for p in contract["implementation_column_patterns"]]
    name = stats["object_name"]
    rows = int(stats["row_count"])
    findings: list[dict[str, Any]] = []
    is_reference = name in set(contract["reference_objects"])

    if not is_reference and rows < int(limits["minimum_rows_for_analysis"]):
        findings.append(_finding(
            # Row volume scales with population; at 1k customers this is informational.
            "too_few_rows", "low", name, [],
            f"{name} has {rows} rows, too few to analyze",
            {"rows": rows, "minimum": limits["minimum_rows_for_analysis"]},
        ))

    exposed = sorted(c for c in stats["columns"] if any(p.search(c) for p in patterns))
    if exposed:
        findings.append(_finding(
            "implementation_columns", "low", name, exposed,
            f"{name} exposes simulator or pipeline bookkeeping columns",
            {"columns": exposed},
        ))

    if rows == 0:
        return findings
    signed = [re.compile(p) for p in contract["signed_column_patterns"]]
    small = rows < int(limits["minimum_rows_for_analysis"])
    for column, col in sorted(stats["columns"].items()):
        if column in exposed:
            continue
        non_null = int(col["non_null"])
        if non_null == 0:
            findings.append(_finding(
                "all_null", "medium", name, [column], f"{name}.{column} is always null", {"rows": rows},
            ))
            continue
        null_share = 1 - non_null / rows
        if null_share >= float(limits["mostly_null_share"]):
            findings.append(_finding(
                "mostly_null", "low", name, [column],
                f"{name}.{column} is null in {null_share:.0%} of rows",
                {"null_share": round(null_share, 4)},
            ))
        if rows > 1 and int(col["distinct"]) == 1 and not is_reference:
            # In a small table a constant column says little; track it without blocking.
            findings.append(_finding(
                "constant_column", "low" if small else "medium", name, [column],
                f"{name}.{column} has one value for every row",
                {"value": col.get("sample_value"), "rows": rows},
            ))
        if col.get("negative_count") and not any(p.search(column) for p in signed):
            findings.append(_finding(
                "negative_values", "medium", name, [column],
                f"{name}.{column} has {col['negative_count']} negative values",
                {"negative_count": col["negative_count"]},
            ))
        if col.get("modal_time_share") is not None and float(col["modal_time_share"]) >= float(limits["modal_time_share_threshold"]) and int(col["distinct"]) > 1:
            findings.append(_finding(
                "uniform_time_of_day", "low", name, [column],
                f"{col['modal_time_share']:.0%} of {name}.{column} values fall at {col['modal_time']}",
                {"modal_time": col["modal_time"], "share": round(float(col["modal_time_share"]), 4)},
            ))
        if col.get("type") == "double" and col.get("integer_share") is not None and int(col["distinct"]) > 5 and float(col["integer_share"]) >= float(limits["integer_share_threshold"]):
            findings.append(_finding(
                "whole_number_amounts", "low", name, [column],
                f"{name}.{column} is a whole number in {col['integer_share']:.0%} of rows",
                {"integer_share": round(float(col["integer_share"]), 4)},
            ))
        if col.get("simulator_vocabulary_count"):
            findings.append(_finding(
                "simulator_vocabulary", "high", name, [column],
                f"{col['simulator_vocabulary_count']} values of {name}.{column} contain simulator words such as {col.get('simulator_vocabulary_example')}",
                {"count": col["simulator_vocabulary_count"], "example": col.get("simulator_vocabulary_example")},
            ))
        if col.get("placeholder_share") and float(col["placeholder_share"]) >= 0.05:
            # The generator had nothing to go on: the column needs a setting (allowed values with
            # weights, a characteristics list, ranges), not a judge to find it.
            findings.append(_finding(
                "placeholder_values", "high", name, [column],
                f"{col['placeholder_share']:.0%} of {name}.{column} are generator placeholders such as {col.get('sample_value')}",
                {"share": round(float(col["placeholder_share"]), 4), "example": col.get("sample_value")},
            ))
        if column.endswith("_id") and col.get("sequential_id_share") is not None and float(col["sequential_id_share"]) >= float(limits["sequential_id_share_threshold"]):
            findings.append(_finding(
                "sequential_ids", "low", name, [column],
                f"{name}.{column} uses readable sequential identifiers such as {col.get('sample_value')}",
                {"share": round(float(col["sequential_id_share"]), 4), "example": col.get("sample_value")},
            ))
    return findings


def dependency_findings(
    object_name: str,
    row_count: int,
    distinct_counts: dict[str, int],
    pair_tables: dict[tuple[str, str], dict[tuple[str, str], int]],
    contract: dict[str, Any],
) -> list[dict[str, Any]]:
    """One attribute that fully determines another is the clearest synthetic-data tell."""
    limits = contract["detectors"]
    strong = float(limits["entity_association_lift_threshold"])
    findings = []
    for (a, b), counts in sorted(pair_tables.items()):
        if distinct_counts.get(a, 0) < 2 or distinct_counts.get(b, 0) < 2:
            continue
        if related_by_name(a, b):
            continue
        if row_count / distinct_counts[a] < int(limits["minimum_rows_per_group"]):
            continue
        predicted, baseline = determination(counts)
        if baseline >= float(limits["dominant_value_share_ignored"]):
            continue
        lift = (predicted - baseline) / (1 - baseline)
        entity = object_name.startswith("entity.")
        if lift >= float(limits["determination_lift_threshold"]) or (entity and lift >= strong):
            mapping: dict[str, dict[str, int]] = defaultdict(dict)
            for (va, vb), count in counts.items():
                mapping[va][vb] = count
            full = lift >= float(limits["determination_lift_threshold"])
            findings.append(_finding(
                "attribute_determines_attribute" if full else "strong_association",
                "high" if entity else "medium",
                object_name, [a, b],
                f"In {object_name}, {a} {'fully determines' if full else 'largely determines'} {b} "
                f"({lift:.0%} of the variation)",
                {"lift": round(lift, 4), "mapping": {k: dict(sorted(v.items())) for k, v in sorted(mapping.items())}},
            ))
    return findings


def referential_findings(coverage: list[dict[str, Any]], contract: dict[str, Any]) -> list[dict[str, Any]]:
    """Keys that do not join to the entity they name break cross-domain analysis."""
    threshold = float(contract["detectors"]["referential_coverage_threshold"])
    findings = []
    for row in sorted(coverage, key=lambda r: (r["object_name"], r["column"])):
        checked = int(row["non_null"])
        if checked == 0:
            continue
        share = int(row["matched"]) / checked
        if share < threshold:
            findings.append(_finding(
                "broken_cross_domain_key", "high" if share < 0.5 else "medium",
                row["object_name"], [row["column"]],
                f"Only {share:.0%} of {row['object_name']}.{row['column']} values exist in {row['reference']}",
                {"matched": row["matched"], "non_null": checked, "reference": row["reference"],
                 "unmatched_examples": row.get("unmatched_examples", [])},
            ))
    return findings


def benchmark_findings(values: dict[str, float | None], contract: dict[str, Any]) -> list[dict[str, Any]]:
    """Headline business metrics outside the declared envelope."""
    findings = []
    for bench in contract["benchmarks"]:
        value = values.get(bench["metric_id"])
        low, high = bench["envelope"]
        if value is None:
            findings.append(_finding(
                "benchmark_unavailable", "medium", f"benchmark.{bench['metric_id']}", [],
                f"{bench['description']} could not be computed", {"envelope": bench["envelope"]},
            ))
            continue
        if low <= value <= high:
            continue
        width = high - low
        distance = (low - value) if value < low else (value - high)
        findings.append(_finding(
            "benchmark_out_of_range", "high" if distance > width * 0.5 else "medium",
            f"benchmark.{bench['metric_id']}", [],
            f"{bench['description']} is {value:.4g}, outside {low}-{high}",
            {"value": value, "envelope": bench["envelope"], "provenance": bench["provenance"], "note": bench["note"]},
        ))
    return findings


def history_findings(window_days: int, contract: dict[str, Any]) -> list[dict[str, Any]]:
    minimum = int(contract["detectors"]["minimum_history_days"])
    if window_days >= minimum:
        return []
    return [_finding(
        "short_history", "medium", "world.window", [],
        f"The world covers {window_days} days; seasonality and year-over-year analysis need at least {minimum}",
        {"window_days": window_days, "minimum": minimum},
    )]


def lifecycle_findings(name: str, lifecycle: dict[str, Any], contract: dict[str, Any]) -> list[dict[str, Any]]:
    """Generator defects visible from column roles alone, on any schema: lifetimes that end
    before they start, statuses that contradict the end time, tables where every recent row is
    already closed at the snapshot, and allowed values that never occur."""
    findings: list[dict[str, Any]] = []
    for pair in lifecycle.get("durations", []):
        ended = int(pair["ended"] or 0)
        if ended < 20:
            continue
        bad = int(pair["not_after"] or 0)
        if bad / ended >= 0.2:
            findings.append(_finding(
                "lifetime_not_positive", "high" if bad / ended >= 0.5 else "medium", name, [pair["start"], pair["end"]],
                f"{bad} of {ended} rows of {name} end at or before they start ({pair['end']} <= {pair['start']})",
                {"rows_ended": ended, "not_after_start": bad},
                hint=f"Check the roles of {pair['start']} and {pair['end']}: a lifecycle end must have role end_time. "
                     "If the roles are right, this is a framework fix (PLAYBOOK: When the framework itself fails)."))
    for check in lifecycle.get("statuses", []):
        rows = int(check["rows"] or 0)
        if rows < 20:
            continue
        for key, text in (("ended_live", "have an end time but a status that does not mean it ended that way"),
                          ("open_final", "have no end time but a status that needs one")):
            bad = int(check[key] or 0)
            if bad / rows >= 0.2:
                findings.append(_finding(
                    "status_contradicts_end", "high" if bad / rows >= 0.5 else "medium", name, [check["status"], check["end"]],
                    f"{bad} of {rows} rows of {name} {text} ({check['status']} against {check['end']})",
                    {"rows": rows, key: bad, "final_values": check["final_values"]},
                    hint=f"Statuses follow the row's end time. Check that {check['end']} has role end_time and that "
                         f"{check['status']}'s allowed values include final values ({', '.join(check['final_values']) or 'none found'})."))
    for check in lifecycle.get("open_at_snapshot", []):
        recent, still_open = int(check["recent"] or 0), int(check["open"] or 0)
        if recent >= 20 and still_open == 0:
            findings.append(_finding(
                "nothing_open_at_snapshot", "medium", name, [check["end"]],
                f"All {recent} {name} rows that started in the last {check['days']} days before the latest one are already closed: "
                "a real snapshot has work in progress",
                {"recent_rows": recent, "open": still_open, "days": check["days"]},
                hint="Lifetimes are too short or always closed before the snapshot. Look at how this table's end time is set "
                     "(a pack parameter for bound concepts, or behaviour code)."))
    for check in lifecycle.get("allowed_coverage", []):
        missing = check["missing"]
        if missing and int(check["rows"]) >= 4 * len(check["allowed"]):
            findings.append(_finding(
                "allowed_values_missing", "medium", name, [check["column"]],
                f"{name}.{check['column']} never takes {len(missing)} of its {len(check['allowed'])} allowed values: {', '.join(map(str, missing[:8]))}",
                {"rows": check["rows"], "missing": missing[:20]},
                hint=(f"{check['column']} is a status: its values follow each row's end time and, for bound concepts, the pack "
                      "(billing statuses follow payments). A missing in-progress value means no row is still open at the snapshot; "
                      "a missing final value means no row ends that way. Change the table's lifetimes or the pack parameter, "
                      "or remove values the business does not have."
                      if check.get("role") == "status" else
                      f"Set value_weights on {check['column']} so every allowed value occurs as often as it should, "
                      "or remove values the business does not have.")))
    return findings


def consolidate(findings: list[dict[str, Any]], contract: dict[str, Any]) -> list[dict[str, Any]]:
    """Collapse detectors that repeat one root cause across many objects into one finding."""
    grouped_detectors = set(contract["consolidated_detectors"])
    kept = [row for row in findings if row["detector"] not in grouped_detectors]
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in findings:
        if row["detector"] in grouped_detectors:
            key_columns = "" if row["detector"] == "implementation_columns" else row["columns"]
            groups[(row["detector"], key_columns)].append(row)
    for (detector, columns), rows in sorted(groups.items()):
        objects = sorted(row["object_name"] for row in rows)
        severity = min((row["severity"] for row in rows), key=SEVERITY_ORDER.__getitem__)
        label = f"{columns} in " if columns else ""
        kept.append(_finding(
            detector, severity, f"multiple.{len(objects)}_objects" if len(objects) > 1 else objects[0],
            [columns] if columns else [],
            f"{rows[0]['message']}" if len(objects) == 1 else f"{detector.replace('_', ' ')}: {label}{len(objects)} objects",
            {"objects": objects, "examples": [json.loads(row["evidence_json"]) for row in rows[:3]]},
        ) | {"finding_key": "|".join([detector, "*", columns])})
    return kept


def apply_triage(findings: list[dict[str, Any]], contract: dict[str, Any]) -> list[dict[str, Any]]:
    """Mark findings accepted as by design, or deferred with a reason; both stay visible."""
    rules = []
    for status, setting, entries in (
            ("accepted", "accepted_findings", contract["accepted_findings"]),
            ("deferred", "deferred_findings", contract.get("deferred_findings", []))):
        for index, rule in enumerate(entries):
            severities = None
            if "max_severity" in rule:
                ceiling = rule["max_severity"]
                if not isinstance(ceiling, str) or ceiling not in SEVERITY_ORDER:
                    raise ValueError(f"profile {setting}[{index}] max_severity must be low, medium or high")
                severities = tuple(severity for severity, rank in SEVERITY_ORDER.items()
                                   if rank >= SEVERITY_ORDER[ceiling])
            rules.append((status, re.compile(rule["finding_key_pattern"]), rule["reason"], severities))
    triaged = []
    for row in findings:
        match = next(((status, why) for status, pattern, why, severities in rules
                      if pattern.search(row["finding_key"])
                      and (severities is None or row.get("severity") in severities)), None)
        status, reason = match if match else ("open", None)
        triaged.append({**row, "status": status, "triage_reason": reason})
    return triaged


def release_status(backlog: list[dict[str, Any]], contract: dict[str, Any]) -> dict[str, Any]:
    """Pass when open findings are within the release criteria."""
    criteria = contract["release_criteria"]
    open_rows = [row for row in backlog if row["status"] == "open"]
    high = sum(row["severity"] == "high" for row in open_rows)
    medium = sum(row["severity"] == "medium" for row in open_rows)
    return {
        "passed": high <= int(criteria["max_open_high"]) and medium <= int(criteria["max_open_medium"]),
        "open_high": high,
        "open_medium": medium,
    }


def merge_backlog(
    previous: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    *,
    run_id: str,
    evaluated_at: datetime,
) -> list[dict[str, Any]]:
    """Update the persistent backlog: new, still-open and resolved findings."""
    prior = {row["finding_key"]: row for row in previous}
    current = {row["finding_key"]: row for row in findings}
    merged = []
    for key in sorted(set(prior) | set(current)):
        old = prior.get(key)
        new = current.get(key)
        if new is not None:
            reopened = old is not None and old["status"] == "resolved"
            merged.append({
                "triage_reason": None,
                **new,
                "status": new.get("status", "open"),
                "first_seen_run": old["first_seen_run"] if old and not reopened else run_id,
                "first_seen_at": old["first_seen_at"] if old and not reopened else evaluated_at,
                "last_seen_run": run_id,
                "last_seen_at": evaluated_at,
                "times_seen": (int(old["times_seen"]) if old else 0) + 1,
                "resolved_run": None,
                "resolved_at": None,
            })
        else:
            merged.append({
                **old,
                "status": "resolved",
                "resolved_run": old["resolved_run"] if old["status"] == "resolved" else run_id,
                "resolved_at": old["resolved_at"] if old["status"] == "resolved" else evaluated_at,
            })
    return sorted(merged, key=lambda r: (r["status"] != "open", SEVERITY_ORDER[r["severity"]], r["finding_key"]))
