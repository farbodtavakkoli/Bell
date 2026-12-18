# Troubleshooting

If a large PostgreSQL schema loses relationships during intake, check for constraints
declared by ALTER TABLE after the CREATE statements. Intake imports those declarations
in a second pass. Compare imported PK, FK and UNIQUE counts with the source before
generating data.

If a lifecycle `state` contains another table's status values, check geographic
inheritance. Lifecycle status columns must not inherit a postal state from a parent.
Numeric key components must retain numeric values, and text category names must not
override a column's declared timestamp type. Composite enumeration keys use the source
enumerations and finite pools can limit the output row count.

Integer-valued numeric keys honor one-sided and fractional bounds. A bounded interval
with no integer value fails explicitly instead of producing an out-of-range key.

For shared-primary-key subtypes that overlap or leave parents uncovered, configure
`subtype_partitions` rather than independently sampling both child tables. A partition
failure is a generation error, not a reason to remove coverage checks.

For very large schemas, SQL context selection retains a complete table directory and
broadens definitions after a failed attempt. Increase `batch.schema_context_tables`
when the question needs more definitions. This changes prompt size, not SQL permissions
or realism judgments.

If dispatched repairs or repeat visits are cancelled exactly when their ticket's
independently sampled resolution occurs, inspect which entity owns completion.
An actual field repair must complete before its ticket can claim successful resolution.
The optional `visits.ticket_completion` mapping makes ticket, work and attendance a joint
private plan. It retains independent customer/service lifetime boundaries and leaves
unfinished repairs unresolved. Enable it explicitly with the SID
`source/field_completion.py` helper after actual execution is enabled. Do not increase
repeat rates, remove reference lifetime checks or patch generated rows to create retries.
A dependency-order error means a ticket consumer would read closure before attendance
is known. Resolve that dependency or remove conflicting completion ownership.

If dependent status events fall after resolution but before closure, check the private
lifetime used to generate child rows. Joint completion keeps the ordinary first
`end_time` boundary for child admission while preserving the public resolution and
later closure timestamps. Both public boundaries must still fit the snapshot and
independent referenced lifetimes.

## Payer behavior ignores account ownership or uses a later credit assessment

Billing accounts can reference customers directly or through an intermediate account table. Payer behavior follows declared foreign keys to the customer. A lookup made before accounts or their intermediate owners are generated is retried when the inputs become available. Multiple accounts retain their existing first-account selection order.

With `financial_timeline` enabled, a credit assessment cannot affect a payment decision before its declared `event_time`. Selection uses the latest assessment known at the decision time and still requires the assessment to be effective and unexpired. Without a declared knowledge timestamp, selection uses the internal row start. Opening-assessment behavior is retained when the timeline is omitted or the caller supplies no decision time.

## A price alteration references a promotion for another offering

Inspect the product's offering history effective at the alteration's start and the promotion's declared offering, plus the promotion's public availability dates. Sharing a product family does not establish eligibility for another exact offering. Optional context that contradicts the required product is left null during generation. The product, customer, amount and benefit dates retain their original lineage. Promotion enrollment can close before the benefit expires, and a later plan change does not invalidate an eligible past enrollment. The public promotion-scope audit fails missing or ambiguous effective history instead of substituting the current stock reference.

## Mobile tickets incorrectly require a technician dispatch

A routed care escalation can force a dispatch outcome through its preset even when a conditional outcome setting exists. Presets own their supplied fields. The SID care escalation leaves the resolution code to the ticket-cause and exact-service weights. Fixed-service repair work orders also require a field-work outcome. Remote closure uses an outcome-based duration factor, while dispatch retains the existing field-work timing. See [Care resolution scenarios](care-resolution.md).

If automated remediation appears only for fixed-access incidents, inspect the intent targets and recommendation routes. A convergent scenario needs mobile radio-cell targets and a radio-cell alarm route as well as the access-node route. The SID template represents these as mutually exclusive nullable target references, enforced by table checks. The same policy, model-evidence, authorization, execution and outcome pipeline applies to either resource. A mobile action cohort establishes scenario coverage. Differences in later ticket rates remain observational and depend on incident mix and sample size.

Alarm-triggered recommendations require `source_active_hours: 0.1`, matching the simulated six-minute delay before execution. Cleared and zero-length alarms cannot initiate an action. Sources that close during that delay are also ineligible. This keeps inference and agent evidence available through execution, including supervisory handover after a failed action.

Known problems and their resolutions.

## Most SLA credits have no overlapping network incident

Inspect the performance recipe before changing SLA targets or credit rules. Background
throughput variability can also generate availability and latency impairment under the
legacy `performance` defaults. A scenario that requires network evidence for those quality
changes can set `quality_impairment_source` to `impacts`. Configure healthy latency to
represent normal service performance against the existing promises. The SID recipe uses
8 ms healthy latency and retains its eight-percent background throughput variation. It
does not add incident references to otherwise unrelated measurements or change entitlements.

## Payments on closed accounts disagree with their allocations

A payment's succeeded or failed outcome remains fixed when its account later closes. The
account's closure can limit the payment record's private lifetime, but it does not undo the
transaction or turn a declined attempt into a settlement. Planned rows with a public lifecycle
end, including an explicitly bound pack end field, still update their lifecycle status when a
parent closes earlier than planned. Check the payment status and public allocation amounts
together when diagnosing settlement differences.

## Campaign contacts lack an eligible customer relationship

The SID template stores nullable `campaign_response.customer_id` context. Retention and upsell require an effective same-party relationship with the campaign's declared segment. Win-back requires a matching relationship closed before the contact. Acquisition and awareness can retain null context for a prospect. A referenced completed order supplies the authoritative customer relationship. The generator suppresses contacts without required context and prints aggregate `reference_eligibility` diagnostics. Inspect those counts, public customer dates, party ownership and target segment before changing campaign volume settings.

The contact timestamp stays fixed. Repeated contact and outcome rows remain valid, and existing response weights remain scenario inputs. Use the independent campaign eligibility audit for public-date, segment and conversion provenance checks. It reports both rows and distinct campaign-party pairs. These are observed records and audiences, not a linked exposure-to-response denominator.

## Partner settlements use another partner's account

The SID template records the designated account on each partner agreement. The account must belong to that partner, and the agreement's settlement currency follows the account. Settlement rows retain the account named by their agreement. Public account effective dates must cover each agreement and settlement period. Settlement period columns use event-date roles and an explicit `reporting_intervals` mapping. Each positive period stays within the public effective dates of both the agreement and its designated account. Periods need not represent complete calendar months. Settlement stage is a category independent of the coverage dates, so an old reporting period can remain unpaid or disputed. A separate reference to the partner alone cannot establish the currency or the designated account. The default recipe generates one account per partner. A scenario with multiple currencies needs accounts and contract selection rules for those currencies.

## Address qualifications reference resource-facing or unrelated services

An address check concerns a requested fixed-service offering. The SID qualification records the requested product specification, its fixed-service plan offering, its exact product-to-service specification mapping and the mapped customer-facing specification of the same family. Each check falls within the public effective dates of its product, offering and service specification. Explicit fixed-service catalog entries supply all five supported families. Restricting specifications to CFS alone cannot establish compatibility with the requested offering. These catalog relationships do not prove geographic serviceability. Coverage-based qualification outcomes require an explicit footprint scenario.

## Radio load ignores cell capacity

Inspect the optional `network_load` mappings and scenario assumptions. The SID recipe combines mapped subscriber traffic with bounded background demand in Mbps, then divides peak demand by each cell's nominal capacity. Capacity, traffic and the configured technology peak factor all affect utilization directly. Resource-specific background demand stays stable across days, with separate daily variation. Adding an unrelated cell does not change an existing cell's load. Missing capacity produces NULL capacity-dependent metrics.

The example's background and peak factors are synthetic assumptions. They do not establish a particular operator's traffic mix or require a fixed ordering between technology averages. Real customer profiling is needed to set those inputs. Final readback fails if later source changes would make a generated load fact stale.

## Short service incidents produce a full day of impairment

An ordinary `performance` measurement uses a fixed impaired value when any qualifying incident overlaps its day. Enable `quality_exposure` with explicit healthy ranges and impact-type ranges to measure duration. The model clips intervals to the service's live daily window and uses the strongest simultaneous impairment, preventing duplicate or overlapping records from counting the same elapsed time twice. Stable service and impact draws supply variation without changing SLA promises or creating incident links for unrelated measurements.

## A service activated at the snapshot has no initial history

An ongoing entity can start at the snapshot's final timestamp. Version generation retains its
initial open assignment even though the observed interval has zero elapsed duration. Entities
whose lifetime has already ended at that timestamp and future entities remain excluded.

## Follow-ups do not reach the expected services

An inferred follow-up relationship may not describe a network with several service layers
and many-to-many dependencies. Set `via` on the `follow_up` effect to name the foreign keys
between the source and the target's parent, including the assignment and bridge tables.
Set the target volume's `per` to the endpoint table. Every step must be connected and use a
single-column foreign key. The error names an invalid step or a mismatched endpoint.

No rows are added when the path has no match at the source event time. Check assignment
and relationship dates, missing references, the target's parent lifetime, and `share`.
Multiple paths to the same endpoint do not increase its chance of being selected. Set the
target volume's `mean` to zero when every target row should be explained by a follow-up.

## Setup

