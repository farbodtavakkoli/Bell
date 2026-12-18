"""One evaluation round over a generated (or existing) world, and the brief for the next fix.

A round runs, in order: the compiled hard checks, the telco concept checks, the static realism
profile, the business-rate benchmarks and, when chat models are configured, the business
question loop. It writes ``report.json`` and ``brief.md`` to the round directory. The brief
lists what is open, with evidence and the world or binding setting that most likely controls
it, so a coding agent can make one change and run the next round.

The world is released when every hard check passes, the profile has no open high or medium
finding, no benchmark fails, and the question loop (if run) meets its release criteria.
"""

from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import re
from typing import Any, Callable
from time import monotonic

from ..benchmarks import compile_benchmarks, compile_concept_checks, run_benchmarks
from ..controls import compile_checks, run_checks, summarize
from .profile import config_for, profile


# Which setting most likely moves each benchmark: (file, key, direction hint).
BENCHMARK_KNOBS = {
    "monthly_churn_rate": ("world", "churn_share", "share of customers leaving per 90 days"),
    "average_invoice_total": ("binding", "parameters.offering_price_tiers / offering prices", "plan prices and extra lines"),
    "lines_per_invoice": ("binding", "parameters.extra_line_probability, parameters.subscriptions_per_customer", "charges per bill"),
    "on_time_payment_share": ("binding", "parameters.payer_mix", "payer profiles and their on-time probability"),
    "unpaid_invoice_share": ("binding", "parameters.payer_mix.non_payer, parameters.payer_mix.late", "payers who never or rarely pay"),
    "tickets_per_100_customer_months": ("binding", "parameters.tickets_per_customer_month", "routine contact rate"),
    "outage_ticket_lift": ("binding", "parameters.outage_ticket_multiplier, parameters.outages_per_element_month", "contacts while the network is down"),
    "usage_events_per_subscription_day": ("binding", "parameters.usage_events_per_day", "usage records per day by type"),
    "subscriptions_per_customer": ("binding", "parameters.subscriptions_per_customer", "services per customer"),
}


@contextmanager
def _phase_timer(phase, callback, evaluation_started):
    """Observe one operation without changing its arguments, result or execution order."""
    if callback is None:
        yield
        return
    started = monotonic()
    callback({"event": "phase_started", "phase": phase,
              "elapsed_seconds": started - evaluation_started})
    try:
        yield
    except BaseException:
        finished = monotonic()
        callback({"event": "phase_failed", "phase": phase,
                  "phase_seconds": finished - started,
                  "elapsed_seconds": finished - evaluation_started})
        raise
    else:
        finished = monotonic()
        callback({"event": "phase_complete", "phase": phase,
                  "phase_seconds": finished - started,
                  "elapsed_seconds": finished - evaluation_started})


