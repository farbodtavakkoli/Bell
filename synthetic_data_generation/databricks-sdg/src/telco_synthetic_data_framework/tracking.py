"""Record each evaluation round as an MLflow run: Databricks MLflow or open-source MLflow.

Optional. Each run holds the round's release flags and counts as metrics, every benchmark
value, and ``brief.md`` and ``report.json`` as artifacts, so rounds can be compared over time.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any


def log_round(report: dict[str, Any], *, experiment: str, round_dir: str | Path, spec_name: str,
              tracking_uri: str | None = None) -> str:
    """Log one round; returns the MLflow run id. ``tracking_uri`` is ``databricks``,
    ``databricks://PROFILE``, a tracking server URL, ``sqlite:///mlflow.db``, or None for MLflow's default."""
    import mlflow

    if tracking_uri:
        mlflow.set_tracking_uri(tracking_uri)
        if tracking_uri.startswith("databricks://"):
            # MLflow's artifact upload reads the profile from the environment, not from the URI.
            os.environ["DATABRICKS_CONFIG_PROFILE"] = tracking_uri.split("://", 1)[1]
    mlflow.set_experiment(experiment)
    release = report["release"]
    questions = report.get("questions") or {}
    question_release = questions.get("release") or {}
    counts = questions.get("status_counts") or {}
    total = int(questions.get("questions") or 0)
    with mlflow.start_run(run_name=f"{spec_name} round {report['round_id']}") as run:
        mlflow.set_tags({"telco_synthetic_data_framework.spec": spec_name, "telco_synthetic_data_framework.round": str(report["round_id"])})
        mlflow.log_params({"round_id": report["round_id"], "spec": spec_name, "questions_run": questions != {}})
        metrics = {
            "released": float(bool(release["passed"])),
            "hard_check_failures": float(report["hard_checks"]["hard_failures"]),
            "profile_open_high": float(report["profile"]["release"]["open_high"]),
            "profile_open_medium": float(report["profile"]["release"]["open_medium"]),
            "benchmarks_failing": float(sum(b["status"] in {"FAIL", "ERROR"} for b in report["benchmarks"])),
        }
        if questions:
            metrics.update({
                "questions": float(total),
                "new_questions": float(questions.get("new_questions") or 0),
                "plausible_share": float(counts.get("plausible", 0)) / total if total else 0.0,
                "questions_open_high": float(question_release.get("open_high", 0)),
                "questions_open_medium": float(question_release.get("open_medium", 0)),
                "regressions": float(question_release.get("regressions", 0)),
                "holdout_red_flag_share": float(question_release.get("holdout_red_flag_share", 0.0)),
            })
        for bench in report["benchmarks"]:
            if bench.get("value") is not None:
                metrics[f"benchmark.{bench['benchmark_id']}"] = float(bench["value"])
        mlflow.log_metrics(metrics)
        for name in ("brief.md", "report.json"):
            path = Path(round_dir) / name
            if path.exists():
                mlflow.log_artifact(str(path))
        return run.info.run_id
