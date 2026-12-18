# Instructions for coding agents

This repository is telco-synthetic-data-framework: a framework that generates synthetic telecom-operator data in a
user's own schema, checks it, and scores its realism each round. The framework measures. You,
the coding agent, make the changes between rounds.

When the user asks you to build or improve a synthetic dataset, follow [PLAYBOOK.md](PLAYBOOK.md)
from step 0. It is written for you. In short:

- Project files (`schema_spec.json`, `world.json`, `binding.json`, `rounds/`, `review_log.md`)
  live in the user's project folder, outside this repository.
- Behaviour code changes go into this repository, on a branch `project/<name>`
  ([Changing behaviour in code](PLAYBOOK.md#changing-behaviour-in-code)).
- Run rounds yourself until a stop condition in [Running the loop](PLAYBOOK.md#running-the-loop)
  is met. Each new world must address confirmed causes of open nonholdout business-question
  findings. Fix several independent causes together when useful, and record the evidence,
  domain, source change and regression coverage for each. Verify the affected questions and
  related questions after regeneration. Repeating an unchanged world is not an improvement
  cycle. After every round run `telco-synthetic-data-framework status --out rounds` and use
  `telco-synthetic-data-framework compare` to decide keep or revert.
- A long loop can outlast your session. Keep `review_log.md` current after every round so a new
  session can continue ([Resuming in a new session](PLAYBOOK.md#resuming-in-a-new-session)).
- Ask the user only for business facts, for accepting or deferring a high finding, and for any
  change to checks, benchmark ranges, the question contract or the judges.
- Never choose a change because of a hold-out finding, and never loosen a check to pass it.
- A traceback inside telco-synthetic-data-framework is a framework bug: fix it with a test on the project branch
  and continue ([When the framework itself fails](PLAYBOOK.md#when-the-framework-itself-fails)).
  Never create or patch table data outside `telco-synthetic-data-framework generate`.

Pick the engine with the user: `--engine databricks --catalog C [--schema S] [--profile P]`, or
`--engine oss --warehouse PATH` (PySpark with Delta Lake, needs Java 17). Install one per
virtual environment: `pip install -e ".[databricks,dev]"` or `pip install -e ".[oss,dev]"`,
Python 3.10 to 3.13.

Working on the framework itself:

- Tests: `python -m pytest -q` in an `.[oss,dev]` environment (several minutes; they start a
  local Spark session). In a Databricks environment the Spark tests are skipped.
- Document every new parameter, command or file format in [docs/reference.md](docs/reference.md),
  and every new problem and fix in [docs/troubleshooting.md](docs/troubleshooting.md).
- Generation must stay deterministic: use the keyed `rng` passed to each builder, never
  `random` or `numpy.random`.
