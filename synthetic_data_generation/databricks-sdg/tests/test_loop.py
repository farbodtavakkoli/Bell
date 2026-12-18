from __future__ import annotations

from datetime import date
import json
from pathlib import Path

from telco_synthetic_data_framework.evaluate.loop import Models, QuestionLoop, check_query, default_contract, similarity
from telco_synthetic_data_framework.evaluate.round import evaluate_round
from telco_synthetic_data_framework.generate import World, draft_volumes, generate
from telco_synthetic_data_framework.packs import draft_binding


ROOT = Path(__file__).resolve().parents[1]
QUESTIONS = [
    ("What is the average bill by plan type?", "SELECT p.plan_type, avg(b.total_amount) AS avg_bill FROM billing.bill b JOIN product.subscription s ON s.subscriber_id = b.subscriber_id JOIN product.tariff_plan p ON p.plan_id = s.plan_id GROUP BY 1"),
    ("How many support tickets were opened per month by channel?", "SELECT date_trunc('month', opened_at) AS m, channel, count(*) AS n FROM care.support_ticket GROUP BY 1, 2"),
    ("What share of bills were paid by the due date?", "SELECT avg(CASE WHEN CAST(p.paid_at AS DATE) <= b.due_date THEN 1.0 ELSE 0.0 END) AS share FROM billing.bill b JOIN billing.payment p ON p.bill_id = b.bill_id"),
    ("Which cells carry the most data usage on weekends?", "SELECT cell_id, sum(data_mb) AS mb FROM usage.usage_event WHERE dayofweek(started_at) IN (0, 6) GROUP BY 1 ORDER BY 2 DESC LIMIT 10"),
]


def fake_models(severity_by_round):
    state = {"round": 0}

    def generator(messages, max_tokens=4000):
        return json.dumps([{"question": q, "question_type": "rate", "domains": ["billing", "care"], "expectation": "plausible"} for q, _ in QUESTIONS])

    def sql_agent(messages, max_tokens=4000):
        text = messages[-1]["content"]
        sql = next(s for q, s in QUESTIONS if q in text)
        return json.dumps({"sql": sql, "approach": "direct"})

    def judge(messages, max_tokens=1500):
        severity = severity_by_round[state["round"]]
        return json.dumps({"answerable": True, "magnitude": "ok", "direction": "ok", "consistency": "ok", "too_perfect": "ok",
                           "severity": severity, "red_flag": "" if severity == "none" else "values look wrong", "likely_cause": ""})

    return Models(generator=generator, sql_agent=sql_agent, judges=[("a", judge), ("b", judge)]), state


def _world(build_world):
    spec, binding, _, engine = build_world("mobile_operator", customers=120, seed=5)
    return spec, binding, engine


def test_sql_guard_allows_only_reads_of_the_schema():
    allowed = {"billing.bill", "crm.subscriber"}
    assert check_query("WITH x AS (SELECT * FROM billing.bill) SELECT count(*) FROM x", allowed, "spark") is None
    assert check_query("SELECT * FROM other.secret", allowed, "spark")
    assert check_query("DELETE FROM billing.bill", allowed, "spark")
    assert check_query("SELECT 1; SELECT 2", allowed, "spark")
    assert check_query("SELECT * FROM read_csv('/etc/passwd')", allowed, "spark")


def test_similarity_drops_rewordings_but_not_new_questions():
    assert similarity("What is the churn rate by plan?", "What is the churn rate by plan type?") > 0.6
    assert similarity("What is the churn rate by plan?", "Which cells had the longest outages?") < 0.2


def test_loop_freezes_sql_reasks_questions_and_flags_regressions(tmp_path, build_world):
    spec, binding, engine = _world(build_world)
    contract = default_contract(spec, binding, customers=120)
    contract["batch"].update({"initial_questions": 4, "new_questions_per_iteration": 0, "parallelism": 2})
    models, state = fake_models(["none", "high"])

    loop = QuestionLoop(spec, contract, rows=lambda sql: engine.columns_and_rows(sql, 40), table_ref=engine.table_ref,
                        dialect="spark", models=models, store=tmp_path)
    first = loop.round("1")
    assert first["questions"] == 4 and first["status_counts"] == {"plausible": 4}
    assert all(q["sql_status"] == "ok" for q in loop.bank())
    state["round"] = 1
    second = loop.round("2", add_questions=False)
    assert second["questions"] == 4 and second["status_counts"] == {"red_flag": 4}
    assert all(v["regression"] for v in second["verdicts"])
    assert not second["release"]["passed"]


