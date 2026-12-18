"""Command line entry points; each prints a short summary and writes JSON."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .benchmarks import compile_benchmarks, compile_concept_checks, run_benchmarks
from .controls import compile_checks, run_checks, summarize
from .evaluate.profile import config_for, profile
from .generate import World, draft_volumes, generate, history_heavy_tables, placeholder_columns, suspicious_columns
from .intake.catalog import spec_from_catalog, spec_from_spark_catalog
from .intake.ddl import spec_from_ddl
from .intake.describe import spec_from_description
from .llm import from_config
from .rules import compile_rules
from .packs import draft_binding
from .spec import complete_spec, load_spec, validate_spec


def _write(path: str, data) -> None:
    Path(path).write_text(json.dumps(data, indent=2, default=str) + "\n", encoding="utf-8")
    print(f"wrote {path}")


def _generation_progress(event: dict) -> None:
    elapsed = f"elapsed {event['elapsed_seconds']:.1f}s"
    if event['phase'] == 'table_complete':
        message = (f"generated table {event['table_index']}/{event['table_count']}: {event['table']} "
                   f"({event['row_count']:,} rows; {elapsed})")
    elif event['phase'] == 'finalization_started':
        message = f"reconciling and validating generated world ({elapsed})"
    elif event['phase'] == 'generation_complete':
        message = (f"finished native generation ({event['row_count']:,} rows in "
                   f"{event['table_count']} tables; {elapsed})")
    else:
        raise ValueError(f"unknown generation progress phase: {event['phase']}")
    print(message, file=sys.stderr, flush=True)


def _publication_progress(event: dict) -> None:
    if 'event' in event:
        actions={'staged_phase_started':'started','staged_phase_complete':'completed',
                 'staged_phase_failed':'failed'}
        if event['event'] not in actions:
            raise ValueError(f"unknown publication progress event: {event['event']}")
        labels={'staging':'private table staging','initial_derived':'initial derived tables',
                'credit_posting':'credit processing','final_derived':'final derived tables',
                'validation':'private hard validation','publishing':'validated table publication',
                'stored_validation':'stored hard validation','cleanup':'staging cleanup'}
        label=labels.get(event['phase'],event['phase'])
        print(f"{actions[event['event']]} {label} "
              f"(phase {event['phase_seconds']:.1f}s; total {event['elapsed_seconds']:.1f}s)",
              file=sys.stderr,flush=True)
        return
    if event['phase'] in {'staged_table_ready', 'validated_table_published'}:
        action = 'staged' if event['phase'] == 'staged_table_ready' else 'published validated'
        print(f"{action} table {event['table']} ({event['row_count']:,} rows)",
              file=sys.stderr, flush=True)
        return
    elapsed = f"elapsed {event['elapsed_seconds']:.1f}s"
    kind = 'derived' if event['phase'].startswith('derived_') else 'base'
    if event['phase'] == kind + '_publication_started':
        message = f"publishing {event['table_count']} {kind} tables ({elapsed})"
    elif event['phase'] == kind + '_table_published':
        message = (f"published {kind} table {event['table_index']}/{event['table_count']}: "
                   f"{event['table']} ({event['row_count']:,} rows; {elapsed})")
    elif event['phase'] == kind + '_publication_complete':
        message = (f"finished publishing {event['table_count']} {kind} tables "
                   f"({event['row_count']:,} rows; {elapsed})")
    else:
        raise ValueError(f"unknown publication progress phase: {event['phase']}")
    print(message, file=sys.stderr, flush=True)


def _evaluation_phase_progress(event: dict) -> None:
    elapsed = f"elapsed {event['elapsed_seconds']:.1f}s"
    if event['event'] == 'evaluation_complete':
        message = f"finished evaluation ({elapsed})"
    elif event['event'] == 'phase_started':
        message = f"started {event['phase']} ({elapsed})"
    elif event['event'] in {'phase_complete', 'phase_failed'}:
        status = 'completed' if event['event'] == 'phase_complete' else 'failed'
        message = f"{status} {event['phase']} in {event['phase_seconds']:.1f}s ({elapsed})"
    else:
        raise ValueError(f"unknown evaluation progress event: {event['event']}")
    print(message, file=sys.stderr, flush=True)


def _question_phase_progress(event: dict) -> None:
    counts = ", ".join(f"{key}={value}" for key, value in event.items()
                       if key not in {"stage", "elapsed_seconds"})
    print(f"questions: {event['stage']} ({counts}; elapsed {event['elapsed_seconds']:.1f}s)",
          file=sys.stderr, flush=True)


def _engine(args, catalog: str | None = None):
    from .engines import open_engine
    return open_engine(args.engine, warehouse=args.warehouse, catalog=catalog or args.catalog, schema=args.schema,
                       profile=args.profile)


def _names(args):
    """How spec tables are named in SQL: catalog.domain.table (Databricks) or domain.table (open source)."""
    from .naming import databricks_ref
    if getattr(args, "catalog", None):
        return databricks_ref(args.catalog, getattr(args, "schema", "") or "")
    return lambda name: name


def _log_round(args, report, spec) -> None:
    if not getattr(args, "mlflow_experiment", None):
        return
    from .tracking import log_round
    uri = args.mlflow_tracking_uri
    if uri is None and args.engine == "databricks":
        uri = f"databricks://{args.profile}" if args.profile else "databricks"
    elif uri is None:
        uri = f"sqlite:///{Path('mlflow.db').resolve()}"  # local MLflow store; `mlflow ui --backend-store-uri sqlite:///mlflow.db`
    run_id = log_round(report, experiment=args.mlflow_experiment, round_dir=Path(args.out) / f"round_{args.round_id}",
                       spec_name=spec["name"], tracking_uri=uri)
    print(f"mlflow run: {run_id}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="telco-synthetic-data-framework")
    sub = parser.add_subparsers(dest="command", required=True)

    def engine_args(p):
        p.add_argument("--engine", choices=["databricks", "oss"], default="databricks",
                       help="databricks: Unity Catalog through Databricks Connect; oss: PySpark with Delta Lake")
        p.add_argument("--catalog", help="databricks: the Unity Catalog catalog")
        p.add_argument("--schema", default="", help="databricks: keep every table in this one schema as domain__table")
        p.add_argument("--profile", help="Databricks CLI profile: the workspace for --engine databricks, and for Databricks-served LLMs on either engine")
        p.add_argument("--warehouse", default="warehouse", help="oss: folder that holds the Delta tables")

    p = sub.add_parser("intake-ddl", help="schema spec from CREATE TABLE statements")
    p.add_argument("ddl_file"); p.add_argument("--name", required=True); p.add_argument("--dialect"); p.add_argument("-o", "--output", required=True)
    p.add_argument("--preserve-checks", action="store_true",
                   help="retain complete source CHECK predicates as approved hard SQL rules")
    p = sub.add_parser("intake-catalog", help="schema spec from existing tables (Unity Catalog, or Delta tables in an oss warehouse)")
    p.add_argument("--schemas", required=True, help="comma-separated schemas to read"); p.add_argument("--name", required=True)
    p.add_argument("-o", "--output", required=True); engine_args(p)
    p = sub.add_parser("intake-describe", help="schema spec from a plain-English description")
    p.add_argument("description_file"); p.add_argument("--name", required=True); p.add_argument("--llm", required=True, help="LLM config JSON")
    p.add_argument("-o", "--output", required=True)
    p = sub.add_parser("validate", help="check a spec and print problems")
    p.add_argument("spec")
    p = sub.add_parser("compile-rules", help="turn plain-English rules into SQL (saved unapproved)")
    p.add_argument("spec"); p.add_argument("--llm", required=True); p.add_argument("-o", "--output", required=True)
    p = sub.add_parser("compile-checks", help="hard checks from a spec, as Spark SQL named for the engine (no session needed)")
    p.add_argument("spec"); p.add_argument("-o", "--output", required=True); engine_args(p)
    p = sub.add_parser("run-checks", help="run compiled checks and report")
    p.add_argument("checks"); p.add_argument("-o", "--output", required=True); engine_args(p)

    p = sub.add_parser("draft-world", help="first world spec (volumes) and concept binding for a schema")
    p.add_argument("spec"); p.add_argument("--customers", type=int, default=1000); p.add_argument("--seed", type=int, default=20260101)
    p.add_argument("--start", default="2026-01-01"); p.add_argument("--end", default="2026-03-31")
    p.add_argument("--world-output", required=True); p.add_argument("--binding-output", required=True)
    p = sub.add_parser("generate", help="generate a world and write it as Delta tables (Unity Catalog or an oss warehouse)")
    p.add_argument("spec"); p.add_argument("world"); p.add_argument("--binding"); engine_args(p)
    p.add_argument("--progress", action="store_true", help="print native generation, validation and table publication progress to stderr")
    p = sub.add_parser("profile", help="static realism profile of generated or existing data")
    p.add_argument("spec"); p.add_argument("--config", help="profile overrides JSON")
    p.add_argument("-o", "--output", required=True); engine_args(p)
    p = sub.add_parser("benchmarks", help="telco concept checks and business-rate benchmarks from a binding")
    p.add_argument("spec"); p.add_argument("binding")
    p.add_argument("-o", "--output", required=True); engine_args(p)

    p = sub.add_parser("benchmark-text2sql", help="separate SQL answer-correctness benchmark")
    p.add_argument("spec"); p.add_argument("suite"); p.add_argument("expected")
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--candidates", help="JSON mapping question IDs to SQL")
    source.add_argument("--llm", help="SQL model configuration JSON")
    source.add_argument("--reference", action="store_true", help="verify reference SQL against independent answers")
    p.add_argument("-o", "--output", required=True); engine_args(p)

    p = sub.add_parser("evaluate", help="one evaluation round: checks, profile, benchmarks, business questions; writes a brief")
    p.add_argument("spec"); p.add_argument("--binding"); p.add_argument("--round-id", required=True); p.add_argument("--out", required=True)
    p.add_argument("--questions", help="question-loop model config JSON; omit to skip the LLM questions")
    p.add_argument("--phase-timings", action="store_true", help="print evaluation phase start, completion and wall times to stderr")
    p.add_argument("--query-cache", help="reuse deterministic validation reads only after hashing persisted public tables")
    p.add_argument("--parallel-questions", action="store_true", help="evaluate business questions concurrently with consistency checks and profiling")
    p.add_argument("--contract", help="question contract JSON (default: drafted from the spec and kept in --out)")
    p.add_argument("--world", help="world.json: gives the drafted contract its period, snapshot date and customer count")
    p.add_argument("--no-new-questions", action="store_true", help="re-ask the bank without adding questions")
    p.add_argument("--profile-config", help="profile overrides JSON (default: profile_overrides.json in the current folder, if present)")
    p.add_argument("--mlflow-experiment", help="log the round as an MLflow run in this experiment")
    p.add_argument("--mlflow-tracking-uri", help="MLflow tracking URI (default: Databricks for the databricks engine, sqlite:///mlflow.db in the current folder for oss)")
    engine_args(p)

    p = sub.add_parser("draft-settings", help="LLM-proposed settings fitted to the operator description (for review)")
    p.add_argument("spec"); p.add_argument("--binding", required=True); p.add_argument("--world")
    p.add_argument("--llm", required=True, help="LLM config JSON"); p.add_argument("--profile", help="Databricks CLI profile for the LLM")
    p.add_argument("-o", "--output", required=True)
    p = sub.add_parser("apply-settings", help="apply a reviewed settings proposal to the spec and binding")
    p.add_argument("proposal"); p.add_argument("--spec", required=True); p.add_argument("--binding", required=True)
    p.add_argument("--world", help="world.json, for the proposal's world settings")
    p = sub.add_parser("status", help="where the loop stands: rounds, release per criterion, changes, stop conditions")
    p.add_argument("--out", required=True, help="the rounds folder"); p.add_argument("--budget", type=int, default=15)
    p.add_argument("--json", action="store_true", help="print JSON instead of a table")
    p = sub.add_parser("compare", help="keep-or-revert facts between two rounds")
    p.add_argument("before"); p.add_argument("after"); p.add_argument("--out", required=True, help="the rounds folder")

    p = sub.add_parser("init-project", help="a Databricks bundle project for a spec: world, binding, contract, jobs")
    p.add_argument("spec"); p.add_argument("directory"); p.add_argument("--customers", type=int, default=1000)
    p.add_argument("--start", default="2026-01-01"); p.add_argument("--end", default="2026-03-31"); p.add_argument("--seed", type=int, default=20260101)
    p.add_argument("--questions", help="question-loop model config JSON to copy into the project")
    p.add_argument("--force", action="store_true", help="redraft world, binding, contract and overrides even if they exist")

    args = parser.parse_args(argv)
    if args.command == "benchmark-text2sql":
        from .text2sql import evaluate as evaluate_sql
        engine = _engine(args)
        spec = load_spec(args.spec)
        engine.prepare(spec)
        read = lambda path: json.loads(Path(path).read_text())
        config = read(args.llm) if args.llm else None
        if config and config.get("provider") == "databricks" and args.profile:
            config["profile"] = args.profile
        report = evaluate_sql(spec, read(args.suite), read(args.expected), engine,
                              candidates=read(args.candidates) if args.candidates else None,
                              model=from_config(config) if config else None, reference=args.reference)
        _write(args.output, report)
        print(f"{report['passed']}/{report['total']} correct ({report['mode']})")
        return 0 if report['passed'] == report['total'] else 1

    if args.command == "init-project":
        return _init_project(args)
    if args.command == "draft-settings":
        from .settings import draft_settings
        config = json.loads(Path(args.llm).read_text())
        if config.get("provider") == "databricks" and args.profile:
            config["profile"] = args.profile  # the command line wins over the file
        world = json.loads(Path(args.world).read_text()) if args.world else None
        result = draft_settings(load_spec(args.spec), json.loads(Path(args.binding).read_text()), world, from_config(config))
        _write(args.output, result)
        p = result["proposal"]
        print(f"proposed: {len(p['parameters'])} parameters, {len(p['world'])} world settings, {len(p['benchmark_ranges'])} benchmark ranges, "
              f"{len(p['columns'])} columns, {len(p['effects'])} effects; dropped {len(result['dropped'])} invalid items")
        for problem in result["dropped"]:
            print(f"dropped: {problem}")
        print(f"Review {args.output} (edit or delete items you do not agree with), then run apply-settings.")
        return 0
    if args.command == "apply-settings":
        from .settings import apply_settings, validate_proposal
        spec, binding = load_spec(args.spec), json.loads(Path(args.binding).read_text())
        loaded = json.loads(Path(args.proposal).read_text())
        clean, problems = validate_proposal(spec, binding, loaded.get("proposal", loaded))
        for problem in problems:
            print(f"skipped: {problem}")
        world = json.loads(Path(args.world).read_text()) if args.world else None
        new_spec, new_binding, new_world = apply_settings(spec, binding, clean, world)
        if clean.get("world") and not args.world:
            print(f"note: the proposal has world settings {clean['world']}; pass --world world.json to apply them")
        errors = validate_spec(new_spec)
        if errors:
            print("\n".join(errors), file=sys.stderr)
            return 1
        targets = [(args.spec, new_spec), (args.binding, new_binding)] + ([(args.world, new_world)] if args.world else [])
        for path, after in targets:
            before = Path(path).read_text()
            Path(str(path) + ".before").write_text(before)
            _write(path, after)
        print("applied; the previous files are kept as *.before. Regenerate and run a round.")
        return 0
    if args.command == "status":
        from .status import print_status, status
        result = status(args.out, args.budget)
        if args.json:
            print(json.dumps({k: v for k, v in result.items()}, indent=1, default=str))
        else:
            print_status(result)
        return 0
    if args.command == "compare":
        from .status import compare
        print(json.dumps(compare(args.out, args.before, args.after), indent=1, default=str))
        return 0
    if args.command == "evaluate":
        from .evaluate.round import evaluate_round
        spec, engine = load_spec(args.spec), _engine(args)
        binding = json.loads(Path(args.binding).read_text()) if args.binding else None
        ref = engine.table_ref
        loop = None
        if args.questions:
            from .evaluate.loop import QuestionLoop, default_contract
            if len((spec.get("description") or "").split()) < 8:
                print("note: the spec has little or no description; the question writer and judges read it. Describe the "
                      "operator (market, customers, products, network) in the spec's \"description\" before relying on the judges.")
            from .llm import loop_models
            contract_path = Path(args.contract) if args.contract else Path(args.out) / "question_contract.json"
            if not contract_path.exists():
                contract_path.parent.mkdir(parents=True, exist_ok=True)
                world = json.loads(Path(args.world).read_text()) if args.world else {}
                _write(str(contract_path), default_contract(
                    spec, binding, customers=world.get("customers"),
                    period=f"{world['start']} to {world['end']}" if world else None, as_of=world.get("end")))
                if not args.world:
                    print("note: no --world given; the question contract has no snapshot date (as_of). Add it to the contract or pass --world.")
            contract = json.loads(contract_path.read_text())

            def table_rows(sql):
                return engine.columns_and_rows(sql, int(contract["batch"]["result_row_limit"]))

            models = json.loads(Path(args.questions).read_text())
            if models.get("provider") == "databricks" and args.profile:
                models["profile"] = args.profile  # --profile selects the workspace that serves the models; it wins over the file
            question_progress = {"progress": _question_phase_progress} if args.phase_timings else {}
            loop = QuestionLoop(spec, contract, rows=table_rows, table_ref=ref, dialect="spark",
                                models=loop_models(models), store=Path(args.out) / "questions", **question_progress)
            if args.no_new_questions:
                original = loop.round
                loop.round = lambda round_id: original(round_id, add_questions=False)
        overrides_path = Path(args.profile_config) if args.profile_config else Path("profile_overrides.json")
        overrides = json.loads(overrides_path.read_text()) if overrides_path.exists() else None
        if overrides and not args.profile_config:
            print(f"profile overrides: {overrides_path}")
        from .status import fingerprint
        inputs = fingerprint({"schema_spec": args.spec, "binding": args.binding, "world": args.world,
                              "profile_overrides": overrides_path if overrides else None,
                              "question_contract": (Path(args.contract) if args.contract else Path(args.out) / "question_contract.json") if args.questions else None})
        phase_options = {"phase_progress": _evaluation_phase_progress} if args.phase_timings else {}
        if args.parallel_questions:
            phase_options['parallel_questions'] = True
        if args.query_cache is not None:
            phase_options['query_cache'] = args.query_cache
        report = evaluate_round(spec, round_id=args.round_id, out_dir=args.out, scalar=engine.scalar, rows=engine.rows,
                                table_ref=ref, dialect="spark", binding=binding, profile_overrides=overrides, question_loop=loop,
                                run_many=engine.scalars, inputs=inputs,
                                progress=lambda phase: print(phase, file=sys.stderr, flush=True), **phase_options)
        _log_round(args, report, spec)
        print(json.dumps(report["release"]))
        if report["release"].get("questions_passed") is None:
            print("not released: business questions were not run. A world is released only by a round with --questions CONFIG")
        print(f"brief: {Path(args.out) / f'round_{args.round_id}' / 'brief.md'}")
        return 0 if report["release"]["passed"] else 2
    if args.command == "draft-world":
        from datetime import date
        spec = load_spec(args.spec)
        world = World(seed=args.seed, start=date.fromisoformat(args.start), end=date.fromisoformat(args.end),
                      customers=args.customers, volumes=draft_volumes(spec, args.customers))
        _write(args.world_output, world.to_dict())
        binding = draft_binding(spec)
        _write(args.binding_output, binding)
        print("bound concepts: " + ", ".join(f"{k}={v['table']}" for k, v in binding["concepts"].items()))
        bound = {v["table"] for v in binding["concepts"].values()}
        generic = [t["name"] for t in spec["tables"] if t["name"] not in bound]
        if generic:
            print("generic behaviour (consistent, but no telco patterns until you bind them or add effects): " + ", ".join(generic))
        core = [c for c in ("customer", "subscription", "invoice", "payment") if c not in binding["concepts"]]
        if core:
            print(f"WARNING: no table found for {', '.join(core)}. The packs that depend on them will not run. If your "
                  "schema has them, set them in binding.json (docs/reference.md: Binding) before you generate.")
        return 0
    if args.command == "generate":
        spec = load_spec(args.spec)
        binding = json.loads(Path(args.binding).read_text()) if args.binding else None
        world_dict = json.loads(Path(args.world).read_text())
        derived = (binding or {}).get("derived") or {}
        if derived:
            from .writers import validate_derived
            problems = validate_derived(spec, derived)
            if problems:
                print("\n".join(problems))
                return 2
        generation_diagnostics = {}
        generation_options = {"diagnostics": generation_diagnostics}
        if args.progress:
            generation_options["progress"] = _generation_progress
        data = generate(spec, World.from_dict(world_dict), binding, **generation_options)
        if generation_diagnostics:
            print('generation diagnostics: ' + json.dumps(generation_diagnostics, sort_keys=True, default=str))
        for table_name, share in history_heavy_tables(spec, World.from_dict(world_dict), data):
            print(f"history: {share:.0%} of {table_name} rows fall in the window; add \"in_window\": true to its volume "
                  f"if questions count it per month, or \"history\": true to keep the spread")
        for table_name, column, share, example in placeholder_columns(spec, data):
            print(f"placeholder values: {share:.0%} of {table_name}.{column} (such as {example}); give it a setting")
        for problem in suspicious_columns(spec, data):
            print(f"suspicious: {problem}")
        engine = _engine(args)
        publication_options = {"progress": _publication_progress} if args.progress else {}
        if (binding or {}).get('parameters', {}).get('credit_posting') is not None:
            result = engine.publish_staged(spec, data, binding, world_dict, **publication_options)
            print('validated publication: ' + json.dumps(result, sort_keys=True))
            return 0
        engine.write(spec, data, **publication_options)
        where = engine.warehouse if engine.warehouse else (f"{args.catalog}.{args.schema}" if args.schema else args.catalog)
        print(f"wrote {sum(len(v) for v in data.values())} rows in {len(data)} Delta tables to {where}")
        if derived:
            counts = engine.derive(spec, derived, world_dict, **publication_options)
            print("derived from the generated tables: " + ", ".join(f"{n} ({c:,} rows)" for n, c in counts.items()))
        return 0
    if args.command == "profile":
        spec, engine = load_spec(args.spec), _engine(args)
        overrides = json.loads(Path(args.config).read_text()) if args.config else None
        report = profile(spec, engine.rows, engine.table_ref, dialect="spark", config=config_for(spec, overrides))
        _write(args.output, report)
        print(json.dumps(report["release"]))
        return 0 if report["release"]["passed"] else 2
    if args.command == "benchmarks":
        spec, binding, engine = load_spec(args.spec), json.loads(Path(args.binding).read_text()), _engine(args)
        checks = run_checks(compile_concept_checks(spec, binding, engine.table_ref, dialect="spark"), engine.scalar, engine.scalars)
        benches = run_benchmarks(compile_benchmarks(spec, binding, engine.table_ref, dialect="spark"), engine.scalar)
        _write(args.output, {"concept_checks": checks, "benchmarks": benches})
        for row in checks + benches:
            name = row.get("check_id") or row.get("benchmark_id")
            print(f"{row['status']:15s} {name} {row.get('violations', row.get('value'))}")
        failed = [r for r in checks if r["status"] != "PASS" and r["severity"] == "hard"] + [r for r in benches if r["status"] in {"FAIL", "ERROR"}]
        return 2 if failed else 0
    if args.command == "intake-ddl":
        spec = complete_spec(spec_from_ddl(Path(args.ddl_file).read_text(), name=args.name,
                                          dialect=args.dialect, preserve_checks=args.preserve_checks))
    elif args.command == "intake-catalog":
        engine = _engine(args)
        schemas = args.schemas.split(",")
        if args.engine == "oss":
            spec = complete_spec(spec_from_spark_catalog(engine.spark, engine.rows, databases=schemas, name=args.name))
        else:
            spec = complete_spec(spec_from_catalog(engine.rows, catalog=args.catalog, schemas=schemas, name=args.name))
    elif args.command == "intake-describe":
        chat = from_config(json.loads(Path(args.llm).read_text()))
        spec = spec_from_description(Path(args.description_file).read_text(), name=args.name, chat=chat)
    elif args.command == "validate":
        errors = validate_spec(load_spec(args.spec))
        print("\n".join(errors) if errors else "spec is valid")
        return 1 if errors else 0
    elif args.command == "compile-rules":
        spec = compile_rules(load_spec(args.spec), from_config(json.loads(Path(args.llm).read_text())))
    elif args.command == "compile-checks":
        checks = compile_checks(load_spec(args.spec), _names(args), dialect="spark")
        _write(args.output, checks)
        print(f"{len(checks)} checks")
        return 0
    elif args.command == "run-checks":
        engine = _engine(args)
        results = run_checks(json.loads(Path(args.checks).read_text()), engine.scalar, engine.scalars)
        _write(args.output, results)
        summary = summarize(results)
        print(json.dumps(summary))
        for row in results:
            if row["status"] != "PASS":
                print(row["status"], row["check_id"], row["violations"], row["error"] or "")
        return 0 if summary["release_passed"] else 2
    errors = validate_spec(spec)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    _write(args.output, spec)
    print(f"{len(spec['tables'])} tables, {sum(len(t['columns']) for t in spec['tables'])} columns, "
          f"{sum(len(t.get('foreign_keys', [])) for t in spec['tables'])} foreign keys")
    return 0


def _init_project(args) -> int:
    """Copy the bundle template, the spec and first drafts of every project file into a folder."""
    from datetime import date
    import re
    import shutil
    import subprocess

    from .evaluate.loop import default_contract

    spec = load_spec(args.spec)
    errors = validate_spec(spec)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    root = Path(args.directory)
    template = Path(__file__).resolve().parent / "templates" / "databricks"
    (root / "project").mkdir(parents=True, exist_ok=True)
    (root / "jobs").mkdir(exist_ok=True)
    (root / "dist").mkdir(exist_ok=True)
    name = re.sub(r"[^a-z0-9_]+", "_", spec["name"].lower())

    # The framework wheel the jobs install: built from this checkout when it is one.
    source = Path(__file__).resolve().parents[2]
    wheel = None
    if (source / "pyproject.toml").exists():
        subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "-q", "-w", str(root / "dist"), str(source)], check=True)
        wheel = sorted((root / "dist").glob("telco_synthetic_data_framework-*.whl"))[-1].name
    bundle = (template / "databricks.yml").read_text().replace("__PROJECT__", f"telco_synthetic_data_{name}")
    bundle = bundle.replace("__WHEEL__", wheel or "telco_synthetic_data_framework-REPLACE.whl")
    (root / "databricks.yml").write_text(bundle)
    for job in (template / "jobs").glob("*.py"):
        shutil.copy(job, root / "jobs" / job.name)

    world = World(seed=args.seed, start=date.fromisoformat(args.start), end=date.fromisoformat(args.end),
                  customers=args.customers, volumes=draft_volumes(spec, args.customers))
    binding = draft_binding(spec)
    files = {
        "schema_spec.json": spec, "world.json": world.to_dict(), "binding.json": binding,
        "question_contract.json": default_contract(spec, binding, customers=args.customers, period=f"{args.start} to {args.end}", as_of=args.end),
        "profile_overrides.json": {"accepted_findings": [], "deferred_findings": []},
    }
    for filename, content in files.items():
        target = root / "project" / filename
        if target.exists() and not args.force and filename != "schema_spec.json":
            if filename == "binding.json":
                # Keep every reviewed choice; add only concepts and fields the drafter now finds.
                reviewed = json.loads(target.read_text())
                added = []
                for concept, entry in content["concepts"].items():
                    if concept not in reviewed.get("concepts", {}):
                        reviewed.setdefault("concepts", {})[concept] = entry
                        added.append(concept)
                        continue
                    columns = reviewed["concepts"][concept].setdefault("columns", {})
                    for field, column in entry["columns"].items():
                        if field not in columns:
                            columns[field] = column
                            added.append(f"{concept}.{field}")
                if added:
                    _write(str(target), reviewed)
                    print("binding: added " + ", ".join(added))
                    continue
            print(f"kept {target}")  # reviewed project files are never overwritten without --force
            continue
        _write(str(target), content)
    if args.questions:
        shutil.copy(args.questions, root / "project" / "question_models.json")
    if not (root / "project" / "review_log.md").exists():
        (root / "project" / "review_log.md").write_text(f"# Review log: {spec['name']}\n\nRecord every change to the spec, world, binding and triage, with the reason.\n")
    print(f"project ready in {root}. Next: review project/binding.json and project/world.json, then "
          f"`export BUNDLE_VAR_catalog=<catalog>`, `databricks bundle deploy` and "
          f"`databricks bundle run build_and_evaluate --params round_id=1`.")
    if not wheel:
        print("note: put the telco-synthetic-data-framework wheel in dist/ and set its name in databricks.yml")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