| Symptom | Fix |
|---|---|
| `ModuleNotFoundError: databricks` | `pip install -e ".[databricks]"` (needed for `--engine databricks` and Databricks LLMs) |
| `ModuleNotFoundError: pyspark` or `delta` | `pip install -e ".[oss]"` for `--engine oss` |
| "Only remote Spark sessions using Databricks Connect are supported" | Databricks Connect is installed in the same environment as `--engine oss`. Use one environment per path |
| pip cannot install `pyspark` 4.0 on Python 3.14 | PySpark 4.0 supports Python 3.10 to 3.13. Create the environment with `python3.13` |
| `JAVA_GATEWAY_EXITED` or "Unable to locate a Java Runtime" | Install Java 17 and set `JAVA_HOME` |
| The first oss session hangs or fails resolving `io.delta#delta-spark` | Maven Central is not reachable. Set `TELCO_SYNTHETIC_DATA_MAVEN_REPO` to a Maven mirror |
| `NullPointerException` in `BlockManagerMasterEndpoint` on a local session | The machine's hostname does not resolve. telco-synthetic-data-framework binds local sessions to 127.0.0.1; if you build your own session, set `spark.driver.bindAddress` and `spark.driver.host` to `127.0.0.1` |
| A local run slows to a stop, Java at high CPU | The driver is out of memory and spends its time in garbage collection. Raise `TELCO_SYNTHETIC_DATA_DRIVER_MEMORY` (default `4g`) |
| `PYTHON_VERSION_MISMATCH` | Spark workers started another Python. telco-synthetic-data-framework sets `PYSPARK_PYTHON` to the running Python; unset any other value you exported |
| MLflow: "filesystem tracking backend ... is in maintenance mode" | MLflow 3 no longer writes `./mlruns`. Use the default `sqlite:///mlflow.db` or an MLflow server |
| MLflow artifacts fail with the wrong Databricks profile | Pass `--profile P`; telco-synthetic-data-framework logs to `databricks://P` and sets `DATABRICKS_CONFIG_PROFILE` for the artifact upload |
| Databricks calls fail with "refresh token is invalid" | `databricks auth login --profile YOUR_PROFILE`, then retry |
| `ENDPOINT_NOT_FOUND` or 404 from Model Serving | The default model names may not exist in your workspace. Edit `config/questions.databricks.json` (or `config/llm.databricks.json`) to endpoints you have |
| OpenAI-compatible calls return 401 | Set `TELCO_SYNTHETIC_DATA_LLM_API_KEY`; set `base_url` in the config or `TELCO_SYNTHETIC_DATA_LLM_BASE_URL` |

## Intake and spec

| Symptom | Fix |
|---|---|
| A child table is generated as a top-level table (for example, SIM cards not linked to subscriptions) | Your DDL has no `NOT NULL`, so references look optional. The generator anchors on optional references to entities, but check `world.json` volumes: a child should have `per` and `via`, not `rows` |
| Catalog intake guessed a wrong key or relationship | Fix `primary_key` and `foreign_keys` in the spec; inferred ones carry `"inferred": true` |
| Generated timestamps break an ordering check | A column has the wrong role. `ingested_at` (arrival) and `event_date` (plain dates) do not follow lifecycle rules; `created_at`, `start_time`, `end_time` do |
| A quote's validity date is missing or its expiry contradicts its state | Model validity as `planned_end`, give it an offset from creation, and configure the table's `expiry` states. A validity deadline is distinct from an actual closure time |
| A lifecycle check fails on rows that are normal for your business | Add a `check_exceptions` entry with a condition and a reason; do not disable the check |

## Generation

| Symptom | Fix |
|---|---|
| A concept is bound to the wrong table | Edit `binding.json` → `concepts`; delete concepts your schema does not have |
| A behaviour is off (too much churn, too many contacts) | Override the parameter in `binding.json` → `parameters` (see `docs/reference.md`). Scale and churn are in `world.json` |
| Memory error or very slow generation | Usage records dominate. Lower `customers`, shorten the period, or lower `usage_events_per_day` while iterating |
| Generation runs for a long time without output | Add `--progress` to the `generate` command. It prints native generation and publication completions, row counts, elapsed time and finalization stages to stderr. Credit-aware publication also reports phase starts, completions and failures for staging, derived tables, credit processing, private hard validation, publication, stored hard validation and cleanup, with phase and total elapsed time. A long individual operation can still be quiet between updates. Output is optional and does not change generated data |
| Evaluation is slow and the expensive phase is unclear | Add `--phase-timings` to `evaluate`. It reports start, completion or failure and wall time for each phase to stderr. It does not alter queries, judges, holdouts or report files. A phase can remain quiet while its operations run |
| Two runs differ | They should not with the same files and seed; check that `world.json` and `binding.json` are identical |
| Collection cases have the wrong suspension stage, or completed cases disagree with their outcome or closure | Collection stages follow overdue age using specific stage labels before shared words such as `suspend`. Literal `unpaid` bills retain their debt. Historical cases with supported terminal outcomes align their stage and closure within the account lifetime and snapshot |
| A service activation task occurs just before its request | Preserve microseconds when interpolating fulfillment task times. Converting the request through whole Unix seconds can move a task before a request with a fractional timestamp, especially when the order has no completion time |
| Dates or times are a few hours off, or ordering checks fail only on your machine | Something converted times through a local time zone. telco-synthetic-data-framework sets the process and session time zone to UTC; if you read the tables from your own session, set `spark.sql.session.timeZone` to `UTC` |
| `generate` through Databricks Connect is slow | Rows are sent from your laptop in batches of 50,000. For large worlds run the bundle job, which generates on the Databricks driver |

## Evaluation

| Symptom | Fix |
|---|---|
| The brief says "business questions not run" | Add `--questions CONFIG` (and `--world world.json` so the contract has the snapshot date) |
| Many findings about the last month (zero revenue, low collections) | Right-censoring at the snapshot: bills issued or due after the end date do not exist yet. Make sure the contract's `world_context` and `as_of` state the snapshot date; triage remaining ones with that reason |
| A finding says a query returned nothing | The loop already retried the SQL once. Read the SQL in `report.json`; if the data truly has none, decide whether that is a gap in your world |
| `sql_failed` questions | The SQL writer could not produce runnable SQL (often a cut-off reply). They are retried next round and never count as data findings |
| A persona has too few questions | Run a normal question refresh. For an existing bank, it prioritizes novel questions for personas below `min_questions_per_persona`, within the refresh budget. Existing questions and frozen SQL stay unchanged. A re-ask-only run adds no questions. Writer failures or rejected duplicates can still leave a gap |
| Consistency checks spend a long time in large scalar SQL batches | Try a smaller `TELCO_SYNTHETIC_DATA_SQL_BATCH_SIZE` and limited `TELCO_SYNTHETIC_DATA_SQL_PARALLELISM`. Defaults are 40 and 1. Compare results and elapsed time before adopting a setting. Concurrent batches preserve query order |
| Many simple count checks repeatedly scan the same table | Try `TELCO_SYNTHETIC_DATA_SQL_COUNT_COALESCE=1` with `TELCO_SYNTHETIC_DATA_SQL_COUNT_COLUMNS=16`. The flag defaults to `0` (off). Eligible single-table counts share a bounded scan, preserving check SQL, order and null/empty results. A failed combined query falls back to the original statements; individual SQL errors remain errors. Joins and other complex queries use the existing execution path. Compare results and elapsed time before adopting it |
| A remote SQL batch fails with `PHOTON_EXPR_COMPILATION_FAILED` while individual checks succeed | Use `TELCO_SYNTHETIC_DATA_SQL_BATCH_SIZE=1` to isolate statements. Limited `TELCO_SYNTHETIC_DATA_SQL_PARALLELISM` can reduce the extra round trips. Failed batches otherwise fall back to individual checks |
| Profiling many tables is slow on a remote session | Set `TELCO_SYNTHETIC_DATA_PROFILE_PARALLELISM` to a small positive count. The default is 1. The row-query callback must support concurrent calls, as the built-in Spark engine does. This changes scheduling only, not statistics, detectors or release criteria |
| Profiling issues fewer pair queries than a raw `table_stats` call | Profiling skips pairs the detector already excludes by related names or insufficient group size in both directions, preserving the same findings. Python `table_stats(..., required_pairs_only=False)` remains the default for complete selected pair statistics. Set it to `True` to use the profiling optimization |
| Hold-out share jumps between rounds | With about 50 hold-out questions, one question is 2 points. Compare over several rounds and use re-ask-only rounds to measure a change |

## Databricks bundle

| Symptom | Fix |
|---|---|
| The job runs old framework code after you changed it | Serverless caches an installed wheel by file name. Bump `version` in `pyproject.toml`, run `init-project` again to rebuild the wheel into `dist/` (reviewed project files are kept), then deploy |
| `OSError: [Errno 29] Illegal seek` writing state | Unity Catalog volumes cannot append to files. Use a current framework version, which rewrites state files |
| A failed round runs again on its own | Serverless auto-retries failed tasks. The template sets `max_retries: 0` and `disable_auto_optimization: true` on the evaluate task; redeploy with a current template |
| A repaired run still uses old settings | A repair re-runs tasks with the settings captured when the run started. Start a new run instead |
| Permission denied creating a schema or volume | The job needs `USE CATALOG`, `CREATE SCHEMA` and `CREATE VOLUME` on the catalog. Or pass `--var table_schema=EXISTING_SCHEMA` and pre-create `telco_synthetic_data_state` |
| `bundle run` says "no value assigned to required variable catalog" | `bundle run` resolves variables too. `export BUNDLE_VAR_catalog=CATALOG` (and any other variable you deploy with) before deploy and run |
| `--var round_id=2` has no effect | `--var` applies at deploy. Pass run parameters with `databricks bundle run build_and_evaluate --params round_id=2` |

### Operational generation mappings fail or produce no rows

Historical installations piling up at the window start indicate a follow-up with
`in_window: true`. Remove that flag when the work belongs to the service's original
activation. Visits retain their work's historical date and draw variable leads, slot lengths,
arrivals and repeat delays. Work without enough time for its first complete slot has no
appointment, attendance outcome or completion timestamp. It remains pending at the snapshot
while its references are still eligible. If a reference has already ended, the work is
cancelled and its internal lifetime ends at that reference closure. Closure does not imply
performed work, so the mapped completion timestamp remains null. The mapped outcome and
completion columns must allow nulls, and a declared state list must include an appropriate
open or cancelled state. Otherwise generation reports the incompatible mapping. Work created
after a referenced lifetime ended also fails instead of being backdated. Use `timing_rules`
on the visits mapping when installation and repair leads differ by technology or work type.
Conditions follow the work order's mapped foreign keys. Put specific repair overrides after
broader technology rules.

A completed retry appointment is a successful attendance even when its work order
records `repeat_visit_needed`. The SID `field_visit` projection uses the current
appointment's completion first. Failed attended attempts retain their recorded
failure or repeat reason. Appointments without an arrival produce no field visit.

If historical field work has no dated premises or equipment context, set `include_history: true`
on those `versions` mappings. The choice inventory must exist for the historical interval.
The builder does not backdate an asset or choose a snapshot value outside its validity.

If an ordinary plan change moves a product to an incompatible access family, set `plan_change_group` to its catalogue family. Ensure each service specification existed when its compatible products were activated. A root volume's `age_days` can place foundational specifications before the generated customer history. Use `per_customer` in reusable volume defaults for stock and event counts that scale with the requested population.

If another required relationship moves a holding's activation, its plan history must start at that resolved activation. The subscription builder aligns the internal history before billing and version tables read it. A plan already withdrawn at the resolved activation cannot become a newly started history interval there.

