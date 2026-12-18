"""The generative business-question loop for any schema, on any engine, with any chat models.

Each round:
1. add new questions (personas x question types x domains), dropping near-duplicates;
2. write SQL once per question and freeze it when it runs, so later rounds re-ask the same
   question of new data;
3. answer every question in the bank;
4. two judges rate each answer; their verdicts are combined (both flag: red flag; one flags:
   needs review);
5. compare with the previous round (plausible before, flagged now: a regression).

State lives in a directory of JSON files (``bank.json``, ``verdicts.jsonl``), so the loop runs
the same on a laptop, in a Databricks job writing to a volume, or in CI. Hold-out questions
(a fixed share, by id) are measured but never used to choose fixes.
"""

from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import re
from time import monotonic
from typing import Any, Callable

import sqlglot
from sqlglot import exp

from ..llm import ChatModel, parse_json
from ..spec import table_index
from .questions import (
    EXAMPLE_QUESTIONS, combine_verdicts, coverage, generation_messages, is_regression, pick_holdouts, judge_messages, question_id,
    question_release, triage_decision, verdict_findings,
)


PERSONAS = [
    {"persona_id": "cfo", "title": "CFO", "cares_about": "revenue, ARPU, collections, bad debt, margin by plan and region", "needs": ["invoice"]},
    {"persona_id": "billing_ops", "title": "Billing operations manager", "cares_about": "invoice accuracy, late payment, adjustments, unpaid bills", "needs": ["invoice"]},
    {"persona_id": "marketing", "title": "Marketing and retention lead", "cares_about": "churn, plan mix, segments at risk, tenure, upgrades", "needs": ["customer"]},
    {"persona_id": "care_lead", "title": "Customer care director", "cares_about": "contact volume, resolution time, repeat contacts, drivers of contact", "needs": ["ticket"]},
    {"persona_id": "network_ops", "title": "Head of network operations", "cares_about": "outages, restoration time, usage load, which customers an outage hit", "needs": ["network_element"]},
    {"persona_id": "product", "title": "Product manager", "cares_about": "plan and product adoption, usage per plan, price points, add-ons", "needs": ["offering"]},
    {"persona_id": "field_ops", "title": "Field operations manager", "cares_about": "work orders, appointments, technician visits, equipment", "needs_tables": ("work_order", "visit", "appointment", "technician")},
    {"persona_id": "enterprise_sales", "title": "Enterprise sales director", "cares_about": "business accounts, contracts, SLAs, account revenue", "needs_tables": ("enterprise", "business_account", "sla")},
]

QUESTION_TYPES = [
    {"type_id": "comparison", "description": "how something differs across segments, plans, regions, technologies or channels"},
    {"type_id": "trend", "description": "how something moved over the months in the data"},
    {"type_id": "relationship", "description": "how one part of the business relates to another, such as network quality and churn"},
    {"type_id": "driver", "description": "what most explains a headline number, such as which plans drive revenue growth"},
    {"type_id": "rate", "description": "a headline rate or share, such as churn rate or on-time payment share, with one breakdown"},
]

RUBRIC = [
    {"criterion": "answerable", "question": "Could this schema answer the question at all? False only when no table or column could hold the answer (a schema gap). If the schema has the place for it but the result is empty, zero or null, it is answerable and that is a data gap: name it in data_gap. A zero in a small group (fewer than about 30 rows) can be chance: judge it as a magnitude question, not a data gap."},
    {"criterion": "magnitude", "question": "Are the sizes believable for an operator of this kind and scale over this period (rates, amounts, counts, durations)?"},
    {"criterion": "direction", "question": "Do relationships and comparisons point the way an experienced telco analyst would expect, or is there a credible reason they do not?"},
    {"criterion": "consistency", "question": "Do the numbers agree with each other (shares sum sensibly, counts fit inside totals, dates in order)?"},
    {"criterion": "labels", "question": "Do names and labels in the result look like a real operator's (market, plan, partner and product names), not generated placeholders such as 'Salem Geographic Area 84'?"},
    {"criterion": "too_perfect", "question": "Does anything look synthetic: perfect correlations, identical values across groups, round numbers, every group the same size, no noise?"},
]