def evaluate_round(spec: dict[str, Any], *, round_id: str, out_dir: str | Path, scalar: Callable[[str], Any],
                   rows: Callable[[str], list[dict[str, Any]]], table_ref: Callable[[str], str], dialect: str,
                   binding: dict[str, Any] | None = None, profile_overrides: dict[str, Any] | None = None,
                   question_loop=None, run_many: Callable[[list[str]], list[Any]] | None = None,
                   inputs: dict[str, str] | None = None,
                   progress: Callable[[str], None] | None = None,
                   parallel_questions: bool = False,
                   query_cache: str | Path | None = None,
                   phase_progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """One round. ``inputs`` (file name -> content hash, see ``telco-synthetic-data-framework status``) is recorded so
    later rounds can show what changed in between. Optional ``phase_progress`` receives
    phase start/completion/failure metadata and monotonic wall times. Existing string
    ``progress`` messages and report contents are unchanged. Callback errors propagate."""
    out = Path(out_dir) / f"round_{round_id}"
    out.mkdir(parents=True, exist_ok=True)
    notify = progress or (lambda phase: None)
    evaluation_started = monotonic() if phase_progress is not None else None
    cached = None
    if query_cache is not None:
        if run_many is None:
            raise ValueError('query_cache requires a bulk SQL reader')
        from ..query_cache import CachedReads
        notify('Fingerprinting persisted public tables for validation reuse')
        with _phase_timer('snapshot_fingerprints', phase_progress, evaluation_started):
            cached = CachedReads(spec, table_ref, scalar, rows, run_many, query_cache, dialect=dialect)
        scalar, rows, run_many = cached.scalar, cached.rows, cached.scalars

    def ask_questions():
        notify('Evaluating business questions with the SQL agent and judges')
        with _phase_timer("business_questions", phase_progress, evaluation_started):
            return question_loop.round(round_id)

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=1) as question_executor:
        questions_future = question_executor.submit(ask_questions) if parallel_questions and question_loop is not None else None
        notify('Checking schema consistency')
        with _phase_timer("schema_checks", phase_progress, evaluation_started):
            checks = run_checks(compile_checks(spec, table_ref, dialect=dialect), scalar, run_many)
        concept_checks, benchmarks = [], []
        if binding:
            notify('Checking business consistency and rate benchmarks')
            with _phase_timer("concept_checks", phase_progress, evaluation_started):
                concept_checks = run_checks(compile_concept_checks(spec, binding, table_ref, dialect=dialect), scalar, run_many)
            with _phase_timer("benchmarks", phase_progress, evaluation_started):
                benchmarks = run_benchmarks(compile_benchmarks(spec, binding, table_ref, dialect=dialect), scalar)
        notify('Profiling data realism')
        with _phase_timer("profile", phase_progress, evaluation_started):
            static = profile(spec, rows, table_ref, dialect=dialect, config=config_for(spec, _pack_triage(binding, profile_overrides)))
        questions = (questions_future.result() if questions_future is not None else ask_questions()) if question_loop is not None else None

        cache_summary = None
        if cached is not None:
            notify('Verifying public tables remained unchanged during evaluation')
            with _phase_timer('snapshot_verification', phase_progress, evaluation_started):
                cache_summary = cached.finish()
        hard = summarize(checks + concept_checks)
        failing_benchmarks = [b for b in benchmarks if b["status"] in {"FAIL", "ERROR"}]
        release = {
            "hard_checks_passed": hard["release_passed"],
            "profile_passed": static["release"]["passed"],
            "benchmarks_passed": not failing_benchmarks,
            "questions_passed": None if questions is None else questions["release"]["passed"],
        }
        # A world is released only when the business questions ran and passed too.
        release["passed"] = all(v is True for v in release.values())
        report = {
            "round_id": round_id, "inputs": inputs or {}, "release": release, "hard_checks": hard,
            "failing_checks": [r for r in checks + concept_checks if r["status"] != "PASS"],
            "profile": static, "benchmarks": benchmarks,
            "questions": None if questions is None else {k: questions[k] for k in ("questions", "new_questions", "status_counts", "release", "findings")},
        }
        if cache_summary is not None:
            report['query_cache'] = cache_summary
        if report["questions"] is not None:
            report["questions"]["history"] = question_history(getattr(question_loop, "store", None))
            for key in ('sql_revisions', 'sql_revision_count', 'sql_query_versions'):
                if key in questions:
                    report['questions'][key] = questions[key]
        (out / "report.json").write_text(json.dumps(report, indent=1, default=str))
        (out / "brief.md").write_text(brief(report))
        notify('Evaluation complete')
        if phase_progress is not None:
            phase_progress({"event": "evaluation_complete", "elapsed_seconds": monotonic() - evaluation_started})
        return report


STATUS_LETTER = {"plausible": "P", "red_flag": "R", "needs_review": "N", "unanswerable": "U", "data_gap": "D", "sql_failed": "S", "judge_error": "E", "query_error": "Q"}