When access technologies need different sold tiers, use `tiering.group_terms` with an explicit catalogue family and matching characteristic definitions. Keep slow access and fiber in separate price-ranking groups.

When tariffs disagree with advertised plan tiers, use `tiering` with the same price groups
and ordered term lists as catalogue characteristics. Declare the mapped price table in
`needs`, filter it to recurring prices, and compare instance terms with effective tariffs.

Generation validates optional behavior mappings before building rows. Correct the named table, column or parent anchor. A table with several references to its parent needs `parent_column`. Include every upstream input in `needs` so it is ready before the builder runs. An event without an effective history interval is omitted. Inspect the parent filters and history coverage before increasing row volumes.

Automatic usage binding excludes calculation and reconciliation ledgers that reference source usage. If the schema has several canonical event families, review the selected concept or bind it explicitly.

Filter values must match the schema's declared vocabulary. The SID template uses `voip` for fixed voice and `dedicated_internet` or `ethernet` for business connectivity. Its source builder completes inferred column roles before applying reviewed overrides, so new tables receive lifecycle and ordering checks as well as generation settings. Rebuild the spec after extending the DDL.

An allocation or reconciliation record can be recorded after the original service ended. Use `historical_references` for that ledger relationship and give recording timestamps their correct roles. Keep the original usage timestamp on the rated record. Do not extend a service's end date to make financial recording times fit.

### SQL benchmark answers do not match

A fingerprint mismatch means the expected answers were prepared from different rows. Regenerate expected answers with the independent oracle on the actual dataset. A reference failure needs investigation of the SQL, oracle and data. Do not replace expected answers with the reference query's output. Check column aliases, counting grain, effective dates and duplicate multiplicities. A `reference_verification` report is a test of the benchmark, not a model score.

### Combined scalar checks exceed the SQL compiler limit

The scalar runner splits only the failing batch and retries its smaller parts in order. Other batches keep their configured concurrency. An individual query failure still propagates to the check runner and is reported. This changes scheduling without changing check SQL or results.

### Publishing many tables is slow

`TELCO_SYNTHETIC_DATA_WRITE_PARALLELISM` allows a bounded number of independent tables to publish together. Start with two or four workers. Batches of the same table remain sequential, and derived summaries run only after all source tables finish. Reduce it if the client is short of memory or the workspace queues requests. A publication error still fails generation.

`TELCO_SYNTHETIC_DATA_DERIVE_PARALLELISM` separately controls independent derived summaries. The default is one worker. Start with two or four and compare elapsed time. A derived table waits until all projections it references have finished publishing. SQL, casts and stored row counts are unchanged. A failed layer prevents dependent projections from starting, and publication errors still fail generation.

### Device financing does not reconcile to bills

Independent principal, monthly amount and remaining-term values do not form a financing schedule. Map the optional `installments` builder to the financed asset and add a matching `charge_lines.schedules` entry. Keep its explicit plan reference on the charge. Exclude generic installment lines so they cannot duplicate scheduled charges. A portfolio-level average bill comparison can still reflect customer and product mix. Compare like-for-like customers before treating a cohort difference as a billing defect.

An accelerated installment schedule has ended and requires an end date. The remaining principal can still be due. The shared lifecycle vocabulary treats `accelerated` as terminal, so existing generic obligations may receive a different status when regenerated.

A device catalogue should use one-time payment and price types, with retail-sized prices. A device purchase held for several years must not produce a recurring service fee each month. Bind physical devices to compatible product holdings and map financing to the same holding and billing account. Optional effective catalogue prices can supply financed principal. Asset-level financing without a sold device offering uses its configured principal range.

### Tickets end with their initiating contact

If every trouble ticket ends with its initiating contact, set the ticket table's `completion_independent_of` to the contact table. This preserves the start-time relationship while allowing investigation to continue after the call.

### Opening bills lack usage

If first-month bills lack usage charges, generate a usage lookback long enough to cover the opening billing period. Set `lookback_days` in the affected daily or bound usage table volume. Scale usage through factor effects before rating so raw quantities and charges stay consistent. Include event-day bursts in the lookback as well as ordinary sessions, or opening bills can understate data overages despite having prior-month records.

### Mobile serving histories ignore geography

If mobile serving histories scatter stationary customers across the whole footprint, add ordered `choice_preferences` to the `versions` mapping. Prefer the home area, then its wider region, and use `unrestricted_share` for travel. Match alarm resource references to the incident area with a `same_value` effect where the footprint has a live resource.

### Linked records lose their configured category

If linked follow-up records lose their configured category, check that explicit presets are protected from `weights_by` and `ranges`. Conditional null rules must run after the final category is assigned. Otherwise a converted campaign response can be mislabeled as sent while keeping an order link.

### Campaigns fall outside the reporting window

If campaigns remain historical despite `in_window: true`, the child volume must honor that explicit setting before inferring entity history. Set `end_share` when the campaign should have a finite duration. Date-only end fields use calendar-day offsets, so child records cannot slip into a day after the published end because of a hidden time component.

### Replacement events reuse the original asset

Two references to the same inventory table can legitimately select the same record unless distinctness is configured. Set `different_from` on the replacement reference. The generator keeps ownership and lifetime filters and skips a required replacement when the owner has no eligible alternative. Do not populate swaps from ordinary provisioning volumes.

When a customer has no related inventory, selection retains that empty ownership scope. It cannot fall back to another customer's assets. Optional references remain empty, while rows needing an unavailable required reference are skipped. Exact-volume requests still fail if this prevents the requested count. Unowned catalogue and shared network tables retain their normal selection behavior.

A vendor or operator reference can resemble customer ownership. For example, an outlet links
to its vendor, whose party is different from the buying customer's party. Mark the outlet
table `shared_reference: true` so it remains available to unrelated customers. This preserves
explicit links from the anchor and lifetime checks. Customer equipment should keep the default
ownership restrictions.

### Dated histories choose incompatible equipment

Use `versions.choice_rules` to map a parent service family to compatible equipment or access technologies. These filters apply even when geographic preferences are bypassed. A missing compatible live choice leaves an uncovered interval for investigation rather than assigning the wrong technology.

If the same serialized asset appears on overlapping service histories, enable `exclusive_choices` for that physical inventory mapping. Check that enough compatible assets exist for the required dates. The builder permits reuse after an assignment ends, but it cannot assign one asset to overlapping parents. Keep this option off for shared access nodes and serving cells.

### Pre-closure contacts disappear

A relationship ending at closure is no longer active at that exact instant. End-relative routed follow-ups resolve dependencies at the scheduled contact time, including negative offsets before closure. Check the contact's other required parents at that time as well.

Explicit foreign-key match effects take precedence over inferred owner or shared-specification reconciliation. This matters when related assets use different catalogue families, such as a device and its SIM profile. Inference must not replace the explicitly selected SIM specification with the device's specification.

### Derived entities need other derived entities

Declare both entities in `binding.derived` and reference their tables with SQL placeholders.
The runner builds dependencies first. A generated source table cannot point to a projected
entity that does not exist until after generation. Move that dependent entity into the
projection graph or retain the original source reference. A dependency cycle fails before
projection starts.

### A correlated inventory or evidence record is missing

For `records`, inspect the parent lifetime, every `reference_choices.match` path and the
declared prerequisite tables. A required choice must match the same business context and be
valid at the event time. With inherited lifetimes it must cover the entire parent interval.
Missing evidence suppresses a record. Supply historically available inventory or correct the
mapped relationship rather than allowing another market's equipment or another incident's
policy evidence to substitute for it.

### Inventory says installed without a current assignment

Generic status sampling does not imply current ownership or service allocation. When an
assignment history is authoritative, configure `binding.snapshot_states` to derive current
status from the interval active at the world snapshot. Use ongoing stock states for unused
or released assets. Keep terminal states for actual lifecycle completion. This mapping runs
inside generation and leaves history, lifetimes and assignment checks intact.

### A simultaneous realization has no distinct compatible resource

For `source_intervals.additional_choice`, inspect both the complete source interval and the mapped `distinct_by` value. A second row naming the same access anchor does not satisfy a request for different anchors. Missing grouping values, incompatible families, wrong locations or short-lived resources cannot supply the additional realization. Provide sufficient compatible inventory for the selected cohort. Keep all coverage and lifetime checks enabled.

### A required catalog type is missing

Supply an explicit entry through the root table's volume `catalog_entries` when a sampled catalog must cover a required type. Include its unique key and required non-lifetime values. The table must be a generic root with no foreign keys. If generation reports that literals changed, inspect conflicting column settings or match effects. Keep the readback validation enabled.

Literal entries remain ongoing for the entire snapshot. A random retirement of an active literal entry can leave an ongoing dependent service without coverage. Native generation excludes these entries from random lifecycle endings while retaining ordinary catalog retirement behavior.

### Integer record values fall outside configured ranges

An integer `records.numeric_ranges` mapping requires integral endpoints. Fractional bounds fail validation because truncating them could put generated values outside the requested interval. Use whole-number bounds such as `[1, 2]`, or use a floating-point output column when fractional values are required.

### JSON date or timestamp presets fail during generation

Use ISO date or timestamp strings in `records` presets, variants and rule presets. The builder converts them to native date/time values before row generation. For example, `2026-01-08` is a date, and `2026-01-08T08:30:00Z` is a UTC timestamp. Unsupported values and malformed strings fail validation. Timestamp offsets normalize to UTC, and date-only timestamps use midnight.

### Spark catalog intake cannot find a temporary view in a database

Spark lists session temporary views alongside tables in each requested database, even though those views have no database-qualified identity. Catalog intake excludes entries marked temporary before inspecting columns or inferring keys. Persistent tables and views remain included, and errors reading their metadata still propagate. Register data as a persistent database table or view when it should be included in database intake.


### Policy exceptions cannot be traced to blocked incidents

Create policy denials from the evaluated recommendation and retain its exact incident
reference. Use the recommendation's evaluation time, then raise the exception afterward.
A policy's effective start is not an incident evaluation. The SID example uses alarm-scoped
observation decisions and denies recommendations below the applicable confidence threshold.
Each action requires the same recommendation's recorded permit.

### A routed follow-up or authorized action is missing

For `numeric_conditions`, inspect both mapped numeric values at the routed endpoint.
Missing or nonfinite values fail closed. For `text_templates`, every named context value
must exist. For `executions.authorization`, inspect the exact parent reference, permit,
evaluation timestamp and duplicate decisions. Correct the source evidence or mapping
rather than adding unrelated authority or bypassing the mode restriction.

### Physical links disappear from a connectivity query

