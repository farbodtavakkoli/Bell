"""One evaluation round on the generated tables; fails the task if the world is not released."""

import json
import sys
from pathlib import Path

from pyspark.sql import SparkSession

from telco_synthetic_data_framework.engines import SparkEngine
from telco_synthetic_data_framework.evaluate.round import evaluate_round
from telco_synthetic_data_framework.naming import databricks_ref
from telco_synthetic_data_framework.spec import load_spec

catalog, table_schema, project_dir, state_schema, round_id, add_questions = sys.argv[1:7]
mlflow_experiment = sys.argv[7] if len(sys.argv) > 7 else ""
project_dir = Path(project_dir)
spark = SparkSession.builder.getOrCreate()
spark.conf.set("spark.sql.session.timeZone", "UTC")
engine = SparkEngine(spark, databricks_ref(catalog, table_schema))
spec = load_spec(project_dir / "schema_spec.json")
binding_path = project_dir / "binding.json"
binding = json.loads(binding_path.read_text()) if binding_path.exists() else None
overrides_path = project_dir / "profile_overrides.json"
overrides = json.loads(overrides_path.read_text()) if overrides_path.exists() else None

spark.sql(f"CREATE SCHEMA IF NOT EXISTS {catalog}.{state_schema}")
spark.sql(f"CREATE VOLUME IF NOT EXISTS {catalog}.{state_schema}.telco_synthetic_data_framework")
state = Path(f"/Volumes/{catalog}/{state_schema}/telco_synthetic_data_framework/{spec['name']}")
state.mkdir(parents=True, exist_ok=True)


loop = None
models_path = project_dir / "question_models.json"
if models_path.exists():
    from telco_synthetic_data_framework.evaluate.loop import QuestionLoop, default_contract
    from telco_synthetic_data_framework.llm import loop_models

    contract_path = project_dir / "question_contract.json"
    contract = json.loads(contract_path.read_text()) if contract_path.exists() else default_contract(spec, binding)

    def table_rows(sql):
        return engine.columns_and_rows(sql, int(contract["batch"]["result_row_limit"]))

    loop = QuestionLoop(spec, contract, rows=table_rows, table_ref=engine.table_ref, dialect="spark",
                        models=loop_models(json.loads(models_path.read_text())), store=state / "questions")
    if add_questions.lower() != "true":
        ask = loop.round
        loop.round = lambda rid: ask(rid, add_questions=False)

report = evaluate_round(spec, round_id=round_id, out_dir=state, scalar=engine.scalar, rows=engine.rows,
                        table_ref=engine.table_ref, dialect="spark", binding=binding,
                        profile_overrides=overrides, question_loop=loop, run_many=engine.scalars)
print((state / f"round_{round_id}" / "brief.md").read_text())
if mlflow_experiment:
    from telco_synthetic_data_framework.tracking import log_round

    run_id = log_round(report, experiment=mlflow_experiment, round_dir=state / f"round_{round_id}", spec_name=spec["name"],
                       tracking_uri="databricks")
    print(f"mlflow run: {run_id}")
if not report["release"]["passed"]:
    raise SystemExit(f"round {round_id} not released: {json.dumps(report['release'])}")