def question_history(store: str | Path | None) -> dict[str, str]:
    """Per question, one letter per round it was asked (P plausible, R red flag, N needs review,
    U unanswerable, D data gap, S SQL failed, E judge error), oldest first."""
    path = Path(store) / "verdicts.jsonl" if store else None
    if path is None or not path.exists():
        return {}
    by_question: dict[str, dict[str, str]] = {}
    for line in path.read_text().splitlines():
        try:
            v = json.loads(line)
        except ValueError:
            continue
        by_question.setdefault(v["question_id"], {})[str(v["round_id"])] = STATUS_LETTER.get(v.get("status"), "?")

    def order(r):
        return (0, int(r), "") if r.isdigit() else (1, 0, r)
    return {q: "".join(rounds[r] for r in sorted(rounds, key=order)) for q, rounds in by_question.items()}


def _pack_triage(binding: dict[str, Any] | None, overrides: dict[str, Any] | None) -> dict[str, Any] | None:
    """Findings the packs cause on purpose are accepted with their reason (discount lines are negative)."""
    concepts = (binding or {}).get("concepts", {})
    line = concepts.get("invoice_line", {})
    if not line.get("columns", {}).get("amount"):
        return overrides
    accepted = [{"finding_key_pattern": f"^negative_values\\|{re.escape(line['table'])}\\|{re.escape(line['columns']['amount'])}$",
                 "reason": "Discount and credit lines carry negative amounts by design."}]
    merged = dict(overrides or {})
    merged["accepted_findings"] = list(merged.get("accepted_findings", [])) + accepted
    return merged


# What usually controls each profile finding, for findings that carry no hint of their own.
DETECTOR_HINTS = {
    "all_null": "If the column should hold values, check its role (an end_time is filled only for rows that end; a "
                "retirement or expiry date needs some rows to end). Otherwise accept it with the business reason.",
    "mostly_null": "Same as all_null: the role decides when the column is filled.",
    "constant_column": "Give the column allowed_values (and value_weights) for the values the business uses, or accept it "
                       "(a single-currency operator).",
    "attribute_determines_attribute": "Two columns decide each other. If that is not a business rule, give one of them "
                                      "allowed_values and value_weights so they vary independently, or fix the pack that sets them.",
    "strong_association": "Two columns move together more than real data does; see attribute_determines_attribute.",
    "negative_values": "Set minimum: 0 on the column, or accept it when negatives are real (credits, adjustments).",
    "whole_number_amounts": "Amounts are all whole numbers: check the column type (decimal) and role (amount).",
    "uniform_time_of_day": "Times cluster at one hour: check the column role (event_time or start_time) so business hours apply.",
    "sequential_ids": "Patterned ids look synthetic: the column should have role identifier.",
    "simulator_vocabulary": "Values contain simulator words: change the allowed_values or the pack text that produced them.",
    "short_history": "Raise history_years in world.json.",
    "too_few_rows": "Volumes follow world.json (rows, or per + mean). Raise them if the business needs more, or accept for a small sample.",
    "benchmark_out_of_range": "See the benchmark's controlling setting in docs/reference.md.",
}


def _question_section(q: dict[str, Any]) -> list[str]:
    """The open business-question findings."""
    history = q.get("history") or {}
    open_q = [f for f in q["findings"] if f["status"] == "open"]
    lines = [f"## Business questions to fix next: {len(open_q)} open of {q['questions']} in bank ({q['new_questions']} new), "
             f"{q['status_counts']}", ""]
    qr = q["release"]
    lines.append(f"- release: {qr}")
    revisions = q.get('sql_revisions') or []
    if revisions:
        lines.append('- SQL measurement corrections: ' + ', '.join(row['question_id'] for row in revisions) +
                     '. These are not evidence of improved generated data.')
    if qr.get("holdout_questions", 0) < qr.get("min_holdout_questions", 0):
        lines.append(f"- only {qr['holdout_questions']} hold-out questions; release needs {qr['min_holdout_questions']}. "
                     "Run rounds that add questions (without --no-new-questions) until there are enough.")
    if qr.get("holdout_share_range"):
        low, high = qr["holdout_share_range"]
        lines.append(f"- hold-out red-flag share {qr['holdout_red_flag_share']:.0%} (95% range {low:.0%} to {high:.0%}): "
                     "a change of less than the range's width may be noise")
    stuck = sorted(qid for qid, h in history.items() if len(h) >= 3 and h[-3:].count("P") == 0
                   and any(f["object_name"] == f"question.{qid}" and f["status"] == "open" for f in open_q))
    if stuck:
        lines.append(f"- {len(stuck)} open questions have not been plausible for 3 or more rounds: {', '.join(stuck)}. "
                     "Fix these first.")
    lines.append("")
    for f in sorted(open_q, key=lambda f: ({"high": 0, "medium": 1, "low": 2}.get(f["severity"], 3), f["object_name"])):
        evidence = json.loads(f["evidence_json"])
        qid = f["object_name"].removeprefix("question.")
        past = f" (history {history[qid]})" if history.get(qid) else ""
        cause = evidence.get("likely_cause", "")
        lines.append(f"- {f['severity']} `{qid}`{past}: {f['message']}" + (f" Likely cause: {cause}" if cause else ""))
    lines.append("")
    return lines


