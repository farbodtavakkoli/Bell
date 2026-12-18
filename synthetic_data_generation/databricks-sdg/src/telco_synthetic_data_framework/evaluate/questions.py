"""Business-question evaluation: the deterministic parts.

Prompts for question writing and judging, duplicate removal, hold-out assignment, verdict
combination, regression detection and conversion to findings. `loop.py` calls the models and
the engine; the SQL safety guard (`check_query`) and the SQL-writing prompt live there too.
"""

from __future__ import annotations

from collections import Counter
import hashlib
import json
import math
import re
from typing import Any, Iterable


SEVERITY_RANK = {"none": 0, "low": 1, "medium": 2, "high": 3}


# ----------------------------------------------------------------------------- parsing


def parse_json(text: str) -> Any:
    """First JSON object or array in a model reply, tolerating code fences and prose."""
    cleaned = re.sub(r"```(?:json)?", "", text).strip()
    starts = [i for i in (cleaned.find("{"), cleaned.find("[")) if i >= 0]
    if not starts:
        raise ValueError(f"No JSON in reply: {text[:200]!r}")
    start = min(starts)
    closing = "}" if cleaned[start] == "{" else "]"
    end = cleaned.rfind(closing)
    return json.loads(cleaned[start : end + 1])


# ----------------------------------------------------------------------------- bank


def question_id(text: str) -> str:
    normalized = re.sub(r"\s+", " ", text.strip().lower())
    return "BQ-" + hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:10]