SEVERITY = {
    "high": "A telco analyst would immediately distrust the dataset (impossible numbers, relationships backwards with no explanation, an obviously synthetic pattern, or a core question that cannot be answered).",
    "medium": "Clearly implausible or inconsistent but explainable by a modelling gap. Also: the question asks about a relationship that real telco data reliably shows (churn rising with repeated care contacts or outages, tickets rising with network problems, revenue rising with plan tier) and the result shows none of it, with groups large enough to show it. A weak or absent link where real data shows no firm pattern is not a problem.",
    "low": "Slightly odd or worth a note.",
    "none": "Plausible.",
}


def default_contract(spec: dict[str, Any], binding: dict[str, Any] | None = None, *, customers: int | None = None,
                     period: str | None = None, as_of: str | None = None) -> dict[str, Any]:
    """A question-loop contract for this schema: personas the schema can serve, its domains, defaults."""
    concepts = set((binding or {}).get("concepts", {}))
    names = [t["name"].lower() for t in spec["tables"]]
    personas = []
    for persona in PERSONAS:
        if "needs" in persona and binding is not None and not set(persona["needs"]) <= concepts:
            continue
        if "needs_tables" in persona and not any(w in n for n in names for w in persona["needs_tables"]):
            continue
        personas.append({k: v for k, v in persona.items() if k not in {"needs", "needs_tables"}})
    domains = sorted({t["name"].split(".")[0] for t in spec["tables"] if "." in t["name"]}) or ["all"]
    scale = (f" This dataset holds about {customers:,} customers: a sample of the operator described. Judge rates, shares "
             f"and per-customer figures against that operator; do not flag totals for being smaller than the whole operator"
             if customers else "")
    when = f" Data covers {period}." if period else ""
    if as_of:
        when += (f" The data is a snapshot taken at the end of {as_of}: treat {as_of} as today. Things that started "
                 f"shortly before then may not have finished (bills not yet due, tickets still open, months not over); "
                 f"fewer of them in the last weeks is expected, not missing data.")
    return {
        "loop_id": f"{spec['name']}_questions",
        "world_context": f"{spec.get('description') or spec['name']}{scale}.{when}".strip(),
        "personas": personas,
        "domains": domains,
        "question_types": QUESTION_TYPES,
        "example_questions": EXAMPLE_QUESTIONS,
        "judge_rubric": RUBRIC,
        "severity_guide": SEVERITY,
        "batch": {"initial_questions": 40, "new_questions_per_iteration": 15, "cross_domain_share": 0.6,
                  "duplicate_similarity": 0.8, "holdout_share": 0.2, "max_sql_attempts": 3, "max_queries": 3, "result_row_limit": 40, "parallelism": 6},
        "release_criteria": {"max_open_high": 0, "max_open_medium": 0, "max_regressions": 0,
                             "max_holdout_red_flag_share": 0.20, "min_questions_per_persona": 4, "min_holdout_questions": 15},
        "as_of": as_of,
        "period": period,
        "triage": [],
    }


def schema_text(spec: dict[str, Any], table_ref: Callable[[str], str]) -> str:
    """Tables, grain, columns and relationships as the question and SQL models see them."""
    lines = []
    for table in spec["tables"]:
        lines.append(f"{table_ref(table['name'])}: {table.get('grain') or table.get('description') or ''}".rstrip(": "))
        if table.get('grain') and table.get('description') and table['grain'] != table['description']:
            lines.append(f"  Context: {table['description']}")
        for column in table["columns"]:
            extra = f" one of {column['allowed_values']}" if column.get("allowed_values") else ""
            note = f" - {column['description']}" if column.get("description") else ""
            role = column.get("role")
            semantics = {
                "end_time": "actual lifecycle closure; not a scheduled expiry or due date",
                "planned_end": "planned date known in advance; may be after the snapshot",
            }.get(role, "")
            role_note = f" [role={role}{'; ' + semantics if semantics else ''}]" if role else ""
            lines.append(f"  {column['name']} {column['type']}{role_note}{extra}{note}"[:240])
        for fk in table.get("foreign_keys", []):
            lines.append(f"  -> {', '.join(fk['columns'])} references {table_ref(fk['references_table'])}({', '.join(fk['references_columns'])})")
            if fk.get('description'):
                lines.append(f"     Relationship meaning: {fk['description']}")
    return "\n".join(lines)