Join each endpoint through its physical port's `equipment_id`. An optional access-function
reference can be null on radio, transport or compute equipment. Comparing those optional
references excludes valid physical links because SQL null comparisons are unknown. Compare
the mandatory equipment references to identify links between separate chassis.

### SLA breaches or accrued credits are absent

Check the agreement's customer, customer-facing specification role, exact service specification and effective interval. Draft agreements, resource-facing specifications and same-metric overlapping contracts do not establish an unambiguous promise for an observation. The observation must be processed by the snapshot or, for repairs, have a completed same-service outage interval. Generic quality thresholds do not replace the SLA's own target. Dropped-call ratios cannot supply packet-loss evidence.

An `unpriced` breach retains its evidence but has no credit amount because a matching recurring billed basis is unavailable. A future invoice or another customer's charge cannot provide that basis. An accrued amount is not a posted adjustment. Use `credit_month` for accrual reporting and retain the source interval for incident attribution.

### A service has no generated SLA contract

The default scoped recipe requires a customer-facing specification, a business customer and an eligible same-owner agreement that covers the inherited service interval. It does not borrow another customer's agreement, use a resource-facing specification or extend a shorter agreement. Inspect omitted service counts before increasing sampling or adding contracts. Null SLA service scope remains available for a specification-wide customer promise.

### A promise starts before its agreement becomes effective

Check the agreement's public `start_date`, which can follow `signed_date`. The default SLA recipe declares `reference_choices.agreement_id.effective_interval` with `start_date` and `end_date`. This selects on business effectiveness instead of signature metadata and requires coverage of the complete inherited service interval. Correct the mapping when those columns differ in another schema. Do not move the service activation or substitute another customer's agreement.

### Specification retirement cuts off an existing service's SLA

Specification withdrawal ends availability for new selections. Existing service and agreement lifetimes determine the ongoing promise. The default SLA table declares `completion_independent_of: ["service.service_specification"]`, and its breach query retains specification publication as a start bound while using SLA, service, product and agreement ends. Keep the actual service termination and agreement expiry bounds in place.

### An offering is withdrawn but still marked active

Offering withdrawal and successor selection can set an end after the generic status filler
has run. The offering pack aligns a live lifecycle status whenever it sets that end.
Declare one `role: "status"` column with retired, withdrawn or obsolete allowed
values. Retired and withdrawn outcomes take precedence, while an existing terminal state
remains intact. If several columns declare those outcomes, the pack leaves them unchanged
because their lifecycle meaning is ambiguous. Other statuses, retirement dates and existing
subscriber lifetimes remain unchanged. Literal `catalog_entries` are supported only on generic
root catalogs and remain invalid on a pack-bound offering table.

### Repair hours disagree with their source timestamp window

`unix_timestamp` truncates each endpoint to whole seconds. Dividing integer durations by a
decimal literal can also limit Spark's fractional precision. The SID SLA query subtracts
integer `unix_micros` endpoints before converting the difference to `DOUBLE`, then divides
by an explicit `DOUBLE` microseconds-per-hour constant. A shared repair-hours expression
supplies both the measured value and breach filter, preserving decisions near the target.
The independent audit derives integer microseconds from the public window and permits only
two floating-point ULPs of calculation difference. A one-microsecond duration error fails.

### A category value in an example CHECK is reported as an unknown column

The SID example builder treats single-quoted SQL strings as literal values when validating CHECK expressions. Use doubled single quotes for an embedded quote. Unquoted identifiers must match declared columns. If validation reports an unknown identifier, correct the column name or quote the intended string value.

### Account hierarchies contain self-links or cycles

Ordinary foreign-key selection preserves ownership but does not establish hierarchy. Use a
mapped `records` builder with the child as its parent input, an explicit `parent_column`, and
a parent reference choice with `earlier_only: true`. Match the owner or group path and filter
the applicable account types. Required references without an earlier eligible account leave
the group root unlinked. An account can be both a parent and a child in a valid multi-level
hierarchy, so verify the directed edges rather than inferring cycles from aggregated labels.

### An earlier medium disposition hides a later high finding

Question dispositions have a severity bound. Entries without `max_severity` apply through
medium severity. When judges raise the finding to high, it remains open and any
plausible-to-flagged regression counts again. Review the current evidence before recording a
new disposition. High findings still require the existing approval process. Holdout findings
remain measured even when their question IDs appear in the triage list.

For profile findings, add `"max_severity": "medium"` to the reviewed `accepted_findings`
or `deferred_findings` entry to limit it to medium and low severity. Profile entries without
this field preserve unrestricted legacy matching. Check for another eligible rule if a high
finding still receives a disposition. Invalid explicit bounds, including null, raise an
error naming the list and entry index. A severity bound does not verify consolidated object
membership or evidence meaning. Review fresh findings before applying a disposition.

### An expanded hierarchy silently includes self-links

`expand_choice` enumerates the selected coverage reference instead of running ordinary
reference selection. It cannot enforce `earlier_only` on that selected reference.
Validation rejects the combination. Use ordinary records for a hierarchy, with
`earlier_only: true`, explicit ownership matching and a required parent reference.

### A synthetic response estimate copies the desired goal

Map `numeric_transforms` to the simulated input feature and declared action response.
Keep the desired goal independent of that formula. In the SID recipe, changing only the
intent target leaves inferences and predictions unchanged. Its action and resource
coefficients are synthetic model decisions, and its confidence is uncalibrated.

### A computed record or contextual summary is absent

Check that the mapped baseline is finite, exactly one response or template case matches,
and every required context path has a value after reference choices. Required missing
evidence suppresses the record. A text template cannot access a key or timestamp that
the later generic filler has not assigned. Map an already resolved parent field or
reference instead. Do not replace missing evidence with a goal, arbitrary summary or
unrelated reference.

### An observation lookup produces no consumer records

Inspect the native `generate(..., diagnostics=collector)` counts under
`collector["latest_available"]`. `missing` means no exact resource and metric match.
`unavailable` means no matched window was both closed and published by the event time.
`stale` measures age from window end, even when publication was recent. `ambiguous`
means the latest rank or immutable key is duplicated. Invalid windows, values or copied
fields also suppress the event. Supply explicit warm-up observations when needed.
Do not borrow a future day or substitute another resource.

### Native evidence is replaced by later SQL or mutations

`latest_available` rejects direct and transitive derived producers and declared mutations
to consumed observation columns. Provisional native radio rows cannot establish lineage
to their later SQL replacement. Make the consumed metric authoritative and immutable in
the native stage, then make downstream projections preserve it. A native/SQL execution
scheduler requires a separate design. Moving SQL earlier alone cannot remove a formula's
dependence on future traffic.

If final evidence readback fails, inspect offsets, lifecycle roles, in-row temporal
ordering and later source mutations. Copied observation fields must retain their exact
source values, and metadata must not replace the consumer's scheduled time with its
measurement window. Fix the mapping or producer. The readback check raises an error
instead of changing generated observations or consumer records.

### Public decision time precedes the selected observation

Each active lookup needs a required public `TIMESTAMP` clock. The default is the first
creation clock, then the first start clock in the generator's lifecycle priority.
Alternatively, declare `latest_available.consumer_time` to publish the scheduled time
in an explicit event field. When a lifecycle clock also exists, both are checked.
Offsets run after ordinary lifecycle assignment, so a final public timestamp can differ
from the private row start. Readback verifies the public clocks after all transformations
and rejects a mismatch. Do not use a parent's timestamp to audit a delayed consumer.
Use the target record's public clock to reconstruct availability and measurement age.

### Freshly delivered observations receive too much weight

Freshness uses the measurement window end. Its optional linear weight and scoring
version describe a configured age heuristic. They do not provide empirical model
confidence. A delayed old observation retains its original age. Keep the desired intent
target out of the feature and response formula, and retain the existing authorization
threshold unless a separate policy change is explicitly intended.

### A resource/day producer omits observations

Inspect `generate(..., diagnostics=collector)` under `resource_observations` for the
mapped output table. `unpublished` includes the last unclosed UTC day and windows whose
publication lag has not elapsed. `resource_not_effective` omits partial activation or
retirement days. `resource_unavailable` means the resource record was published after
the day start. `capacity_missing`, `capacity_unavailable` and `capacity_ambiguous` mean
there is no unique whole-day capacity version published by that start. Supply explicit
capacity intervals and retain their immutable version keys. `incident_ambiguous` means
two latest revisions for an incident share a publication timestamp. Give revisions an
unambiguous publication order. Never fill missing days with unrelated resources or
later capacity.

### Resource/day history changes after future input is added

Keep each historical capacity version and incident revision immutable. Add a separate
version or revision with its own public publication clock. Usage belongs to its UTC
completion day and counts only when published by the observation deadline. An incident
resolution published later cannot rewrite an earlier observation. Effective capacity
intervals must be explicit and nonoverlapping when known. Do not overwrite a capacity
attribute on a current resource row or calculate resource ranks from the full dataset.

The native producer's final readback rejects changed public source inputs, transformed
output metrics and altered ledger lifetimes. Inspect deferred effects, offsets, temporal
ordering and lifecycle roles. Map window end as metadata and retain resource and capacity
`historical_references` so later publication can survive retirement. The ledger has no
expiry. Fix the producer or mapping and regenerate through the framework.

### Resource/day calculations disagree in the last decimal places

`output_decimal_places: 4` declares native DOUBLE serialization. Source-key ordering and
`math.fsum` make reductions deterministic. Calculate the complete peak and availability
formulas before rounding once. Recomputing a peak from its already rounded public
components can differ in the last decimal. Capacity remains an exact copied input and
must be representable at that precision. Invalid, nonfinite, negative or out-of-bounds
inputs raise an error. Readback compares exact rounded values without a tolerance.

A raw integer or decimal capacity must retain its numeric value when copied to DOUBLE.
Values above 2^53 are not all representable. Large exact integers remain supported, but
9,007,199,254,740,993 is rejected because DOUBLE would publish 9,007,199,254,740,992.
Decimal fractions must also be exactly representable, such as 1.25. Supply an exact
source value or use a different output representation in a separately designed producer.

### Government customers have private-company display names

Generic organization names are chosen before customer segments exist. Use optional
`identity_profiles` with an existing `identity_relationships` group when a declared
segment needs an institutional display name. The rule finalizes names from private
target plans before identity capture, using the exact existing party owner. Supply
complete institutional templates and fictional place pools in the scenario settings.
Keep people outside the organization guard. An incompatible identity kind or mixed
categories on one owner indicates inconsistent inputs and fails generation. The
option does not infer legal entity type or alter customer segment assignments. When
the schema stores legal/trading names and institution categories on an organization
subtype, map that exact one-to-one alias explicitly. The SID scenario assigns its
government category and coherent complete names while retaining every subtype key
and lifecycle field. Missing or ambiguous alias ownership fails generation.

