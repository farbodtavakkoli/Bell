# Telco synthetic data playbook

Steps for an AI coding agent (or a person) to take a target schema from intake to a
realistic, consistent synthetic telco dataset. Read the [README](README.md) first for what the
framework is for; file formats and every setting are in [docs/reference.md](docs/reference.md).

Follow the steps in order. Each step ends with a **gate**: a command that must succeed before
the next step starts. Keep the project files (spec, world, binding, rounds) in a project folder
of your own, not inside this repository, and record every decision in `review_log.md` there:
what changed, why, and the numbers before and after. Code changes go into this repository, on a
branch for the project (see [Changing behaviour in code](#changing-behaviour-in-code)).

The framework measures; you (the agent) make the changes. Step 6 is a loop you run yourself,
round after round, until the world is released or a stop condition in
[Running the loop](#running-the-loop) is met.

All seven steps are implemented. Every step runs Spark SQL on Delta tables, on one of two
paths (see the README):

- **Databricks:** `--engine databricks --catalog CATALOG [--schema SCHEMA] [--profile P]`, a
  serverless session through Databricks Connect. `init-project` also creates a Databricks Asset
  Bundle that runs steps 4–6 as a job.
- **Open source:** `--engine oss --warehouse PATH`, PySpark with Delta Lake. Needs Java 17, no
  cloud account.

Below, `$E` stands for the engine flags of the path you chose, for example
`E=(--engine oss --warehouse warehouse)`.

---

## 0. Set up

```bash
python3.13 -m venv .venv                                  # Python 3.10 to 3.13
.venv/bin/pip install -e ".[oss,dev]"                     # open source (needs JAVA_HOME pointing at Java 17)
# or: .venv/bin/pip install -e ".[databricks,dev]"        # Databricks; then `databricks auth login --profile P`
export PATH="$PWD/.venv/bin:$PATH"
cp config/llm.databricks.json config/llm.json             # or config/llm.openai.json
```

Paths in the commands below (`config/llm.json`, `schema.sql`) are relative to the folder you run
them from. If your project files live outside the framework folder, give the config files as
absolute paths or copy them into the project folder.

Install one path per virtual environment; Databricks Connect and PySpark conflict. On the
open-source path, set `TELCO_SYNTHETIC_DATA_MAVEN_REPO` to a Maven mirror if Maven Central is blocked
(the first Spark session downloads the Delta Lake jars).

LLM config (`config/llm.json`), either:

```json
{"provider": "databricks", "endpoint": "databricks-claude-sonnet-5-5", "profile": "my-profile"}
{"provider": "openai_compatible", "model": "gpt-4.1", "base_url": "https://api.openai.com/v1"}
```

For the second form, set `TELCO_SYNTHETIC_DATA_LLM_API_KEY`. The business-question loop uses its own
config with four models (question writer, SQL writer, two judges) and an embedding model:
`config/questions.databricks.json` or `config/questions.openai.json`. Use endpoints that exist
in your workspace or account. Databricks-served models use the CLI profile from `--profile P` on the
command (on either engine), else `"profile"` in the config file, else
`DATABRICKS_CONFIG_PROFILE`, else the CLI's default profile.

**Gate:** `.venv/bin/python -m pytest -q` passes. In an `.[oss,dev]` environment this runs
every test on local Spark (several minutes); in a Databricks environment the Spark tests are
skipped.

## 1. Intake the schema

Use whichever form the user has. All three produce the same `schema_spec.json`.

| The user has | Command |
|---|---|
| DDL (`CREATE TABLE …`, any dialect) | `telco-synthetic-data-framework intake-ddl schema.sql --name NAME -o schema_spec.json` |
| Existing tables in Unity Catalog | `telco-synthetic-data-framework intake-catalog --engine databricks --catalog CAT --schemas a,b --profile P --name NAME -o schema_spec.json` |
| Existing Delta tables (open source) | `telco-synthetic-data-framework intake-catalog --engine oss --warehouse PATH --schemas a,b --name NAME -o schema_spec.json` (tables in `PATH/<schema>/<table>`) |
| A description in words | `telco-synthetic-data-framework intake-describe description.md --name NAME --llm config/llm.json -o schema_spec.json` |

If the user describes the schema to you in conversation, write that description to
`description.md` first, then run the third command. Never hand-write a spec when a command
can produce it.

**Gate:** `telco-synthetic-data-framework validate schema_spec.json` prints `spec is valid`.

## 2. Review the spec

Intake infers what it can. Read the spec and fix what is wrong. Check, in this order:

1. **Every table has the right primary key.** Keys inferred from data (catalog intake) say so
   in the table description. A summary table may have none; that is fine.
2. **Every relationship is a foreign key.** Inferred keys carry `"inferred": true`. Delete wrong
   ones. Add missing ones, especially where several tables share an id name (intake does not
   guess those).
3. **Column roles.** Roles decide which checks apply and how data is generated. Pay attention to
   `created_at`, `start_time`, `end_time` (lifecycle) versus `ingested_at` (pipeline arrival)
   and `event_date` (a plain date, such as a billing period).
4. **Allowed values** for every status, type, channel and category column.
5. **Temporal order** inside each table (opened before resolved, issued before due).
6. **The operator description.** Set the spec's top-level `description` to a few sentences on the
   operator: market, customer types, products, network, billing. DDL intake leaves it empty. The
   question writer and the judges read it, and their judgement is only as good as this context.

Ask the user only about things the schema cannot tell you, such as which statuses exist.
Write each change and why into `review_log.md`.

**Gate:** `telco-synthetic-data-framework validate schema_spec.json` prints `spec is valid`.

## 3. Compile the hard checks

```bash
telco-synthetic-data-framework compile-checks schema_spec.json -o checks.json $E
```

The checks are Spark SQL, with tables named the way the engine flags name them
(`domain.table` for `--engine oss`, `CATALOG.domain.table` or `CATALOG.SCHEMA.domain__table`
for Databricks). Compiling needs no Spark session. This file is for reading the SQL and for running checks on
their own (`run-checks`); every evaluation round compiles the same checks itself. Checks are
generated for:

| Kind | Example |
|---|---|
| primary key | `invoice_id` is present and unique |
| required | `subscriber.status` is always filled |
| allowed values | `payment.method` is one of the listed methods |
| range | `bill.total_amount` ≥ 0 |
| foreign key | every `bill.subscriber_id` exists in `subscriber` |
| ordering | `ticket.opened_at` is not after `resolved_at` |
| lifecycle | a payment is not before its bill was issued; no usage after the subscription ended |
| business rule | approved plain-English rules (below) |

Add business rules the schema cannot express by writing them in plain English in the spec's
`rules` list, then:

```bash
telco-synthetic-data-framework compile-rules schema_spec.json --llm config/llm.json -o schema_spec.json
```

Compiled rules are saved with `"approved": false`. Show each rule's SQL to the user; set
`"approved": true` only after they agree. Unapproved rules never run.

If an inferred check is right in general but some rows are realistic exceptions (collections
activity after a disconnect is normal), allow those rows instead of switching the check off:

```json
"check_exceptions": [{"check_id": "before_parent_end:...", "where": "c.journey_id = 'COLLECTIONS'",
                      "reason": "Debt collection continues after a service ends."}]
```

The condition names the checked table's columns as `c.<column>`. Only when a check is wrong
for this business altogether, add its `check_id` to `disabled_checks`. Note either in
`review_log.md`.

**Gate:** `checks.json` exists and every approved rule compiled.

## 4. Generate the first world

```bash
telco-synthetic-data-framework draft-world schema_spec.json --customers 1000 --start 2026-01-01 --end 2026-03-31 \
    --world-output world.json --binding-output binding.json
telco-synthetic-data-framework generate schema_spec.json world.json --binding binding.json $E
```

`world.json` holds the seed, the period, the customer count, the churn share and a row volume
for every table. `binding.json` maps telco concepts to the user's tables and columns:

| Concept | Meaning | Built by the pack |
|---|---|---|
| customer, billing_account | who is served and who is billed | lifetimes from the generic core |
| offering, offering_rate | plans or products and their prices | catalog rows |
| subscription | a service a customer holds | 1–4 per customer, plan picked from what was on sale |
| invoice, invoice_line | monthly bills and their charges | one bill per account per cycle; lines per live subscription; tax; final bill on close |
| payment, payment_allocation | money against a bill | payer profiles (autopay, prompt, late, non-payer), partial payments |
| usage_event | calls, messages, data sessions | daily volume by type, evening peak, heavy and light users |
| network_element, outage | cells, nodes, sites and their outages | fragile elements fail more often |
| ticket | care contacts | routine rate, several times higher while the customer's element is down |

Then fit the settings to the operator. The defaults describe a consumer operator; for any other
kind (business, enterprise, wholesale, fixed-only) start from settings drafted from the spec's
description:

```bash
telco-synthetic-data-framework draft-settings schema_spec.json --binding binding.json --world world.json \
    --llm config/llm.json [--profile P] -o settings_proposal.json
# Read settings_proposal.json: every item has a reason. Edit or delete what is wrong for this
# business, then:
telco-synthetic-data-framework apply-settings settings_proposal.json --spec schema_spec.json --binding binding.json --world world.json
```

The proposal covers behaviour parameters, world settings (base churn, growth, history), benchmark
ranges, column values, weights and limits, and effects. Invalid items are dropped with a message.
Two calls can propose different values: treat it as a draft. Check the benchmark ranges in
particular: wide ranges make benchmarks pass without making the data better. `apply-settings`
keeps the previous files as `*.before`. Record what you kept and changed in `review_log.md`.

Review the binding before generating: every concept should point at the right table, and each
field at the right column. `draft-world` prints the bound concepts, the tables left with generic
behaviour, and a WARNING when it found no table for a core concept (customer, subscription,
invoice, payment). If your schema has that concept under another name, bind it by hand now:
without a customer, for example, subscriptions, bills, payments and contacts all fall back to
generic rows, and every round will say so. Remove a concept the schema does not have; the generic core then
fills that table. Tune behaviour in `binding.json` under `parameters` and scale in `world.json`.
`parameters` holds only this project's overrides; every default is listed in `DEFAULT_PARAMETERS`
in `packs.py` (segment profiles and mix, payer mix, prices, tax, usage rates, roaming, contact
rates and effects, outage rates). An override replaces the whole default value of that key.
Every unbound table is still generated consistently from its keys, roles and volumes.

Generation is deterministic: the same files and seed give the same rows on any machine.

Before the first round, cover every column the generator cannot fill on its own. A question that
needs one of these is a data gap until the column has a setting:

- **Placeholders.** `generate` prints each text column it filled with placeholders
  (`notes-123`), and the profile reports them as `placeholder_values` (high). Give each one
  `allowed_values` with weights. `draft-settings` lists them too.
- **Characteristics.** Name/value tables (a product's speed, a plan's data allowance) need a
  `characteristics` list on the definition table; without it they hold placeholders. Mark tiers
  that rise with price `ordered`.
- **Optional links.** A nullable reference is filled on every row unless a setting says otherwise:
  set `null_share` (a trade-in on a third of plans) and `null_when` (no device on a payment arrangement).
- **Numbers that depend on a category.** An SLA target, a measured value, a device price: set
  `ranges` by the category, or the values will not make sense together.
- **Rows only some parents have.** SLAs on business agreements only: a `where` on the volume,
  with a `match` effect setting the parent's category first.
- **Event or record.** Tables named for things that happen (violations, problems, top-ups,
  quotes) are events in the window; long-lived records carry years of history. Check that the
  tables your questions count per month have most of their rows in the window.

**Gate:** `telco-synthetic-data-framework run-checks checks.json $E -o check_results.json` reports
`"release_passed": true` (with `checks.json` compiled for the same path, step 3), and every core
concept your schema has is bound. Before the first round, look at a few rows of the main tables
(bills, payments, lines, orders) with `pyspark` or a SQL editor: constant amounts, every bill paid
on time or a status that never varies mean a missing binding or a wrong role, which is cheaper to
fix now than after a round of questions.

## 5. Evaluate

```bash
telco-synthetic-data-framework evaluate schema_spec.json --binding binding.json --round-id 1 --out rounds \
    $E --world world.json --questions config/questions.databricks.json --mlflow-experiment EXPERIMENT
```

`--questions` adds the business questions (omit it to skip the LLMs). `--mlflow-experiment` is
optional and records the round as an MLflow run (release flags, counts, every benchmark value,
the brief and the report), so rounds can be compared side by side. On Databricks the experiment
is a workspace path such as `/Users/me@example.com/telco-synthetic-data-framework-my-operator`; on the open-source
path it is any name, stored in `mlflow.db` in the current folder unless
`--mlflow-tracking-uri` points at an MLflow server.

One round runs, in order:

1. **Hard checks** compiled from the spec (step 3) and **concept checks** from the binding (an
   invoice total equals its lines; no bill is paid more than its total).
2. **Static realism profile**: columns that decide each other, constant or empty columns,
   uniform times of day, patterned ids, round amounts, simulator words, too few rows.
3. **Benchmarks**: churn per month, average bill, lines per bill, on-time payment share, unpaid
   share, care contacts per 100 customers, contact lift during outages, usage per subscription
   day, subscriptions per customer. A benchmark the schema cannot measure is `NOT_APPLICABLE`;
   one without enough rows is `NO_DATA`. Ranges can be overridden in the binding under
   `benchmark_ranges`.
4. **Business questions**: an LLM writes questions from personas the schema can serve (CFO,
   billing, marketing, care, network, product, field, enterprise); an LLM writes SQL once per
   question and it is frozen; every question in the bank is re-asked each round; two judges
   rate each answer; a question that was plausible and is now flagged is a regression. 20% of
   questions are hold-outs: measured, never used to choose fixes.
   - Questions are business questions a manager would ask ("How does churn differ across
     customer segments?"), not metric lists ("revenue by plan type"). Each is answerable from
     this schema with one to three queries; many connect two areas of the business. The
     example questions in the contract set the style only; replace them with your own if you like.
   - The contract carries the snapshot date (`as_of`); SQL may not use the current date, and
     frozen SQL that a stricter guard rejects is rewritten (not counted as a regression).
   - A query that returns no rows is rewritten once with that feedback before judging: it is
     usually a wrong filter or join, not missing data.
   - A question whose SQL cannot be written or run is `sql_failed`: retried next round and
     never judged as a data finding.

The round writes `rounds/round_1/report.json` and `rounds/round_1/brief.md`. The brief lists
what is open, with evidence and the setting that most likely controls it. The first round with
`--questions` also writes `rounds/question_contract.json`: check its `world_context` (operator,
size, period, snapshot date) and personas before the next round, since the question writer and
judges read it. A round without `--questions` is never released: it reports `"passed": false`
and exits with code 2 even when checks, profile and benchmarks pass.

**Gate:** none; step 6 decides what to do with the brief.

## 6. Improve until it passes

Read the brief. Fix in this order:

1. Hard and concept checks (consistency bugs).
2. Open question findings (red flags, data gaps, then needs-review), high first. Fix as many as
   you can in one round. `status` warns when a round closes none, and lists questions that have
   not been plausible for three rounds.
3. Benchmarks out of range.
4. High and medium profile findings.

A data gap is a question the schema can answer but the generated rows cannot: the table has rows,
but none with the link, period or value the question needs. Treat it like a red flag.

Make one change for one cause. Use a setting when one controls the behaviour: `world.json`
(scale, volumes), `binding.json` (`parameters`, every default listed in
[docs/reference.md](docs/reference.md)) or the spec (allowed values, limits, roles). For
behaviour the packs do not have, which is most behaviour of tables they do not recognise, the
fix is code: see [Changing behaviour in code](#changing-behaviour-in-code). Regenerate (step 4),
then run the next round with a new `--round-id`. Add `--no-new-questions` to re-ask the bank
only, which isolates the effect of a fix. Write each change, its cause and the before/after
numbers into `review_log.md`.

Before fixing a question finding, confirm it in the data: read its SQL and result in
`report.json`. Common findings that are not defects:

- right-censoring at the snapshot (bills issued after `as_of`, invoices not yet due);
- the schema has no table for it (prepaid top-ups when only postpaid bills exist);
- tiny groups (a rate over 20 rows);
- the query is wrong (it reports overlaps the data does not have).

A finding that is realistic for this business may be accepted, and one that needs a bigger
change may be deferred, each with a written reason that names the evidence: profile findings in
`profile_overrides.json` in the project folder (read automatically by `evaluate` when you run
it from that folder), question findings in the
question contract's `triage` list (`{"question_id", "status": "accepted"|"deferred", "reason"}`).
A profile override names the finding by its key (`detector|table|columns`, shown in
`report.json`) as a regular expression:

```json
{"accepted_findings": [{"finding_key_pattern": "^allowed_values_missing\\|billing\\.monthly_bill\\|bill_status$",
                        "reason": "Disputes are rare: none in a 300-customer quarter is plausible."}],
 "deferred_findings": []}
```

**Stop** when the round prints `"passed": true`: every hard check passes, no open high or
medium profile finding, no failing benchmark, and the question release criteria hold: no open
high or medium question finding (fix it or triage it with a reason), no regressions, hold-out
red-flag share at most 20% over at least 15 hold-out questions, at least four questions per
persona. The hold-out share is the honest measure. The first bank of 40 sets aside 15 hold-outs. Hold-out findings are labelled `holdout` in the brief and report: read them as
a score, never choose a change because of one, and do not triage them.

When the framework code changes, give the wheel a new version (`pyproject.toml`) before
deploying: serverless jobs cache an installed wheel by its file name.

### Running the loop

The user normally asks for a released world, not for one round. Run the loop without stopping
to ask, one cycle per change:

Every round of the loop runs with `--questions`; rounds without them only tell you whether
the data is consistent.

1. **Pick** the open question findings (after any failing hard check). Skip hold-out findings.
2. **Check** it against the data: read its SQL and result in `report.json`, then query the
   generated tables for the defect itself (durations, status against timestamps, the mix of a
   category, values per parent). Decide which of these it is:
   - **not a defect** (see the list above): triage it with the evidence (medium and low
     findings) or note it for the user (high findings), then pick the next item;
   - **a generator defect**: a pattern that is wrong for any schema, such as zero-length
     durations, a status that contradicts its timestamps, or ids in a date column. That is a
     framework fix ([When the framework itself fails](#when-the-framework-itself-fails));
   - **missing business behaviour**: the data is consistent but not like this operator. Fix
     it with a setting if one controls it (`world.json`, `binding.json` parameters or
     `effects`, a column's `allowed_values`, `value_weights`, `minimum`, `maximum`), otherwise
     with code. The brief names the likely setting for profile findings.

   Do not put findings down to scale. The question contract tells the judges the world is a
   sample of the operator; a judge that still flags totals is wrong, and that finding can be
   triaged with that reason.
3. **Fix the cause across its domain**: use a setting or a reusable code correction for
   each confirmed defect. Include regression coverage for the same rule on other applicable
   rows or schemas. Several independent causes can change in the same round. Record the
   question, observed defect, source change and verification query for each. An unchanged
   world does not count as an improvement cycle. Keep unresolved targets visible when the
   next result shows that a correction was incomplete. A wrong query needs separate query
   evidence rather than changing valid data to satisfy it.
4. **Regenerate** (step 4) and run its gate. A hard check that now fails means the change is
   wrong: fix it or revert it before evaluating.
5. **Re-ask** the bank: `evaluate ... --round-id N+1 --no-new-questions`.
6. **Compare** with the previous round: `telco-synthetic-data-framework compare N N+1 --out rounds` lists the inputs
   that changed, the counts before and after, benchmarks that moved, and the findings that closed
   and opened. Keep the change if the target finding closed and nothing regressed; otherwise
   revert it (restore the setting; `git restore` or `git revert` the code) and record why. A move
   smaller than the hold-out share's 95% range (in the brief) is noise.
7. **Log** the change, the reason, the numbers and keep/revert in `review_log.md`. Commit kept
   code changes with the finding they fix in the message.
8. **Refresh the bank** every three or four kept changes, and before declaring a release: run a
   round without `--no-new-questions` so new questions probe the changed world.

On Databricks, iterate from your machine with `--engine databricks` (the CLI uses the code in
your clone directly, so a code change needs no wheel rebuild), and use the bundle job for the
large final runs.

After every round run `telco-synthetic-data-framework status --out rounds`. It prints every round, warns when a
round changed more than one input or ran without questions, and says `STOP` when a stop
condition below is met; otherwise it says to continue. Follow it rather than judging the
conditions yourself.

**Stop and report** when any of these is true:

- The world is released on a round that added new questions.
- The round budget the user gave is used (default: 15 rounds).
- Three rounds in a row closed no finding and did not lower the hold-out red-flag share.
- The next fix needs something only the user can decide: a business fact the schema and data
  cannot answer (real churn, whether prepaid exists, the market), accepting or deferring a high
  finding, or changing a check, a benchmark range, the question contract or the judges. Ask
  with the evidence; keep working on other findings meanwhile if there are any.

Decide everything else yourself and log it. The report at the end gives: rounds run; release
status per criterion; plausible share and hold-out red-flag share per round; changes kept and
reverted, with their effect; open items with their reason; decisions waiting for the user.

### When the framework itself fails

A command that fails with a traceback inside `telco-synthetic-data-framework` code, or that writes values of the
wrong type, is a framework bug, not a problem with the user's schema. Do not work around it
outside the framework (no hand-written scripts that create or patch tables: every row must
come from `telco-synthetic-data-framework generate`), and do not stop. Fix it in your clone on the project branch:
reproduce it in a test under `tests/`, make the fix, run `pytest -q`, commit it with the
message "framework fix: ...", log it in `review_log.md` under "Framework fixes", and continue
the loop. List every framework fix in the final report so the user can send it upstream.

### Resuming in a new session

A loop of many rounds can outlast one agent session. Everything needed to continue is on disk:
`review_log.md` (decisions, numbers, questions for the user), `rounds/round_N/brief.md` and
`report.json`, the project files, and the commits on the project branch. Keep `review_log.md`
complete enough that a new session can continue from it alone: after every round, record the
round id, the change, keep or revert, and the next item you planned. A new session reads
`review_log.md`, the latest brief and this playbook, then continues the loop with the next
round id.

### Changing behaviour in code

Code changes go into your clone of this repository, installed with `pip install -e`, on a
branch for the project: `git switch -c project/<name>`. This is a fork of the framework for that
project; to take later framework updates, merge them into the branch. Commit each kept change
separately.

The defaults are sized for a consumer operator (plan prices of about 25 to 110 a month,
consumer contact and churn rates). For a business, enterprise or wholesale operator, set the
scale first: `offering_price_tiers`, `segment_mix` and the rate parameters in `binding.json`
(all listed in [docs/reference.md](docs/reference.md#behaviour-parameters)), or let
`telco-synthetic-data-framework draft-settings` propose them from the description.

Check first whether a setting expresses it. Cause and effect between tables (a fault ticket
leads to a visit, an outage to contacts from the households it hits, usage that grows with plan
size) is an `effects` entry in `binding.json` ([docs/reference.md](docs/reference.md#effects)),
not code. Then the spec and world: a column's `allowed_values`,
`value_weights` (how often each value occurs), `minimum` and `maximum`, `nullable` and `role`
(roles decide how a column is generated: a lifecycle end that is not `end_time` is filled
with the row's start); a table's volume in `world.json` (`rows`, or `per` + `via` + `mean`
children per parent).

Where behaviour lives:

| Need | Where |
|---|---|
| Reshape a table that later tables read (a device catalogue, a price list) | `Packs.after_table` in `packs.py` |
| Values that depend on other tables (an instalment that matches the device; usage that grows with plan speed; a port-out date at churn) | `Packs.post` in `packs.py`, which runs once every table exists. Change values only; keep each date inside its row's `__start`/`__end` and its parents' |
| More rows in a table because of another table (follow-up tickets after installs, a visit for a fault ticket, repeat contacts) | `Packs.extra_skeletons` in `packs.py`: return `{"__parent", "__start", "__preset"}` per row; the generator fills the other columns, keeps the row inside every parent's lifetime (or drops it) and gives it a key. Never append rows to `data` in `post` |
| A new telco concept with its own volume and timing (number ports, top-ups, field visits) | `packs.py`: `draft_binding` finds its table and columns, `PARENT_CONCEPT` and `NEEDS` name its parent and inputs, a `_<concept>` builder returns row skeletons (parent, start, end, preset values) |
| A default for the new behaviour | `DEFAULT_PARAMETERS` in `packs.py`, documented in [docs/reference.md](docs/reference.md), so the next project can set it without code |
| A better default for any table (amount sizes by column name, status mix, times of day) | `generate.py`: `_amount`, `_number`, `_status_value`, `finish_row` |

Rules for behaviour code:

- Use only the keyed random generator passed in (`rng.uniform(*key)`, `rng.integer(low, high, *key)`,
  `rng.lognormal(median, spread, *key)`, `rng.choice(values, *key, weights=...)`), with a key
  naming the table, the row and the purpose. Never `random` or `numpy.random`: the same seed
  must give the same rows.
- Do not change primary keys or foreign keys, and keep every date inside its parent's lifetime
  and in order with the row's other dates. The compiled checks depend on it. A parent's
  lifetime ends at its end time (an order at `completed_at`): a child dated after it breaks a
  check, so link such follow-ups to a longer-lived parent or add a `check_exceptions` entry.
- Check that a change did something before you run a round: regenerate, then query the rows
  you meant to change. A change that moved nothing is reverted, not kept. A documented setting
  (a `binding.json` parameter, a column setting, an effect) that changes nothing in the rows it
  describes is a framework bug: fix it as in "When the framework itself fails".
- Fields that start with `__` exist only during generation; never write them to tables or read
  them in evaluation.
- Make a new behaviour a parameter when another project might want a different value.
- After the change: `pytest -q` passes (in an `.[oss,dev]` environment), the step 4 gate passes
  on the project world, then run the round.
- For a bundle deployment, bump `version` in `pyproject.toml`, run `telco-synthetic-data-framework init-project`
  into the same folder again (reviewed project files are kept) and deploy.

## 7. Scale and deploy

```bash
telco-synthetic-data-framework init-project schema_spec.json my_project --customers 10000 --questions config/questions.databricks.json
cd my_project
# Bundle variables: deploy and run both need them, so set them once in the shell.
export BUNDLE_VAR_catalog=MY_CATALOG
export BUNDLE_VAR_table_schema=MY_SCHEMA                            # optional: every table in one schema
export BUNDLE_VAR_mlflow_experiment=/Shared/telco_synthetic_data_framework/NAME  # optional: one MLflow run per round
databricks bundle deploy
databricks bundle run build_and_evaluate --params round_id=1
# After each change: deploy again, then run with the next round id.
databricks bundle deploy && databricks bundle run build_and_evaluate --params round_id=2
databricks bundle run build_and_evaluate --params round_id=3,add_questions=false   # re-ask only
databricks fs cat dbfs:/Volumes/MY_CATALOG/telco_synthetic_data_state/telco_synthetic_data_framework/SPEC_NAME/round_3/brief.md
```

`init-project` copies the spec, world, binding, question contract and profile overrides into
`my_project/project/` (keeping files you already reviewed; `--force` redrafts them), builds the
framework wheel into `my_project/dist/`, and writes a bundle
with one job: `generate` writes Delta tables to Unity Catalog, `evaluate` runs a round and
fails the task when the world is not released. State (question bank, verdicts, reports) lives
in the volume `MY_CATALOG.telco_synthetic_data_state.telco-synthetic-data-framework`.

On the open-source path there is no bundle: run the same CLI commands on the machine or
cluster that will hold the data (`TELCO_SYNTHETIC_DATA_SPARK_MASTER` selects a Spark master, for example
`spark://host:7077`; the warehouse path must then be shared storage the cluster can read), from
your own scheduler if you want them repeated.

Scale in steps (1k, then 10k, then the target) and run step 6 at each size: rates that look
right at 1k can drift at 10k. Generation runs on the job's driver; see the README for measured
times.

---

## Rules for the agent

- Run commands; do not imitate their output.
- Run the loop to a stop condition; do not hand back after one round.
- Every row comes from `telco-synthetic-data-framework generate`. Never create or edit table data by other means.
- A failed gate is information. Fix the cause, not the check.
- Never loosen a check or a benchmark to make it pass without the user's agreement and a note in
  `review_log.md`.
- Hidden simulator state never feeds evaluation; evaluators read only the published tables.