def business_text(spec: dict[str, Any]) -> str:
    """What each table holds, without its columns: what the question writer sees, so it asks about
    the business rather than about columns and codes."""
    lines = []
    for table in spec["tables"]:
        about = table.get("description") or table.get("grain") or ""
        lines.append(f"- {table['name'].split('.')[-1].replace('_', ' ')}: {about}".rstrip(": ")[:220])
    return "\n".join(lines)


def check_query(sql: str, allowed_tables: set[str], dialect: str) -> str | None:
    """None if ``sql`` is one read query over the allowed tables; otherwise the reason it is not."""
    text = sql.strip().rstrip(";")
    try:
        statements = [s for s in sqlglot.parse(text, read="databricks") if s is not None]
    except Exception as failure:  # noqa: BLE001
        return f"could not parse: {str(failure)[:200]}"
    if len(statements) != 1:
        return "only one statement is allowed"
    tree = statements[0]
    if not isinstance(tree, (exp.Select, exp.Union, exp.Intersect, exp.Except)) and not tree.find(exp.Select):
        return "only SELECT or WITH queries are allowed"
    if any(tree.find(kind) for kind in (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter, exp.Merge)):
        return "write statements are not allowed"
    for function in tree.find_all(exp.Anonymous, exp.ReadCSV) if hasattr(exp, "ReadCSV") else tree.find_all(exp.Anonymous):
        name = (function.name if isinstance(function, exp.Anonymous) else "read_csv").lower()
        if name.startswith(("read_", "glob", "load_", "http", "parquet_scan", "csv_scan")):
            return f"function {name} is not allowed"
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    allowed = {t.lower().replace('"', "").replace("`", "") for t in allowed_tables}
    used = set()
    for table in tree.find_all(exp.Table):
        parts = [p for p in (table.catalog, table.db, table.name) if p]
        name = ".".join(parts).lower()
        if name in ctes or (len(parts) == 1 and parts[0].lower() in ctes):
            continue
        used.add(name)
    bad = sorted(used - allowed)
    if bad:
        return f"tables not allowed: {bad}; use only {sorted(allowed)[:12]}..."
    if not used:
        return "the query reads no table"
    if re.search(r"(?i)\b(current_date|current_timestamp|now|getdate|today|sysdate)\b", text):
        return "do not use the current date; use the snapshot date given in the instructions"
    return None


def _shingles(text: str) -> Counter:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return Counter(" ".join(words[i:i + 2]) for i in range(max(1, len(words) - 1)))


def similarity(a: str, b: str) -> float:
    """Word-pair overlap; used to drop near-duplicate questions when no embedding model is set."""
    x, y = _shingles(a), _shingles(b)
    dot = sum(x[k] * y[k] for k in x)
    norm = math.sqrt(sum(v * v for v in x.values()) * sum(v * v for v in y.values()))
    return dot / norm if norm else 0.0


@dataclass
class Models:
    generator: ChatModel
    sql_agent: ChatModel
    judges: list[tuple[str, ChatModel]]
    embed: Callable[[list[str]], list[list[float]]] | None = None
    names: dict[str, Any] = field(default_factory=dict)


def queries_of(question: dict[str, Any]) -> list[str]:
    """A question's frozen queries: one to three (older banks hold one, as ``sql``)."""
    return list(question.get("queries") or ([question["sql"]] if question.get("sql") else []))