### Customers reference non-customer roles or outlive their roles

Use the optional `identity_relationships` mapping when each customer requires its own
customer role on its existing party. The reservation planner retains existing roles and
customer identities. It reuses one unambiguous, fully covering role or adds a covering role
through normal generation. It cannot extend the party's lifetime or borrow another party.
Inspect the public customer, role and party timestamps when generation reports a coverage
conflict. Invalid source intervals require a valid generation recipe.

A DATE customer start records a calendar day. Same-day role or party creation can be eligible
without proving that the role existed at the start of that day. Inspect the same-day
uncertainty in Python generation diagnostics. Use a TIMESTAMP start with `instant` precision
when the workload requires an exact activation instant. Public end coverage always remains
exact. Moving timestamps or relabeling existing roles is not a reservation operation.

For a reservation-order error, inspect every foreign key and declared behavior dependency
that consumes the role table. Those consumers must run after the target group, and the group
cannot depend on them. Other required parents need public TIMESTAMP lifecycle clocks with
full coverage. Unsupported mappings, derived group tables and deferred mutations are rejected.

### Customer segments conflict with party kinds

Declare the segment's `weights_by` path through the role to the party kind. Give each kind
only its eligible segments, with positive relative weights. For example, allow consumer and
small-business segments for an individual, and small-business, enterprise, government and
wholesale segments for an organization. The customer pack preserves this explicit choice.
Unknown contexts and invalid weights cause generation to fail. A global consumer target may
be unattainable when too few parties are individuals. Inspect the party mix before changing
segment weights, and preserve sole-proprietor eligibility when small-business individuals
are part of the workload.

### Additive records replace ordinary catalog rows or lose inherited dates

Use `augment: true` on a `records` declaration to append records to ordinary generic
rows. Its parent and `parent_column` must match the volume's explicit `per` and `via`.
Exact volumes, `additional_inputs` and `expand_choice` cannot combine with this mode.
Validation rejects these combinations before table generation.

For an inherited catalog interval, map `fields.start` and `fields.end` to the public
lifetime columns and set `lifetime: "inherit"`. An explicitly preset lifecycle status
also belongs to that contract. Offering packs preserve these declared fields while
continuing normal naming, payment and price shaping. Conflicting later mutations fail
the final lifecycle readback. Correct the conflicting declaration or effect rather than
editing generated rows.

### A characteristic expires while its instance remains active

Implicit characteristic values inherit their instance interval, bounded by applicable noncatalog parents. Inspect explicit `end_share`, `expiry`, `durations`, temporal-column settings and history declarations when a value ends independently. Those settings keep their existing behavior. Catalog withdrawal alone does not end an existing instance value.

Only assigned references bound an implicit value. An optional parent cleared by `null_share` or `one_of` contributes no lifecycle boundary. A retained finite parent still bounds the value. Explicit lifecycle declarations continue through their existing construction path.

An inherited characteristic lifecycle error means a finalizer or effect changed a value boundary, owner reference, or parent interval after construction. Fix the conflicting generation declaration. Readback rejects the conflict without restoring or editing rows.

### Exclusive version histories have missing intervals despite available inventory

An exclusive history allocates all requests by interval start, so a parent's later replacement cannot reserve an asset before a request that starts earlier is considered. Explicit metadata reservations retain priority. Inspect compatible asset lifetimes, choice filters and overlapping assignments if an interval remains unavailable.

Use `require_coverage: true` on a regular exclusive `versions` mapping when missing intervals are invalid. Generation then fails with the affected parent and interval instead of returning a sparse history. For an ongoing parent, a finite asset end at or before the snapshot is insufficient. Supply compatible inventory or correct the mapped declarations rather than editing generated histories. Nonexclusive mappings and `source_intervals` mappings reject this setting.

### Owned records have conflicting public lifecycle clocks

Every public lifecycle column in `lifetime_ownership` or `expanded_lifetime` mode
must match its explicit `fields.start` or `fields.end` mapping. Multiple start or
end clocks are unsupported. The error `owned lifecycle column ... requires its
explicit fields... mapping` identifies an unmapped or incorrectly typed boundary.
Map the authoritative lifecycle clock. Give independent creation, publication or
observation times their appropriate non-lifecycle roles. Contradictory preset
start or retirement dates must not be hidden behind an internal owned interval.

### Installed equipment retires when an unrelated specification closes

A provisional reference can shorten a physical record before a later match selects
the correct specification. Compare the selected specification, chassis and owning
area with the physical record's public commissioning date and native `__start` and
`__end`. A specification's sale end does not establish physical retirement.

For inherited physical records, explicitly preselect compatible references with
`reference_choices`. Use `match_record` to match candidates against computed record
presets, such as resource type and technology. Declare their lifetime roles:

```json
"lifetime_ownership": {
  "parent": "residency",
  "references": {
    "resource_specification_id": "admission",
    "equipment_id": "residency"
  }
}
```

This optional `records` configuration requires `lifetime: "inherit"`. Admission
references must be available at creation. Residency references bound the physical
lifetime. Ownership also protects internal boundaries when no public end exists.
`owned reference intervals do not overlap` indicates incompatible selected dates.
Final lifecycle or reference readback errors identify later conflicting mutations.
Correct the declaration or effect and regenerate.

### A finite access node has no resource-facing service

Ordinary inherited expansion requires the selected node to cover the entire parent
interval. For a realization that starts when its catalog and node are available,
retain `expand_choice`, map `fields.start` and `fields.end`, and add:

```json
"expanded_lifetime": {"parent": "admission", "choice": "residency"}
```

The realization retains the node's retirement endpoint. DATE effectiveness ends
include their complete final day. Empty overlaps produce no eligible coverage
choice. An ongoing customer interval still needs compatible physical coverage
throughout its interval. Preserve strict compatibility and distinct-node checks
when the available inventory genuinely cannot provide it.

### A promotion targets a different historical offering

A product's current offering can differ from its offering when a price alteration
started. Configure a foreign-key `match` with `history_match` to read the effective
offering history at the alteration's public timestamp and require a promotion
whose public validity interval covers that timestamp. A null promotion offering
is broadly applicable only when `allow_null_attribute: true` is explicit.

`expected one effective history` identifies missing or overlapping history.
`no eligible reference` means the available catalog cannot support that event.
Correct the history or catalog declarations and regenerate. If an alteration may
legitimately have no promotion, explicitly choose `unmatched: "null"` on its
nullable promotion foreign key. This retains the alteration and its timestamp.
It does not establish that the promotion catalog has adequate coverage.

`by` must name a history table and column, such as
`commercial.product_offering_history.product_offering_id`. Missing or non-string
values are reported as configuration errors before generation.

### A field remains populated after a match changes its class or status

Use the column's existing `null_when` rule to declare states where it must be empty.
The generator reapplies these rules after each complete pack shaping and match batch,
before later builders read the table. Deferred matches receive the same treatment before
postprocessing reads them. Ordered matches finish before fields are cleared. If a match
makes the null condition false, an already empty field stays empty unless another declared
rule supplies its value. Tables without `null_when` retain their existing behavior.

### Historical eligibility changes after a match

An applied `history_match` preserves the foreign-key hops in its mapped context during
ordinary reference reconciliation. This includes nested source paths and the history and
target interval paths. It uses the historical offering at the event time, so reconciliation
must not substitute another product based on its current offering.

Generation retains each matched event's public key, resolved source identity and event
time in a private receipt. Final readback rejects changes to these saved values or event
membership, including a source swap or time shift that still satisfies eligibility.
It also verifies the public historical mapping after postprocessing. A
`final reference is not eligible` error rejects the result without changing references,
event times or row counts. Inspect later effects or custom postprocessing that change
the source, effective history, target attribute or public intervals. Historical context
cannot read the output reference that the same match replaces.

`requires a nonempty public primary_key` means the event table needs a declared
key for saved context. Composite event keys are supported. A null key component
or duplicate key tuple rejects the entire matching batch before any references
change. These requirements apply only when `history_match` is enabled.

`must traverse a reference to ... single-column primary key` identifies a nested
context lookup that the historical matcher cannot resolve. Map that hop to the
target's single-column primary key. Alternate unique target columns and composite
target keys are unsupported for traversed paths. A direct identity field does
not perform such a lookup.


### Generation diagnostics include dates

Generation diagnostics can contain date or timestamp samples from catalogue and eligibility checks. The CLI and Databricks generation job emit these values as strings in their JSON diagnostic output. This reporting does not change generated rows or their date types.

### Number-port requests refer to another customer's service

Anchor requests to the customer-facing service and preserve its exact phone number and product owner. The SID template excludes numberless services. Ordinary attempts use submitted, confirmed, rejected or cancelled states. Completed incoming ports retain a completed telephone ADD service-order-item reference and its actual completion time. Completed outgoing ports derive from an already terminated product whose termination reason is `port_out` and a terminated service on that product. A completed number port does not establish whole-customer churn. `examples/sid_telco_template/text2sql/number_portability_audit.py` validates these public relationships without consulting generator metadata.

For routed copies, an incompatible type, missing path, unrelated referenced key or overlapping assignment fails binding validation. Missing required evidence or an impossible completion interval suppresses the event instead of selecting unrelated data or shifting its clock. For volume exclusions, `where_not` requires declared parent paths and nonempty value lists, including when no parents exist.

### An active service references spare or another customer's telephone number

Generate allocated inventory from actual telephone products and match each service
to its exact `allocation_product_id`. The SID recipe gives one line to each mobile
or VoIP plan product. Voice, data and messaging CFS on that product may share it.
Broadband CFS have no direct number. Spare stock has no product allocation or
assignment date. `number_inventory_audit.py` checks ownership, type, current state
and the reference scenario's explicit no-recycling assumption using public columns.

For a generic FK match, set `fill_absent: true` to supply an absent link, then use
`on_missing: null` or `error` when missing allocation evidence must not preserve a
sampled reference. An error means the declared relationship has no effective target.
Fix the source allocation or its dates instead of borrowing unrelated inventory.

### Multiple service rows create duplicate physical handoffs