def brief(report: dict[str, Any]) -> str:
    """What to fix next, most serious first, with evidence and the likely setting."""
    release = report["release"]
    if release.get("questions_passed") is None:
        others = all(v for k, v in release.items() if k not in {"passed", "questions_passed"})
        verdict = ("not released: checks, profile and benchmarks pass, but business questions were not run (add --questions)"
                   if others else "not released (business questions not run)")
    elif not release["passed"]:
        verdict = "not released"
    else:
        verdict = "RELEASED"
    lines = [f"# Round {report['round_id']}: {verdict}", ""]
    lines += [f"- {k.replace('_', ' ')}: {'not run' if v is None else v}" for k, v in report["release"].items() if k != "passed"]
    lines.append("")
    if report["failing_checks"]:
        lines += ["## Hard checks failing (fix first: these are consistency bugs)", ""]
        for r in report["failing_checks"]:
            lines.append(f"- `{r['check_id']}` ({r['severity']}): {r['violations']} violations. {r['description']} {r['error'] or ''}".rstrip())
        lines.append("")
    q = report.get("questions")
    if q:
        lines += _question_section(q)
    open_profile = [f for f in report["profile"]["findings"] if f.get("status", "open") == "open" and f["severity"] in {"high", "medium"}]
    if open_profile:
        lines += ["## Static realism findings (high and medium; after the questions above)", ""]
        for f in open_profile:
            where = f"{f['object_name']}.{f['column_name']}" if f.get("column_name") else f["object_name"]
            lines.append(f"- {f['severity']} `{f['detector']}` on `{where}`: {f.get('message', '')}")
            hint = f.get("hint") or DETECTOR_HINTS.get(f["detector"])
            if hint:
                lines.append(f"  - setting or fix: {hint}")
        lines.append("")
    bad = [b for b in report["benchmarks"] if b["status"] in {"FAIL", "ERROR"}]
    if bad:
        lines += ["## Benchmarks out of range", ""]
        for b in bad:
            where, key, what = BENCHMARK_KNOBS.get(b["benchmark_id"], ("", "", ""))
            value = "error" if b["value"] is None else f"{b['value']:.4g}"
            lines.append(f"- `{b['benchmark_id']}` = {value}, expected {b['low']} to {b['high']}. Likely setting: {where} `{key}` ({what}). {b['error'] or ''}".rstrip())
        lines.append("")
    skipped = [b for b in report["benchmarks"] if b["status"] in {"NOT_APPLICABLE", "NO_DATA"}]
    if skipped:
        lines += ["## Benchmarks not measured", ""]
        lines += [f"- `{b['benchmark_id']}`: {b['status']} ({b['error'] or 'not enough rows'})" for b in skipped]
        lines.append("")
    lines += ["## Rules for the next change", "",
              "- Fix hard checks first; never relax a check to make it pass.",
              "- Fix the open question findings above first: check each against the data, then change a setting or the code. "
              "Profile findings and benchmarks come after them.",
              "- One change per cause. Several causes can change in one round; log which change targets which finding.",
              "- Do not tune to hold-out questions; they measure, they do not steer.",
              "- Accept or defer a finding only with a written reason (profile overrides or the question contract's triage).",
              ""]
    return "\n".join(lines)