def test_round_report_and_brief(tmp_path, build_world):
    spec, binding, engine = _world(build_world)
    phases = []
    report = evaluate_round(spec, round_id="1", out_dir=tmp_path, scalar=engine.scalar, rows=engine.rows,
                            table_ref=engine.table_ref, dialect="spark", binding=binding, progress=phases.append)
    assert report["release"]["hard_checks_passed"]
    # Without business questions a round is never released, whatever else passes.
    assert report["release"]["questions_passed"] is None and not report["release"]["passed"]
    assert (tmp_path / "round_1" / "brief.md").read_text().startswith("# Round 1: not released")
    assert phases == ['Checking schema consistency', 'Checking business consistency and rate benchmarks',
                      'Profiling data realism', 'Evaluation complete']


def test_spark_engine_keeps_parallel_results_apart(new_engine):
    from concurrent.futures import ThreadPoolExecutor

    engine = new_engine()

    def ask(i):
        rows = engine.rows(f"SELECT {i} AS v, id AS r FROM range({i % 30 + 1})")
        return all(row["v"] == i for row in rows) and len(rows) == i % 30 + 1

    with ThreadPoolExecutor(8) as pool:
        assert all(pool.map(ask, range(60)))


def test_lifecycle_detectors_find_generator_defects():
    from telco_synthetic_data_framework.evaluate.detectors import lifecycle_findings

    stats = {
        "durations": [{"start": "started_at", "end": "restored_at", "ended": 40, "not_after": 40}],
        "statuses": [{"status": "status", "end": "completed_at", "final_values": ["completed"], "rows": 100,
                      "ended_live": 60, "open_final": 0}],
        "open_at_snapshot": [{"end": "resolved_at", "days": 14, "recent": 50, "open": 0}],
        "allowed_coverage": [{"column": "download_mbps", "allowed": [100, 500, 1000, 2000], "missing": [100, 2000], "rows": 40}],
    }
    found = {f["detector"]: f for f in lifecycle_findings("x.t", stats, {})}
    assert found["lifetime_not_positive"]["severity"] == "high"
    assert found["status_contradicts_end"]["severity"] == "high"
    assert "nothing_open_at_snapshot" in found and "allowed_values_missing" in found
    assert all(f.get("hint") for f in found.values())
    # Healthy counts raise nothing.
    healthy = {"durations": [{"start": "a", "end": "b", "ended": 40, "not_after": 0}],
               "statuses": [{"status": "s", "end": "b", "final_values": ["closed"], "rows": 100, "ended_live": 2, "open_final": 1}],
               "open_at_snapshot": [{"end": "b", "days": 14, "recent": 50, "open": 9}],
               "allowed_coverage": [{"column": "c", "allowed": [1, 2, 3], "missing": [3], "rows": 6}]}
    assert lifecycle_findings("x.t", healthy, {}) == []


def test_several_queries_and_a_query_problem_is_rewritten_not_blamed_on_the_data(tmp_path):
    from telco_synthetic_data_framework.evaluate.questions import combine_verdicts
    spec = json.loads((ROOT / "examples" / "mobile_operator" / "schema_spec.json").read_text())
    contract = default_contract(spec, None, customers=120, period="2026-01-01 to 2026-03-31")
    contract["batch"].update({"initial_questions": 1, "new_questions_per_iteration": 0, "parallelism": 1})
    first, second = QUESTIONS[0][1], QUESTIONS[1][1]
    calls = {"sql": 0, "judge": 0}

    def generator(messages, max_tokens=4000):
        return json.dumps([{"question": "How does the average bill differ by plan?", "question_type": "comparison",
                            "domains": ["billing"], "expectation": "higher plans bill more"}])

    def sql_agent(messages, max_tokens=4000):
        calls["sql"] += 1
        assert "2026-01-01 to 2026-03-31" in messages[0]["content"]
        return json.dumps({"queries": [{"sql": first, "shows": "bill by plan"}, {"sql": second, "shows": "tickets"}], "approach": "two"})

    def judge(messages, max_tokens=8000):
        calls["judge"] += 1
        assert "Query 2:" in messages[-1]["content"]
        problem = "the join counts each bill twice" if calls["judge"] <= 2 else ""
        return json.dumps({"answerable": True, "severity": "high" if problem else "none", "query_problem": problem,
                           "red_flag": "", "suspect": "", "likely_cause": ""})

    models = Models(generator=generator, sql_agent=sql_agent, judges=[("a", judge), ("b", judge)])
    loop = QuestionLoop(spec, contract, rows=lambda sql: (["n"], [[1]]), table_ref=lambda n: n, dialect="spark",
                        models=models, store=tmp_path)
    result = loop.round("1")
    [question] = loop.bank()
    assert len(question["queries"]) == 2 and question["query_retry"] == "1"
    assert result["status_counts"] == {"plausible": 1} and calls["sql"] == 2
    # Both judges blaming the query is a query error; one judge alone is not.
    assert combine_verdicts([{"severity": "high", "query_problem": "x"}, {"severity": "high", "query_problem": "y"}])["status"] == "query_error"
    assert combine_verdicts([{"severity": "high", "query_problem": "x", "red_flag": "r"}, {"severity": "high", "red_flag": "r"}])["status"] == "red_flag"
