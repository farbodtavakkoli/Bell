"""Where a project's loop stands, read from its round reports: rounds run, release per
criterion, what changed between rounds, and whether a stop condition in PLAYBOOK.md is met."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def fingerprint(paths: dict[str, str | Path | None]) -> dict[str, str]:
    """Content hashes of a round's inputs, plus the framework code that generated the data."""
    out: dict[str, str] = {}
    for name, path in paths.items():
        if path and Path(path).exists():
            out[name] = hashlib.sha256(Path(path).read_bytes()).hexdigest()[:12]
    code = hashlib.sha256()
    package = Path(__file__).resolve().parent
    for file in sorted(package.rglob("*.py")):
        code.update(file.read_bytes())
    out["framework_code"] = code.hexdigest()[:12]
    return out


def load_rounds(out_dir: str | Path) -> list[dict[str, Any]]:
    """Every round report under ``out_dir``, in round order (numeric ids first)."""
    reports = []
    for path in Path(out_dir).glob("round_*/report.json"):
        report = json.loads(path.read_text())
        report["_path"] = str(path)
        reports.append(report)

    def order(r):
        rid = str(r["round_id"])
        return (0, int(rid), "") if rid.isdigit() else (1, 0, rid)
    return sorted(reports, key=order)


def _row(report: dict[str, Any]) -> dict[str, Any]:
    release = report["release"]
    q = report.get("questions") or {}
    qr = q.get("release") or {}
    total = int(q.get("questions") or 0)
    counts = q.get("status_counts") or {}
    profile = report["profile"]["release"]
    return {
        "round": str(report["round_id"]), "passed": bool(release["passed"]),
        "hard": bool(release["hard_checks_passed"]), "profile_open": profile["open_high"] + profile["open_medium"],
        "benchmarks": bool(release["benchmarks_passed"]), "questions_run": bool(q),
        "questions": total, "new_questions": int(q.get("new_questions") or 0),
        "plausible_share": counts.get("plausible", 0) / total if total else None,
        "open_high": qr.get("open_high"), "open_medium": qr.get("open_medium"), "regressions": qr.get("regressions"),
        "holdout_share": qr.get("holdout_red_flag_share"), "holdout_questions": qr.get("holdout_questions"),
        "inputs": report.get("inputs") or {},
    }


def _closed_question_finding(before, after):
    """Compare actual open findings, including when the question bank expands."""
    a, b = before['questions'], after['questions']
    if 'findings' in a and 'findings' in b:
        keys = lambda q: {f['finding_key'] for f in q['findings'] if f.get('status') == 'open'}
        return bool(keys(a) - keys(b))
    # Historical reports without finding identities retain count-based evidence.
    values = [q.get('release', {}).get(k) for q in (a, b) for k in ('open_high', 'open_medium')]
    return all(value is not None for value in values) and sum(values[2:]) < sum(values[:2])


def status(out_dir: str | Path, budget: int = 15) -> dict[str, Any]:
    reports = load_rounds(out_dir)
    rows = [_row(r) for r in reports]
    for previous, row in zip(rows, rows[1:]):
        a, b = previous["inputs"], row["inputs"]
        row["changed"] = sorted(k for k in set(a) | set(b) if a and b and a.get(k) != b.get(k))
    if rows:
        rows[0]["changed"] = []
    questioned = [r for r in rows if r["questions_run"]]
    stop: list[str] = []
    if any(r["passed"] and r["new_questions"] > 0 for r in rows):
        stop.append("released on a round that added new questions")
    if len(rows) >= budget:
        stop.append(f"round budget used ({len(rows)} of {budget})")
    last = questioned[-4:]
    if len(last) == 4:
        question_reports = [r for r in reports if r.get('questions')][-4:]
        stalled = all(not _closed_question_finding(before, after)
                      and left['holdout_share'] is not None and right['holdout_share'] is not None
                      and right['holdout_share'] >= left['holdout_share']
                      for before, after, left, right in zip(question_reports, question_reports[1:], last, last[1:]))
        if stalled:
            stop.append("three rounds in a row closed no finding and did not lower the hold-out red-flag share")
    warnings = []
    for row in rows:
        data_changes = [c for c in row.get("changed", []) if c != "question_contract"]
        if len(data_changes) > 1:
            warnings.append(f"round {row['round']}: {len(data_changes)} inputs changed ({', '.join(data_changes)}); "
                            "log which change targets which finding")
    # Rounds that closed no open question finding, and questions that stay open.
    open_sets = [(str(r["round_id"]), {f["finding_key"] for f in (r.get("questions") or {}).get("findings", []) if f.get("status") == "open"})
                 for r in reports if r.get("questions")]
    for (_, before), (rid, after) in zip(open_sets, open_sets[1:]):
        if before and not (before - after):
            warnings.append(f"round {rid} closed no open question finding")
    history = ((reports[-1].get("questions") or {}).get("history") or {}) if reports else {}
    stuck = sorted(q for q, h in history.items() if len(h) >= 3 and "P" not in h[-3:]
                   and f"business_question|{q}|" in (open_sets[-1][1] if open_sets else set()))
    if stuck:
        warnings.append(f"{len(stuck)} open questions not plausible for 3 or more rounds: {', '.join(stuck)}")
    if rows and not rows[-1]["questions_run"]:
        warnings.append(f"round {rows[-1]['round']} ran without --questions: it cannot be released")
    return {"rounds": rows, "rounds_used": len(rows), "budget": budget, "stop_conditions": stop,
            "should_stop": bool(stop), "released": any(r["passed"] for r in rows), "warnings": warnings}