Several service rows can describe one allocated telephone number. Generating one
completed port for each service would count the same physical handoff repeatedly.
The SID scenario permits at most one incoming and one outgoing completed port per
allocation lifetime, while retaining ordinary attempts. Its completed-port effects
use `distinct_by: ["phone_number_id"]` and `order_by: ["completed_at"]`. Selection
happens before the single share draw for each allocation. The earliest eligible
completion and stable source/parent keys determine its exact causal provenance.
The public number-port audit rejects duplicate physical completions even when the
service or request IDs differ. Scenarios with number recycling or repeated carrier
handoffs need explicit allocation/history identity rather than this one-lifetime rule.

A released service can use the declared final status `inactive` as well as
`terminated`. The outgoing port still needs an actual public service end equal to
the product's allocation release. An inactive label alone supplies no completion
evidence. The outgoing effect excludes a missing `end_date` through
`parent_where_not`, then retains the exact product and service clocks.

### Offering history changes an installed product's family

An offering's retirement date can describe the end of sales while an existing subscription continues. Ordinary version generation otherwise requires a choice to cover an assignment's known end and can select another eligible choice. For installed offering history, use `choice_validity: "at_start"`, map `choice_matches` to the product family, and set `require_current: true`. Enrollment still must occur while the offering is available. Historical assignments retain their public dates, and the last assignment must match the product's current offering. Invalid explicit history fails generation.

### Constant confidence leaves an authorization branch unused

A fixed recommendation confidence above the policy minimum cannot produce confidence-based denials. Declare `numeric_ranges: {"confidence": [0.65, 0.95]}` on the recommendation's causal follow-up to vary synthetic scenario scores around the existing threshold. Keep confidence copied into inference and prediction, and preserve the authorization check before execution. The range describes scenario coverage without asserting calibrated probabilities or a fixed denial count. Invalid types, unrepresentable bounds and overlapping output assignments fail validation.

Configured numeric ranges must also survive the framework's native coercion and publication path. Use DOUBLE bounds with at most four decimal places, integers within `[-2**53, 2**53]`, or DECIMAL types with precision at most 15 and scale at most 2. Higher precision decimals and physical FLOAT outputs fail before generation. Existing generation settings keep their current behavior.

### Catalog bundles are selected as ordinary single-line subscriptions

Declare an explicit offering scope such as
`single_line_offering_where: {"is_bundle": [false]}`. Give each package its own
bundle offering, dated non-bundle components and recurring price. Grouped
`expand_choice` selection can retain one eligible component per specification.
An inherited zero-delay follow-up preserves the package specification's dates.
The SID example models catalog packages only. Installed package products and
their component expansion require a separate purchased-package model.

### Adding an unsold package changes existing standalone terms

Use the same `single_line_offering_where` scope for the standalone world. The
scope covers implicit offering and price references, characteristic price
ranking and tariff tiers as well as subscription selection. Explicit package
record choices still use the complete catalog. Compare every public noncatalog
table before and after the addition, including product prices, characteristics
and daily service speeds. The SID example's `standalone_world_audit.py` accepts
raw or materialized snapshots and permits only the two package offerings, their
own price rows and declared component memberships to differ.

### Roaming events spread across the whole reporting window

A generic per-service roaming volume does not imply customer trips. Configure
`parameters.roaming_trips` with the event table, its parent, the parent-to-customer
foreign-key path, timestamp, traveler probability and duration range. Customer
membership and trip dates are shared across that customer's eligible services.

`roaming_trips:` validation errors identify unsupported volume/builders, invalid
mappings, probabilities or dependency cycles. Use a generic mean volume and a
single-column primary-key path. The ticket source must be able to follow roaming
in dependency order. Customers with insufficient active time and services outside
the trip correctly produce no roaming. Care uses surviving events, so it has no
roaming signal when required related records prevent event generation.

A roaming event's duration needs explicit units in `duration_columns`. Map every
duration-role column. The generator reserves its minimum duration and bounds the
sampled value before dependent records are built. Timestamp ends follow the same
trip boundary. A `final event` error means later reconciliation changed dates,
ownership or durations incompatibly. Resolve the conflicting rule. Do not repair
rows after generation. Date-only event ends and enumerated durations are rejected.


### Promotions appear unrelated to orders or bill discounts

Use `parameters.commercial_promotions` when the schema has public offering history,
orders/items, promotions and price alterations. Map those sources and declare each
rule's customer segments, product families and event types. The completed order,
alteration and bill then share one causal benefit schedule.

A missing benefit can be valid: the history may start after activation, the change
may have an equal or lower recurring price, a rate may be missing or incomparable,
the order may complete after termination, or no declared offer may be effective.
A historical free month may expire before the reporting window. Examine the public
order completion, product history and offer dates before changing probabilities.

A `commercial_promotions:` error identifies an unsupported mapping, invalid rule,
dropped dependency, or final public record that changed after causal planning.
Supply catalog foreign keys explicitly, including null scope. Avoid assigning a
second behavior builder to the mapped order, item or alteration table. Fix the
source mapping or conflicting behavior and regenerate through the framework.


A negotiated concession can fail historical promotion matching when its reference
is null but an eligible catalog program exists. Declare `concession.catalog_id`
and a separate `catalog_offers` row with the same amount or percentage and term.
The generator uses that public reference while retaining the business rule's
customer segments, event kinds and product families. The program must be valid
for the offering and completed order date.


A completed commercial order requires an effective recurring price at completion,
an active offering and customer, and comparable upgrade pricing. Events without
this evidence do not create completed orders or orphan order items. Declared
programs are reserved for their configured journeys. Generic alteration generation
uses other historically eligible catalog entries and creates no enrollment when
none is available. Final readback rejects any managed program without its own
completed rule event, including products outside the configured customer or
product-family scope.

### A SIM is shared by unrelated lines or assigned to a wired service

Map `parameters.subscriber_resources` when the schema has public product ownership,
component services, dated assignments and SIM replacements. The option gives each
mobile product its own profile chain. It requires explicit technology rules for
fixed equipment and access. See Subscriber resource ownership in the reference.

A `subscriber_resources:` error identifies a mapping, dependency, inventory,
coverage or public-readback problem. Missing equipment or location history must be
fixed at its source. Increase inventory only when that capacity is a justified
scenario assumption. Keep ordinary consistency checks enabled. An unavailable
resource is never borrowed from a different subscriber.

An active SIM total is a snapshot inventory count. Historical assignment rows can
refer to swapped profiles. Compare effective intervals when checking a point-in-time
service count, and group voice/data components by their product when counting lines.


### A usage detail ends before its fractional start

Second-based timestamp conversion can discard fractional precision. A valid
zero-duration event can then appear to end before it starts. The SID usage-detail
projections add integer durations at microsecond precision, casting the duration
to `BIGINT` before multiplication. Keep zero-duration source events and the hard
ordering checks enabled. Fix the projection arithmetic rather than changing rows.

### Opening balances and partially paid debt

Enable `financial_timeline` when a short reporting window needs earlier billing context. A statement carries only debt from earlier statements, less successful allocated payments posted by its issue time. Later payments do not rewrite that historical balance. Collections use the unpaid portion of overdue statements. Payment decisions use the latest credit assessment effective at bill issue. Account-level churn and care propensities retain their stable baseline profile. This model does not invent collections stage history or apply unallocated credit to a different invoice. In ledger mode, invoice paid amounts and settlement times use successful allocated receipts posted by the snapshot. Pending, scheduled, processing, authorized, cancelled and failed receipts do not reduce debt. A paid-in-full date is the first receipt time at which the allocated total covers the invoice, even if another payment arrives later.
### Quotes or campaign conversions have no purchase evidence

Independent quote counts and randomly assigned campaign statuses can produce
many assisted sales without inventory changes, or conversions unrelated to a
customer's purchase. Enable `commercial_funnel` with explicit public mappings,
use zero generic quote/contact volumes and remove independent follow-up effects
that create these same outcomes. The planner records successful events from
inventory history and positive recurring prices. It also retains unfinished
quotes and contacts that do not convert.

A `commercial_funnel:` error identifies a missing relationship, invalid rate,
unsupported state or changed public purchase provenance. Correct the source
mapping or conflicting generation effect. Do not edit generated rows to make a
conversion appear successful. An absence of eligible campaigns or a unique
positive price produces no attributed conversion for that event. Annual rates
must be supplied as annual rates, rather than repeated in full for each short
reporting period.

### Mandatory historical equipment coverage runs out of one type

A total inventory count can be adequate while overlapping historical services
exhaust one compatible type. Keep `exclusive_choices` and `require_coverage`
enabled. Inspect the missing service interval, the compatible equipment types and
their existing reservations. Do not substitute an incompatible device or shorten
the service's history.

When the scenario assumes that every qualifying service procures its own equipment,
map `parameters.exclusive_supply`. It commissions an additional typed physical unit
at each eligible demand start while retaining spare inventory. This makes supply
follow actual generated service demand rather than an independent type draw. A
missing compatible catalog specification still fails. Fix that source mapping or
catalog lifetime and regenerate. An `exclusive_supply:` readback error means a
planned public inventory field or its source demand changed during normal
processing. Resolve the conflicting source rule instead of repairing generated rows.

### Derived-table row counts repeat an expensive query

Derived tables are counted from their written Delta result. This avoids running
the source projection again after publication and reports the stored row count.

### Operational credits have no service attribution

Generate outage credits from no-service tickets and follow the service's actual product to its billing account. Dispute and goodwill credits can follow eligible care contacts. Keep general corrections and debits separate from these causal events.

CSAT linked to a ticket-creating interaction measures that contact. The interaction lifecycle requires its response to occur during the linked interaction. Post-resolution feedback needs an explicit historical relationship.

### Every retention contact has no positive outcome

Purchase attribution uses acquisition and upsell campaigns by default. Set
`commercial_funnel.retention_purchase_kinds` to `['upgrade', 'attachment']` when
retention campaigns can offer an existing customer a priced upgrade or paid
add-on. The customer must be beyond `new_customer_days`, and both the completed
purchase and an eligible campaign must exist. An account save with no purchase
requires its own observed source event. Increasing a response status weight does
not create that evidence.

### A service opens exactly when its parent closes

A generic child's opening delay can exceed a short-lived parent's available interval. Its start must be sampled inside that interval. Business-hour preferences also need to retain a valid interior time when their adjustment would exceed the parent end. Explicit source timestamps and declared inherited lifetimes keep their own scheduling rules. The subscriber-resource validator continues to reject zero-duration public service intervals.

### A planned record closes before its routed activation