def holdout_score(qid: str) -> float:
    """Stable 0-1 draw from the id."""
    return int(hashlib.sha256(f"holdout|{qid}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


def is_holdout(qid: str, share: float) -> bool:
    """The same question is always in or out."""
    return holdout_score(qid) < share


def pick_holdouts(new_ids: list[str], bank_size: int, bank_holdouts: int, share: float, minimum: int) -> set[str]:
    """Hold-outs among new questions: the share, and enough for the release minimum as soon as
    the bank can spare them (never more than half the bank). Chosen by the stable draw, lowest first."""
    total = bank_size + len(new_ids)
    target = min(max(round(share * total), minimum), total // 2)
    by_share = {q for q in new_ids if is_holdout(q, share)}
    extra = max(0, target - bank_holdouts - len(by_share))
    rest = sorted((q for q in new_ids if q not in by_share), key=holdout_score)
    return by_share | set(rest[:extra])


def coverage(bank: list[dict[str, Any]], contract: dict[str, Any]) -> dict[str, Any]:
    """Counts per persona, domain and type, plus the thinnest cells for the generator."""
    personas = Counter(row["persona_id"] for row in bank)
    types = Counter(row["question_type"] for row in bank)
    domains = Counter(domain for row in bank for domain in row["domains"])
    cross = sum(len(set(row["domains"])) >= 2 for row in bank)
    gaps = {
        "personas": sorted((p["persona_id"] for p in contract["personas"]), key=lambda p: personas.get(p, 0))[:4],
        "domains": sorted(contract["domains"], key=lambda d: domains.get(d, 0))[:5],
        "question_types": sorted((t["type_id"] for t in contract["question_types"]), key=lambda t: types.get(t, 0))[:3],
    }
    return {
        "questions": len(bank),
        "by_persona": dict(personas),
        "by_type": dict(types),
        "by_domain": dict(domains),
        "cross_domain_share": round(cross / len(bank), 3) if bank else 0.0,
        "gaps": gaps,
    }


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a) * sum(y * y for y in b))
    return dot / norm if norm else 0.0


def select_new_questions(
    candidates: list[dict[str, Any]],
    candidate_vectors: list[list[float]],
    bank_vectors: list[list[float]],
    *,
    threshold: float,
    limit: int,
) -> list[dict[str, Any]]:
    """Drop near-duplicates of the bank and of each other, keeping the first of each group."""
    kept: list[dict[str, Any]] = []
    kept_vectors: list[list[float]] = []
    for candidate, vector in zip(candidates, candidate_vectors):
        if any(cosine(vector, other) >= threshold for other in bank_vectors + kept_vectors):
            continue
        kept.append(candidate)
        kept_vectors.append(vector)
        if len(kept) >= limit:
            break
    return kept


# ----------------------------------------------------------------------------- prompts


EXAMPLE_QUESTIONS = [
    "How does churn differ across customer segments?",
    "How does network quality relate to the number of tickets opened and to customer churn?",
    "How does ARPU differ by plan and region?",
]


def generation_messages(
    contract: dict[str, Any],
    *,
    persona: dict[str, Any],
    count: int,
    schema_text: str,
    existing_questions: Iterable[str],
    gaps: dict[str, Any],
) -> list[dict[str, str]]:
    """``schema_text`` here is the business view of the tables (names and what each holds), not
    their columns: questions are about the business, and the SQL agent works out the columns."""
    types = "\n".join(f"- {t['type_id']}: {t['description']}" for t in contract["question_types"])
    existing = "\n".join(f"- {q}" for q in list(existing_questions)[-60:]) or "- (none yet)"
    examples = "\n".join(f"- {q}" for q in contract.get("example_questions", EXAMPLE_QUESTIONS))
    system = (
        "You write the business questions that managers at a telecom operator ask their analytics team. "
        "Each one is a plain question about the business, the kind asked in a meeting, that an analyst answers with "
        "one to three simple queries. Return JSON only."
    )
    user = f"""World: {contract['world_context']}

You are writing for: {persona['title']} (cares about {persona['cares_about']}).

What the data covers:
{schema_text}

Question types:
{types}

The style wanted (examples of style only: do not copy them, keep to their topics, or ask about things the data above does not cover):
{examples}

Write {count} new questions this person would really ask. Rules:
- Ask only what the data listed above can answer. If an area is not in that list, do not ask about it.
- Plain business words. Never name tables, columns, codes or status values, and do not list categories in brackets.
- One idea per question, broken down by at most two things (segment, plan, region, month, technology, channel).
- Answerable with one to three simple queries: counts, rates, averages or totals, grouped and compared.
- About the business as a whole, never about single customers, records or IDs.
- At least {int(contract['batch']['cross_domain_share'] * 100)}% must connect two areas of the business that the data covers (for example network quality and churn, care contacts and revenue).
- Mix the question types; favour these under-covered types: {', '.join(gaps['question_types'])}; and areas: {', '.join(gaps['domains'])}.
- Do not repeat or lightly reword these existing questions, and do not pair the same two areas as one of them:
{existing}
- For each question, write what an experienced telco analyst would expect to see (direction, rough range) BEFORE seeing the data.

Return a JSON array of objects with keys:
"question", "question_type" (one of the type ids), "domains" (list of domain names from: {', '.join(contract['domains'])}), "expectation".
"""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def judge_messages(
    contract: dict[str, Any],
    *,
    question: dict[str, Any],
    sql: str | None,
    approach: str | None,
    columns: list[str],
    rows: list[list[Any]],
    error: str | None,
    results: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    rubric = "\n".join(f"- {r['criterion']}: {r['question']}" for r in contract["judge_rubric"])
    severity = "\n".join(f"- {k}: {v}" for k, v in contract["severity_guide"].items())
    limit = contract["batch"]["result_row_limit"]
    if error:
        answer_text = f"SQL used: {sql or '(none)'}\nApproach: {approach or ''}\nQuery error: {error}"
    else:
        # One to three queries; each result is shown with the query that made it.
        parts = results or [{"sql": sql, "columns": columns, "rows": rows}]
        answer_text = f"Approach: {approach or ''}\n" + "\n\n".join(
            f"Query {i + 1}: {p['sql']}\nResult {i + 1}: " + json.dumps({"columns": p["columns"], "rows": p["rows"][:limit]}, default=str)
            for i, p in enumerate(parts))
    system = (
        "You are a veteran telecom analyst reviewing whether a synthetic operator's data looks real. "
        "First check each query: a join that counts rows more than once, a period other than the data's, or a wrong "
        "filter makes a number wrong without the data being wrong. Then judge the numbers, not the writing. Be specific and cite values. "
        "Do not penalise the data for being fictional or small; judge plausibility for an operator of the stated size. Return JSON only."
    )
    user = f"""World: {contract['world_context']}

Question from the {question['persona_id']}: {question['question']}
What an analyst expected beforehand: {question['expectation']}

{answer_text}

Criteria:
{rubric}

Severity:
{severity}

Return JSON with keys:
"answerable" (true/false), "magnitude", "direction", "consistency", "labels", "too_perfect" (each "ok", "concern" or "unclear"),
"severity" ("none", "low", "medium" or "high", for the data alone),
"query_problem" (one sentence when a number is wrong because of the query, not the data: rows counted twice by a join, the wrong period, a wrong filter; else ""),
"red_flag" (one sentence naming a problem in the data itself, with the values that show it, or "" if none),
"suspect" (the table and column a data problem most likely comes from, as table.column, or ""),
"data_gap" (when the schema holds the answer but the rows or values for it are empty, zero or null: one sentence naming the table and column, else ""),
"likely_cause" (one sentence on what in the data generation could cause it, or "")."""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


# ----------------------------------------------------------------------------- verdicts


def combine_verdicts(judgements: list[dict[str, Any]]) -> dict[str, Any]:
    """Two judges agree on a red flag, agree it is plausible, or disagree (needs review)."""
    valid = [j for j in judgements if isinstance(j, dict) and j.get("severity") in SEVERITY_RANK]
    if not valid:
        return {"status": "judge_error", "severity": "none", "red_flag": "", "agreement": 0.0}
    problems = [str(j.get("query_problem") or "").strip() for j in valid]
    if all(problems):
        # Every judge says the query, not the data, is wrong: the SQL is rewritten with that
        # feedback and the data is not judged on it.
        return {"status": "query_error", "severity": "none", "red_flag": "", "query_problem": problems[0],
                "likely_cause": "", "agreement": 1.0}
    flags = [SEVERITY_RANK[j["severity"]] >= SEVERITY_RANK["medium"] for j in valid]
    unanswerable = [j.get("answerable") is False and not str(j.get("data_gap") or "").strip() for j in valid]
    gaps = [bool(str(j.get("data_gap") or "").strip()) for j in valid]
    worst = max(valid, key=lambda j: SEVERITY_RANK[j["severity"]])
    mildest = min(valid, key=lambda j: SEVERITY_RANK[j["severity"]])
    if all(gaps):
        # The schema holds the answer but the generated data is empty there: a realism defect to fix.
        status = "data_gap"
        severity = worst["severity"] if SEVERITY_RANK[worst["severity"]] >= SEVERITY_RANK["medium"] else "medium"
    elif all(unanswerable):
        status, severity = "unanswerable", worst["severity"] if worst["severity"] != "none" else "medium"
    elif all(flags):
        status, severity = "red_flag", mildest["severity"]
    elif any(flags):
        status, severity = "needs_review", "low"
    else:
        status, severity = "plausible", "none" if worst["severity"] == "none" else "low"
    return {
        "status": status,
        "severity": severity,
        "red_flag": (worst.get("red_flag") or worst.get("data_gap") or "") if status != "plausible" else "",
        "data_gap": next((j["data_gap"] for j in valid if str(j.get("data_gap") or "").strip()), "") if status == "data_gap" else "",
        "likely_cause": worst.get("likely_cause", ""),
        "suspect": worst.get("suspect", "") if status != "plausible" else "",
        "agreement": sum(flags) / len(flags) if status != "needs_review" else 0.5,
    }


def is_regression(previous_status: str | None, status: str) -> bool:
    return previous_status == "plausible" and status in {"red_flag", "unanswerable", "data_gap"}


def triage_decision(verdict: dict[str, Any], contract: dict[str, Any] | None) -> dict[str, Any] | None:
    """A recorded review applies only within its severity bound and never to a holdout."""
    if verdict.get("holdout"):
        return None
    triage = {row["question_id"]: row for row in (contract or {}).get("triage", [])}
    decision = triage.get(verdict["question_id"])
    if decision is None:
        return None
    ceiling = decision.get("max_severity", "medium")
    if ceiling not in {"low", "medium", "high"}:
        raise ValueError("question triage max_severity must be low, medium or high")
    return decision if SEVERITY_RANK[verdict["severity"]] <= SEVERITY_RANK[ceiling] else None


def verdict_findings(verdicts: list[dict[str, Any]], contract: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Backlog rows for red flags.

    Hold-out questions are recorded but not open for fixing. A reviewer can accept a red
    flag as realistic or defer it, each with a reason, in the contract's ``triage`` list.
    """
    findings = []
    for v in verdicts:
        if v["status"] not in {"red_flag", "unanswerable", "data_gap", "needs_review"}:
            continue
        decision = triage_decision(v, contract)
        status = "holdout" if v["holdout"] else (decision["status"] if decision else "open")
        findings.append({
            "finding_key": f"business_question|{v['question_id']}|",
            "detector": f"business_question_{v['status']}",
            "severity": v["severity"],
            "domain": (v["domains"] or ["general"])[0],
            "object_name": f"question.{v['question_id']}",
            "columns": "",
            "message": f"[{v['persona_id']}] {v['question']} — {v['red_flag'] or 'judges disagree'}",
            "evidence_json": json.dumps({
                "question": v["question"], "expectation": v["expectation"], "sql": v["sql"],
                "result_preview": v["result_preview"], "judges": v["judgements"], "regression": v["regression"],
                "likely_cause": v.get("likely_cause", ""),
            }, default=str),
            "status": status,
            "triage_reason": (
                "hold-out question: measured, not used to choose fixes" if v["holdout"]
                else decision["reason"] if decision else None
            ),
        })
    return findings


def wilson_interval(flagged: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """95% range for a share measured on few questions."""
    if total == 0:
        return 0.0, 1.0
    p = flagged / total
    centre = (p + z * z / (2 * total)) / (1 + z * z / total)
    half = z * ((p * (1 - p) / total + z * z / (4 * total * total)) ** 0.5) / (1 + z * z / total)
    return max(0.0, centre - half), min(1.0, centre + half)


def question_release(verdicts: list[dict[str, Any]], backlog: list[dict[str, Any]], contract: dict[str, Any]) -> dict[str, Any]:
    criteria = contract["release_criteria"]
    open_rows = [r for r in backlog if r["status"] == "open"]
    high = sum(r["severity"] == "high" for r in open_rows)
    medium = sum(r["severity"] == "medium" for r in open_rows)
    regressions = sum(bool(v["regression"]) for v in verdicts)
    holdout = [v for v in verdicts if v["holdout"]]
    holdout_flagged = sum(v["status"] in {"red_flag", "unanswerable", "data_gap"} for v in holdout)
    holdout_flag_share = holdout_flagged / len(holdout) if holdout else 0.0
    low, high_end = wilson_interval(holdout_flagged, len(holdout))
    # With few hold-outs one question moves the share by many points: require enough of them.
    min_holdouts = int(criteria.get("min_holdout_questions", 15))
    per_persona = Counter(v["persona_id"] for v in verdicts)
    thin = [p["persona_id"] for p in contract["personas"] if per_persona.get(p["persona_id"], 0) < int(criteria["min_questions_per_persona"])]
    passed = (
        high <= int(criteria["max_open_high"]) and medium <= int(criteria["max_open_medium"])
        and regressions <= int(criteria["max_regressions"])
        and holdout_flag_share <= float(criteria["max_holdout_red_flag_share"]) and not thin
        and len(holdout) >= min_holdouts
    )
    return {"passed": passed, "open_high": high, "open_medium": medium, "regressions": regressions,
            "holdout_red_flag_share": round(holdout_flag_share, 4), "holdout_questions": len(holdout),
            "holdout_share_range": [round(low, 3), round(high_end, 3)], "min_holdout_questions": min_holdouts,
            "thin_personas": thin}