def compare(out_dir: str | Path, before: str, after: str) -> dict[str, Any]:
    """The facts for keeping or reverting a change: counts, benchmarks and findings that closed or opened."""
    ordered = load_rounds(out_dir)
    reports = {str(r["round_id"]): r for r in ordered}
    a, b = reports[str(before)], reports[str(after)]
    ra, rb = _row(a), _row(b)
    keys = ("open_high", "open_medium", "regressions", "holdout_share", "plausible_share", "profile_open")
    delta = {k: {"before": ra[k], "after": rb[k]} for k in keys}

    def findings(report):
        out = {f["finding_key"]: f for f in report["profile"]["findings"] if f.get("status", "open") == "open" and f["severity"] != "low"}
        for f in (report.get("questions") or {}).get("findings", []):
            if f.get("status") == "open":
                out[f["finding_key"]] = f
        return out
    fa, fb = findings(a), findings(b)
    bench = {x["benchmark_id"]: x.get("value") for x in a["benchmarks"]}
    benchmarks = {x["benchmark_id"]: {"before": bench.get(x["benchmark_id"]), "after": x.get("value")}
                  for x in b["benchmarks"] if bench.get(x["benchmark_id"]) != x.get("value")}
    changed = sorted(k for k in set(ra["inputs"]) | set(rb["inputs"]) if ra["inputs"].get(k) != rb["inputs"].get(k))
    better = (rb["open_high"] or 0, rb["open_medium"] or 0) < (ra["open_high"] or 0, ra["open_medium"] or 0) and not rb["regressions"]
    result = {"before": before, "after": after, "inputs_changed": changed, "counts": delta, "benchmarks_changed": benchmarks,
            "closed": [fa[k]["message"][:160] for k in fa if k not in fb],
            "opened": [fb[k]["message"][:160] for k in fb if k not in fa],
            "suggestion": "keep (fewer open findings, no regressions)" if better else
                          "revert, unless the target finding closed and the rest is noise (check the hold-out range)"}
    qa, qb = a.get('questions') or {}, b.get('questions') or {}
    va, vb = qa.get('sql_query_versions') or {}, qb.get('sql_query_versions') or {}
    revised = {qid for qid in set(va) | set(vb) if va.get(qid, 1) != vb.get(qid, 1)}
    left, right = sorted((ordered.index(a), ordered.index(b)))
    for report in ordered[left + 1:right + 1]:
        revised.update(row['question_id'] for row in (report.get('questions') or {}).get('sql_revisions', []))
    if revised:
        def corrected(finding):
            return (finding.get('object_name', '').removeprefix('question.') in revised or
                    any(finding.get('finding_key') == f'business_question|{qid}|' for qid in revised))
        comparable = {label: {severity: sum(f.get('status') == 'open' and f.get('severity') == severity and not corrected(f)
                         for f in (report.get('questions') or {}).get('findings', []))
                         for severity in ('high', 'medium')} for label, report in (('before', a), ('after', b))}
        improved = tuple(comparable['after'][s] for s in ('high', 'medium')) < tuple(comparable['before'][s] for s in ('high', 'medium'))
        result.update(sql_revised_questions=sorted(revised), comparable_question_counts=comparable,
                      query_corrections={'closed': [fa[k]['message'][:160] for k in fa if k not in fb and corrected(fa[k])],
                                         'opened': [fb[k]['message'][:160] for k in fb if k not in fa and corrected(fb[k])]},
                      closed=[fa[k]['message'][:160] for k in fa if k not in fb and not corrected(fa[k])],
                      opened=[fb[k]['message'][:160] for k in fb if k not in fa and not corrected(fb[k])],
                      suggestion=('keep (fewer comparable open findings, no regressions; SQL corrections excluded)'
                                  if improved and not rb['regressions'] else
                                  'review comparable findings; SQL corrections alone do not establish generated-data improvement'))
        result['query_correction_counts'] = {'questions': len(revised),
            **{key: len(value) for key, value in result['query_corrections'].items()}}
    return result


def print_status(result: dict[str, Any]) -> None:
    print(f"{'round':>6} {'pass':>5} {'hard':>5} {'prof':>5} {'Q':>4} {'new':>4} {'plaus':>6} {'high':>5} {'med':>4} {'regr':>5} {'holdout':>10}  changed")
    for r in result["rounds"]:
        plaus = f"{r['plausible_share']:.0%}" if r["plausible_share"] is not None else "-"
        hold = (f"{r['holdout_share']:.0%}" + (f"/{r['holdout_questions']}" if r["holdout_questions"] is not None else "")
                if r["holdout_share"] is not None else "-")
        print(f"{r['round']:>6} {str(r['passed'])[0]:>5} {str(r['hard'])[0]:>5} {r['profile_open']:>5} {r['questions']:>4} "
              f"{r['new_questions']:>4} {plaus:>6} {str(r['open_high'] if r['open_high'] is not None else '-'):>5} "
              f"{str(r['open_medium'] if r['open_medium'] is not None else '-'):>4} {str(r['regressions'] if r['regressions'] is not None else '-'):>5} "
              f"{hold:>10}  {', '.join(r.get('changed', []))}")
    print(f"rounds used: {result['rounds_used']} of {result['budget']}; released: {result['released']}")
    for w in result["warnings"]:
        print(f"warning: {w}")
    print("STOP: " + "; ".join(result["stop_conditions"]) if result["should_stop"] else "continue the loop: no stop condition met")