Selecting final references can move a planned record's activation later. If its actual closure then falls before activation, the two intervals do not overlap. The generator omits that planned record instead of moving its actual closure into the future. A valid overlapping record retains its original closure, subject to its parents' end boundaries. This preserves the distinction between actual lifecycle closure and a planned deadline. Subscriber ownership validation continues to require each component to fit its line owner's public lifetime.

### All commercial and service orders are completed

The commercial funnel retains completed purchases supported by actual inventory and price history. Changing status weights does not create a valid unfinished purchase. Use the optional mapped `commercial_funnel.pending_requests` cohort for outstanding ADD requests. Its matched product and service request records retain null inventory and completion fields. Do not relabel completed purchases as pending or assign an unrelated active service to an unfulfilled request.

Outstanding request parents are reserved for their explicitly mapped request chain. Generic fulfillment records select other parents, including during cyclic-reference reconciliation. An unexpected descendant reference fails validation with its table, key, column and parent so the producer can be fixed before publication.

## Payment methods appear in incompatible channels

Method and channel sampling is independent unless a compatibility mapping is supplied.
Set `parameters.payment_method_channels` to an object mapping every declared payment
method to a nonempty list of its allowed channels. For example, a retail cash method
can use only `store`, while a bank debit can use only `autopay`. Both concept columns
must declare allowed values. Invalid or incomplete mappings fail before generation.
Method selection and already compatible channel choices remain unchanged. Unmapped
schemas retain independent sampling. Use `payment_method_words` to include supported
method and channel labels in the relevant payer groups.

### Active agreements have no scheduled contractual expiry

The actual agreement `end_date` records closure. It cannot also describe the next
scheduled term end. Map separate nullable current-term and scheduled-end outputs
with `contract_terms` when an inception-time renewal policy is appropriate.
Unknown signatures, terms or renewal flags leave those outputs null. A
nonrenewing agreement that remains active after its initial term also has an
unknown current term. Supply dated renewal evidence for a different historical
policy instead of filling future closure dates or forcing an expiry percentage.

A `contract terms: final public term projection is inconsistent` error means a
later transformation changed the projection or its inputs. Remove the conflicting
producer and regenerate. Do not repair generated term dates after publication.

### No post-resolution care responses appear

Inspect `repair_feedback` diagnostics. Open tickets, missing repair attendance, responses
scheduled after the snapshot and nonrespondents produce no feedback row. A short,
small scenario may contain no completed ticket. Retain those conditions rather than
substituting another ticket or assigning a score before resolution. A readback error
means native evidence or a planned response changed after generation. Fix the source
rule and regenerate.

### Business quotes have consumer-scale values or all older proposals are lost

Without `commercial_funnel.proposed_deals`, unfinished quotes use a single
recurring catalog price and the common `quote_valid_days`. Enable the mapped
proposal option when a workload needs business deal quantities and different
sales validity periods. Declare segment-compatible catalog eligibility, public
quantity and unit-price columns, and explicit segment size and validity ranges.
Quote totals then follow those quantities and catalog prices. The option creates
no completed sales.

If no proposals appear, check offering availability at quote creation, the
explicit saleability filters, customer-to-offering segment matches, configured
families and unique positive recurring prices. One-time charges require a unique
applicable catalog entry in the recurring price's currency. Missing one-time
entries produce zero charges. Conflicting same-date entries make an offering
ineligible.

`commercial_funnel: proposed_deals` readback errors mean that a public proposal,
its ownership or its catalog evidence changed during generation. Fix the native
source mapping or conflicting producer. Preserve the checks and regenerate.

### Supplementary purchases all begin inside the reporting period

The default attachment clock begins at the reporting window. Set
`commercial_funnel.attachments.exposure_start` to `core_activation` when the scenario
needs an installed paid supplementary base. The generator then samples from the
core holding's admitted history using publicly available positive prices. It retains
real historical purchases rather than relabeling current purchases as existing lines.

## Problem contacts concentrate in one channel

A follow-up preset can force every service-problem contact into the call center while ordinary contacts use a mixed channel distribution. Inspect the source-contact mapping before interpreting the resulting first-contact resolution gap as a channel-performance effect. The SID optional support-channel helper removes this fixed channel while preserving unresolved contact evidence.

## Fiber speed tiers share a narrow price range

Speed tiers assigned by relative catalogue-price rank inherit whatever price span the source catalogue provides. A generic amount distribution can make multi-gig offerings only slightly more expensive than entry plans. The SID optional fiber-price helper declares a wider monthly recurring scenario band. Its values are assumptions and do not establish operator calibration.

## Executable frozen SQL uses the wrong business meaning

Inspect the source schema and query before changing generated data. Actual closure and planned expiry, for example, describe different events. For a proven nonholdout query defect, request an explicit SQL revision with the exact frozen-query hash and an evidence-backed reason. The next round uses the existing writer and judges. Reports separate the resulting measurement correction from changes to generated data. See [Explicit revision of frozen SQL](sql_revisions.md).

A child cancellation is not evidence that the owning customer or account left.
Use the declared parent lifecycle for whole-parent exits. For a start-of-period
cohort, measure membership and tenure at that start. Later purchases cannot
establish initial acquisition. An observed-order channel is a proxy, requires
both order and completion before cohort start, and must retain unknowns when
acquisition evidence is missing. The SQL writer receives these distinctions
and both the table grain and description. Existing frozen queries still require
an explicit revision.

### Calculated SLA credits do not reduce billed debt

A calculated credit is not a posted financial event. Enable the optional mapped
[credit-posting path](credit_posting.md) to post eligible SLA credits into an
explicit noncash ledger. Keep invoice gross charges and cash payments intact.
Use the separate applied-credit and outstanding fields to inspect settlement.
Other native adjustment types remain independent records in this activation.

### Credit publication is incomplete or failed

Read `_telco_publication_state` beside the first output table. A private-validation
failure leaves existing public data intact. A failure during final writes can
leave partial new output. Consumers must require `status='complete'`. Resolve the
reported failure and rerun generation for the full world. Successful native
row generation alone does not mean that a credit-aware world was published.

Credit-posting publication uses the same write and derive concurrency settings.
If many managed staging tables make a serverless run slow, try two or four write
workers and compare elapsed time. Every phase waits for all its workers, including
after a failure, before updating its marker or cleaning up internal stages.
Reduce concurrency if client memory or workspace capacity is constrained.
### Reference preparation rejects a changed source mapping

`Reference source changed` or `selector must match exactly once` means a sparse
scenario override no longer matches the shared schema. Review the identified
mapping and its scenario assumption, then update their expected values together.
Do not apply the override to an arbitrary effect or bypass the check. The recipe
does not alter the shared specification or existing project files.

### Reference preparation refuses an output directory

The reference preparation command requires a new or empty project directory.
Choose another directory to preserve existing inputs. To use different sample
dimensions, pass `--customers`, `--start`, `--end` and `--seed` when creating the
new project. Connection and evaluation configuration are supplied separately.

### Newly activated lines cancel as often as established lines

If a line activated near the reporting-window end receives the same independent
cancellation probability as an established line, opt into
`parameters.subscription_cancellation_exposure="admitted_time"`. The existing
per-90-day rate then applies only to that line's admitted active time. This
option changes product cancellation exposure. Use customer relationship closure
for whole-customer churn, and distinguish partial product cancellations from
customer exits when evaluating tenure patterns.

### Repeated derived work after credit posting

Staged publication calculates the derived world once before valuing and posting credits.
After posting, it recalculates the full downstream dependency closure of the changed
financial tables. Independent telemetry and inventory projections retain their already
materialized rows. Credit valuation remains frozen. Both private and stored hard checks
still run against every table. The generation receipt lists `recomputed_derived`.


### Event feedback appears missing despite existing response rows

Check the observation stage and direct relationship before changing generation.
A response linked to a completed event may deliberately leave its earlier
contact reference empty. Joining only through the contact can exclude the
outcome response and substitute a different experience measurement.

Describe each relationship with `foreign_keys[].description` and use the
relationship matching the requested event. Keep score types and scales
separate, and request only measures needed for the question. An unavailable
score from an unrequested family does not justify inventing responses. Review
an explicit SQL revision separately when a frozen query uses the wrong link.

## A setup fee replaces a monthly price

With a separate offering-price table, untyped selection can accidentally use a
setup charge when it is the last row or the latest row in effect. Supply the
explicit `commercial_promotions.price` mapping for the same table, offering and
amount as the `offering_rate` concept, including the price-kind column and
`recurring_value` label. Subscription selection and billing then select the
recurring kind at the relevant public effective date. The invoice price reference
uses that same row. One-time product purchases retain their upfront kind.
Ambiguous latest rows and invalid amounts raise an error rather than depending
on input order. Schemas without that explicit mapping keep their existing behavior.

A proposed quote has a zero setup total when its own offering has no valid
one-time catalog price. A fee attached to a device or a different plan is not
evidence of a fee for the quoted offering. Add a deliberate same-offering catalog
assumption through normal generation if the scenario needs such a charge. The
SID reference recipe provides physical business-access setup assumptions for its
canonical dedicated-internet and Ethernet offers.

## Repeated top-ups use many unrelated channels

An event-level category draw does not preserve a subscriber's habitual channel.
Inspect counts of distinct channels per line alongside event counts and overall
monthly participation. Enable an explicit `event_category_preferences` mapping
when a scenario needs a stable preferred channel with occasional independent
choices. Keep the configured category weights and the existing event production.
Do not remove top-ups or change their amounts to force a method-membership ratio.

## Campaign joins omit applied commercial benefits

A promotion's catalog campaign is distinct from the campaign attributed to a
specific completed purchase. An inner join through the catalog campaign drops
applied benefits whose catalog promotion has no campaign link. Inspect actual
price alterations first. When configured, use their exact originating-order
reference and the order's converted campaign response for purchase attribution.
An accepted offer without an applied benefit is not a promotion receipt. Leave
unproven references null rather than selecting a plausible order or campaign.

## Outage grants exist but a bill-reduction query returns zero

An outage care adjustment is an account-level grant with an exact ticket and
service owner. Its empty originating-bill reference is deliberate. The current
posting activation funds only calculated SLA credits, so an outage grant alone
does not reduce a bill's debt. Account-level grant receipt and bill debt reduction
are different measurements. Count actual net allocation and release events for
the latter. Do not attach a nearby bill or increase credit rates to fill this gap.
See [credit posting](credit_posting.md) for the supported financial scope.

### Fixed-count activity appears years before the reporting period

A root `rows` volume historically received customer-tenure or reference-catalog dates, even
when the project needed current activity. Set `in_window: true` on the event volume. The root
scheduler now honors that setting. Keep catalogs and established customer inventory on their
historical policies.