class QuestionLoop:
    def __init__(self, spec: dict[str, Any], contract: dict[str, Any], *, rows: Callable[[str], tuple[list[str], list[list[Any]]]],
                 table_ref: Callable[[str], str], dialect: str, models: Models, store: str | Path,
                 progress: Callable[[dict[str, Any]], None] | None = None):
        self.spec, self.contract, self.rows, self.table_ref, self.dialect = spec, contract, rows, table_ref, dialect
        self.models, self.store = models, Path(store)
        self.progress = progress
        self.store.mkdir(parents=True, exist_ok=True)
        self.batch = contract["batch"]
        self.schema = schema_text(spec, table_ref)
        self.business = business_text(spec)
        self.allowed = {table_ref(name) for name in table_index(spec)}

    # ------------------------------------------------------------------ state

    def bank(self) -> list[dict[str, Any]]:
        path = self.store / "bank.json"
        return json.loads(path.read_text()) if path.exists() else []

    def request_sql_revision(self, question_id: str, *, reason: str, expected_query_hash: str) -> dict[str, Any]:
        """Queue one explicit nonholdout SQL correction for the next round."""
        from .query_revisions import request_sql_revision
        return request_sql_revision(self.store, question_id, reason=reason, expected_query_hash=expected_query_hash)

    def previous_status(self) -> dict[str, str]:
        path = self.store / "verdicts.jsonl"
        latest: dict[str, str] = {}
        if path.exists():
            for line in path.read_text().splitlines():
                row = json.loads(line)
                latest[row["question_id"]] = row["status"]
        return latest

    def _parallel(self, function, items):
        with ThreadPoolExecutor(max_workers=int(self.batch["parallelism"])) as pool:
            return list(pool.map(function, items))

    # ------------------------------------------------------------------ steps

    def new_questions(self, bank: list[dict[str, Any]], count: int, round_id: str) -> list[dict[str, Any]]:
        cov = coverage(bank, self.contract)
        personas = self.contract["personas"]
        per_persona = math.ceil(count * 1.5 / max(1, len(personas)))
        minimum = int(self.contract.get("release_criteria", {}).get("min_questions_per_persona", 0))
        deficits = {p['persona_id']: max(0, minimum - cov['by_persona'].get(p['persona_id'], 0)) for p in personas}
        prioritize_coverage = bool(bank) and any(deficits.values())
        types = {t["type_id"] for t in self.contract["question_types"]}
        domains = set(self.contract["domains"])
        contract = {**self.contract, "batch": {**self.batch, "cross_domain_share": self.batch["cross_domain_share"]}}

        def ask(persona, written):
            own = [q["question"] for q in bank if q["persona_id"] == persona["persona_id"]]
            others = [q["question"] for q in bank if q["persona_id"] != persona["persona_id"]][-20:] + written
            try:
                items = parse_json(self.models.generator(generation_messages(
                    contract, persona=persona,
                    count=max(per_persona, min(count, deficits[persona['persona_id']])) if prioritize_coverage else per_persona,
                    schema_text=self.business, existing_questions=own + others, gaps=cov["gaps"])))
            except Exception:  # noqa: BLE001 - one persona failing does not stop the round
                return []
            clean = []
            for item in items if isinstance(items, list) else []:
                text = str(item.get("question", "")).strip()
                picked = [d for d in item.get("domains", []) if d in domains] or [sorted(domains)[0]]
                if text:
                    clean.append({"question": text, "persona_id": persona["persona_id"],
                                  "question_type": item.get("question_type") if item.get("question_type") in types else "comparison",
                                  "domains": picked, "expectation": str(item.get("expectation", ""))})
            return clean

        # One persona at a time, each seeing the questions written so far, so two personas do not
        # both ask the same pairing (care contacts against revenue).
        batches = []
        for persona in personas:
            batches.append(ask(persona, [q["question"] for b in batches for q in b]))
        # Interleave personas so de-duplication and the limit keep the mix balanced.
        candidates = [b[i] for i in range(max((len(b) for b in batches), default=0)) for b in batches if i < len(b)]
        threshold = float(self.batch.get("duplicate_similarity", 0.9))
        kept: list[dict[str, Any]] = []
        if self.models.embed:
            from .questions import select_new_questions
            vectors = self.models.embed([q["question"] for q in candidates]) if candidates else []
            bank_vectors = [q["embedding"] for q in bank if q.get("embedding")]
            kept = select_new_questions(candidates, vectors, bank_vectors, threshold=threshold,
                                        limit=len(candidates) if prioritize_coverage else count)
            by_text = {q["question"]: v for q, v in zip(candidates, vectors)}
            for q in kept:
                q["embedding"] = by_text[q["question"]]
        else:
            texts = [q["question"] for q in bank]
            for q in candidates:
                if all(similarity(q["question"], t) < threshold for t in texts):
                    kept.append(q)
                    texts.append(q["question"])
                if not prioritize_coverage and len(kept) >= count:
                    break
        if prioritize_coverage:
            # Reserve the refresh budget for missing persona coverage after novelty filtering.
            # Existing questions and frozen SQL are untouched; duplicates never fill a quota.
            priority, remainder = [], []
            remaining = dict(deficits)
            for question in kept:
                persona_id = question['persona_id']
                if remaining.get(persona_id, 0):
                    priority.append(question)
                    remaining[persona_id] -= 1
                else:
                    remainder.append(question)
            kept = (priority + remainder)[:count]
        known = {q["question_id"] for q in bank}
        out = []
        for q in kept:
            qid = question_id(q["question"])
            if qid not in known:
                known.add(qid)
                out.append({**q, "question_id": qid, "added_round": round_id, "sql": None, "approach": None, "sql_status": "pending"})
        holdouts = pick_holdouts([q["question_id"] for q in out], len(bank), sum(bool(q.get("holdout")) for q in bank),
                                 float(self.batch["holdout_share"]),
                                 int(self.contract.get("release_criteria", {}).get("min_holdout_questions", 15)))
        return [{**q, "holdout": q["question_id"] in holdouts} for q in out]

    def run(self, sql: str) -> tuple[list[str], list[list[Any]]]:
        columns, rows = self.rows(sql)
        limit = int(self.batch["result_row_limit"])
        return columns, [[round(v, 4) if isinstance(v, float) else v for v in r] for r in rows[:limit]]

    def write_sql(self, question: dict[str, Any], round_id: str, *, feedback: str | None = None) -> dict[str, Any]:
        engine = "Spark SQL (Databricks or open-source Spark)"
        max_queries = int(self.batch.get("max_queries", 3))
        error, sql = (feedback, question.get("sql")) if feedback else (None, None)
        for attempt in range(int(self.batch["max_sql_attempts"])):
            context = self.schema
            context_limit = int(self.batch.get('schema_context_tables', 120)) * (attempt + 1)
            if context_limit < 1:
                raise ValueError('schema_context_tables must be positive')
            if len(self.spec['tables']) > context_limit:
                from .schema_context import context_spec
                relevant = context_spec(self.spec, {**question, 'question': question['question'] + ' ' + (error or '')}, context_limit)
                directory = '\n'.join(self.table_ref(t['name']) for t in self.spec['tables'])
                context = ('Complete table directory (request other tables by name if needed):\n' + directory +
                           '\n\nRelevant table definitions and declared relationships:\n' + schema_text(relevant, self.table_ref))
            messages = _sql_messages(self.contract, engine=engine, question=question, schema_text=context,
                                     as_of=self.contract.get("as_of"),
                                     previous_error=error, previous_sql=sql, limit=int(self.batch["result_row_limit"]),
                                     max_queries=max_queries)
            try:
                reply = parse_json(self.models.sql_agent(messages, max_tokens=8000))
            except Exception as failure:  # noqa: BLE001
                error = f"unparseable reply: {failure}"
                continue
            approach = reply.get("approach")
            listed = reply.get("queries") or ([reply["sql"]] if reply.get("sql") else [])
            queries = [str(q.get("sql") if isinstance(q, dict) else q).strip() for q in listed if q][:max_queries]
            sql = "\n;\n".join(queries) or None
            if not queries:
                if (len(self.spec['tables']) > context_limit
                        and attempt + 1 < int(self.batch['max_sql_attempts'])):
                    error = ('The supplied definitions cover only part of the schema. '
                             'Recheck the requested tables and declared join paths in the expanded context '
                             'before concluding that a required field is absent. Your stated limitation: '
                             + str(approach or 'No query was supplied.'))
                    continue
                return {**question, "sql": None, "queries": [], "approach": approach, "sql_status": "unanswerable", "sql_round": round_id}
            error = next((f"query {i + 1}: {e}" for i, e in enumerate(check_query(q, self.allowed, self.dialect) for q in queries) if e), None)
            if error:
                continue
            from .identity_joins import identity_join_problem
            error = next((f"query {i + 1}: {problem}" for i, query in enumerate(queries)
                          if (problem := identity_join_problem(self.spec, query, self.table_ref,
                                                               dialect=self.dialect))), None)
            if error:
                continue
            try:
                for i, query in enumerate(queries):
                    error = f"query {i + 1}: "
                    self.run(query)
                return {**question, "sql": sql, "queries": queries, "approach": approach, "sql_status": "ok", "sql_round": round_id}
            except Exception as failure:  # noqa: BLE001
                error = (error or "") + str(failure)[:800]
        return {**question, "sql": sql, "approach": f"failed after retries: {error}", "sql_status": "failed", "sql_round": round_id}

    def judge(self, question: dict[str, Any], answer: dict[str, Any]) -> dict[str, Any]:
        messages = judge_messages(self.contract, question=question, sql=answer["sql"], approach=question.get("approach"),
                                  columns=answer["columns"], rows=answer["rows"], error=answer["error"], results=answer.get("results"))
        judgements = []
        for name, model in self.models.judges:
            # Reasoning models spend tokens before they answer: a small limit returns nothing.
            for attempt in range(2):
                try:
                    judgements.append({"model": name, **parse_json(model(messages, max_tokens=8000))})
                    break
                except Exception as failure:  # noqa: BLE001
                    if attempt == 1:
                        judgements.append({"model": name, "error": str(failure)[:300]})
        return {**combine_verdicts(judgements), "judgements": judgements}

    def round(self, round_id: str, *, add_questions: bool = True) -> dict[str, Any]:
        started = monotonic() if self.progress is not None else None

        def observe(stage, **counts):
            if self.progress is not None:
                self.progress({"stage": stage, "elapsed_seconds": monotonic() - started, **counts})

        bank = self.bank()
        target = 0
        if add_questions:
            target = max(int(self.batch["initial_questions"]) - len(bank), 0) or int(self.batch["new_questions_per_iteration"])
        observe("question_generation_started", questions=len(bank), requested=target)
        fresh = self.new_questions(bank, target, round_id) if target else []
        observe("question_generation_complete", questions=len(bank) + len(fresh), new_questions=len(fresh))
        # Frozen SQL that a stricter guard now rejects (for example, it uses the current date)
        # is rewritten; its answer counts as new, not as a regression.
        for q in bank:
            if q["sql_status"] == "ok" and q.get("sql") and any(check_query(x, self.allowed, self.dialect) for x in queries_of(q)):
                q["sql_status"], q["rewritten_round"] = "pending", round_id
        retry = [q for q in bank if q["sql_status"] in {"failed", "pending"}]
        settled = [q for q in bank if q["sql_status"] not in {"failed", "pending"}]
        from .query_revisions import rewrite_pending, revision_event
        observe("sql_writing_started", questions=len(bank) + len(fresh), requested=len(retry) + len(fresh))
        bank = settled + self._parallel(lambda q: rewrite_pending(self, q, round_id), retry + fresh)
        observe("sql_writing_complete", questions=len(bank), executable=sum(q["sql_status"] == "ok" for q in bank))

        def answer(q):
            base = {"question_id": q["question_id"], "sql": q["sql"]}
            if q["sql_status"] != "ok":
                return {**base, "status": q["sql_status"], "error": q.get("approach") or q["sql_status"], "columns": [], "rows": []}
            try:
                results = []
                for query in queries_of(q):
                    columns, rows = self.run(query)
                    results.append({"sql": query, "columns": columns, "rows": rows})
                return {**base, "status": "ok", "error": None, "columns": results[0]["columns"], "rows": results[0]["rows"], "results": results}
            except Exception as failure:  # noqa: BLE001 - frozen SQL broken by a data change is rewritten next round
                q["sql_status"] = "failed"
                return {**base, "status": "error", "error": str(failure)[:800], "columns": [], "rows": []}

        observe("query_execution_started", questions=len(bank))
        answers = self._parallel(answer, bank)
        observe("query_execution_complete", questions=len(bank), errors=sum(a["status"] == "error" for a in answers))
        # A query that returns no rows is usually a query mistake (a wrong filter or join), not
        # missing data: rewrite it once, with that feedback, before anyone judges the data.
        empty = [i for i, (q, a) in enumerate(zip(bank, answers)) if a["status"] == "ok" and not q.get("empty_retry")
                 and not any(r["rows"] for r in a.get("results") or [a])]
        if empty:
            observe("empty_query_retry_started", questions=len(bank), requested=len(empty))
            hint = ("The query ran but returned no rows. Check the filters, joins and date ranges against the table "
                    "descriptions. If the data truly has none, return the counts per group so the zero is visible.")
            rewritten = self._parallel(lambda i: self.write_sql(bank[i], round_id, feedback=hint), empty)
            for i, q in zip(empty, rewritten):
                bank[i] = {**q, "empty_retry": round_id}
                answers[i] = answer(bank[i])
        # A question whose SQL could not be written or run says nothing about the data: it is
        # recorded as sql_failed, retried next round, and not judged.
        def judge_or_skip(pair):
            q, a = pair
            if q["sql_status"] == "failed":
                return {"status": "sql_failed", "severity": "none", "red_flag": "", "likely_cause": "", "agreement": 0.0, "judgements": []}
            return self.judge(q, a)

        observe("judging_started", questions=len(bank))
        judged = self._parallel(judge_or_skip, list(zip(bank, answers)))
        observe("judging_complete", questions=len(bank))
        # The judges said a query, not the data, was wrong: rewrite it once with what they said and
        # judge again, so the round measures the data.
        wrong = [i for i, r in enumerate(judged) if r["status"] == "query_error"]
        if wrong:
            observe("query_correction_started", questions=len(bank), requested=len(wrong))
            rewritten = self._parallel(lambda i: self.write_sql(bank[i], round_id, feedback=judged[i]["query_problem"]), wrong)
            for i, q in zip(wrong, rewritten):
                bank[i] = {**q, "query_retry": round_id}
                answers[i] = answer(bank[i])
                judged[i] = judge_or_skip((bank[i], answers[i]))
        previous = self.previous_status()
        # Suppress regressions only while the recorded review still applies to this severity.
        verdicts = []
        for q, a, result in zip(bank, answers, judged):
            revision = revision_event(q, round_id)
            verdicts.append({
                "round_id": round_id, "question_id": q["question_id"], "question": q["question"], "persona_id": q["persona_id"],
                "question_type": q["question_type"], "domains": q["domains"], "expectation": q["expectation"],
                "holdout": bool(q["holdout"]), "sql": q["sql"], "result_preview": {"columns": a["columns"], "rows": a["rows"][:12]},
                "results_preview": [{"columns": r["columns"], "rows": r["rows"][:12]} for r in a.get("results") or []],
                **result, "previous_status": previous.get(q["question_id"]),
                "regression": q.get("rewritten_round") != round_id
                              and triage_decision({**q, **result}, self.contract) is None
                              and is_regression(previous.get(q["question_id"]), result["status"]),
                **({"sql_revision": revision, "comparable_to_previous_sql": False} if revision else {}),
                **({"sql_version": q['sql_version']} if 'sql_version' in q else {}),
            })
        findings = verdict_findings(verdicts, self.contract)
        release = question_release(verdicts, findings, self.contract)
        (self.store / "bank.json").write_text(json.dumps(bank, indent=1, default=str))
        # Rewrite rather than append: cloud volumes (Unity Catalog, object stores) cannot append.
        history = self.store / "verdicts.jsonl"
        earlier = history.read_bytes() if history.exists() else b""
        separator = b"\n" if earlier and not earlier.endswith(b"\n") else b""
        history.write_bytes(earlier + separator + "".join(json.dumps(v, default=str) + "\n" for v in verdicts).encode('utf-8'))
        summary = {"round_id": round_id, "questions": len(bank), "new_questions": len(fresh),
                   "status_counts": dict(Counter(v["status"] for v in verdicts)), "release": release}
        revisions = [v['sql_revision'] for v in verdicts if v.get('sql_revision')]
        versions = {q['question_id']: q.get('sql_version', 1) for q in bank if q.get('sql_revisions')}
        if revisions:
            summary['sql_revisions'] = revisions
            summary['sql_revision_count'] = len(revisions)
        if versions:
            summary['sql_query_versions'] = versions
        (self.store / f"round_{round_id}.json").write_text(json.dumps({**summary, "findings": findings}, indent=1, default=str))
        observe("question_round_complete", questions=len(bank), new_questions=len(fresh))
        return {**summary, "findings": findings, "verdicts": verdicts}