### Drafted billing selects bill items as invoice headers

Short names such as `bill_item` can match a generic bill-name search. Drafting now selects an
amount-bearing line first and requires its declared relationship to the dated bill header.
A payment candidate must carry a monetary value and an event date, so a payment-association
table cannot stand in for cash activity. Complex abstract models can disable inference with
`generation.binding.infer_concepts: false` and supply explicit mappings.

### Gross, net and remaining amounts contradict each other

Independent numeric sampling does not establish financial arithmetic. Supply explicit
`row_calculations` for those relationships. Calculation outputs are generated inside the
framework, before downstream consumers, and verified again after finalization. These local
calculations do not establish payment allocation, account ownership or cross-table totals.
Those require separate declared business relationships and generation behavior.

Net and gross columns named `tax_excluded_amount` or `tax_included_amount` now receive a
whole-charge magnitude. The generic amount sampler previously treated either name as a tax
component and assigned much smaller values. Actual tax-component sampling is unchanged.


### Missing mapped subtype rows or incompatible account joins

Repeated selection of an existing reference key can collapse mapped subtype records
when their output primary keys duplicate. Use a unique reference choice for a declared
single-column output key and provide enough lifetime-compatible referenced rows.
Explicit per-root closure rates can keep foundational reference populations open while
other populations retain the world churn model.

Two tables with similarly named account or party columns may reference different
entities. Follow the declared foreign keys and association tables. The SQL writer
retries newly written incompatible-key joins. Preserve source ownership ambiguity and
use an explicit versioned correction for an already frozen nonholdout query.


### Repeated validation on a large relational model

When thousands of small tables dominate evaluation time, opt into `--query-cache PATH`.
The framework hashes persisted public contents and schema before and after evaluation,
then reuses only deterministic reads whose exact SQL and every source fingerprint
remain unchanged. Changed or unclassified reads still execute normally. Questions and
judges always execute. A snapshot-change error requires a stable data publication and
a new round attempt. An empty cache performs a complete initial measurement.


### Missing definitions in a large schema

A full table-name directory is not the same as complete column definitions.
If the SQL writer names an unavailable definition, inspect the source table before
accepting the claim that a field is absent. Expanded-context retries prioritize
explicit table names. Archive any existing nonholdout no-SQL decision through the
context retry API. Preserve genuine schema gaps and existing holdout queries.


### Settled bills without payment evidence

Independently sampled bill states and payment rows can produce apparently settled
bills without cash, or no bills paid on time. In normalized schemas, configure
`bill_cashflow` so receipts, their applications, allocation links and remaining
balances come from the same plan. Keep unrelated account keys distinct and supply
explicit common-party ownership associations. A receipt after the snapshot must not
make a current bill paid.

### Care activity unrelated to trouble tickets

Independent event ownership can erase an expected business relationship even when
all foreign keys pass. For normalized association tables, `association_events` can
create causal follow-up events through the same party's distinct owner wrappers.
Keep ordinary events alongside causal events and measure the resulting public
customer-level relationship. The example rates are scenario assumptions.


### Identical plan mix across customer types

Uniform offer selection can erase meaningful customer-type differences. For schemas
whose ownership is normalized into association tables, use
`associated_reference_weights` to follow the declared account-to-customer identity
and its subtype. Supply explicit weights for mixed and unknown ownership instead
of guessing a customer type. Keep source plan prices unchanged and measure the
resulting mix independently.


### Accidental shared customer ownership

Sampling account references independently can assign several customer types to the
same account. When the intended scenario has distinct account ownership, use a
records `reference_choices` entry with `without_replacement: true` and provide enough
eligible accounts. Set the customer volume explicitly per party when the scenario
also needs distinct customer parties. These settings preserve the source schema's
ability to represent genuine shared ownership in other scenarios.


### Bills unrelated to customers' actual plans

Independently sampled bill amounts can hide differences in product mix, business
accounts and contract participation. When accounts connect through normalized
ownership associations, configure `portfolio_billing` alongside `bill_cashflow`.
Map the actual product-price association and product charge-line table. Keep
inventory and billing account identities distinct. Charge only monthly recurring
prices and inspect the resulting account-level totals. Stable billing days and
snapshot-aware receipts retain real collection lag without sampling unrelated
financial totals.

### Product charges precede activation

When inventory creation and service activation use different dates, map
`portfolio_billing.product.start` to the activation column and optionally map
`product.end` to retirement. Billing then requires both the public service
interval and generated lifetime to cover the charge date. For instantaneous
completed payments, set a status-date column's offset to zero from the actual
payment date. Otherwise a generic status timestamp can misstate collection timing.
### Resource specifications conflict with physical or logical subtypes

When specifications determine resource kind, add parent-column `where` filters
to the declared `subtype_partitions` entries. Select the resource specification
before assigning its subtype. A physical equipment specification then admits a
physical subtype and a virtual specification admits a logical subtype. Do not
rename an incompatible specification or change a shared primary key afterward.

### Association-owned components have unlinked pool rows

Generating components as an independent pool and then sampling associations leaves
unassigned inventory and can share components across owners. Use
`binding.association_children` to create one component and its exact ownership link
per eligible parent. Check reference supply before increasing parent volumes. Missing
eligible or distinct reference supply fails explicitly. A final ownership or preset
error means a later producer changed the declared component plan. Remove the competing
producer rather than relaxing the identity checks.

### Impact counts disagree with their association rows

A fixed one-per-parent record mapping cannot represent a variable number of affected
services. Set `repeat_from` to the parent's declared integer impact count and select
compatible services through `reference_choices`. Audit actual association counts,
including suppressed rows when eligible evidence is unavailable. Use distinct
reference selection when repeated links would duplicate a composite key. Keep
resolution durations and location mappings tied to actual impact and root-cause
fields rather than independent generic values.

### A query matches one reference against several unrelated identifiers

An `IN` list of columns does not establish polymorphic ownership. Each compared
foreign key still identifies its declared entity. SQL validation rejects a column
list containing a demonstrably incompatible key, even when another alternative
is valid. Use the declared role, party or account bridge for each relationship.
Literal filters and lists of the same declared identity remain valid.

### An explicit relative time pushes an event beyond the snapshot

A temporary sampled schedule must not move the source clock before explicit
column offsets are applied. Finalization preserves that clock for directly mapped
offset pairs. The offset then sets its target, and the original compiled ordering
checks still verify the final values. Negative or contradictory offsets remain
visible to those checks. Omitted offsets preserve ordinary ordering behavior.


### Sparse conversions in normalized sales schemas

Independent quote and order generation can leave very few same-customer orders
inside a quote's validity window. Adding arbitrary bridge rows conceals ownership
and timing errors. Use `associated_followups` when quotes and account ownership
are represented by normalized associations. It generates orders from the actual
source quote, retains the same party through its account and writes the original
quote/order bridge. Use `source_outcome` when source completion represents the
conversion. Conversion rates are scenario assumptions that still need business
question evaluation.

### Sparse add-ons despite a populated product inventory

Independent product sampling can leave almost no compatible add-on on the same
account after a main plan starts. Increasing arbitrary bridge rows does not create
valid holdings. Use `record_attachments` to generate a new component from the
actual main plan, with the same owner, a later activation and an exact parent-child
bridge. Configure component offering and specification together. Downstream price,
billing and usage builders then read those actual holdings.

### Normalized account references are absent or cross customer boundaries

An inventory account and a billing account may have different identifiers for
the same customer. Copying one key into the other foreign key produces an invalid
or unrelated link. Use `associated_references` to resolve both account ownership
associations through their declared common identity. An ambiguous owner, expired
ownership or missing matching account raises an error. Inspect those source
relationships and their lifetime coverage instead of substituting an arbitrary
account.

An owned record cannot resolve a previously absent reference after its lifetime
has been planned. Undated normalized ownership is resolved before that planning
step, so its exact selected reference receives an ordinary owned-lifetime receipt.
Dated normalized ownership with that planner is rejected before generation.


### Eligibility checks rarely lead to orders

Independent qualification and order sampling can leave most eligibility checks
without any subsequent order, even when quote conversions are present. Map a
separate `associated_followups` stream from qualifications to the shared order
table, with its own declared qualification/order bridge. Retain original source
identity and customer ownership. Item associations must use that actual order and
an eligible product belonging to the same customer.


### Optional events are universal or reference choices look uniform

A mapped `records` builder emits one record per eligible parent by default. Use
an explicit `share` for occasional events such as refunds. Derive amounts and
ownership from the actual source payment and retain its public key. Use explicit
reference-choice `weights` for a nonuniform channel mix. Both settings preserve
source rows and all ordinary owner, lifetime and consistency checks.


A mapped refund can use `row_calculations` to derive exact tax and total from its
actual payment-based amount. Leave calculated columns out of every other record option.
A `competing record output` error identifies an explicit assignment that must be removed
or consolidated into the calculation. Final readback still rejects arithmetic changes.


Chained temporal offsets use the finalized source offset even when that source column
is declared later. A cyclic dependency fails before generation. For short operational
orders generated as roots, configure `end_share` and category-based `durations` rather
than inheriting customer-style churn. Keep actual end dates consistent with the
declared terminal-state checks and leave unfinished orders open at the snapshot.


If every optional ticket-specification link is empty, check whether the definitions
were explicitly declared with `catalog_entries`. Such definitions are reusable catalog
reference supply. They must not be treated as unrelated recent ticket events just
because their table name contains `ticket`. Ordinary event links still need a related
recent event and cannot fall back to arbitrary catalog rows.


### Generation settings

- For complete source CHECK expressions, use `intake-ddl --preserve-checks`.
- Match billing and inventory owners through their declared associations. Record
  references must coexist at admission.
- Use `lifecycle_states` for explicit completion and abandonment outcomes.
- Supply JSON booleans and exact numeric values in direct `match` effects.
- Route acquisition orders with `start_order.via`; copy actual dates with
  `source_paths`. Exclude acquisition orders from ordinary modification records.
- Use demand-backed inventory for dedicated service instances and
  `contained_references` for distinct references on repeated events.
- Use `encoded_temporals` for dates stored as strings and `records.processing`
  for work observed at the snapshot.
- Configure `bill_cashflow.payer_signal` when a baseline rating should affect
  payment probabilities, and a generic child volume's `churn_share` for its own
  independent closure rate.
- The loop tracks finding identities when the question bank expands. Bulk SQL
  validation retries supported compilation failures using the original query.

See [reference.md](reference.md#additional-generation-options) for the settings.