def _sql_messages(contract, *, engine: str, question, schema_text: str, previous_error, previous_sql, limit: int, as_of=None,
                  max_queries: int = 3):
    period_text = f" ({contract['period']})" if contract.get("period") else ""
    snapshot = (f" The data is a snapshot at the end of {as_of}: use DATE '{as_of}' wherever you need today, never the current "
                f"date, and leave out bills or events whose outcome falls after {as_of}.") if as_of else ""
    system = (
        f"You are a senior analytics engineer at a telecom operator. Answer the business question with one to "
        f"{max_queries} {engine} queries over the tables listed, using their names exactly as written. Use as few queries "
        f"as the question needs: one is usual; use more only when the question has parts that do not fit one result "
        f"(for example network quality by market, then churn by market). Each query returns a compact, aggregated "
        f"result (at most {limit} rows) with clear column names. Unless the question names a period, use the data's "
        f"period{period_text}. Aggregate each table to the level you need before joining, so a join never counts a row twice."
        f" Join entity keys only along declared relationships. Similar column names do not establish identity. "
        f"Different account or related-party tables may represent different entities. Follow the actual foreign "
        f"keys and bridge tables. Where the source permits shared ownership, preserve its ambiguity rather than "
        f"asserting a unique customer or product attribution."
        f" Match the numerator and denominator to the question's entity and declared table grain. A child cancellation "
        f"does not establish the parent entity's exit, even when counting distinct parent IDs. Use the parent's own "
        f"declared lifecycle closure evidence for whole-parent exits. For a cohort present at period start, establish "
        f"membership and tenure at cohort start. Determine acquisition attributes from evidence known before cohort "
        f"start: later purchases or expansion orders do not establish initial acquisition. Prefer explicit acquisition "
        f"evidence. If only an observed-order proxy is available, require both order and completion before cohort start, "
        f"label it as a proxy, and retain unknowns where acquisition is unproven rather than inventing attribution."
        f" Match a measure to its declared purpose, event and observation stage. Follow an explicitly declared "
        f"event or follow-up relationship for that event's outcome; a shared contact or account is not a substitute. "
        f"Do not require optional contextual links when the direct outcome relationship is present. Contact-experience "
        f"measurements and measurements after an event completes describe different stages. Select only the measures "
        f"needed to answer the question. Do not add an unrelated score family merely because the table contains it, "
        f"or combine scores with different declared scales. Preserve unknown or unavailable measurements."
        f"{snapshot} Return JSON only."
    )
    user = f"""Tables:
{schema_text}

Question ({question['persona_id']}): {question['question']}

Return JSON: {{"queries": [{{"sql": "...", "shows": "what this result shows"}}], "approach": "one sentence"}}. If the tables cannot answer it, return {{"queries": [], "approach": "what is missing"}}."""
    if previous_error:
        user += f"\n\nYour previous queries had a problem:\n{previous_sql}\nProblem: {previous_error[:600]}\nFix it."
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]
