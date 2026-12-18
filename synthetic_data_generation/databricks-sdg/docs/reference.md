# Reference

## Large relational schemas

PostgreSQL intake retains primary keys, foreign keys, UNIQUE and supported CHECK
constraints declared inside CREATE TABLE or later with ALTER TABLE. Simple standalone
UNIQUE indexes become alternate keys. Partial and expression indexes are not promoted
to unconditional keys. Alternate keys generate hard checks using SQL NULL semantics.
Generation retains only distinct complete key combinations. A finite combination pool
can therefore produce fewer rows than requested. Exact-volume settings still fail when
the requested count cannot be produced. Final checks also run after relationship shaping.

An optional `binding.subtype_partitions` maps an exclusive, exhaustive set of shared-key
subtypes. Each actual parent is assigned once using keyed randomness. Child volume hints
do not override partition membership. Generation validates the complete result before
publication and the check compiler adds a hard coverage/disjointness check.

```json
{"subtype_partitions": [{"parent": "crm.party", "key": "id", "types": [
  {"table": "crm.person", "column": "id", "weight": 0.75},
  {"table": "crm.organization", "column": "id", "weight": 0.25}
]}]}
```

Each child must have a single-column primary key that references the mapped parent key.
Other required child references, nested partitions and competing behavior builders are
rejected. Weights must be positive and finite. Omit the mapping to retain ordinary
subtype generation.

A subtype can add `where`, mapping direct parent columns to nonempty literal
lists. Only matching subtypes participate in the keyed weighted selection.
For example, `"where": {"specification_id": ["physical-router"]}` limits a
physical subtype to those specifications. Every actual parent must match at
least one subtype or generation fails. Overlapping filters use the configured
weights. Final generation readback rejects later parent values that invalidate
membership. The existing compiled exhaustive/disjoint coverage check remains
active. Omitting filters preserves the original selection.

For SQL generation, `question_contract.batch.schema_context_tables` defaults to 120.
Smaller schemas retain the complete prompt. Larger schemas supply a complete table-name
directory and deterministic relevant definitions, including connecting FK paths. SQL
retries broaden the definition set. The allowed-table guard still covers the full schema,
and question generation, judges and release thresholds remain unchanged.

The SID care recipe uses `resolution_code.weights_by` with the exact customer-facing service path and ticket cause. Its existing `durations.scale` applies to the selected closure mechanism. The example also configures the existing `reopen_share` at 0.05 and a mean of five status-history changes per ticket. These are illustrative scenario inputs. See [Care resolution scenarios](care-resolution.md) for assumptions and scope.

Everything a project contains, every command, and every setting you can change.

- [Words used](#words-used)
- [Project files](#project-files)
- [Schema spec](#schema-spec-schema_specjson)
- [World](#world-worldjson)
- [Binding](#binding-bindingjson)
- [Behaviour parameters](#behaviour-parameters)
- [Benchmarks](#benchmarks)
- [Question contract](#question-contract)
- [Profile overrides](#profile-overrides)
- [Round output](#round-output)
- [LLM configuration](#llm-configuration)
- [Commands](#commands)
- [Extending](#extending)

## Words used

| Word | Meaning |
|---|---|
| Spec | `schema_spec.json`: your tables, columns, keys, relationships and what each column means |
| Role | What a column means (`created_at`, `amount`, `status`, ...). Roles drive both generation and checks |
| Check | A SQL query that counts rows breaking a rule. Hard checks must return 0 |
| World | `world.json`: seed, period, customer count, churn and the row volume of every table |
| Concept | A telecom idea the behaviour packs understand: customer, invoice, payment, usage event, ... |
| Binding | `binding.json`: which of your tables and columns plays each concept |
| Pack | The code that gives a bound table telco behaviour (`packs.py`) |
| Round | One evaluation of the current data. Writes a report and a brief |
| Brief | `brief.md`: what is open, most serious first, with evidence and the likely setting |
| Bank | All business questions asked so far. Each keeps its SQL once it works, so it is re-asked unchanged every round |
| Red flag | Both judges rate an answer medium or high severity |
| Needs review | One judge flags, the other does not |
| Regression | A question that was plausible last round and is flagged now |
| Hold-out | 20% of questions, chosen by id, never shown as findings to fix; their red-flag share is the honest measure |
| Triage | A written decision that a finding is realistic (`accepted`) or a known gap (`deferred`) |
| Snapshot | The date the data is "as of" (the world's end date). Events after it have not happened |

## Project files

| File | Written by | You edit it? |
|---|---|---|
| `schema_spec.json` | `intake-*` | Yes, at review (step 2 of the playbook) |
| `checks.json` | `compile-checks` | No. Optional: `evaluate` compiles the same checks itself; use this file to read the SQL or run checks alone |
| `world.json` | `draft-world` | Yes: scale, period, churn, row volumes |
| `binding.json` | `draft-world` | Yes: concept-to-table mapping and behaviour overrides |
| `question_contract.json` | `evaluate --questions` or `init-project` | Yes: personas, batch sizes, release criteria, triage |
| `profile_overrides.json` | you or `init-project` | Yes: accept or defer profile findings |
| `rounds/round_N/report.json` | `evaluate` | No |
| `rounds/round_N/brief.md` | `evaluate` | No |
| `rounds/questions/bank.json`, `verdicts.jsonl` | `evaluate --questions` | No (state of the question loop) |
| `review_log.md` | you or your agent | Yes: every change, its cause, before and after |

## Schema spec (`schema_spec.json`)

Validated against `src/telco_synthetic_data_framework/schema_spec.schema.json`. Top level:

| Key | Meaning |
|---|---|
| `spec_version`, `name`, `description` | Identity. `description` is shown to the question writers and judges, so describe the operator |
| `tables` | List of tables (below) |
| `rules` | Plain-English business rules; `compile-rules` adds SQL; only `"approved": true` rules run |
| `check_exceptions` | `[{"check_id", "where", "reason"}]`: rows a check allows on purpose. `where` uses `c.<column>` |
| `disabled_checks` | Check ids switched off because they are wrong for this business (note why) |

A table: `name` (`domain.table`), `description`, `grain`, `primary_key`, `columns`,
`foreign_keys` (`columns`, `references_table`, `references_columns`, `inferred`),
`unique_keys`, `temporal_order` (pairs `[earlier, later]` inside one row).

A column: `name`, `type` (`string`, `int`, `long`, `double`, `boolean`, `date`, `timestamp`,
`decimal(p,s)`), `nullable`, `role`, `description`, `allowed_values`, `value_weights`, `minimum`,
`maximum`, `unit`. `value_weights` sets how often each allowed value occurs, for example
`{"broadband": 6, "tv": 3, "home_phone": 1}` (relative weights; values not listed keep the
default). Without it, allowed values get an uneven mix in a random order.

A column's `null_when` (`{"appointment_status": ["failed"]}`) leaves it empty on rows whose other columns have those values, for columns that are only filled in some states (an arrival time on a visit that happened).

A nullable reference's `null_share` (0 to 1) is the share of rows where it is empty (`trade_in_device_id` on most installment plans). Without one, a second optional reference to a table that another column already references (`trade_in_device_id` beside `device_id`) is empty on 60% of rows. Columns that share the reference's prefix (`trade_in_credit_amount`) are empty whenever it is.

A reference's optional `different_from` names another reference column on the same row. Both must be single-column foreign keys to the same table and key. For example, `"different_from": "old_asset_id"` on `new_asset_id` selects a different eligible asset while retaining ownership and lifetime requirements. If no replacement exists, a required replacement causes the row to be skipped. Conflicting explicit presets raise an error. Omit this setting when two references may legitimately identify the same record.

An inferred ownership scope can be empty. When the referenced table has customer-owned rows but none belong to this customer, the generator does not substitute another customer's inventory. A missing required parent skips the dependent row. Exact-volume validation remains in force.

A table can set `shared_reference: true` when its rows serve unrelated owners, such as a sales
channel linked to its operator or vendor. Incoming references then skip inferred reverse
ownership restrictions. Explicit references from the anchor still take precedence, and
lifetime checks still apply. The default is false. Keep customer-owned asset tables unshared.

A reference to the same table (`parent_product_id`) points at an earlier row of the same owner (the same customer or account). Its `set_when` says which rows have one and `target_when` which rows it may point at, each `{column or "fk_column.column": [values]}`: add-ons hang off the customer's plan with `"set_when": {"product_offering_id.offering_type": ["add_on"]}, "target_when": {"product_offering_id.offering_type": ["plan"]}`. Without `set_when`, 30% of rows of an optional one have it.

A number's `ranges` gives its usual range by a category: `{"by": "metric", "values": {"availability_pct": [99.5, 99.99], "mean_time_to_repair_hours": [4, 24]}}`. `by` is a column of the row, or a path through its references: `fk_column.column` (`service_level_agreement_id.metric` on a violation) or `fk_column.fk_column.column` (`customer_facing_service_id.service_specification_id.service_type` on a daily reading). Volume `where` and `scale_by` take the same paths.

A column's `weights_by` gives its value weights by a category, with the same `by`: `{"by": "survey_type", "values": {"csat": {"1": 0.06, "2": 0.08, "3": 0.16, "4": 0.35, "5": 0.35}, "nps": {...}}}` puts each survey type on its own scale. Use it on category and small integer columns, not on status columns (their values follow the row's end).

A time column's `offset` sets it relative to another time of the row: `{"from": "slot_start", "minutes": [-10, 25], "tail": {"share": 0.12, "minutes": [31, 120]}}` (most technicians arrive near the slot start, 12% more than 30 minutes late), or `"hours"` or `"days"` instead of `"minutes"` (`slot_end` 3 to 4 hours after `slot_start`; `fiber_serviceable_date` weeks after `fiber_passed_date`). An end column stays within its parents' lifetime. Chained offsets are evaluated in dependency order, independently of the column declaration order. Multi-column dependency cycles fail before generation. An offset from the same column shifts its existing value once.

A table's `durations` sets how long its rows last by a category: `{"by": "severity", "hours": {"sev1": [4, 30], "sev4": [0.5, 3]}}`. Most rows fall near the low end with a tail to the high end (the median is a quarter of the way up), as repair times do. With `"scale": {"by": "severity", "factors": {"sev1": 0.5}}` a second category stretches or shortens it.

A table's optional `expiry` keeps pending states consistent with a planned deadline:
`{"at":"valid_until","status":"quote_status","expired":"expired","open_values":["draft","proposed","in_negotiation"]}`.
Use a `planned_end` column with an `offset` from creation, rather than an actual lifecycle end.
After offsets, an overdue open row becomes expired, and a row marked expired before its
deadline returns to one of the open states. Accepted, rejected and cancelled states are
preserved. All configured states must appear in the status column's `allowed_values`.
A date-only deadline remains valid through that date in UTC. Omitting `expiry` preserves
existing behavior.

A table's `completion_independent_of` lists referenced tables whose completion does not end this row. For example, `["care.interaction"]` lets a linked trouble ticket continue after its initiating call. The child still starts during the referenced event, and all relationship and start-time checks remain in force. Other parents continue to bound its lifetime.

A table's `one_of` lists references of which a row has exactly one: `[{"columns": ["radio_cell_id", "access_node_id"], "weights": [0.6, 0.4]}]` puts each alarm on a radio cell or an access node. Rows under the same parent take the same one, so an incident's alarms are all on the mobile network or all on the fixed one. With a volume `scale_by` on the child table (`{"by": "severity", "factors": {"sev1": 3.0, "sev4": 0.3}}`), long, severe incidents also hit more services.

Without settings, numbers stay inside the column's own range (a 300-850 credit score, a 0-10 score) instead of piling at one limit; a calendar's year, quarter, month, weekday and weekend flag come from its date; an event's planned end (an appointment slot) is hours after its start, an agreement's months; a time named for the row's end (`released_at`) is empty until the row ends; a period pair (`period_start`, `period_end`) covers a calendar month; a second end (`closed_at` after `resolved_at`) comes hours to days after the first. `generate` prints `suspicious:` columns found from the rows: a number at one limit or with one value, a status almost always a failure word, a second time equal to the first.

Telco identifiers and codes get their real formats by column name: IMEI, IMSI, ICCID, EID, MSISDN, MAC address, serial numbers, `*_number` document numbers, postal codes, masked IDs, country codes, industries, device models, fiscal periods. Descriptions and a contact's value are built from the row's other columns (an email for an email medium). Any other free-text column without a setting is filled with a placeholder such as `notes-123`; `generate` prints those columns and the profile reports them as `placeholder_values` (high), so each one gets a setting before a round.

### Characteristic tables

Name/value tables (a product's download speed, a service's data allowance) are set on the definition table, the one that lists each specification's characteristics:

```json
"characteristics": {"by": "product_line", "items": [
  {"name": "download_speed_mbps", "for": ["home_internet"], "value_type": "number", "unit": "Mbps",
   "values": ["100", "300", "500", "1000", "2000"], "ordered": true},
  {"name": "data_allowance_gb", "for": ["mobility"], "unit": "GB", "values": ["5", "15", "50", "unlimited"],
   "weights": [0.15, 0.25, 0.2, 0.4]}]}
```

The definition table gets one row per characteristic of each specification whose `by` value is listed in `for` (all specifications when `for` is omitted), with its name, value type, unit and allowed values filled in. A value table (a foreign key to the definition table, a `*value*` text column, and a required reference to a product or service) gets one row per characteristic of each product or service, found through the product's plan to its specification. Every product on one plan shares a value unless `per_instance` is true; `ordered` values rise with the plan's price (cheapest plans get the lowest tier).

An implicit value with one optional lifecycle interval follows its instance lifetime and applicable noncatalog parents. It stays open while those parents stay open. Catalog withdrawal limits new admission without ending existing values. Explicit `end_share`, `expiry`, `durations`, temporal-column settings, and versioned or history shapes retain their configured lifecycle paths. Alternative allowed values are choices for one value, rather than successive versions. Generation rejects later changes that conflict with an inherited value interval or its parent boundaries.

For implicit values, optional-null and `one_of` reference assignments are resolved before interval boundaries. A reference left empty does not constrain the value's start, end or catalog admission. Parent eligibility and keyed reference choices keep their ordinary selection rules.

### References that agree

After every table exists, two rules make a row's references consistent (tables a pack builds keep the pack's choices):

- A reference to a specification follows what the row's customer has: an SLA's `service_specification_id` is one of the service types on that customer's products.
- A row that references two things that each reference the same specification or catalog row takes a matching pair: an SLA violation's service is one of that customer's services of the SLA's type; a product's price row is one of its own plan's prices.
- A row that references a price list (a table of prices or rates under a catalog row) carries that price in its amount column of the same name: a product's price is its plan's price.

A `match` effect is applied right after its table is generated when the rows it reads already exist, so later tables (and `where` volumes) see the matched values.

### Column roles

| Role | Generated as | Checks it adds |
|---|---|---|
| `identifier` | Opaque, unique-looking key | Primary key present and unique |
| `foreign_key` | A parent row's key, consistent with the row's other parents | Reference exists |
| `created_at` | When the row came into being | Not before its parent existed |
| `start_time`, `end_time` | Lifecycle start and end. An end column is empty for rows still live | Ordering; nothing after a parent ended |
| `planned_end` | A required end date that live rows also have (contract expiry, term end): the start plus the row's term (a `term`/`months` column when present, else 12 to 36 months). Intake gives it to an end-named column that is NOT NULL. A row past it without ending can show an expired-style status | Ordering after the start |
| `event_time` | When something happened | Inside the parent's lifetime |
| `event_date` | A plain date (billing period, due date). Names containing `birth` or `dob` become birth dates | Ordering where declared |
| `ingested_at` | Pipeline arrival, minutes after the event | None (arrival may lag) |
| `amount` | Money, lognormal around a sensible median for its name | Range |
| `quantity`, `duration`, `measure`, `rate` | Counts, seconds or minutes, volumes, ratios. Any number with `maximum` 100 or a `_pct`/`percent` name is a percentage: availability-type names mostly 99.x, utilisation-type names 20 to 80 | Range |
| `status` | Live or terminal value consistent with the row's end | Allowed values |
| `category` | Uneven distribution over allowed values; shared vocabularies for common names (region, city, technology, ...) | Allowed values |
| `flag` | Boolean, mostly false | Required |
| `name`, `email`, `phone`, `address`, `geo`, `text` | Realistic values; person names only for person-like tables; company names for organizations (an organization table, or a row whose category says organization, such as a party's type); product names for catalogs | Required |
| `other` | Text or numbers by type | Required |

## Reporting intervals

A table's optional `reporting_intervals` explicitly generates the dates a record covers. These dates do not represent the record's creation or lifecycle closure. Each configuration names output `start` and `end` columns, positive `duration_days` bounds and one or more public relationship intervals in `within`.

```json
{"reporting_intervals": [{
  "start": "period_start", "end": "period_end", "duration_days": [1, 31],
  "within": [
    {"start": "agreement_id.valid_from", "end": "agreement_id.valid_to"},
    {"start": "account_id.valid_from", "end": "account_id.valid_to"}
  ]
}]}
```

Both outputs must have the same temporal type and use `event_date`, `event_time` or `other` roles. They cannot be keys, lifecycle fields, or columns with offsets or conditional settings. The table needs a public primary key for deterministic sampling. Bounds follow single-column foreign keys to public date or timestamp columns. Missing starts, malformed dates, reversed or empty intervals, missing relationships and an empty intersection suppress the source row. A null public end is open. Deferred cyclic references are unsupported.

The ordinary source event supplies the starting point. The generator advances it only as needed to reach the public lower bound. DATE output starts on the first whole eligible calendar day, and its end includes the entire final day. A same-day DATE period has one day of coverage. TIMESTAMP output has strictly positive elapsed duration. DATE duration bounds must be integral. The chosen duration stays within the configured range, every mapped public upper bound and the generation snapshot. If less than the minimum duration fits, the row is suppressed. Periods need not be calendar months. Configured pairs bypass the generator's name-based calendar-month expansion.

References are finalized before reporting dates are sampled. Ordinary generic reconciliation then preserves those references. The generator samples periods before writing rows and does not modify materialized tables. Exact candidate volumes can therefore yield fewer output records when public bounds cannot support the requested duration. Omit the setting or use an empty list to retain ordinary generation behavior.

The compiler emits two hard predicates per mapped public interval. Each predicate verifies a present, ordered period with its configured positive duration. The start predicate also verifies the public lower bound and a valid mapped interval. The end predicate verifies coverage of the full final DATE day or exact TIMESTAMP endpoint. A DATE public end is inclusive through its calendar day. A TIMESTAMP bound is exact. Existing key, required-field and in-row ordering checks remain.

A settlement process stage is sampled independently of its reporting dates. The SID template maps `settlement_status` to `category`, retaining its allowed values and weights. Past reporting periods can legitimately remain calculated, invoiced or disputed. Reporting-period end does not establish payment or lifecycle closure.

## Contract terms

A table can opt into an explicit inception-time renewal policy with `contract_terms`.
It publishes a known current term without changing the agreement's actual closure,
status, original start or child lifetimes.

```json
{"contract_terms": {
  "start": "start_date", "signed": "signed_date", "actual_end": "end_date",
  "months": "term_months", "auto_renew": "auto_renew", "status": "agreement_status",
  "current_start": "current_term_start_date", "scheduled_end": "scheduled_end_date",
  "active_values": ["active"], "policy": "automatic_at_boundary"
}}
```

The mappings name distinct columns on that table. `start`, `signed` and `actual_end`
are dates with roles `start_time`, `created_at` and `end_time`. `months` is an `int`
or `long`. `auto_renew` is a boolean with role `flag`. `status` is a string status
column. `active_values` lists declared nonterminal values eligible for the policy.
The outputs are nullable dates. `current_start` has role `other` and `scheduled_end`
has role `planned_end`. Another default, offset, weights mapping, builder or effect
cannot assign these outputs. The policy cannot share a table with `expiry` or a
deferred SQL projection.

`automatic_at_boundary` is a generation model decision: the automatic-renewal flag
describes a standing policy established at inception and unchanged throughout the
generated agreement. It is not an inference that a customer's current flag proves
historical renewal. Use this option only when that synthetic policy is appropriate.
Historical policy changes and negotiated renewals require dated source events.

The first term starts on the public `start` date. Anniversaries use calendar-month
arithmetic anchored to that original date. A missing day clamps to the target
month's last day. Each anniversary is calculated from the original start, so
clamping does not accumulate across renewals. `scheduled_end` is the final covered
date, one day before the next anniversary. A 12-month term beginning January 1
therefore covers through December 31. Renewal starts at midnight on January 1.
Only renewals whose boundary has been reached by the snapshot are executed. The
next scheduled end can be in the future because the term commitment is already known.

A known signed date no later than the start, a positive term and a started, active,
unclosed agreement are required. Draft, ended, not-yet-started or unsigned
agreements have null outputs. Missing or zero terms and an unknown renewal flag
also leave both dates null. A nonrenewing agreement's initial term is known while
that term covers the snapshot. Afterward its current term remains unknown. The
policy does not invent an extension or relabel an active agreement as expired.
An actual closure after the snapshot rejects generation because that outcome has
not yet been observed.

The generator checks the final public projection against the policy. Two additional
hard checks validate output shape and anchored calendar arithmetic. Existing
lifecycle checks remain unchanged. Use the scheduled date for planned-expiry
analysis and the actual end for closure analysis. Omitting `contract_terms` retains
the ordinary term behavior.

## World (`world.json`)

An optional table-volume `catalog_entries` list appends explicit entries to a generic root table while preserving its ordinary generated rows. It requires an explicit `rows` volume, a primary key and no foreign keys or mapped builder. Entries supply typed keys and required values. Native generation controls their lifetimes and rejects collisions or changed literals. See [Root catalog entries](catalog-entries.md) for the format and validation rules.

| Key | Default | Meaning |
|---|---|---|
| `seed` | 20260101 | Same seed and files give the same rows anywhere |
| `start`, `end` | 2026-01-01, 2026-03-31 | The observed window. `end` is the snapshot date |
| `customers` | from `--customers` | Size of the primary customer table |
| `churn_share` | 0.06 | Share of customers leaving per 90 days (before segment, tenure and payer effects). Long-lived rows under a living parent (an account of a customer who stays) close on their own at 15% of this rate; the rest close with their parent |
| `net_growth_share` | 0.01 | Customers joining per 90 days beyond replacing those who leave |
| `history_years` | 6.0 | How far back long-lived entities (customers, accounts, sites) may start |
| `volumes` | drafted | Per table: `{"rows": N}` for root and reference tables, or `{"per": parent_table, "via": [fk columns], "mean": M}` children per parent, or `"total"` instead of `"mean"`. Event tables with a mean of 2 or less spread their rows over the last three years; add `"in_window": true` to keep them inside the world's period (care contacts at 0.25 per customer a month), or `"history": true` to say the spread is meant. A parent gets at most one row when the mean is under 1; add `"spread": 1.2` to draw each parent's count around its own rate instead, so a few parents have many rows (repeat callers). `generate` prints each event table with under 30% of its rows in the window and neither flag. A row under something that ends (an order's work order, an incident's alarms) starts early in its parent's life. A row that lines reference, up to their customer (a billing account and its customer account), does not close on its own while the customer stays. Add `"where": {column or "fk_column.column": [values]}` to give rows only to parents with those values (SLAs only on business agreements; services only on plans, not add-ons); `total` is then spread over those parents. The first child of a catalog row (an offering's first price) takes each category column's most common value, so no offering lacks its usual price. For a generic child table, `"total": N, "exact": true` distributes exactly N rows across eligible parents, with counts differing by at most one. It cannot combine `spread` or `scale_by`. Generation fails if relationships or lifetimes prevent the requested count. Without `exact`, `total` remains a statistical target. Bound tables ignore volumes; their packs decide. A daily table (primary key = a parent's key plus one `date` column, such as `(service_id, usage_date)`) gets one row per parent per day the parent is alive, whatever its volume says |

For generic child tables, `in_window: true` also overrides inferred entity history, including exact totals. This lets a long-lived campaign or asset record start within the reporting period when the scenario requires it. Date-only duration fields retain calendar-day gaps and agree with the generator's internal end day.

## Binding (`binding.json`)

```json
{"binding_version": "1.0",
 "concepts": {"invoice": {"table": "billing.bill", "columns": {"id": "bill_id", "account": "subscriber_id", "total": "total_amount"}}},
 "parameters": {},
 "benchmark_ranges": {}}
```

`draft-world` guesses the binding from your names, keys and roles. Review it: every concept
should point at the right table and every field at the right column. Delete a concept your
schema does not have. A missing field is simply not generated by the pack (the generic filler
covers it). `init-project` adds newly detected fields to an existing binding and never changes
your choices.

| Concept | Fields | What the pack does |
|---|---|---|
| `customer` | `id`, `start`, `end`, `status`, `segment`, `birth` | Segment mix, churn by segment, tenure, payer type and age, matching end date and status |
| `billing_account` | `id` | Who bills are addressed to (defaults to the customer) |
| `offering` | `id`, `price`, `allowance`, `payment_type`, `name` | Tiered prices and allowances, product names, prepaid share, a few new plans |
| `offering_rate` | `id`, `offering`, `amount`, `start`, `end` | Price history that follows the offering price |
| `subscription` | `id`, `customer`, `offering`, `start`, `end`, `status`, `number` | Lines per customer by segment, plan fit to usage, cancellations, suspensions, in-place plan changes |
| `invoice` | `id`, `account`, `issued`, `due`, `period_start`, `period_end`, `subtotal`, `tax`, `total`, `paid_amount`, `previous_balance`, `paid_in_full`, `status`, `type` | One bill per account per cycle on fixed cycle days, a final bill on close, totals from lines, status from payments. A collection table (a `*collection*` table referencing the billing account) gets an open case for each account with a bill unpaid 30 days past due, at a stage by how late (reminder, soft and hard suspension, agency); an account is in collections only with an open case |
| `invoice_line` | `id`, `invoice`, `subscription`, `rate`, `type`, `amount`, `unit_price`, `quantity`, `tax`, `period_start`, `period_end`, `status` | Recurring charge per live postpaid line, discounts, overage and roaming from actual usage (a usage category value such as `international` counts as roaming when there is no roaming flag; it is billed as a usage charge when there is no roaming charge type), tax by the state on the line's billing address (government mostly exempt) |
| `payment` | `id`, `invoice`, `account`, `paid_at`, `amount`, `unallocated`, `status`, `method`, `channel` | Payer types with on-time rates and lags, method and channel by payer type, partial payments |
| `payment_allocation` | `payment`, `invoice`, `amount` | Links each payment to its bill |
| `usage_event` | `id`, `subscription`, `time`, `type`, `duration`, `volume`, `roaming`, `element` | Daily volume by type and hour, heavy and light lines, dormant lines, trips, home cells, device technology, event days |
| `network_element` | `id` | Sites or nodes that outages happen on |
| `outage` | `id`, `element`, `start`, `end`, `resolved`, `duration`, `status` | Fragile elements fail more often; durations with a tail |
| `ticket` | `id`, `customer`, `opened`, `resolved`, `reason`, `channel`, `status` | Contact propensity per customer; rises during outages, before leaving, after bill jumps, for new lines, after overage and trips; resolution time by channel |

How the concepts line up with TM Forum SID, and the names the drafter recognises:

| Concept | SID entity | Recognised table names (any of) |
|---|---|---|
| `customer` | Party / Customer | customer, subscriber, household, party |
| `billing_account` | CustomerAccount, BillingAccount | the table bills reference that belongs to the customer |
| `offering` | ProductOffering | offering, product, plan, tariff, bundle, package |
| `offering_rate` | ProductOfferingPrice | a table with an amount that references the offering (price, rate, tariff) |
| `subscription` | Product (inventory) | subscription, product_inventory, installed_product, product, service, contract; under the customer or the customer account |
| `invoice`, `invoice_line` | CustomerBill, AppliedCustomerBillingRate | invoice, bill, statement; invoice_line, bill_line, line_item, billing_rate, bill_item, applied, charge |
| `payment` | Payment | payment |
| `usage_event` | Usage | usage, cdr, call_detail, session |
| `network_element`, `outage` | Resource; ServiceProblem, Alarm | cell, site, node, cabinet, olt, exchange, resource, element; outage, service_problem, problem, incident, fault, alarm |
| `ticket` | TroubleTicket, PartyInteraction | ticket, contact, case, complaint, interaction |

When no table name matches, concepts are found by structure: the customer is the entity at the
top of the bill's chain of required references (bill -> agreement -> organization), product
inventory is the non-catalog entity with a lifetime that bill lines reference (a circuit),
usage is a table of measured volumes per line (or of a table in between that belongs to the line,
such as SID usage on a customer-facing service: the binding entry then carries
`"through": "<that table>"` and `subscription` names the usage table's column that points at it), and the network element is the root table an
outage references (a router). Orders, tickets and bills are never taken as product inventory.
`draft-world` lists the bound concepts, the tables left generic, and warns when a core concept
(customer, subscription, invoice, payment) has no table.

Lifecycle fields (start, end, opened, resolved, status) are found by column role when the name
does not match, so SID names such as `valid_from`, `valid_to`, `creation_date`,
`resolution_date` and `state` bind without edits. Other SID entities (ProductOrder, WorkOrder,
Service, GeographicAddress) are generated consistently from keys and roles; give them behaviour
with `effects`.

### Identity relationship reservations

An optional `binding.identity_relationships` list reserves one distinct role for each target
identity before the target table is published. A customer keeps its key, business dates and
underlying party. Existing roles keep their keys, kinds, owners and timestamps. The generator
reuses a uniquely compatible role that covers the full relationship, or creates an additional
role on the same party through ordinary row finalization.
The configured role volume supplies the initial population. Reservation additions increase
the final role count, including when the initial volume is exact, and appear in diagnostics.

```json
"identity_relationships": [{
  "table": "business.account",
  "reference": "role_ref",
  "start": "joined",
  "end": "account_until",
  "start_precision": "calendar_day",
  "key_namespace": "customer-role-v1",
  "identity": {
    "table": "people.identity", "key": "identity_key",
    "start": "known_since", "end": "identity_until"
  },
  "roles": {
    "table": "people.role", "key": "role_key", "identity": "identity_ref",
    "kind": "role_kind", "required_value": "customer",
    "start": "role_since", "end": "role_until"
  }
}]
```

Each object requires exactly the fields shown. Names refer to the supplied schema. The three
tables must be distinct, with single-column primary keys and exact declared foreign keys from
target to role and role to identity. The target and identity keys are STRING, INT or LONG. The
role key is STRING. The role table contains exactly its five mapped columns. Keys, references,
role kind and start columns are required. End columns may be nullable. Set `identity.end` to
`null` only when the identity has no public lifecycle end column. Target and role end columns
are required in the schema and have TIMESTAMP type.

Use `start_precision: "calendar_day"` for a DATE target start, or `"instant"` for a TIMESTAMP.
Identity and role starts are TIMESTAMP. All mapped clocks must match the generator's lifecycle
selection: the first `created_at` column, otherwise the first `start_time`, and the first
`end_time`. For a DATE start, a role or party created later on that same UTC calendar day is
eligible. Reports mark the uncertainty and make no claim of exact subday coverage. New roles
start no earlier than the party's public creation time. TIMESTAMP starts and all public ends
require exact coverage, including microseconds. An open target needs an open role and identity.

`key_namespace` is a nonempty string used with the target table and immutable target key to
derive deterministic `reserved-...` role keys. One role can serve only one target in the group.
Multiple compatible, fully covering roles are ambiguous and cause an error. A shorter role is
retained, and a new covering role is added when the identity lifetime permits it. Missing
identity supply, invalid source intervals, key collisions and conflicting finalizer output
cause generation to fail.

One group is allowed per target and role table. Other declared role consumers wait for the
target group to complete. Cyclic dependencies are rejected before generation. Group tables
cannot be derived, mapped columns cannot have deferred effects or snapshot mutations, and
follow-up builders cannot add target rows. Other required target parents need single-column
references and public TIMESTAMP lifecycle clocks. Their public intervals must cover the target
without truncating its planned dates. Published keys, ownership and mapped timestamps are
checked again before generation returns.

Explicit customer-segment `weights_by` mappings retain their generated values during pack
shaping, with or without identity reservations. Missing contexts, invalid weights and
incompatible values fail instead of using the default pack mix. Weights express relative
preferences within each eligible context. They do not guarantee a global segment share when
the identity population restricts eligibility. Omitting the mapping preserves the default mix.

Python callers can supply `generate(spec, world, binding, diagnostics=report)` with an empty
dictionary. Active groups populate `report["identity_relationships"][target_table]` with counts
and per-target receipts: immutable target and identity keys, original and reserved role keys,
public start and end, start precision, same-day uncertainty and whether exact subday coverage
is claimed. These diagnostics are returned to the caller in memory and are not written as a
CLI report. Omitting `identity_relationships` leaves ordinary generation unchanged.

### Institutional identity profiles from private plans

Optional `binding.identity_profiles` finalizes a mapped institutional identity profile from a
declared category on an `identity_relationships` target. It runs after private
target shaping and before the existing identity planner captures its immutable
source rows. Outputs are explicit non-key display names and optional case-mapped
categories on an exact one-to-one alias record.

```json
{
  "identity_profiles": [{
    "table": "commercial.customer",
    "category": "customer_segment",
    "identity_name": "party_name",
    "identity_kind": {"column": "party_type", "values": ["organization"]},
    "aliases": [{
      "table": "commercial.organization", "reference": "party_id",
      "columns": ["legal_name", "trading_name"],
      "assignments": {"organization_type": {"government": "government"}}
    }],
    "cases": {
      "government": {
        "templates": ["{place} Public Health Authority", "{place} County Council"],
        "pools": {"place": ["Riverton", "Lakeside", "Fairview"]}
      }
    }
  }]
}
```

Ownership follows the reservation group's exact role and identity keys. Each optional
alias uses its identity reference as its primary key and exact declared foreign key.
Its mapped name columns receive the same complete name. Optional `assignments` maps
an alias category column to declared case/value pairs. Keys, lifecycle columns and
undeclared category values are rejected. Aliases run before the private target group,
and their consumers run after it. Unsupported dependency cycles fail generation.
A matching
category with an incompatible identity kind fails generation. Conflicting categories
on one identity, duplicate keys and multiple reservation groups sharing a named
identity table are rejected. Templates use exactly the supplied pool variables,
without attributes, conversions or formats. Draws use the immutable identity key.

Unmatched identities retain their ordinary values. Keys, party kinds, roles,
customer segments, dates and undeclared fields retain their existing values. Existing
identity readback remains unchanged, and a separate naming readback checks final
ownership, categories and names. Omitting the option or setting it to `[]` preserves
ordinary output. Python diagnostics report only named-identity counts per target.
The SID example enables coherent party/legal/trading names and an explicit government
organization classification for government customers. Fictional name templates are
scenario assumptions. The rule preserves person versus organization identity and
does not add, remove or reassign subtype records.

## Conditional reference eligibility

`binding.reference_eligibility` optionally selects a nullable reference using public relationship dates and mapped source fields. It runs after the source table's ordinary generation and effects. Source event time, event volume settings and outcome weights stay unchanged. A required reference with no eligible candidate suppresses its source row. An optional reference stays null when no eligible candidate exists. Candidate ordering and keyed selection are deterministic.

```json
{"reference_eligibility": [{
  "table": "sales.contact", "column": "relationship_id", "time_column": "contacted_at",
  "match": {"party_id": "party_id"},
  "cases": [{
    "when": {"campaign_id.kind": ["retention"]},
    "mode": "effective", "required": true,
    "effective_interval": {"start": "valid_from", "end": "valid_to"},
    "match_when_present": {"segment": "campaign_id.target_segment"}
  }]
}]}
```

`table` and `column` name the managed output. It must be a nullable single-column foreign key to another table's single-column primary key. `time_column` is a date or timestamp path in the source. Paths can follow single-column foreign keys. In `match`, candidate paths are keys and source paths are values. Both values must be present and equal. A case can add `match` paths. `match_when_present` applies equality only when the mapped source value is non-null, which permits an unspecified target segment.

Exactly one case must match each source row. `when` maps source paths to nonempty lists of accepted values, including null when explicitly listed. An empty object is an unconditional case. Each case declares a boolean `required` and a `mode`. `effective` requires `start <= event < end`, with a null end meaning open. `closed_before` requires a non-null end strictly before the event. Date-only ends include their entire calendar day. `none` emits a null reference and cannot be required. Missing or reversed candidate intervals do not qualify.

Optional `source_reference` names a source path carrying an authoritative target key, such as `order_id.relationship_id`. A present key restricts selection to that relationship. If it is ineligible, the source row is suppressed even in an optional case. Another relationship cannot replace it. Required mappings, dates and candidate identities must be valid. Missing or duplicate target identities fail generation.

Managed references cannot anchor source events, be managed by a match effect, or appear in the rule's source paths. Tables with deferred cyclic references are unsupported. Ordinary reference reconciliation preserves the managed output. Omit the configuration or use an empty list to retain ordinary generation behavior.

Python callers can supply an empty dictionary as `generate(spec, world, binding, diagnostics=result)`. Configured tables populate `result["reference_eligibility"][table]` with input, output and suppressed row counts, selected relationship modes, missing candidate modes and explicit or optional null counts. Counts for individual rules describe selection attempts, including attempts on a row later suppressed by another rule. `generate` and the Databricks job template print this dictionary as sorted JSON when nonempty.

`compile_checks(..., binding=binding)` emits per-case public-date and mapped-match contracts plus exactly-one-case coverage. Without an explicit binding, it uses specification generation defaults. Existing foreign-key and parent-start checks remain. The managed reference uses conditional eligibility in place of a blanket parent-end lifecycle inference. Independent public audits can additionally verify scenario-specific null-selection and conversion rules.

## Effects

When a required business parent and optional context declare the same catalog scope, the required parent remains authoritative. An incompatible optional link becomes null. Reconciliation preserves the product, owner, amount and business dates instead of moving them to fit the optional context. Every declared non-null scope value must match exactly. A null context scope adds no restriction. Public availability dates govern the application time, and a date-only end includes its complete final day.

For a promotion-linked price alteration, the exact offering effective at the alteration's start must match the promotion's declared offering. Promotion validity describes enrollment availability. An enrolled benefit can continue after that window closes. The independent `examples/sid_telco_template/text2sql/promotion_scope_audit.py` audit requires a unique public offering-history interval at enrollment, with inclusive starts and exclusive timestamp ends. It checks historical offer identity and enrollment dates without changing records. A current stock reference does not replace the offering effective at a past enrollment.

Cause and effect between tables, set in `binding.json` under `"effects"` instead of in code.
They work on any schema: tables are named by the spec, and relations are found by following
foreign keys.

**`follow_up`**: rows of one table cause rows in another.

```json
{"type": "follow_up", "from": "care.ticket", "to": "field.field_visit",
 "where": {"category": ["no_service", "slow_speed"]}, "share": 0.4,
 "after_hours": [4, 72], "preset": {"visit_type": "repair"}}
```

| Field | Meaning |
|---|---|
| `from`, `to` | Source and target tables. The target is generated after the source |
| `where` | Optional filter on source columns: `{column: value or [values]}` |
| `share` | Chance of a follow-up per source row (per affected parent when it fans out, below) |
| `after_hours` | `[low, high]` delay after the source row's start |
| `from_time` | `"end"` counts the delay from the source's end; sources that have not ended are skipped |
| `source_active_hours` | Optional nonnegative hours for which the source must remain active after the scheduled follow-up time. `0` requires an open source at that time. The source's end is excluded, and zero-length sources are ineligible. Omit this option for follow-ups that can occur after source closure. |
| `preset` | Values for target columns; everything else is filled like any generated row |
| `numeric_ranges` | Optional `{column: [low, high]}` synthetic numeric values. Bounds must be finite, ordered and within column limits. Integers must be integral and within `[-2**53, 2**53]` and their declared type. DOUBLE endpoints support at most four decimal places. DECIMAL supports precision up to 15 and scale up to 2, with endpoints fitting that precision and scale. Physical FLOAT outputs are unsupported. These limits preserve values through native generation and Delta publication. Keys, numeric enumerations and outputs assigned by another effect option are excluded. |
| `link` | Default `true`: when the target has a foreign key to the source, the new row references its source and falls while the source is open (a visit before its ticket is resolved). `false` links it to the target's parent instead |
| `via` | Optional list of foreign keys named `table.column`, forming a connected path from the source to the target's parent. Each step follows that foreign key forward or backward. The endpoint must match the target volume's `per` (or its bound concept's parent) |
| `distinct_by` | Optional nonempty list of scalar target columns supplied by `source_paths` or `parent_paths`. Generate at most one follow-up per distinct tuple within this effect. Requires `via`, `order_by`, and source/parent primary keys. |
| `order_by` | With `distinct_by`, a nonempty list of copied scalar output columns in ascending order. Choose the first eligible causal candidate by these values, then source and parent primary keys. |
| `parent_where_not` | Optional nonempty object mapping declared endpoint paths to nonempty exclusion lists. Requires an explicit valid `via`. `[null]` excludes missing public evidence. All parent filters apply before a follow-up candidate is selected. |

Numeric ranges use deterministic draws keyed by effect, source, parent and output column. Integers and supported decimals sample their representable grid inclusively. DOUBLE values interpolate between the bounds and round to the framework's four decimal places. Supported decimals travel as native floats before their declared decimal cast during publication. Omitting the option preserves existing draws and output. A score range describes synthetic scenarios and makes no probability calibration claim. The SID confidence range `[0.65, 0.95]` is a scenario setting around its existing `0.8` authorization threshold. Actual denial counts vary with the generated cases.

Distinct follow-ups collect eligible causal candidates before applying `share`. A group
receives one keyed share draw, so duplicate service representations cannot increase
its selection probability. Group and order values must be nonnull and finite. Null
or duplicate source/parent primary keys fail explicitly. Other follow-up effects and
ordinary generated records are independent and remain separate. For example,
`"distinct_by": ["asset_id"], "order_by": ["completed_at"]` selects the earliest
eligible completion on one physical asset while retaining that exact source row's
provenance and timestamps. This setting models one event per asset for this effect.
It must not be used for a process that allows repeated real events without including
their distinct event identity in `distinct_by`.

Where a new row goes: linked to its source when the target references the source table;
to the source's own rows when the target's parent table references the source (a ported-out
product's lines, only those the target's volume `where` allows);
otherwise to the target's parent row the source belongs to (an install order's household); and
when the source belongs to no single parent, to every parent that shares an ancestor with it,
`share` per parent (an outage on a cabinet reaches each household whose premises hang from that
cabinet). A new row also keeps the source's reference to any table both reference once (a
service problem raised from an incident's impact keeps that incident). New rows keep every lifecycle rule, so the compiled checks keep passing; a row that
cannot fit its parents' lifetimes is dropped.

A follow-up from a table to itself (`from` = `to`: a customer contacts care again about the same thing)
copies the source row later on: a new key, every time moved by the delay, the `preset` applied, and the
columns in `redraw` drawn again from their values and weights (the outcome of the repeat contact). A copy
whose parents have ended by then is dropped.

```json
{"type": "follow_up", "from": "care.interaction", "to": "care.interaction",
 "where": {"outcome": ["transferred", "abandoned"]}, "share": 0.45, "after_hours": [2, 144], "redraw": ["outcome", "channel"]}
```

Fan-out shares are per affected row: for outage contacts 0.01 to 0.05 per household per outage
is typical. Check the `outage_ticket_lift` benchmark after adding one; the ticket pack already
raises contacts during outages when it can follow keys from the customer to the element.

Use `via` when a source reaches its affected parents through several relationships or a
many-to-many bridge. For the SID template, a fixed-network alarm reaches customer-facing
services through access-node assignments and the CFS/RFS bridge:

```json
{"type": "follow_up", "from": "resource.resource_alarm", "to": "resource.network_incident_impact",
 "share": 1.0, "after_hours": [0, 0], "preset": {"impact_type": "outage"},
 "via": ["resource.resource_alarm.access_node_id",
         "service.service_resource_assignment.access_node_id",
         "service.service_resource_assignment.resource_facing_service_id",
         "service.cfs_rfs_relationship.resource_facing_service_id",
         "service.cfs_rfs_relationship.customer_facing_service_id"]}
```

Set the target volume to `{"per": "service.customer_facing_service", "mean": 0}` to produce
these impacts only from follow-ups. Otherwise ordinary generated rows are added as well.
Each path step names the table that declares the foreign key. Single-column foreign keys
can be traversed in either direction. All rows along the path must be valid at the source's
trigger time (`start`, or `end` with `from_time`). An end-relative routed follow-up resolves dependencies at its scheduled time, so a negative delay can reach relationships that are still active before closure. That scheduled time is sampled once per source event. Validity includes the start and excludes
the end. Duplicate routes to one parent produce one candidate per source event. `share`
is sampled once per candidate. A missing, null or inactive dependency produces no follow-up.
The path's tables are generated before the target. Effects without `via` keep their inferred
routing. The normal parent-lifetime checks still apply to every new row. Shared references
are kept from the source. If a shared reference is missing and the target requires it,
the follow-up is skipped. For example, an alarm without an incident cannot create an
incident impact. Routed events keep their configured start time and are dropped if another
parent would require moving that time. A delay past a linked source's lifetime is skipped.
`preset` cannot replace the selected endpoint reference. Match effects that change path
foreign keys must run before routing. A dependency cycle that prevents this is reported
as an error rather than producing events from an unfinished relationship.

For this example, generate alarms under incidents with a volume such as
`{"per": "resource.network_incident", "mean": 4, "in_window": true}` and configure their
resource types and severities for the intended scenario. These illustrative settings exercise
the relationship chain and need calibration for the operator.

This example covers fixed access. Mobile serving cells should be resolved from time-dependent
associations or usage, rather than treated as permanent assignments. Use separate effects for
outages and degradations, with source filters and matching impact types.

A `scale` whose `by` table hangs from a row above the scaled row reads that table's latest row
(`"by": "product.offering_price.amount"` on usage reads the plan's current price); `"among":
{"price_type": ["recurring"]}` keeps only those rows. When prices live in their own table, plan
names follow them: within each product line the cheapest plan gets the lowest tier word.

**`match`**: a row's catalog reference agrees with a related row.

```json
{"type": "match", "table": "service.customer_facing_service", "column": "service_specification_id",
 "attribute": "service_type", "by": "product.product_specification.product_line",
 "map": {"mobility": ["mobile_voice", "mobile_data"], "home_internet": ["fiber_broadband", "dsl_broadband"]},
 "among": {"specification_type": ["customer_facing"]}}
```

| Field | Meaning |
|---|---|
| `table`, `column` | The rows to fix and the reference (or category column) to set |
| `attribute` | A column of the referenced table; the reference moves to a row whose `attribute` is a mapped value. Omit it to set `column` itself to a mapped value |
| `by` | `table.column` of a related row, found by following foreign keys from the row |
| `map` | Related value -> allowed values. Rows whose related value is not listed are left alone |
| `among` | Optional filter on the referenced rows: `{column: [values]}` |
| `weights` | Optional: how often each mapped value is chosen (`{"fiber_broadband": 0.6, "fixed_wireless": 0.25}`). Without it, a row already on a mapped value keeps it |

The new reference is a row on sale when the row starts. Matches run as soon as their related inputs exist, with a final pass before numeric scales. An applied foreign-key match takes precedence over inferred owner and shared-specification reconciliation. Set `same_value: true` instead of `map` to match the actual related value, such as an incident’s geographic area. `attribute` may follow foreign-key paths on the referenced row. Missing optional references stay missing, and an unavailable preferred value leaves the existing reference unchanged.

For a foreign-key `attribute` match, `fill_absent: true` also resolves an empty
`same_value` link. Optional `on_missing` selects `preserve` (the default), `null`
or `error` when the related key or an effective matching target is unavailable.
`null` requires a nullable output. Explicit `null` and `error` policies also
recheck the lifetime of an existing matching reference. These options do not
select an unrelated fallback and cannot combine with `history_match`.
Without them, matching retains its prior behavior.

An optional `history_match` on a foreign-key `same_value` match reads the `by`
value from the effective history at the row's public event time. It does not
accept `map` or `weights`:

```json
{"type": "match", "table": "commercial.product_price_alteration", "column": "promotion_id",
 "attribute": "product_offering_id", "by": "commercial.product_offering_history.product_offering_id",
 "same_value": true, "history_match": {
   "source": "product_id", "entity": "product_id", "start": "valid_from", "end": "valid_to",
   "time_column": "valid_from", "target_interval": {"start": "valid_from", "end": "valid_to"},
   "allow_null_attribute": true, "unmatched": "null"}}
```

`source` is a path on the event row. `entity`, `start` and `end` are paths on the
history table named by `by`. Exactly one history interval must cover `time_column`.
Missing or overlapping histories fail generation. `target_interval` maps public
start and end paths on the referenced catalog. Timestamp ends are exclusive.
DATE ends include the full final day. Null ends are unbounded. Missing starts and
empty or reversed intervals fail generation.

The selected catalog row must match the effective history value and cover the
event time. `allow_null_attribute: true` also permits catalog rows whose attribute
is null, for broadly applicable entries. Its default is false. A valid existing
reference stays selected. Otherwise a keyed draw over candidates sorted by public
identity selects a replacement, including for an initially empty reference.
No eligible candidate raises an error unless `unmatched: "null"` is explicit and
the output foreign key is nullable. This mode retains the event with an empty
reference. Event times, row counts and volume settings are unchanged. Omitting
`history_match` preserves ordinary match behavior.

The event table must declare a nonempty public primary key. Composite keys are
supported. Every key tuple must be unique, with no null components. Generation
validates all event key tuples before changing any reference.

Each foreign-key hop traversed by a historical context path must reference the
target table's single-column primary key. Paths through alternate unique columns
or composite target keys are unsupported and fail configuration validation.
A terminal identity field is read directly and does not traverse its reference.

**`scale`**: a numeric column grows with a numeric column of a related row.

```json
{"type": "scale", "table": "usage.daily_usage", "column": "download_gb",
 "by": "product.broadband_plan.download_mbps", "exponent": 0.6}
```

Each value is multiplied by `(related / median related) ** exponent`, within the column's
`minimum` and `maximum`. `exponent` 1 is proportional; 0.3 to 0.7 is typical for usage against
plan size. Scales run after every table exists.

Explicit behavior outputs and follow-up presets take precedence over `ranges` and `weights_by`. `null_when` is checked again after conditional values and expiry, so optional links agree with the final category.

With `factors`, scaling runs immediately after the target table is generated, before rating and billing. The source table becomes a generation dependency. `among` filters related child rows, such as a plan's data tariff: `{"by": "billing.tariff.allowance", "among": {"kind": ["data"]}, "factors": {"5": 0.5, "50": 2.0}}`. For a bound subscription's offering, the lookup follows its plan history at the event time. The related child lookup uses the latest matching row for that offering, so use a versioned behavior when tariffs themselves change over time.

A daily, bound usage or `versions` history table's volume may include `lookback_days`, a nonnegative integer. It generates that many days before the reporting window, within parent lifetimes, so opening-period bills can include earlier usage. The default is zero. Existing reporting dates and in-window random keys stay unchanged. Cell-event traffic bursts also cover the lookback at the reporting period's expected daily frequency, using separate random keys. Historical usage remains visible in the raw tables, so reporting queries should filter their intended period.

`generate` checks the effects against the spec first and stops with a message that names the
problem (unknown table or column, share outside 0 to 1).

## Derived tables

Summary tables (monthly revenue, KPIs, churn events) should agree with the detail they summarise.
List them in `binding.json` under `"derived"` with a Spark SQL query each; `generate` writes every
generated table, then builds SQL projections in dependency order:

```json
"derived": {"reporting.churn_event": "SELECT ... FROM {product.product} p WHERE p.end_date BETWEEN {start} AND {end}"}
```

`{domain.table}` is replaced by the engine's name for the table and `{start}` / `{end}` by the world's
dates. The query must return every column of the table (extra columns are dropped; values are cast
to the column types). A derived table may be referenced by other derived tables. Generated
source tables cannot reference a derived parent because generation finishes before projection.
SQL placeholders determine projection order, independently of configuration order. Cycles fail
before any projection runs. Derived tables are built on both engine paths. In-memory
`generate()` supplies source rows, so tests must call the engine's `derive` method before
checking projected entities or summaries.

## Behaviour parameters

Set under `binding.json` → `parameters`. Only overrides go there; anything not set uses the
default below (`DEFAULT_PARAMETERS` in `src/telco_synthetic_data_framework/packs.py`). An override replaces the
whole value of that key.

**Customers and segments**

| Key | Default | Meaning |
|---|---|---|
| `segment_mix` | enterprise 0.03, business 0.11, consumer 0.86 | Share of customers per segment (matched to your segment values by word) |
| `segment_profiles` | see code | Per segment: `subscriptions` (lines multiplier), `plan_tier_preference`, `churn`, `autopay`, `discount_share` |
| `tenure_churn` | [1.6, 1.0, 0.75] | Churn multiplier for tenure under 1 year, 1-2 years, longer |
| `segment_tenure_exponent` | 0.5 | Segments that churn less have longer tenure: tenure of customers who joined before the window times (segment churn) ** -exponent |
| `first_months_churn` | 0.45 | Churn multiplier in the first 90 days (contracts, onboarding) |
| `late_payer_churn_multiplier` | 1.8 | Late and non-paying accounts churn more |
| `young_age`, `young_churn_multiplier`, `young_prepaid_preference` | 30, 1.3, 2.0 | Customers under this age churn more and lean prepaid |

**Catalog and lines**

| Key | Default | Meaning |
|---|---|---|
| `subscriptions_per_customer` | 1.3 | Average lines per consumer customer |
| `offering_price_tiers` | 25 ... 110 | The range catalog prices span, cheapest to dearest plan (also the fallback when the catalog has no price column). Consumer-sized by default: set enterprise or wholesale tiers for business schemas, e.g. `[500, 1000, 2500, 5000, 10000]` |
| `prepaid_offering_share` | 0.3 | Share of plans that are prepaid |
| `prepaid_preference` | consumer 0.6, business 0.05, enterprise 0 | Weight of prepaid plans by segment |
| `retired_offering_share` | 0.2 | Share of older offerings withdrawn from sale before the window (needs an offering end column); earlier lines stay on them |
| `newest_offerings` | 2 | Plans launched within the last year |
| `successor_offerings` | true | Each new plan replaces a plan already off sale: the older plan takes the same allowance and payment type at a slightly lower price and is retired the day the new one launches |
| `extra_line_cancel_share` | 0.03 | Share of lines cancelled on their own per 90 days |
| `subscription_cancellation_exposure` | none | Optional `admitted_time` scales independent line cancellation risk by actual active days after all parent relationships admit the native row. Existing rate, segment, prepaid, price and bundle factors remain in force. Omitted or null retains existing behavior. Inherited and externally planned closures remain authoritative |
| `bundle_churn_factor` | 0.5 | Line cancellations of a customer holding two or more product lines, against one |
| `prepaid_churn_multiplier` | 2.2 | Prepaid lines are cancelled more |
| `plan_change_share_per_quarter` | 0.04 | Lines changing plan per 90 days (60% up, 40% down) |
| `plan_change_group` | `null` | Optional `table.column` reachable from an offering. A plan change stays in the same group, such as an access technology or product family. Without it, the existing price-ranked selection applies. |
| `dormant_line_share`, `prepaid_dormancy_multiplier` | 0.04, 2.5 | Lines never used |
| `prepaid_data_stops_at_allowance` | true | Prepaid data stops for the rest of the month once the plan allowance is used |

With `subscription_cancellation_exposure="admitted_time"`, active time runs from the
actual admitted activation or window start, whichever is later, to the window end
or owner closure. Full-window selections retain their original cancellation dates.
Shorter exposures use the same keyed selection draw and sample any cancellation
inside the admitted interval. This option preserves inherited and explicitly
planned closures. It does not rerun plan-change or suspension planning after a
cancellation is removed.

When offering withdrawal or succession sets an offering's end, the pack also aligns its
declared lifecycle status. It uses a single `role: "status"` column with an allowed retired,
withdrawn or obsolete outcome, preferring retired or withdrawn values.
Existing terminal states remain unchanged. The pack leaves other status columns alone and
does not infer a lifecycle when no suitable column exists or several columns qualify.
This requires no additional binding field or parameter and does not change retirement dates.

**Billing and payments**

| Key | Default | Meaning |
|---|---|---|
| `bill_cycle_days` | 1, 4, 8, ... 28 | Days of the month bills are issued |
| `invoice_due_days` | 21 | Days from bill to due date |
| `financial_timeline` | none | Optional `{"history_months": 6}`, an integer from 1 to 36. Generates opening statements from that many calendar months before the history window, bounded by account and billable-product lifetimes. Opening balances sum unpaid prior statements using only successful payments posted by issue time. Credit assessments affect payments only once effective and known. In ledger mode, a declared `event_time` column supplies the assessment knowledge time and latest-assessment order. An absent or null knowledge timestamp falls back to the internal row start. Existing assessment expiry still applies. Collection amounts use unpaid overdue balances and invoice status is measured at the world snapshot. The SID example selects six months as a synthetic modeling assumption. Legacy behavior is retained when omitted |
| `collection_timeline` | none | Optional [cash-backed collection episodes](collection_timeline.md) with explicit case column/state mappings and reminder/escalation delays. Requires `financial_timeline`. Merges overlapping account debt, retains paid history and closes only on actual posted allocated cash. Generic case row budgets are ignored while enabled. Arrangement and writeoff processes are not inferred |
| `credit_posting` | none | Optional [post-derived noncash credit posting](credit_posting.md). Requires explicit public source, ownership, availability, adjustment, ledger and financial-output mappings plus financial and collection timelines. Validates privately before publication, keeps gross charges and actual cash separate, and adds credit-aware debt and collection settlement. The SID activation covers explicitly posted SLA credits |
| `tax_rate` | 0.075 | Base tax rate, varied by customer region |
| `extra_line_probability`, `extra_line_median` | 0.25, 9.0 | One-off charges |
| `discount_share_of_price`, `promo_discount_share_new_lines` | [0.1, 0.3], 0.5 | Discount size; share of new lines (first 120 days) with a promotion |
| `overage_charge_per_gb`, `overage_billable_gb_max`, `overage_cap` | 10, 5, 150 | Data over the allowance: charged per GB, slowed down beyond a few GB, capped |
| `roaming_charge_per_gb`, `roaming_charge_per_minute` | 12, 0.35 | Roaming charges from roaming usage |
| `payer_mix` | autopay, prompt, late, non_payer | Per payer type: `[share, on-time probability, on-time lag low, high, late lag low, high]` in days |
| `partial_payment_probability` | 0.04 | Base share of partial payments (higher for late payers) |
| `failed_payment_share` | `{"autopay": 0.03, "prompt": 0.012, "late": 0.07, "non_payer": 0.5}` | Share of bills whose first payment attempt fails (declined card, returned debit) a few days before the payment that settles it; accounts that stop paying only have failed attempts |
| `payer_risk` | none | `{"table", "column", "factors": {rating: {profile: factor}}}`: payer profiles follow a rating held elsewhere, such as a party's credit profile (`{"high": {"late": 2.5, "non_payer": 3.0, "autopay": 0.65}, "low": {"late": 0.45}}`). Tables that read payer profiles are generated after that table |
| `payment_method_channels` | null | Optional mapping of every allowed payment method to its compatible allowed channels |
| `payment_method_words` | see code | Which method and channel values each payer type uses |

**Usage and network**

| Key | Default | Meaning |
|---|---|---|
| `usage_events_per_day` | data 5, voice 2, sms 1.5 | Events per line per day by type (your type values); a usage table without a type column uses `data` |
| `offering_mix` | none | Share of new lines by a column of a row the offering references, such as a product line: `{"by": "product.product_specification.product_line", "shares": {"mobility": 0.55, "home_internet": 0.2}, "by_segment": {"enterprise": {...}}}`. The share of a value is spread over its offerings. A customer's first line is never an attached line (an add-on or device, by name, or the values listed in `"attached"`), so add-ons always come on top of a core line |
| `usage_lines` | none | Which lines get usage records when the subscription table also holds other products (home internet, devices): `{"by": "table.column", "values": [...]}` on a row the line references, such as `{"by": "product.product_specification.product_line", "values": ["mobility"]}` |
| `single_line_offering_where` | none | Direct offering-column filters for standalone shaping, subscriptions, implicit offering/price references, characteristic tiers and tariffs, such as `{"is_bundle": [false]}`. Explicit catalog records and preset references retain the complete catalog. Column names and typed value lists are validated. An empty eligible catalog fails generation |
| `data_session_mb` | 35 | Median data per session in MB. Mobile-sized by default; fixed broadband households use several GB a day, so raise it (or the data events per day) |
| `roaming_traveller_share`, `roaming_by_segment` | 0.05; business x2.2, enterprise x3.5 | Lines that travel when the bound usage table has a roaming flag |
| `commercial_promotions` | none | Optional mapped activation/upgrade orders, eligible catalog offers or negotiated concessions, and the same effective-dated benefit on bills. See Commercial promotion events below |
| `exclusive_supply` | none | Optional demand-backed typed equipment commissioned at actual service starts, retaining spare stock and strict exclusive assignment. See Demand-backed exclusive stock below |
| `subscriber_resources` | none | Optional mapped line-owned SIM profiles and technology-compatible service realizations. See Subscriber resource ownership below |
| `roaming_trips` | none | Optional shared customer trips for a separately mapped generic roaming event table. Maps its parent, customer FK path and timestamp. See Customer roaming trips below |
| `home_cells_per_line`, `home_cell_share` | 3, 0.8 | Cells a line mostly uses |
| `mobile_line_share` | 0.05 | Lines on the move all day |
| `newest_technology_capable_share` | postpaid 0.78, prepaid 0.45 | Devices that can use the newest technology |
| `newest_technology_since_year`, `newest_technology_share_of_new_sites` | 2019, 0.75 | Which sites carry the newest technology |
| `newest_technology_dense_region_weight` | 0.5 | Regions with more sites (big cities) are densified (up to 60% of their older sites rebuilt after the rollout year) and carry the newest technology at the share times density, where density = (sites / mean sites per region) ** weight |
| `newest_technology_volume_multiplier` | 1.6 | Data per session on the newest technology |
| `cell_event_days_per_cell`, `cell_event_visitor_share` | 1.5, 0.12 | Busy days on a cell (a match, a concert) |
| `degraded_cell_share` | 0.12 | Cells with a degraded period whose traffic moves to a neighbour |
| `zero_usage_share` | 0.02 | Failed calls and signalling-only sessions |
| `outages_per_element_month`, `outage_hours_median` | 0.15, 3.0 | Outage rate and duration |

**Care contacts**

| Key | Default | Meaning |
|---|---|---|
| `tickets_per_customer_month` | 0.08 | Base contact rate |
| `contact_propensity_spread` | 1.0 | How unequal customers are (repeat callers) |
| `outage_ticket_multiplier` | 6.0 | Contact lift while the customer's element is down |
| `older_technology_coverage_exponent` | 2.0 | Customers mostly on older-technology cells (rural areas, older phones) raise more network contacts: the 15% network share of contacts times (their share of usage on older cells / the mean) ** exponent, at most 60% |
| `contacts_before_churn_multiplier`, `contacts_before_churn_days` | 4.0, 45 | Contact lift before leaving |
| `line_cancel_contact_share` | 0.5 | Share of line cancellations that start with a contact about the line (billing, plan or cancellation reasons) 1 to 14 days before |
| `bill_jump_contact_multiplier` | 2.0 | After a bill 30% above the last |
| `new_line_contact_multiplier` | 3.0 | First 30 days of a line |
| `late_payer_billing_contact_multiplier` | 1.5 | Late payers about bills |
| `overage_plan_contact_multiplier`, `roaming_contact_multiplier` | 3.0, 3.0 | After an overage bill or a trip |
| `plan_change_contact_share` | 0.5 | Plan changes preceded by a contact |
| `resolution_hours` | quick 2 h, complex 40 h | Lognormal medians and spread; share of complex cases (0.3), higher in outages (0.7), for network faults (0.55) and lower for billing questions (0.08) |
| `channel_resolution_multiplier` | store 0.6 ... mail 2.5 | Resolution time by channel (your channel values, matched by word) |
| `contacts_before_churn_multiplier`, `contacts_before_churn_days` | 4.0, 45 | Contact rate multiplier in the days before a customer leaves |
| `outages_per_element_month`, `outage_hours_median` | 0.15, 3.0 | Outages per network element per month (fragile elements more); median outage length in hours |
| `extra_line_probability`, `extra_line_median` | 0.25, 9.0 | Chance a bill carries an extra one-off line (fees, add-ons) per line; its median amount |
| `discount_share_of_price` | 0.1 to 0.3 | Size of a discount line as a share of the plan price |
| `promo_discount_share_new_lines` | 0.5 | Chance a line in its first 120 days carries a promotional discount (older lines use the segment's `discount_share`) |
| `overage_charge_per_gb`, `overage_cap`, `overage_billable_gb_max` | 10.0, 150.0, 5.0 | Overage price per GB over the allowance; most one bill charges; billable GB taper off towards this many |
| `roaming_traveller_share`, `roaming_by_segment` | 0.05; consumer 1.0, business 2.2, enterprise 3.5 | Share of lines that take a trip in the window; how much more often each segment travels |
| `roaming_charge_per_gb`, `roaming_charge_per_minute` | 12.0, 0.35 | Roaming prices on the bill |
| `dormant_line_share`, `prepaid_dormancy_multiplier` | 0.04, 2.5 | Lines that are never used (spare SIMs, unused prepaid); how much likelier for prepaid |
| `prepaid_data_stops_at_allowance` | true | Prepaid data stops for the rest of the month once the plan allowance is used (calendar month) |
| `young_age`, `young_prepaid_preference`, `young_churn_multiplier` | 30, 2.0, 1.3 | Customers under this age prefer prepaid more and leave more often (needs a birth date) |
| `home_cells_per_line`, `home_cell_share` | 3, 0.8 | Cells a line usually uses; share of its usage on them |
| `newest_technology_since_year`, `newest_technology_share_of_new_sites` | 2019, 0.75 | Sites commissioned since this year mostly carry the newest technology (5G) |
| `newest_technology_dense_region_weight` | 0.5 | Regions with more sites (big cities) are densified (up to 60% of their older sites rebuilt after the rollout year) and carry the newest technology at the share times density, where density = (sites / mean sites per region) ** weight |
| `cell_event_days_per_cell`, `cell_event_visitor_share` | 1.5, 0.12 | Event days per cell in the window (a match, a concert); share of nearby lines that visit and add data sessions |

## Benchmarks

Ranges for a consumer operator; override under `binding.json` → `benchmark_ranges`, for
example `{"monthly_churn_rate": [0.005, 0.03]}`. A benchmark the binding cannot measure is
`NOT_APPLICABLE`; one with too few rows is `NO_DATA`.

| Benchmark | Measured as | Default range |
|---|---|---|
| `monthly_churn_rate` | Customers (or subscriptions) live on the first bill date that end later / those live then, per month the bills cover | 0.3% to 4% |
| `average_invoice_total` | Mean total of bills above zero | 15 to 300 |
| `lines_per_invoice` | Mean bill lines per bill | 1 to 8 |
| `on_time_payment_share` | Paid bills whose last payment is on or before the due date / paid bills | 60% to 97% |
| `unpaid_invoice_share` | Bills due before the latest bill date with no payment / those bills | 1% to 40% |
| `tickets_per_100_customer_months` | Tickets / customers / months the tickets cover x 100. The pack's default `tickets_per_customer_month` of 0.08 gives about 8 before outage and bill-shock lifts | 0.5 to 25 |
| `outage_ticket_lift` | Tickets per customer-day while the customer's element is down / tickets per customer-day otherwise (`NO_DATA` when outages are too few) | 1.5x to 20x |
| `usage_events_per_subscription_day` | Usage rows per subscription on days it has any | 0.5 to 300 |
| `subscriptions_per_customer` | Subscriptions per customer that has at least one | 1 to 4 |

The ranges are for a consumer operator. An enterprise or wholesale operator has larger bills,
fewer contacts per customer, more lines per customer and lower churn: set its ranges in
`benchmark_ranges` together with its parameters (`telco-synthetic-data-framework draft-settings` proposes both).

Concept checks (hard): an invoice total equals its lines plus their tax; no invoice is paid more
than its total. Soft: an account has at most two bills in a month.

## Question contract

Drafted from the spec on the first `evaluate --questions` (pass `--world world.json` so it knows
the snapshot date), or by `init-project`. Keys:

| Key | Meaning |
|---|---|
| `world_context` | One paragraph the question writer and judges read: the operator, its size, the period, the snapshot date. Make it accurate |
| `as_of` | Snapshot date. SQL may not use the current date |
| `personas` | Who asks questions; drafted from what the schema supports (CFO, billing, marketing, care, network, product, field, enterprise) |
| `domains`, `question_types` | Coverage the generator spreads questions over: comparison, trend, relationship, driver, rate |
| `example_questions` | The style of question wanted ("How does churn differ across customer segments?"). The question writer sees what each table holds, not its columns, so questions are about the business; the SQL agent answers each with one to `max_queries` queries |
| `judge_rubric`, `severity_guide` | What the judges check and how severity is defined |
| `batch` | `initial_questions` 40, `new_questions_per_iteration` 15, `holdout_share` 0.2, `duplicate_similarity` 0.8, `max_sql_attempts` 3, `max_queries` 3, `result_row_limit` 40, `parallelism` 6 |
| `release_criteria` | `max_open_high` 0, `max_open_medium` 0, `max_regressions` 0, `max_holdout_red_flag_share` 0.2, `min_questions_per_persona` 4, `min_holdout_questions` 15 |
| `triage` | `[{"question_id", "status": "accepted" or "deferred", "reason", "max_severity": "medium"}]`. The optional severity bound is `low`, `medium` or `high`; omitted bounds default to `medium` |

A question disposition applies only while the current finding is at or below its
`max_severity`. A higher finding remains open and retains any plausible-to-flagged regression.
The same rule controls both the finding status and regression suppression. Holdout findings
remain measured regardless of triage entries.

Existing entries without a bound continue to cover low and medium findings. A high finding
requires a fresh review before recording `max_severity: "high"`. The field records the scope
of a review and does not establish reviewer authority. Follow the existing approval policy
for high findings. Invalid severity bounds raise an error.

## Profile overrides

`profile_overrides.json`:

```json
{"accepted_findings": [{"finding_key_pattern": "^constant_column\\|\\*\\|currency$", "reason": "Single-currency operator.", "max_severity": "medium"}],
 "deferred_findings": [],
 "detectors": {"low_cardinality_max": 30}}
```

A finding key is `detector|table|columns`, for example `all_null|product.broadband_plan|retired_date`.
Consolidated column findings use `detector|*|columns` and list their objects in the evidence.
Patterns are regular expressions matched against the key. In the JSON file, escape the `|` and `.` separators
(`\\|`, `\\.`), and use `.*` for any table, as in `^all_null\\|.*\\|retired_date$`. `evaluate`
reads `profile_overrides.json` from the current folder unless `--profile-config` names another
file. Accepting findings only clears the profile; a world is released only by a round with
business questions.

An `accepted_findings` or `deferred_findings` entry may set `max_severity` to `low`,
`medium` or `high`. The entry applies only at that severity or lower. For example,
`"max_severity": "medium"` leaves a high finding with the same key open. Other eligible
rules may still match. Accepted rules retain precedence over deferred rules, and the first
eligible rule within either list supplies its reason.
A bounded entry does not match a finding with missing or unknown severity.

Omitting this field preserves unrestricted legacy matching for profile overrides. This
differs from question triage, whose omitted bound defaults to medium. An invalid explicit
bound, including null, raises an error when profile triage is applied, even with no findings.
The bound records review scope and grants no authority to accept or defer high findings.
Follow the existing approval policy for those findings.

The filter checks severity and the existing key pattern. It does not verify the complete
object membership of a consolidated finding, evidence contents, or whether its meaning has
changed. Review those against fresh profile evidence before applying a disposition. Detector
outputs and release criteria are unchanged.

Python callers of `evaluate.profile.table_stats(..., required_pairs_only=False)` receive
complete statistics for the selected column pairs by default. With `required_pairs_only=True`,
it skips pairs the dependency detector already excludes: related column names, or too few
rows per distinct group in both directions. The profiling and evaluation commands use this
option internally. Findings, evidence, severities, thresholds and release criteria stay the same.

## Round output

`evaluate` prints its current stage to stderr while it runs. Python callers can pass
`progress=callback` to `evaluate_round` to receive the same stage messages.

Add `evaluate --phase-timings` for flushed stderr messages at the start and end of each
phase, with phase and total elapsed seconds. The phases follow the existing execution
order: `schema_checks`, `concept_checks`, `benchmarks`, `profile`, `business_questions`.
Concept checks and benchmarks run only with a binding, and business questions run only
with a question loop. A long phase can remain quiet between its start and completion.

Python callers can pass `phase_progress=callback` to `evaluate_round`. Events contain
`event` (`phase_started`, `phase_complete`, `phase_failed`), `phase` and
`elapsed_seconds`. Completion and failure events also contain `phase_seconds`.
`evaluation_complete` contains only `event` and `elapsed_seconds` and is emitted after
both report files have been written. `phase_failed` means an operation raised an exception,
not that a completed check or judge returned a failing verdict. Exceptions propagate
without an evaluation completion event. Callback errors also propagate. Events contain metadata rather than SQL, data,
question text or judge responses. Times measure wall time, including callback overhead,
not query CPU time, token consumption or monetary cost. With the option omitted there
are no timing clock reads or additional messages. Reports and evaluation operations are
unchanged.

`report.json` keys: `round_id`, `release` (`hard_checks_passed`, `profile_passed`,
`benchmarks_passed`, `questions_passed`, `passed`), `hard_checks` (counts), `failing_checks`,
`profile` (`findings`, `release`), `benchmarks` (value, range, status per benchmark), `questions`
(`questions`, `new_questions`, `status_counts`, `release`, `findings`). Each question finding
carries its `evidence_json`: the question, the expectation, the SQL, a result preview, both
judges' ratings, whether it is a regression and the likely cause.

`brief.md` is the readable summary: release status, failing checks, open profile findings,
benchmarks out of range (with the setting that controls each), open question findings with
their likely cause, and the rules for the next change.

Question statuses: `plausible`, `red_flag`, `needs_review`, `data_gap` (the schema holds the
answer but the generated rows or values are empty, zero or null; counted like a red flag, and the
judges name the empty table and column), `unanswerable` (no table or column could hold the answer,
or the SQL writer said so), `sql_failed` (no runnable SQL; retried next round, not judged),
`judge_error`. The brief shows each open question's history, one letter per round
(P, R, N, D, U, S, E).

## LLM configuration

| File | Used by | Shape |
|---|---|---|
| `config/llm.databricks.json`, `config/llm.openai.json` | `intake-describe`, `compile-rules` | `{"provider": "databricks", "endpoint": NAME, "profile": CLI_PROFILE}` or `{"provider": "openai_compatible", "model": NAME, "base_url": URL}` |
| `config/questions.databricks.json`, `config/questions.openai.json` | `evaluate --questions`, `init-project --questions` | `{"provider", "generator", "sql_agent", "judges": [two models], "embedding"}`; add `"profile"` for a local Databricks CLI profile |

OpenAI-compatible providers read the key from `TELCO_SYNTHETIC_DATA_LLM_API_KEY` and the URL from
`base_url` or `TELCO_SYNTHETIC_DATA_LLM_BASE_URL`. Use two different model families as judges; their
disagreement is a signal (`needs_review`).

## Commands

Run `telco-synthetic-data-framework <command> --help` for every flag.

| Command | Does |
|---|---|
| `intake-ddl FILE --name N -o spec.json [--dialect D] [--preserve-checks]` | Spec from DDL, optionally retaining source CHECK predicates |
| `intake-catalog --schemas a,b --name N -o spec.json ENGINE` | Spec from existing tables (Unity Catalog, or persistent tables and views under an oss warehouse); infers keys from data when there are no constraints. Spark session temporary views are excluded from database intake |
| `intake-describe FILE --name N --llm CONFIG -o spec.json` | Spec from a description |
| `validate spec.json` | Problems with the spec, or `spec is valid` |
| `compile-rules spec.json --llm CONFIG -o spec.json` | SQL for plain-English rules (saved unapproved) |
| `compile-checks spec.json -o checks.json ENGINE` | All hard checks as Spark SQL, tables named for the engine; needs no session |
| `run-checks checks.json -o results.json ENGINE` | Runs checks; exit code 2 if a hard check fails |
| `draft-world spec.json --customers N [--start --end --seed] --world-output world.json --binding-output binding.json` | First world and binding |
| `generate spec.json world.json [--binding binding.json] [--progress] ENGINE` | Data, written as Delta tables (each table overwritten) |
| `profile spec.json -o profile.json [--config overrides.json] ENGINE` | Static realism profile alone |
| `benchmarks spec.json binding.json -o bench.json ENGINE` | Concept checks and benchmarks alone |
| `evaluate spec.json --binding binding.json --round-id N --out DIR ENGINE [--questions CONFIG] [--world world.json] [--contract FILE] [--no-new-questions] [--profile-config FILE] [--mlflow-experiment E [--mlflow-tracking-uri U]]` | One full round; exit code 2 if not released |
| `draft-settings spec.json --binding binding.json [--world world.json] --llm CONFIG [--profile P] -o proposal.json` | LLM-proposed parameters, world settings, benchmark ranges, column settings and effects fitted to the spec's description, validated, each with a reason |
| `apply-settings proposal.json --spec spec.json --binding binding.json [--world world.json]` | Apply a reviewed proposal; keeps `*.before` copies |
| `status --out DIR [--budget 15] [--json]` | Every round in one table, warnings (more than one input changed, no questions), and whether a stop condition is met |
| `compare A B --out DIR` | Keep-or-revert facts between rounds A and B: inputs changed, counts, benchmarks moved, findings closed and opened |
| `init-project spec.json DIR [--customers --start --end --seed] [--questions CONFIG] [--force]` | Databricks bundle project; keeps reviewed files unless `--force` |

`generate --progress` prints one flushed line to stderr after each table's local generation,
including its position, table name, current row count and elapsed generation time. It then
reports when whole-world reconciliation and validation start, and when native generation
finishes successfully. Table completion alone does not mean generation has succeeded.
All these events precede publication. The flag does not change generated data, and omitting
it leaves the command's output unchanged.

It also reports base and derived table publication starts and completions. A base-table
completion follows its last write batch. A derived-table completion follows its existing
stored row count. These messages contain table names, completion index, counts and
elapsed wall time, with no additional count queries. Parallel table completions can arrive
out of schema order. Native generation, base publication and derived publication each
have their own elapsed-time origin.

Python callers can pass `generate(spec, world, binding, progress=callback)`. The callback
receives fresh metadata dictionaries with a `phase`, `table_count` and `elapsed_seconds`
(monotonic time since generation started). Other fields depend on the phase:

| Phase | Additional fields | Meaning |
|---|---|---|
| `table_complete` | `table_index` (one-based), `table`, `row_count` | The table's local processing is complete. Its count describes this stage |
| `finalization_started` | None | Whole-world reconciliation and validation are starting |
| `generation_complete` | `row_count` | All native validation succeeded. The count is the final total across all tables. Publication has not started |

Events contain no row values or record identifiers. The callback is synchronous, and an
exception from it stops generation. Generation errors propagate normally and prevent the
`generation_complete` event.

Writers and engines separately accept `progress=callback` on `write_spark`, `derive_spark`,
`SparkEngine.write` and `SparkEngine.derive`. Publication events use `phase` values
`base_publication_started`, `base_table_published`, `base_publication_complete` and the
corresponding `derived_` values. All carry `table_count` and `elapsed_seconds`. Table
completions also carry `table`, `table_index` and `row_count`; stage completions carry the
total `row_count`. Worker callbacks are serialized and synchronous, so they should return
quickly. Callback exceptions propagate. A failed write or stored count has no table
completion, and a failed stage has no stage completion. Concurrent independent tables may
still finish after another fails. No timing clock is read without a callback. Existing
parallelism, batch order, dependency layers, returned counts and stdout remain unchanged.
Writer completion covers writes and stored counts. An engine catalog refresh or registration
can still fail afterward.

Credit-aware publication accepts the same optional `progress=callback` on `publish_staged`
and `SparkEngine.publish_staged`. In addition to `staged_table_ready` and
`validated_table_published` table notifications (`table` and `row_count`), it reports phase
boundaries. These dictionaries have `event` values `staged_phase_started`,
`staged_phase_complete` or `staged_phase_failed`, plus `phase`, `phase_seconds` and
`elapsed_seconds`. Both durations use monotonic seconds. The phase duration starts at that
phase's entry, and total elapsed time starts before the initial publication marker.
Failure events add `error_type`, without exception text, SQL or row values.

Phases are `staging`, `initial_derived`, `credit_posting`, `final_derived`, `validation`
(private hard checks), `publishing`, `stored_validation` (hard checks on stored data) and
`cleanup`. `generate --progress` renders these boundaries as flushed stderr lines. A long
individual operation can remain quiet between boundaries. A failed operation has no phase
completion event. Worker pools join before phase failures and cleanup are reported.
Cleanup notifications cannot prevent resource release or replace an earlier publication
error. A cleanup callback error after otherwise successful publication propagates only after
cleanup finishes. These events add no SQL, checks, count queries or writes, and omitting the
callback reads no timing clock. Table notifications retain their existing fields and may
arrive between phase events.

`ENGINE` is one of:

| Path | Flags | A spec table `billing.bill` is |
|---|---|---|
| Databricks | `--engine databricks --catalog C [--profile P]` | `C.billing.bill` (one schema per domain, created if missing) |
| Databricks, one schema | `--engine databricks --catalog C --schema S [--profile P]` | `C.S.billing__bill` (the same naming as a bundle project with `table_schema`) |
| Open source | `--engine oss --warehouse PATH` | the Delta folder `PATH/billing/bill`, registered as `billing.bill` |

`--engine` defaults to `databricks`, and `--warehouse` to `./warehouse`. The Databricks path opens a serverless
session through Databricks Connect with the CLI profile `P` (or the default profile). The
open-source path starts a PySpark session with Delta Lake and registers every Delta table it
finds under the warehouse path, so a later command (or your own `pyspark`) sees them by name.

Environment variables for the open-source path:

| Variable | Default | Use |
|---|---|---|
| `JAVA_HOME` | (none) | A Java 17 runtime; required by PySpark |
| `TELCO_SYNTHETIC_DATA_MAVEN_REPO` | Maven Central | A Maven mirror for the Delta Lake jars when Maven Central is blocked |
| `TELCO_SYNTHETIC_DATA_SPARK_MASTER` | `local[*]` | A Spark master URL, e.g. `spark://host:7077` (the warehouse must be storage the cluster can read) |
| `TELCO_SYNTHETIC_DATA_DRIVER_MEMORY` | `4g` | Driver memory for a local session; raise for large worlds |
| `TELCO_SYNTHETIC_DATA_SHUFFLE_PARTITIONS` | `4` | Shuffle partitions for a local session; raise for large worlds |
| `TELCO_SYNTHETIC_DATA_SPARK_LOG_LEVEL` | `ERROR` | Spark log level |

Both paths set the session time zone to UTC: generated times are UTC wall-clock times.

SQL execution, profiling and table publication on either engine can be tuned with these environment variables:

| Variable | Default | Use |
|---|---|---|
| `TELCO_SYNTHETIC_DATA_SQL_BATCH_SIZE` | `40` | Maximum independent scalar queries combined into one SQL statement |
| `TELCO_SYNTHETIC_DATA_SQL_PARALLELISM` | `1` | Maximum scalar batches executed concurrently; results retain input order |
| `TELCO_SYNTHETIC_DATA_SQL_COUNT_COALESCE` | `0` | Opt-in execution optimization: `1` combines compatible single-table `COUNT(*)` checks into one scan; `0` retains the existing execution path. Joins, subqueries, CTEs, grouping, limits and uncertain expressions remain separate. Original check SQL and results are unchanged. |
| `TELCO_SYNTHETIC_DATA_SQL_COUNT_COLUMNS` | `16` | Maximum count columns per combined scan, from 2 to 32. Each combined SQL AST is also capped at 4,096 nodes. Used only when count coalescing is enabled. |
| `TELCO_SYNTHETIC_DATA_PROFILE_PARALLELISM` | `1` | Maximum tables profiled concurrently; findings retain table order |
| `TELCO_SYNTHETIC_DATA_WRITE_PARALLELISM` | `1` | Maximum distinct tables written concurrently, including credit-posting native staging, changed-table staging and final public writes. Each table's batches remain sequential. Every phase joins its workers before the next phase or failure cleanup. |
| `TELCO_SYNTHETIC_DATA_DERIVE_PARALLELISM` | `1` | Maximum independent derived tables published concurrently, including credit-posting private projections. Each dependency layer finishes before dependent projections begin. |

The count-coalescing flag accepts `0` or `1`; its column limit accepts integers from 2 to 32.
Other values must be positive integers. Smaller batches and limited concurrency can help
remote sessions with large check sets. Keep concurrency low enough for the workspace's
capacity. The Python `scalars(sqls, batch=...)` argument overrides the batch-size setting. The Python `write_spark(..., parallelism=...)` and `derive_spark(..., parallelism=...)` arguments override their respective publication concurrency settings. Higher write concurrency uses more client memory and workspace capacity.

Count coalescing uses `COUNT(CASE WHEN predicate THEN 1 END)` to preserve null predicates
and zero counts on empty tables. It preserves input order and retries the unchanged original
SQL if a combined query fails. Individual SQL errors remain check errors. Compare results
and elapsed time before adopting the opt-in setting.

MLflow (`--mlflow-experiment`): on Databricks the experiment is a workspace path and runs go to
the workspace's MLflow (`databricks://P`). On the open-source path runs go to `sqlite:///mlflow.db`
in the current folder (view with `mlflow ui --backend-store-uri sqlite:///mlflow.db`), or to
`--mlflow-tracking-uri`, for example `http://mlflow-server:5000`. Each run has the release flags
and counts as metrics, `benchmark.<id>` for every benchmark value, and `brief.md` and
`report.json` as artifacts.

## Extending

| To add | Where | Notes |
|---|---|---|
| A behaviour setting | `DEFAULT_PARAMETERS` in `packs.py`, read with `self.params[...]` | Projects override it in `binding.json`; document it in this file |
| A concept field | `draft_binding` in `packs.py` (find the column with `_find`), then use `self.col(concept, field)` in the builder | `init-project` adds new fields to existing bindings |
| Behaviour for a table no concept covers | `Packs.after_table` (tables later tables read) or `Packs.post` (values that depend on other tables) in `packs.py` | Keep keys, foreign keys and date order; see PLAYBOOK.md, Changing behaviour in code |
| A behaviour for a concept | The `_<concept>` builder in `Packs` returns row skeletons (parent, start, end, preset values); `post` fixes cross-table facts after generation | Keep every compiled check passing: run `pytest` |
| A benchmark | `compile_benchmarks` in `benchmarks.py` plus a default range in `DEFAULT_RANGES`; a knob hint in `BENCHMARK_KNOBS` in `evaluate/round.py` | Return `NOT_APPLICABLE` when the binding cannot measure it |
| A realism detector | `evaluate/detectors.py` and the statistics it needs in `evaluate/profile.py` | Findings need a stable `finding_key` |
| A way to get a Spark session | A function returning a `SparkSession` in `engines.py`, wrapped in `SparkEngine(spark, table_ref, ...)` and wired into `open_engine` | Everything else is Spark SQL; `SparkEngine` must stay safe to call from several threads |
| An LLM provider | A function returning `chat(messages, max_tokens=...) -> str` in `llm.py`, wired into `from_config` | Embeddings are optional |

## Optional mapped generation behaviors

A specification may contain `generation: {"binding": {...}, "volumes": {...}}`. These are reusable schema defaults. `draft_binding` merges concept overrides with inferred concepts and copies the other binding defaults. `draft_volumes` overlays the volume defaults. A default volume can use `per_customer` as a nonnegative ratio. Drafting resolves it to a rounded `total` for child tables or `rows` for roots, using the requested customer count. The consuming world contains ordinary resolved counts. A root or reference volume can use `age_days: [minimum, maximum]` with nonnegative integer days before the window starts, so foundational catalogues can predate the full customer history. Existing project world and binding files are not changed automatically. A specification without this object keeps the original behavior.

`binding.behaviors` is an optional list of builders. Every builder names `kind`, output `table`, `parent`, semantic-to-output `fields`, and prerequisite tables in `needs`. `preset` supplies fixed output values. `parent_column` selects the anchor when the output has several references to the parent. Invalid tables, mapped columns, paths, shares and ambiguous anchors fail before generation.

| Kind | Purpose and additional inputs |
|---|---|
| `records` | Correlated one-per-parent records or events. `source_paths` copies output columns from mapped parent FK paths. `lifetime: "inherit"` preserves the complete parent interval for subtypes and inventory. Event mode uses a keyed `after_hours` delay within the parent interval. `variants` supplies repeated role or type variants, and `repeat` repeats the configured variants. `rules` applies conditional presets through parent paths. `numeric_ranges` samples keyed values within configured bounds. `reference_choices` selects related evidence using candidate-to-parent path matches and optional filters. Every choice table belongs in `needs`. Required unmatched evidence suppresses the record. Optional unmatched references remain empty. |
| `versions` | Contiguous half-open intervals. `choices` names the value table, `current_column` the parent's snapshot value, and `metadata` an existing plan-history field. Otherwise `change_share` or `interval_hours` controls changes. Optional `where` filters parents through FK paths and `choice_where` filters choices. `include_history: true` starts at the parent's creation, rather than the sampled window, so historical work can resolve its premises and equipment. With the default interval validity, every chosen value, including a current value, must be valid for its interval. Metadata histories already start at parent creation. Optional `choice_preferences` is an ordered list of `{choice: "path", parent: "path"}` mappings. Each interval uses the first matching group with a live choice, then falls back to the full eligible pool. `unrestricted_share` lets a configured share bypass those preferences, such as travel outside a home area. All choices still obey their lifetimes and `choice_where`. Optional `choice_rules` is a list of `{where: {"parent_fk.attribute": ["value"]}, choice_where: {"choice_attribute": ["value"]}}` objects. Each rule whose parent conditions match adds a choice filter. All matching rules apply, including during unrestricted selection. Conditions can traverse foreign-key paths. If no compatible live choice exists, the interval is skipped. Explicit metadata histories retain their supplied values. A volume `lookback_days` extends the history before the reporting window. Keep high-frequency movement within the sampled window unless full-history volume is intended. |
| `tariffs` | One category per parent and entry in `rates`. Entries supply unit, allowance, rate and speed. Optional `speed_tiers` selects a sold tier per offering. Optional `tiering` ranks offerings by latest recurring price within a mapped group and selects consistent allowance, rate or speed terms. Tariffs remain available to existing holdings after an offering leaves sale. |
| `rated_usage` | `sources` map raw service, event time, kind, quantities, unit multipliers, constant quantities, source references, rejected statuses and arrival delay. Service, product, tariff and optional offering-history mappings determine the price at event time. `deadline_days` is measured from the start of the following calendar month. |
| `installments` | Generate financing under mapped asset rows selected by `where` and optional `take_share`. `account_path` and `product_path` follow the asset's keys. `principal_range` supplies financed amounts and `terms` supplies allowed month counts. Required fields map account, product, principal, installment, term, remaining, state, start and end. States default to active, paid_off and accelerated, with optional `states` overrides. Monthly due dates retain the original day, clipping to month end. Regular installments round down to cents, and the last payment absorbs the residual. Early asset closure accelerates the remaining principal. Remaining installments describe the contractual schedule, not payment delinquency. Optional `principal_price` reads a price in effect at asset acquisition: map `table`, `parent` (the price row's asset/offering key), `amount` and an `asset_path` from the financed asset. Its optional `where` filters asset rows by mapped paths. Declare the price table in `needs`. Matching assets without an effective price receive no financing plan. Unmatched assets use `principal_range`. |
| `charge_lines` | Aggregate positive ratings by eligible bill and product. Mappings name rating amount, availability and account, and bill period and account. `missing_share` omits whole eligible aggregated items. `augment` preserves ordinary pack lines, with `exclude_types` removing replaced line types. Optional `schedules` adds financing charges to the bill period containing each monthly due date. Each schedule maps `table`, `account`, `product`, `principal`, `installment`, `term`, `start`, the output `reference` column and a charge `preset`. Declare the schedule table in `needs`. Use `historical_references` where the bill can be issued after the financing record or product ends. The final installment settles cent rounding. Early termination bills the residual in its termination period when that period has a bill. The normal invoice pack recognizes `one_time`, `one_off` and `upfront` offering payment types. It charges a purchase once in its activation period, suppresses its upfront charge when a mapped financing schedule exists, and continues statements for scheduled installments even when the account has no recurring service. Periods without a bill remain unbilled rather than creating an extra statement. |
| `allocations` | Use charge-line provenance to allocate each included rating to its actual bill item. |
| `reconciliation` | Compare expected rating amounts with actual allocations at the world snapshot. Zero, included, pending, billed and overdue missing cases stay distinct. |
| `visits` | Build actual appointment outcomes under work orders. `repeat_share`, `cancel_share`, `order_state`, `order_outcome` and `order_end` keep visits and the parent outcome consistent. `lead_hours` (default `[4,72]`), `slot_hours` (`[1.5,3]`), `arrival_minutes` (`[0,60]`) and `repeat_after_hours` (`[24,120]`, measured from the first slot's end) are keyed uniform ranges. Arrival stays within its slot. Historical work retains historical appointments. Completion fits referenced record lifetimes and the snapshot. If the first complete slot does not fit, no appointment is generated and the mapped outcome and completion timestamp are null. Work still eligible after the snapshot remains pending, with no internal end. Work whose reference has already ended is cancelled, with its internal lifetime ending at the earliest referenced closure. Declared state values may supply an equivalent open or cancelled state. The outcome and completion columns must allow nulls for unattempted work. A reference ending before work creation fails generation rather than backdating the work. Optional `timing_rules` is a list of objects with `where` conditions on the work order (including foreign-key paths) and overrides for those four ranges. All matching rules apply in list order, with later rules taking precedence. For example, `{"where":{"service_id.technology":["fiber"]},"lead_hours":[48,240]}` gives fiber work a longer lead. Unmatched work uses the base ranges. |
| `observations` | Separate delivery envelopes for canonical events. `event_time`, `max_delay_hours` and `duplicate_share` control arrival imperfections. Canonical event identities and charges stay unchanged. |
| `performance` | Measurements against an effective sold tier. Mapped histories identify the product and context. Optional `impacts` and `impact_service` connect network impairment to performance. |
| `ports`, `links` | Physical endpoints per parent and links between different nodes. `per_parent`, `speed`, `node_table` and `port_node` describe the small transport topology. |
| `executions`, `outcomes` | Simulated policy-authorized actions using mapped `mode_path`, `action_path` and `target_path`. `failure_share` controls execution failure. Outcomes compare observed after-values with the actual target. `before_range` controls the sampled initial utilization. |

An ordinary event-mode `records` builder can use `age_days: [minimum, maximum]` to sample
its own UTC start day before the world's start. Bounds are inclusive nonnegative integer
days. The builder must explicitly map `fields.start` to a lifecycle date or timestamp.
The allowed days are intersected with the actual parent's lifetime, and a parent without
an eligible day produces no record. Existing reference selection still checks availability
at the sampled start. This option cannot combine with inherited lifetime, a nonzero
`after_hours`, expansion, or another assignment to the mapped start column. Omitting it
preserves the existing scheduling draws.

The SID network-site recipe assumes commissioning 2,500–7,000 days before the reporting
window, with two sites per geographic area. This synthetic age range predates the example's
six-year customer history. Buildings and hosted equipment inherit the resulting site
interval. An undated geographic area establishes location, rather than a commissioning date.
Inherited RAN and cloud dates do not model independent technology rollout or hardware refresh.
Network ports explicitly select line cards hosted by their own equipment and an optional
access function on the same equipment, preserving the installed equipment interval.

A `records` builder can generate the same output entity from different parent types with `additional_inputs`. Each entry declares `parent` and `parent_column` and can override the normal record options. It inherits shared options and merges its `preset` with the primary preset. Every input parent belongs in the builder's `needs`. The primary input also needs an explicit `parent_column`. Each input must explicitly preset the other input parent columns to null. Those columns must be nullable. Rules, variants, copied paths, ranges and reference choices cannot assign an inactive parent column. This keeps a mobile-cell intent from acquiring an unrelated fixed-access node. Each row retains its selected parent's identity and lifetime. Keyed values and evidence-choice indexes are separate for different input parents.

```json
{"kind":"records","table":"intent.intent","parent":"network.access_node",
 "parent_column":"access_node_id","fields":{},"lifetime":"inherit",
 "needs":["network.access_node","network.radio_cell"],"preset":{"radio_cell_id":null},
 "additional_inputs":[{"parent":"network.radio_cell","parent_column":"radio_cell_id",
                       "preset":{"access_node_id":null}}]}
```
For ordinary, nonexclusive `versions`, `choice_validity: "at_start"` checks a choice at the start of each assignment. Its later retirement does not end an installed holding. The default `"interval"` also requires each chosen value to cover the assignment's known end. Use start-only validity when the choice's dates describe enrollment or sale availability. Physical custody and exclusive assignments require full interval validity and reject this setting.

`require_current: true` requires `current_column` to reference the choices table. The final history interval must retain that exact current identity. Missing, incompatible or unavailable current values fail generation instead of selecting a replacement. With start-only validity, explicit metadata assignments must also reference a unique available choice and satisfy `choice_matches` and choice filters. `choice_matches` with metadata requires `choice_validity: "at_start"`. Neither option changes public stock or catalogue dates. Both options reject source-interval and exclusive builders.


For `performance`, `quality_impairment_source` defaults to `throughput`: background
`impaired_share` days and overlapping mapped impacts degrade speed, latency, availability
and drop rate together. Set it to `impacts` to retain the same throughput variation while
latency, availability and drop-rate impairment require a same-service impact overlapping
the measurement day. This mode requires `impacts` in `needs` and an `impact_service` foreign key to the
performance parent's single-column primary key. Impact intervals
require a positive-duration or open-ended interval intersecting the half-open day.
Empty and reversed impact intervals supply no quality loss in `impacts` mode.
The legacy throughput overlap remains unchanged. `healthy_latency_ms` is a finite nonnegative
number and defaults to 12. Impaired latency remains 60 ms. Other healthy and impaired
quality values remain unchanged. These settings model the measurement process, not the
SLA entitlement or credit calculation.

### Duration-weighted service quality

`performance.quality_exposure` is optional and requires
`quality_impairment_source: "impacts"`. Omitting it preserves the existing generation
path and keyed values. Its `impact_type` maps a required allowed-value column on the
same-service impacts table. That table must have a single-column primary key.

```json
{"healthy_availability_pct":[99.95,99.999],
 "healthy_latency_ms":[6,10],"healthy_drop_rate":[0.0005,0.002],
 "impact_type":"impact_type",
 "types":{
   "outage":{"availability_loss":[1,1],"latency_ms":[80,140],
             "drop_rate":[0.03,0.08],"speed_factor":[0,0.1]},
   "degradation":{"availability_loss":[0.1,0.4],"latency_ms":[30,70],
                  "drop_rate":[0.005,0.025],"speed_factor":[0.4,0.8]}}}
```

All pairs are inclusive finite ordered bounds. Availability is a percentage. Drop
rates, availability loss and speed factors are fractions within zero to one. Latency
is in milliseconds. Every allowed impact type requires all four mappings. Impact
latency and drop ranges must be at least the largest healthy value.

A keyed draw fixes healthy values per service. A separate keyed draw fixes each
service/impact impairment. The model clips impact intervals to the measurement day
and the service's live interval. On overlapping intervals it uses the strongest
impairment for each metric, so repeated intervals do not add extra downtime. A
six-hour full outage in a full day contributes one quarter of a day's impairment.
An unresolved impact ends at the observation window boundary. Empty and reversed
intervals contribute nothing. The daily background throughput draw still uses
`impaired_share`. Incident exposure multiplies that day's speed by the remaining
speed factor. The existing noon measurement eligibility and context histories apply.

These settings generate measured values. SLA targets, measurement ownership, evidence
scope and credit rules remain separate inputs.

### Absolute network load

The optional `network_load` behavior creates one resource/day row using mapped traffic,
capacity, technology and incident ownership. It replaces a derived SQL producer for
that output table when enabled. The output primary key must be the mapped resource
column plus day. All output columns require a mapping. It uses the normal generator's
DOUBLE precision of four decimal places.

| Setting | Meaning |
|---|---|
| `table`, `parent`, `parent_column` | Output, resource inventory and its exact foreign key. The resource has a single-column primary key. |
| `fields` | Exactly `day`, `traffic_gb`, `voice_minutes`, `utilization`, `availability`, `drop_rate`, `throughput`. Day is a DATE. Other fields are numeric. Capacity-dependent fields must allow NULL. |
| `capacity`, `technology` | Resource columns containing nominal Mbps and an allowed-value technology category. |
| `peak_factors` | A finite peak-to-average demand factor of at least one for every allowed technology. |
| `background_demand` | `median_mbps`, lognormal `spread`, `bounds_mbps`, `weekend_factor`, and a bounded uniform daily `day_factor`. Median must lie within its nonnegative bounds. |
| `traffic` | Distinct raw source tables, each with `table`, exact resource foreign key `resource`, timestamp `time`, and `quantities`. Each quantity has a distinct numeric `column`, nonnegative `to_mbit` and `to_voice_minutes` conversions, and a `where` column-to-values filter. An empty filter accepts every row. |
| `incidents` | Event `table`, ownership `links` table, exact resource `resource` and event `incident` foreign keys on the links table, event `start` and nullable `end` timestamps, event `type`, and a `loss_fractions` value within zero to one for every event type. |
| `healthy_availability_pct`, `healthy_drop_rate` | Ordered pairs for stable resource-specific healthy measurements. |
| `congestion_drop_rate`, `throughput_fraction`, `congestion_penalty` | Finite model coefficients within zero to one. |
| `needs` | Exactly the mapped parent, traffic, incident and link tables. Inputs require acyclic raw ancestry. |

Background Mbps is sampled once per resource and bounded before use. It represents
demand outside the sampled subscriber population. Daily factors vary that demand.
Observed quantities contribute only to their exact resource and the half-open live
daily interval. NULL quantities contribute zero. Negative or nonfinite quantities
fail generation.

Total traffic in Mbit is observed traffic plus background Mbps multiplied by live
seconds. `traffic_gb` divides this by 8,000 to express decimal GB consistently with Mbps. Peak utilization is `100 * average_Mbps * peak_factor / capacity_Mbps`,
capped at 100. A missing or nonpositive capacity produces NULL utilization, drop rate
and throughput. It does not substitute another resource's capacity.

Incident links are deduplicated by resource and incident identity. Loss uses the
strongest concurrent incident loss fraction, integrated over the live observation
window. Availability is the resource's healthy availability multiplied by one minus
that loss. With utilization `u` on a zero-to-one scale, drop rate is healthy drop rate
plus `congestion_drop_rate * u^4 + 0.1 * loss`, capped at one. Throughput is
`capacity * throughput_fraction * (1 - congestion_penalty * u^2) * (1 - loss)`.
These coefficients are explicit synthetic model decisions.

The SID example assumes 30 Mbps median background demand, spread 0.8, bounds of
1 to 300 Mbps, daily factors 0.9 to 1.1, and a 0.9 weekend factor. It assumes peak
factors of four for LTE and 3.5 for NR. Nominal capacity is read from each cell's
inventory. These inputs are scenario assumptions and require customer profiling
before they can represent a particular operator. Voice traffic uses 4.096 Mbit per
minute as a workload equivalent. Voice minutes themselves come from mapped usage.

Deferred population scales, derived inputs and feedback consumers cannot supply load
inputs. Early factor scales and deterministic reference matches are permitted. Final
readback recomputes the owned facts from the final public inputs and requires exact
serialized equality. Out-of-range output values fail generation. This catches late
input changes without patching generated facts.

Builders use keyed randomness and the existing key, type and row-generation machinery. They are optional. The SID example's `source/generation.json` supplies complete mappings for all kinds. Generic code contains no SID table names.

A `versions.source_intervals` mapping can include `additional_choice: {"share": 0.10, "distinct_by": "access_node_id", "where": {...}}` to emit two simultaneous compatible resources for a keyed parent cohort. The optional `where` filters apply to the parent. The second choice must have a different key and a different non-null mapped `distinct_by` value. Every original interval, family, location and lifetime constraint still applies. A selected parent without a distinct compatible choice fails generation. See [Coverage generation](coverage-generation.md) for the complete interval mapping and scope.

`records.variant_numeric_ranges` optionally supplies one numeric-range object per `variants`
entry, in the same order. The list length must match. Each object uses the same validation
as `numeric_ranges` and overrides shared bounds for its columns. Sampling remains keyed
by parent, repeat, variant and output column. Conditional presets still apply afterward.
This supports distinct physical ranges for numbered sectors or equipment variants while
retaining their identities. Omitting it preserves the shared-range behavior.

`links.port_capacity` optionally names a numeric capacity column on the mapped parent port.
The link rating is the lower capacity of its two selected endpoints. An explicit `speed`
adds a positive provisioned ceiling. The output speed column must have the same declared
numeric type as the port capacity. Missing, nonfinite or nonpositive endpoint values fail
generation. Without this mapping, links retain their configured fixed speed, defaulting to
10,000. Endpoint selection and topology are unchanged.

For `records.numeric_ranges`, integer columns require integral endpoints. For example, `[1, 2]` and `[1.0, 2.0]` are valid for an `INT` column, while `[1.9, 2.5]` fails validation. Bounds are inclusive for integer sampling.

`records.numeric_transforms` maps floating numeric output columns to bounded synthetic
response models. A model declares `baseline` with exactly one `parent_path` or
`record_path`, a nonempty `responses` list, and `clip: [low, high]`. Each response has
`where`, which filters categorical paths on the parent, and a nonnegative
`factor: [low, high]`. An optional `residual: [low, high]` defaults to `[0, 0]`.
All bounds must be finite and ordered. The clip must stay within the output column's
specification bounds and match its scalar precision. Exactly one response must match.
Missing or nonfinite baseline values, absent responses and overlapping responses suppress
the record.

```json
{"numeric_transforms":{"estimate":{
  "baseline":{"record_path":"sampled_feature"},
  "responses":[{"where":{"action":["balance"]},"factor":[0.65,0.9]}],
  "residual":[-2,2],"clip":[0,100]
}}}
```

Generation calculates `clip(baseline * factor + residual)`, with independent keyed draws
for factor and residual. These draws preserve existing range, delay and reference-choice
draws. Baseline values and computed outputs use the generic filler's normal scalar casts,
including four decimal places for `double`, so estimates and text agree with published
values. A `record_path` reads copied values, presets, sampled ranges or resolved references.
It cannot depend on another transform or template output. Response filters use parent
string or boolean paths, including nullable resource keys. The response parameters are
model decisions. They do not establish empirical calibration. Keep a desired outcome
threshold separate from the baseline and response selection when testing goal achievement.

`records.text_templates` maps non-key string outputs to a template object or a nonempty
list of template cases. Each case declares `template`, optional `parent_paths` and
`record_paths`, and optional `where` filters on the resolved output record. A list can
select different wording for request and response stages. Exactly one case must match.
Mapped variables must have unique names and match the named template fields exactly.
Only plain named fields such as `{incident}` are supported. Attribute access, indexing,
conversions and format specifications are rejected. Values follow declared single-column
foreign keys. No expression evaluation occurs.

```json
{"text_templates":{"summary":{
  "template":"Incident {incident}: runbook {document}, version {version}, estimate {estimate}.",
  "parent_paths":{"incident":"incident_id"},
  "record_paths":{"document":"runbook_id","version":"runbook_id.version_number","estimate":"estimate"}
}}}
```

Templates render after reference choices and numeric transforms. Missing, null or
nonfinite context suppresses the record. A template cannot read or filter on another
template output. Transforms and templates cannot assign keys or share an output with
presets, rules, variants, copied paths, sampled ranges or reference choices. These rules
avoid order-dependent text and hidden value replacement. Omitting both options preserves
ordinary record generation.

`latest_available` optionally selects one immutable native observation for an event. It is
supported on ordinary `records` and routed `follow_up` effects with an explicit `via` path.
For records, `match` maps direct observation columns to paths from the record's parent.
For follow-ups, those paths start at the selected path endpoint. `where` filters direct
observation columns, for example by metric, unit and aggregation grain.

```json
{"latest_available": {
  "table": "telemetry.resource_day",
  "match": {"resource_id": "managed_resource_id"},
  "where": {"metric_name": ["utilization_pct"], "unit": ["percent"], "grain": ["daily_peak"]},
  "window_start": "window_start", "window_end": "window_end",
  "available_at": "published_at", "value": "measured_value",
  "consumer_time": "recommended_at",
  "max_age_hours": 72,
  "copy": {
    "evidence_resource_id": "resource_id", "evidence_date": "measure_date",
    "observed_value": "measured_value", "evidence_start": "window_start",
    "evidence_end": "window_end", "evidence_available_at": "published_at"
  },
  "freshness": {
    "age_hours": "evidence_age_hours", "weight": "freshness_weight",
    "version_column": "freshness_version", "version": "linear-age-v1",
    "horizon_hours": 120
  }
}}
```

Every active lookup requires a public consumer timestamp. Without `consumer_time`, the
clock is the first `created_at` role column, followed by the first `start_time` role
column if no creation clock exists. This follows the generator's lifecycle priority.
That column must be a required `TIMESTAMP`. A date alone cannot publish the event's
exact time. The inferred lifecycle value is generated normally and then verified.

Optional `consumer_time` names a required public `TIMESTAMP` that receives the scheduled
lookup time explicitly. Use it for an event clock when the table has no lifecycle
clock. If both are present, both must equal the selection time. Clock columns cannot
overlap primary or foreign keys, copied evidence, freshness outputs, or another mapped
value producer. Offsets that preserve the time may pass. Earlier or later clock values
raise an error at final readback. The target row's public clock establishes evidence
availability and freshness, including when a consumer follows its parent after a delay.

`copy` must publish the complete source primary key, numeric value, window start,
window end and availability timestamp in required output columns. The copied key must
use the exact declared observation foreign key, including composite keys. Copy types
must match and output bounds cannot narrow source bounds. Copies and freshness outputs
cannot have another value producer. A declared `revision` maps an integral column that
belongs to the immutable source primary key and is also copied publicly.

Windows use UTC timestamps and a half-open interval with start before end. Availability
must be at or after window end. Selection requires both window end and availability at
or before the consumer's scheduled time. Age is measured from window end and must be at
most `max_age_hours`. The latest eligible row ranks by window end, availability and,
when declared, revision number. Equal latest ranks and duplicate source keys fail
closed. Missing, stale, malformed, nonfinite or wrong-resource evidence suppresses the
consumer. No future or unrelated fallback is used.

The optional `freshness` block publishes age, `max(0, 1 - age / horizon_hours)` and its
explicit scoring version. Age and weight use `DOUBLE` outputs rounded to four decimal
places. This is a configurable freshness heuristic. It provides no estimate of model
accuracy or empirical calibration, and does not change recommendation confidence or
policy thresholds automatically. Publication delay does not make an old measurement
fresh on arrival.

Evidence reads add generation dependencies. A cycle is rejected rather than omitted.
Direct or transitive dependencies on deferred derived tables are rejected, including
provisional native rows that later SQL would replace. Consumed columns cannot have
declared scale, match or snapshot mutations. Inherited records and `expand_choice`
cannot use this option. The producer must supply immutable authoritative observations.
Before returning, native generation checks the final consumer time, resource context,
copied values and referenced source row against the selection receipt. Later generic transformations or
source mutations that break that lineage raise an error. Rows are never repaired by
this check. No native/SQL scheduler is introduced.

Native callers can pass `generate(spec, world, binding, diagnostics=collector)`. The
collector receives `latest_available`, with per-consumer counts such as `selected`,
`missing`, `unavailable`, `stale`, `ambiguous` and `invalid_value`. Routed effects have
separate labels that include the effect index. These counts expose evidence gaps
without inserting replacement rows. The CLI does not export this collector. Omitting
the lookup preserves ordinary generation, and omitting the collector preserves the
return type.

Date and timestamp values in `records` presets, variants and rule presets accept ISO strings or native Python date/time values. Use `YYYY-MM-DD` for dates. Timestamps can include a time and an optional UTC `Z` or numeric offset, such as `2026-01-08T08:30:00+02:00`. Offset timestamps normalize to UTC and are stored without timezone information. Date-only timestamp values become midnight. Invalid temporal values fail validation before generation. Date/time values copied through `source_paths` use the same conversion.

A `records.reference_choices` entry can declare `effective_interval: {"start": "start_date", "end": "end_date"}` when a record's business effectiveness differs from its creation or signature time. Both paths are required and must resolve to date or timestamp columns on the candidate or through its declared single-column foreign keys. A missing start cannot establish coverage. A null end is unbounded. Date starts use midnight UTC and date ends include their final second, 23:59:59 UTC, matching the generator's date lifetime precision. Timestamp ends are exact and exclude events at the endpoint. The selected candidate must cover the record's start and, for `lifetime: "inherit"` or `expand_choice`, the entire parent interval. Required choices without coverage suppress the record. Ordinary parent lifetime constraints still apply during row generation. Omitting `effective_interval` retains selection by the candidate's private generation lifetime.

A `versions` mapping can set `exclusive_choices: true` when its choices are physical assets that cannot serve two parents at once. The builder reserves each chosen asset for its half-open interval. It can reuse the asset when the earlier interval ends. An ongoing interval keeps the asset reserved. If no compatible free asset exists, the interval is skipped for investigation. Conflicting explicit metadata assignments raise an error. The default is false, so shared sites, catalogues and network resources keep their existing behavior.

Tariff `tiering` uses mapped price rows. Optional `group_terms` maps the string value of `group_by` to category and field overrides. For example, `"group_terms":{"fiber":{"broadband":{"speed":[300,1000,2000,5000]}}}` supplies fiber speeds while keeping the common rate and allowance. Ranks are calculated within each group. Groups without overrides use `terms` and the base rates. For example:

```json
{"prices":"catalog.price","price_parent":"offering_id","price_amount":"amount",
 "price_where":{"price_type":["recurring"]},"group_by":"specification_id.product_line",
 "terms":{"data":{"allowance":[5,15,50,0],"rate":[4,4,4,0]},"broadband":{"speed":[50,100]}}}
```

Declare the price table in `needs`. The latest eligible price per offering determines its
position within `group_by`, ordered by amount then offering key. Each term list uses that
fractional rank, matching ordered catalogue characteristics with the same groups and lists.
Terms can override numeric `allowance`, `rate` or `speed` fields. Other fields keep `rates`.
In the final data tier above, zero unit rate models unlimited charging without an artificial
large quota. Keep display labels and value mappings consistent in characteristic settings.

A rating source can map `delivery: {"table": "raw.delivery", "source": "event_id", "source_key": "id", "available": "processed_at"}`. Here `source_key` is the canonical event's key column, while `source` and `available` belong to the delivery table. Include that table in the rating builder's `needs`. Rating waits for the first processed delivery and the configured mediation delay. An event with no delivery at the snapshot remains unrated. Multiple deliveries never create multiple ratings.

For a hierarchy within one entity table, set `reference_choices.<column>.earlier_only: true`.
The choice table must equal the builder's parent table. Candidates must precede the parent
in the strict order `(generation start timestamp, primary key as a string)`. This prevents
self-links, reciprocal edges and longer cycles. Existing `match`, `where` and lifetime
filters still apply. A required reference with no preceding candidate suppresses the record,
so each group can have a root without an incoming relationship. The default is false.
The selected `expand_choice` reference cannot use `earlier_only: true`. Validation rejects
that combination. Other ordinary reference choices retain `earlier_only` support.

For ledger records that remain valid after an event or service ends, `historical_references` lists parent tables whose private generation lifetimes do not constrain the ledger's recording time. Referential existence still applies. Choose timestamp roles that describe the business meaning: allocation and reconciliation recording timestamps are not service activation times. This option does not disable compiled checks.

`binding.temporal_references` replaces an event reference with the history value active at its event time:

```json
{"table": "usage.events", "column": "cell_id", "source_column": "line_id",
 "history": "network.serving_history", "entity": "line_id", "value": "cell_id",
 "time_column": "event_at"}
```

The history must have generated lifecycle start and end columns. Intervals use `start <= event < end`. `source_column` may be an FK path. An uncovered event is omitted, an overlapping history raises an error, and the event is never moved to another interval. Define enough history to cover the event window.

`binding.snapshot_states` optionally derives current inventory status from mapped assignment
history, after generation and before status histories are finalized:

```json
{"table": "inventory.unit", "key": "unit_id", "state": "unit_status",
 "history": "service.assignment", "reference": "unit_id",
 "start": "valid_from", "end": "valid_to", "assigned": "installed",
 "unassigned": ["in_warehouse"], "released": ["in_warehouse"]}
```

Each entry maps a target single-column primary key, a string status column, a history foreign
key to that target, and date or timestamp interval columns. A live target receives `assigned`
when any interval contains the world snapshot, using `start <= snapshot < end` with an empty
end meaning ongoing. A target with only completed assignments receives a value from optional
`released`, otherwise from required `unassigned`. Future assignments do not count as prior
use. Ended or future targets retain their lifecycle state. Values must be declared status
values when the column has an allowed-value list, and must describe ongoing states. A target
cannot be configured twice. Multi-value lists use deterministic draws keyed by target identity.
Both target and history must be generated source tables. Tables in `binding.derived` are
materialized later and cannot participate in snapshot state synchronization.
This operation sets current status only. Assignment history remains authoritative for past
use, exclusivity, installation dates and location. It does not repair conflicting intervals.

Follow-up effects also support `parent_where` to restrict reached parents through FK paths. Their source `where` supports those paths too. `in_window: true` places a follow-up from a pre-window entity relative to the window start, useful for installation scenario sampling. Omit it to preserve the source's actual start. Neither a sampled installation cohort nor a small transport ring is a model of an operator's full estate.

## SQL correctness benchmark

`benchmark-text2sql` runs separately from `evaluate`. It does not change realism judges or release criteria.

```sh
telco-synthetic-data-framework benchmark-text2sql schema_spec.json suite.json expected.json \
  --reference --engine oss --warehouse warehouse -o reference_report.json
telco-synthetic-data-framework benchmark-text2sql schema_spec.json suite.json expected.json \
  --candidates candidates.json --engine oss --warehouse warehouse -o sql_report.json
```

Use the same Databricks engine flags as other commands for a Unity Catalog dataset. Replace `--candidates` with `--llm config.json` to evaluate generated SQL. Exactly one of these modes or `--reference` is required.

A suite contains `name` and `questions`. Each question has a unique `id`, `question`, counting `definition`, `reference_sql` and optional `paraphrases`, `tolerance` (default 0.005), `ordered` (default false) and `row_limit` (default 10,000). SQL may use `{table:domain.name}` and `{as_of}` placeholders. Paraphrases are supplied for repeatable alternative wording. To score one, replace that question's wording in a copy of the suite and preserve its ID and answer definition.

Expected answers contain `suite`, `as_of`, `dataset_sha256` and `answers`, where each answer has `columns` and a list of complete result `rows`. Prepare them independently of reference SQL. The SID example's Python oracle reads actual source rows, joins and aggregates them in Python, and does not trust reconciliation status labels. For example:

```sh
python /path/to/framework/examples/sid_telco_template/text2sql/oracle.py \
  --spec schema_spec.json --as-of '2026-03-31 23:59:59' \
  --engine oss --warehouse warehouse --out expected.json
```

The runner reads the dataset and checks its fingerprint before scoring. Column names must match. Unordered comparison preserves duplicate multiplicities and numeric comparison uses absolute tolerance. Date and timestamp values are normalized. Truncated results, missing submissions, unsafe SQL and execution errors cannot pass. Queries use the existing read-only SQL guard and allowed-table list. Save all inputs and reports in the consuming project.

The example includes bad-join and double-counting regression tests. Passing the reference suite verifies those SQL implementations against the independent oracle on the tested dataset. It does not establish model generalization or workload realism.


### Contextual follow-ups and recorded authorization

A routed `follow_up` can compare source values with the selected path endpoint using
`numeric_conditions`. Each condition maps a numeric `source` path, a numeric `parent`
path and `operator: "gte"` or `"lt"`. All conditions must pass. Missing, nonnumeric or
nonfinite values suppress the follow-up. The options require an explicit `via` route.

`text_templates` maps non-key string output columns to a `template`, `source_paths`
and `parent_paths`. Named fields must match those path mappings exactly. Attribute
access, conversions and format specifications are rejected. A missing mapped value
suppresses the follow-up. Templates do not change the effect's keyed identity or timing.

```json
{
  "numeric_conditions": [{"source": "confidence", "operator": "gte", "parent": "minimum_confidence"}],
  "text_templates": {
    "summary": {
      "template": "Review {action} for incident {incident}.",
      "source_paths": {"incident": "incident_id"},
      "parent_paths": {"action": "allowed_action"}
    }
  }
}
```

An `executions` behavior can require an `authorization` object with `table`, `reference`,
`decision`, `permit_value` and `time`. The reference must point to the execution parent,
and the decision table must appear in `needs`. Execution requires exactly one matching
record with the configured permit value. A missing, denied, unrelated or ambiguous
record prevents execution. The evaluation timestamp must be present and at or after
the proposal. Execution starts after both its ordinary delay and that evaluation.
The existing execution-mode restriction still applies. Omitting `authorization`
retains the existing mode-based behavior.

The SID example records one incident-linked policy result per recommendation. Observation
mode denies execution. Other modes require the rule's minimum confidence before they can
recommend or permit. A denied result creates one exception afterward. Agent assessments
retain the exact policy result. Action scopes and permission labels describe network
operations. These are generated records and do not invoke a network or external agent.

The SID inference uses an independently sampled, simulated utilization feature. Its
response model applies action-specific and fixed-access or mobile resource factors,
bounded residual variation and clipping. The intent target remains a separate success
threshold. Predictions copy the recorded inference. Agent text names the exact incident,
inference, selected runbook and versions, or recorded policy authority and threshold.
The feature has no measured telemetry provenance, and the synthetic confidence has no
calibration claim. Action outcomes retain their own simulated observations.

### SID SLA evidence and accrued credits

The SID example derives `commercial.sla_violation` from exact daily quality measurements or completed outage impacts. `service_quality_measurement_id` and `network_incident_impact_id` identify the source, with exactly one populated. `window_start` and `window_end` retain its interval, and `credit_month` identifies the daily observation month or repair completion month. `credit_status` distinguishes calculated, unposted `accrued` credit from `unpriced` observations with no billed basis. `credit_basis_amount` records the recurring product charge allocated to that service. `customer_bill_adjustment_id` remains empty because this recipe does not post adjustments.

The default scenario evaluates one daily measurement or completed repair per breach, allocates prorated positive recurring charges equally across covered active services and shares the strictest service/month cap across breached metrics. Same-metric overlapping contracts are omitted as ambiguous. Packet loss requires its own observations. The recipe preserves customer, specification and effective-interval ownership and does not fill coverage gaps with unrelated services or metrics.

`commercial.service_level_agreement.customer_facing_service_id` optionally narrows a promise to one exact service. A null reference retains specification-wide customer coverage. The SID default uses the existing `records` behavior to create one scoped SLA per eligible business CFS, copying its specification and selecting a same-customer agreement effective for the complete inherited service interval. The declared metric mix is unchanged. Missing or shorter agreement coverage produces no promise.

The scoped recipe maps agreement `start_date` and `end_date` as its effective interval. A signature before the business start does not activate the promise. Specification publication remains a coverage start bound. Retiring a specification prevents new selection after withdrawal but does not terminate an existing customer's service or its SLA. The SLA's `completion_independent_of` setting excludes specification withdrawal from its end bounds. Breach evidence must still fall inside the SLA, service, product and agreement intervals.

Repair hours use the integer `unix_micros` difference between the public impact endpoints,
then divide by 3,600,000,000 with explicit `DOUBLE` arithmetic. The same computed value supplies
`measured_value` and the strict comparison against the repair target. A repair exactly at the
target is not a breach. Fractional seconds remain available to both calculation and selection.

### Published resource/day observations

The optional `resource_observations` behavior creates one resource/day fact table from
public raw usage, versioned capacity and incident revisions. It owns every output column.
Table names and columns are mapped explicitly. The example SID recipe does not enable
this producer or replace its existing measurement tables.

```json
{
  "kind": "resource_observations",
  "table": "facts.resource_daily", "parent": "assets.machine", "parent_column": "resource_id",
  "needs": ["assets.machine", "inputs.capacity_version", "inputs.transfer", "inputs.fault_revision"],
  "historical_references": ["assets.machine", "inputs.capacity_version"],
  "resource": {"start": "active_from", "end": "active_until", "available_at": "known_at"},
  "capacity": {"table": "inputs.capacity_version", "resource": "resource_id",
    "start": "valid_from", "end": "valid_until", "available_at": "published_at", "value": "bandwidth_mbps"},
  "usage": [{"table": "inputs.transfer", "resource": "resource_id", "completed_at": "completed_at",
    "available_at": "published_at", "quantity": "quantity_mb", "quantity_to_mbit": 8}],
  "incidents": [{"table": "inputs.fault_revision", "resource": "resource_id", "incident": "incident_id",
    "start": "opened_at", "end": "resolved_at", "available_at": "published_at", "impact": "impact_fraction"}],
  "fields": {
    "day": "measured_day", "window_start": "window_start", "window_end": "window_end",
    "available_at": "available_at", "producer_version": "producer_version", "capacity_source": "capacity_version_id",
    "capacity_mbps": "capacity_mbps", "usage_count": "usage_count", "usage_mbit": "usage_mbit",
    "sample_load_pct": "sample_load_pct", "background_pct": "background_pct", "residual_pct": "residual_pct",
    "peak_utilization_pct": "peak_utilization_pct", "incident_lost_seconds": "incident_lost_seconds",
    "availability_pct": "availability_pct"
  },
  "producer_version": "resource-day-v1", "publication_lag_hours": 2,
  "background_pct": [20, 30], "residual_pct": [-2, 2], "peak_factor": 3,
  "output_decimal_places": 4
}
```

All options shown are required. `usage` and `incidents` may be empty lists or contain
several distinct streams. Every source table must be distinct from the output, resource
and other source tables. `needs` must contain exactly the mapped raw input tables.
The resource and each raw source need a required single-column primary key. Source
resource columns must use exact foreign keys to the resource key. Capacity version keys
and usage keys are immutable. Incident rows have immutable revision keys and a stable
incident identity that cannot move between resources within a stream.

The output primary key is the resource foreign key plus mapped `day`. Map `day` to a
required DATE, timestamps to required TIMESTAMPs, `producer_version` to a required STRING,
`usage_count` to a required integer and every numeric metric to a required DOUBLE.
`capacity_source` uses the exact foreign key to the immutable capacity version key.
The output contains only these mapped fields and its resource foreign key. Window
timestamps and metrics are metadata. `available_at` may have `role: "created_at"`.
No output column may have another lifecycle, planned-end or status role.

All source clocks are TIMESTAMPs interpreted in UTC. Native timezone-aware values are
normalized to UTC. Effective ends and incident resolution timestamps may be null.
The full observation day must fit inside the resource interval. Its resource record
must be published by the day start. Exactly one capacity version must cover the whole
day and be published by that start. An unavailable, missing or overlapping capacity
version suppresses the day. The public output retains its exact key and capacity value.
Capacity must be finite, positive and exactly representable at the declared public
precision. Append capacity versions with explicit effective intervals instead of
overwriting historical values.

The raw capacity scalar must also equal the numeric value represented by its copied
DOUBLE. Integer and decimal sources that lose value during conversion are rejected
before calculation. For example, 9,007,199,254,740,993 cannot be copied exactly, while
9,007,199,254,740,992 and 9,007,199,254,740,994 remain supported. Exact decimal values
such as 1.25 are supported. A Decimal value of 0.10 cannot be represented exactly by a
binary DOUBLE. This check compares the original scalar before conversion loses precision.

Each usage record contributes its full nonnegative quantity to its completion UTC day.
Publication cannot precede completion. A record counts only when published by the
observation's publication time. A late record does not move into another day.
`quantity_to_mbit` is a finite positive conversion factor. For decimal megabytes it is
8. Use a different factor when the source unit differs.

For each incident identity, the producer selects the latest revision published by the
observation's publication time. Equal latest publication timestamps suppress the day
as ambiguous. A revision cannot expose a start or known resolution after its publication.
An unresolved revision has a null end. A later resolution is a new revision, preserving
earlier publications. Impact is a finite fraction in `[0, 1]`.

For each full UTC day `[D, D + 1 day)`, the formulas use 86,400 seconds:

```text
Q = fsum(completed published quantities * quantity_to_mbit)
sample_load_pct = 100 * Q / capacity_mbps / 86400
peak_utilization_pct = clip(background_pct + peak_factor * sample_load_pct + residual_pct, 0, 100)
incident_lost_seconds = integral(max(active incident impact_fraction)) over the clipped day
availability_pct = 100 * (1 - incident_lost_seconds / 86400)
available_at = window_end + publication_lag_hours
```

Floating reductions use stable source-key ordering and `math.fsum`. Background is a
keyed uniform draw per resource and producer version. Residual is a keyed uniform draw
per resource, day and producer version. Background bounds must lie within `[0, 100]`.
Residual bounds must be finite and ordered. `peak_factor` and publication lag must be
finite and nonnegative. These intervals and the peak factor are synthetic model
decisions with no calibration claim. Completed sampled traffic is not a claim of
complete operator traffic coverage, and this peak formula is a synthetic proxy.

`output_decimal_places` must be 4, matching native DOUBLE serialization. Compute the
full formulas before rounding each DOUBLE once to that precision. The public rounded
background and residual can differ slightly from the full values used in the peak
formula. Readback compares the exact declared quantization. It applies no numeric
tolerance and does not change rows to satisfy the check.

Only closed windows whose `available_at` is at or before `World.end_ts` are emitted.
The inclusive world end date ends at 23:59:59, so that day's midnight-to-midnight
window is still open. Per-table `lookback_days` adds earlier windows. Partial activation
or retirement days are omitted. Required `historical_references` preserve ledger rows
published after a resource or capacity version retires. Ledger rows have no expiry.

The producer rejects cyclic input ancestry, direct or transitive derived/provisional
tables, execution/outcome builders and `latest_available` consumer ancestry. Declared
scale, match or snapshot mutations of consumed columns are rejected. Inputs must be
raw facts rather than recommendation, action or outcome feedback, even when a generic
builder's semantic purpose cannot be inferred from its mappings. Final native readback
rejects changed public source inputs or transformed ledger fields. It does not repair
generated data.

Native `generate(..., diagnostics=collector)` adds `collector["resource_observations"]`
only when this producer is enabled. Per-table counts include `candidate_windows`,
`generated`, `unpublished`, `resource_not_effective`, `resource_unavailable`,
`capacity_missing`, `capacity_unavailable`, `capacity_ambiguous` and
`incident_ambiguous` when present. Existing `latest_available` consumers can read these
public windows and copy the exact resource/day key, value and publication clocks.
A daily observation alone cannot establish a short action-to-outcome interval.

### Additive records and inherited lifecycle fields

`records.augment: true` appends mapped records after the ordinary generic skeletons.
Existing ordinary keys and lifetime planning are preserved. The records parent and
`parent_column` must match the generic volume's explicit `per` and single-column `via`.
This mode cannot combine with an exact volume, `additional_inputs` or `expand_choice`.
Omitting `augment` retains replacement behavior. Existing pack-line augmentation remains
available through its mapped builder.

For `lifetime: "inherit"`, explicit `fields.start` and `fields.end` mappings to columns
with lifecycle roles own those public boundaries and their internal interval.
Lifecycle status values supplied by presets, variants or rules also remain owned by the
records declaration when their allowed values include both a live state and an end-of-life
state such as retired, terminated or closed. Administrative and review states keep their
ordinary behavior.
Catalog packs preserve these fields through launch, retirement and succession shaping.
They continue shaping names, payment categories and prices. Ordinary catalog rows keep
the pack's normal lifecycle behavior.

A final readback rejects changes to the declared lifecycle values after effects and
shaping. It reports a configuration conflict without restoring rows. Event records and
undeclared fields keep their existing behavior. Business-effective catalog intervals and
recording or observation clocks retain their separate meanings.

### Exclusive version request planning

Regular `versions` mappings with `exclusive_choices: true` plan every parent interval before allocating choices. Allocation follows interval start and stable parent identity. Explicit metadata assignments reserve their intervals first and conflicting assignments fail. Adjacent half-open intervals may reuse an asset. Existing parent-index change draws, segment times and output identities are preserved. Choice order is stable by public key. Shared, nonexclusive versions retain their existing behavior.

`require_coverage: true` is an optional boolean for regular exclusive versions. It raises a diagnostic naming the parent and interval when no compatible free choice exists, including an empty choice table. Required explicit metadata must also identify a compatible choice that covers the interval. For an ongoing interval, coverage must reach through the observation snapshot. A finite asset end at or before that snapshot cannot cover an ongoing parent. An asset ending after the snapshot may cover the observed interval without inventing a later history end. Ongoing reservations and their emitted open end remain unchanged. The default preserves sparse output when allocation is unavailable. The setting is rejected on nonexclusive mappings, other behavior kinds and `source_intervals` mappings.

Allocation is deterministic for identical planned requests and source-choice permutations. Parent row order controls the existing parent-index change draws and output identities, so reordering parents may produce a different request plan. A greedy chronological allocator can report shortage when constrained pools require a broader matching search.

### Explicit admission and residency for mapped records

`records.expanded_lifetime: {"parent": "admission", "choice": "residency"}`
creates one realization for each eligible catalog and physical-resource overlap.
Creation begins when both are available. Catalog withdrawal blocks creation after
withdrawal. Physical retirement ends the realization. Set `parent` to `residency`
when the parent must also bound the realization's lifetime. This optional mode
requires `expand_choice`, `lifetime: "inherit"`, and mapped lifecycle boundaries.
DATE effectiveness ends include their complete final UTC date. Internal intervals
use exact half-open instants. Existing expansion behavior remains the default.

`records.lifetime_ownership` declares `parent: "residency"` and an explicit
`references` map from each secondary foreign-key column to `admission` or
`residency`. Preselect these references with `reference_choices` or literal
presets. `reference_choices.match_record` maps candidate paths to paths in the
computed record presets. It complements the existing parent-path `match` map.
The SID access-node recipe selects compatible resource specifications and local
chassis before planning physical boundaries. A descriptive specification's sale
end cannot retire installed equipment.

Creation uses the latest selected start. Residency endpoints bound the record.
Every admission interval must contain creation. Empty overlaps fail. Ownership
covers internal boundaries even without a public end column. Final readback
rejects changed public boundaries, internal lifetimes, selected identities,
reference coverage, effective-date evidence, or explicitly absent links. It does
not restore generated values.

Owned lifecycle modes support one explicitly mapped public start and one explicitly
mapped public end, when those columns exist. Additional `created_at`, `start_time`
or `end_time` columns are rejected before generation. Use a separate event or
observation role for clocks that do not describe the record's lifetime.

### Routed follow-up scalar copies

A `follow_up` with an explicit `via` path may supply `source_paths` and `parent_paths` objects. Each maps a target column to a declared column path from the triggering source or selected parent. For example, `"source_paths": {"completed_at": "completed_at"}` preserves a provisioning item's actual completion, while `"parent_paths": {"customer_id": "product_id.customer_id", "phone_number_id": "phone_number_id"}` preserves its service's owner and number. Copies require compatible scalar types. Foreign-key copies must retain the same declared referenced key. They cannot replace primary keys, routed source or parent references, presets, text-template outputs or evidence outputs.

A missing required copied value suppresses that follow-up. A missing optional value remains null. At most one lifecycle `end_time` output may be copied. Its public completion and internal lifecycle stay aligned. Copied end-time values must fall between the requested event and the snapshot, within the selected parent's lifetime. Numeric values must be finite and respect declared bounds and allowed values. Without these objects, follow-up behavior is unchanged.

### Parent exclusions in volumes

A parent-based volume may add `"where_not": {"phone_number_id": [null]}` to exclude parents without a number. Each entry names a declared parent column or a path through single-column foreign keys and a nonempty list of excluded values. Any matching entry excludes the parent. The filter applies alongside `where` for ordinary events, daily and monthly rows, and routed follow-ups. Empty objects leave the parent population unchanged. Malformed paths or lists fail even when the parent population is empty. Root `rows` volumes do not support parent exclusions.

### Catalog packages and single-line offerings

`parameters.single_line_offering_where` optionally filters direct columns of the
bound offering table, for example `{"is_bundle": [false]}`. Each column must
exist and have a nonempty list of typed literal values. The scope applies to
single-line catalog shaping, recurring price ladders and subscription choices,
including plan history. It also scopes implicit foreign-key choices to the
bound offering and offering-rate tables, reference reconciliation, ordered
characteristic tiers and tariff parents. Adding an unsold package therefore
does not change the commercial terms or measured service speed of existing
standalone lines. Explicit catalog records, reference-choice configurations
and preset references retain the complete catalog for package components and
list prices. An empty eligible catalog fails generation. Omitting the parameter
preserves the existing offering population and ordering.

A direct `follow_up` can declare `lifetime: "inherit"` with explicit
`fields: {"start": "valid_from", "end": "valid_to"}` to create a catalog entry
with its source's exact lifetime. This requires a direct source foreign key,
zero `after_hours`, the default start clock and distinct source and target
tables. Routing through `via` and presets for either boundary are unsupported.
An open source end stays open.

On the expanded output of `records.expand_choice`, a reference choice can add
`select_one_per: "product_specification_id"`. After its ordinary filters and
effective-interval checks, the builder selects one eligible candidate per
distinct group using keyed randomness. The path must identify a string or
integer on the choice or through its declared foreign keys. Missing grouping
values fail generation. Candidate ordering does not affect the selected rows.

## Customer roaming trips

`parameters.roaming_trips` optionally limits a separate generic roaming event table
to one shared trip per selected customer in the reporting window:

```json
{
  "table": "activity.abroad", "parent": "network.service",
  "customer_path": "holding.owner", "time": "occurred",
  "traveller_share": 0.08, "duration_days": [3, 12],
  "segment_column": "segment", "segment_factors": {"consumer": 1.0, "business": 1.5},
  "duration_columns": {"elapsed_seconds": "seconds"}
}
```

The path follows single-column primary-key foreign references from `parent` to the
bound customer. `time` must be a timestamp with role `start_time`. The table must
have a generic `per` volume, with an unambiguous parent reference. Existing `where`,
`where_not`, `mean`, `spread` and `scale_by` settings still select eligible services
and determine event counts within their trip. Pack, behavior and effect builders,
periodic tables, exact totals, root rows and catalog entries cannot share the target.

Membership, start and duration use the customer key, seed and reporting window.
Multiple services therefore share the customer's trip. A segment factor multiplies
the traveler probability and must keep it at most one. The complete trip fits inside
the customer lifetime and reporting window. A lifetime shorter than the minimum
duration has no trip. Each service uses only the intersection with every ancestor
lifetime on the configured path. Finite interval ends are exclusive for starts. Event end timestamps may reach the
trip boundary. Map every numeric duration-role column through `duration_columns`
with units `seconds`, `minutes`, `hours` or `days`. The generator reserves enough
room for each duration's nonnegative minimum, then bounds its sampled value to the
time remaining. Durations with enumerated allowed values are unsupported. End-time
columns require timestamp precision. Required reference incompatibility drops an
event rather than moving it outside the trip. A final readback rejects later
reconciliation that moves starts, ends, ownership or durations outside the trip.

The ticket pack reads dates of actual generated roaming events through the same
customer path. Its existing `roaming_contact_multiplier` applies within 14 days of
those dates. A planned trip without surviving events supplies no care exposure.
Generation orders the roaming source before care and rejects incompatible dependency
cycles. Omitting the option or setting it to null preserves the existing path.
Traveler probabilities, segment factors and durations are synthetic scenario
assumptions unless calibrated from operator measurements.


## Commercial promotion events

`parameters.commercial_promotions` connects a product activation or true upgrade
to a completed order, its item, a price alteration and the corresponding bill discount.
It is optional. An absent or null value preserves the ordinary generation path.
The mapped schema needs public product and offering history, order/item, promotion,
price alteration, recurring price, invoice and invoice-line records.

Each map contains `table` and the following column names:

| Map | Required column mappings |
|---|---|
| `source` | `customer`, `offering`, `start`, `end` |
| `history` | `source`, `offering`, `start`, `end` |
| `order` | `customer`, `created`, `completed`, `status` |
| `item` | `order`, `source`, `offering`, `action`, `status` |
| `promotion` | `offering`, `start`, `end`, `amount`, `percentage`, `months` |
| `alteration` | `source`, `promotion`, `start`, `end`, `amount`, `percentage`, `type` |
| `price` | `offering`, `amount`, `start`, `end`, `kind`, `currency`, `period` |

Mapped tables need a single string primary key. Relationships between these maps
must be direct primary-key foreign keys. `source` must be the subscription concept.
The customer concept must map `segment` and public start/end dates. Invoice concepts
must map issue date and reporting-period boundaries. Invoice lines must support
negative amounts and a discount category. Order and alteration volumes must anchor
to customers and products respectively. Item volumes must anchor to orders.
These three tables cannot also have a behavior builder.

`family_path` is a column path from an offering, such as
`product_specification_id.product_family`. It follows unambiguous single-column
foreign keys. Every rule declares a stable `id`, explicit `segments`, `families`,
`events` (`activation`, `upgrade` or both) and an `acceptance` probability.
A rule chooses exactly one of:

- `promotion_ids`: stable public promotion identifiers. Their offering scope must
  be null or match the event's new offering, and their sale dates must contain
  the completed order time.
- `concession`: an amount or percentage plus `months`, with optional `catalog_id`.
  A catalog-backed concession references its own declared public program. Its
  catalog row must have identical benefit terms, a matching or null offering, and
  dates that include the completed order. Its ID must differ from every consumer
  promotion ID. Customer segments, event kinds and product families still come
  from the rule. Use a distinct public program name to identify negotiated terms.
  Without `catalog_id`, the reference remains null. Use this form only when the
  schema's historical matching contract permits a null reference.

`catalog_offers` optionally declares literal promotion rows. Supply all mapped
benefit/availability fields and every foreign-key column explicitly, including
nulls. Catalog rows pass through normal generation. Existing generic catalog rows
remain present. Rules select only their declared identifiers. Declared program IDs
are reserved for completed coordinator events. Generic alterations select an
eligible unowned catalog entry during ordinary row construction. If none is
available, no generic enrollment is created. The configured volume remains a
sampling input. The number of eligible enrollments is a generated result.

`order` and `item` accept `completed_value` (default `completed`). `item` also
accepts `add_value` and `modify_value` (defaults `add`, `modify`). `alteration`
accepts `discount_value` (default `discount`), and `price` accepts `recurring_value`
(default `recurring`). Each map can include a `preset` object for additional fields.
Mapped causal values take precedence over presets.

When the price table, offering and amount mappings also match the bound
`offering_rate` concept, ordinary subscription selection and recurring billing
honor the explicit `kind` and `recurring_value` mappings. They select the latest
same-offering price valid at the subscription or invoice timestamp, using public
start-inclusive, end-exclusive intervals. One-time catalog fees cannot replace a
recurring charge or its invoice-line price reference. Upfront product purchases
select the `commercial_funnel.proposed_deals.one_time_value` kind (default
`one_time`). Tied latest prices and invalid amounts fail explicitly. Without an
active mapped price, the existing offering-price or tier fallback applies and
the invoice price reference is null. Without an explicit matching price-kind
map, legacy price selection is unchanged.

The SID reference recipe's `physical_business_setup_fees` activation adds
illustrative catalog setup prices to its canonical standalone dedicated-internet
and Ethernet access offerings. Synthetic source assumptions of USD62.50 and
USD125.00 become USD1,000 and USD2,000 per access unit after the recipe's
existing business-connectivity factor of 16 and catalog rounding. These are
access-provisioning assumptions, not measured customer prices. The catalog rows
belong to the same offering and inherit its availability interval. Unfinished
quotes multiply the actual catalog fee by the proposed quantity, measured in
sites or circuits by the existing segment-specific proposal mapping. This catalog
activation does not create an invoice setup-charge line. Shared example defaults,
mobile, app, consumer and bundle offerings keep their existing behavior.

`order_share` defaults to 1. It is a keyed per-event order probability.
`before_hours` defaults to `[0, 5]`, and `completion_hours` to `[0, 24]`.
They bound order creation before the event and completion after it. Orders cannot
begin before the customer exists. A completion outside the product, customer,
offering-history interval or generation snapshot yields no benefit.

An activation requires the first public offering-history row to start exactly
at product activation. An upgrade requires adjacent continuous history and a
strictly higher effective recurring price in the same family, currency and period.
Missing or incomparable rates yield no offer. Completed-time eligibility is checked
again before selection. A stable keyed draw chooses acceptance and then an eligible
offer. Recipient counts and shares are outputs, with no quotas.

Each benefit uses exactly one positive fixed amount or percentage and a duration
of 1–60 whole calendar months. Percentages cannot exceed 100. Its interval begins
at completion and ends at the earliest duration expiry, product/customer end,
offering-history end or promotion sale end. Date-only sale ends include their
whole calendar day. Historical activations can produce benefits that have expired
before the reporting window.

For customers and product families covered by the rules, the planner replaces the
independent promotional bill draw and generic product price alterations. Lifecycle
orders replace the existing `start_order` additions for those products. Other sales
orders remain available. A bill receives only the overlap of its actual reporting
period with the benefit interval. The discount is capped at the recurring charge.
Existing recurring-charge and tax calculations retain their semantics, including
billing the offering effective at issue time. This option does not introduce a
historical recurring-charge recalculation.

Required causal dependencies are checked before generation. Final readback verifies
public events, completed orders/items, eligibility, alteration dates/values, and
exact recurring/discount line membership and amounts. Changed or missing records
raise an error. Readback does not repair rows.

The SID example's `source/generation.json` contains a complete mapped configuration.
Acceptance probabilities, benefit values, timing intervals and availability dates
are scenario assumptions requiring customer calibration.

## Subscriber resource ownership

`parameters.subscriber_resources` allocates SIM profiles to individual mobile
products and connects each customer-facing component to its own resource-facing
realization. Voice and data components of one product can use the same SIM.
Separate products receive separate profiles. Shared network-service rows remain
available with an empty subscriber-component reference.

The option defaults to null. Every map names a table with a single string primary
key and the following public columns. Column paths can follow unambiguous
single-column foreign keys where indicated.

| Map | Required column mappings |
|---|---|
| `owner` | `start`, `end`, `customer` |
| `component` | `owner`, `start`, `end`, `kind` (column path) |
| `resource` | `owner`, `start`, `kind`, `status`, `specification`, `device` |
| `resource_specification` | `kind` |
| `realization` | `component`, `specification`, `start`, `end`, `status`, `access` |
| `specification` | `kind`, `role` |
| `bridge` | `component`, `realization`, `start`, `end` |
| `assignment` | `realization`, `resource`, `equipment`, `access`, `start`, `end` |
| `swap` | `component`, `old`, `new`, `time` |
| `usage` | `component`, `resource`, `time` |
| `equipment_history` | `component`, `value`, `start`, `end` |
| `equipment` | `kind` |
| `location_history` | `component`, `start`, `end`, `area` (column path) |
| `access` | `technology`, `area`, `start` |
| `access_history` | `realization`, `value`, `start`, `end` |

The maps require distinct tables and direct primary-key foreign keys between
owners, components, resources and their relationships. Interval boundaries must
be timestamps. Null ends mean that the interval remains open. Each component's
`kind` needs an explicit rule containing `kind`, `mobile`, `access` and `equipment`.
The last two fields list permitted access technologies and equipment categories.
A mobile rule has empty access and equipment lists. `specification.role` must use
`resource_facing` for a resource-facing service specification.

`resource_kinds` maps each SIM kind to permitted resource-specification categories.
For example, `{"physical": ["sim"], "esim": ["esim_profile"]}` distinguishes
physical SIMs and eSIM profiles. The planner chooses compatible specifications
using stable random keys. Optional device links remain empty because this option
does not establish device capability or purchase ownership.

The planner determines inventory demand from actual mobile-product lifetimes and
replacement requests. `swap_share` is a per-component replacement probability,
defaulting to zero. `swap_max` bounds requests per component and defaults to one.
Requests on different components of the same product enter one chronological
replacement chain. The SID example uses the existing scenario's 0.02 probability.
`stock` adds a fixed number of unallocated profiles and defaults to zero. `capacity`
optionally limits the total inventory count. Insufficient capacity raises an error.
The planner never reassigns a profile to another product.

SIM states default to `active`, `suspended`, `swapped`, `retired` and `in_stock`.
`resource_status` can map the keys `active`, `suspended`, `swapped`, `retired` and
`stock` to schema-specific values. `realization_status` maps `active`, `inactive` and `ended`,
whose defaults are `active`, `inactive` and `terminated`.

An optional `availability` map provides public suspension and reactivation history.
It contains `table`, `owner`, `start`, `end`, `status` and `active_values`. Its intervals
must cover each mobile owner's lifetime without gaps or overlaps. Usage and swap
requests require an active interval. Without this map, the model assumes availability
throughout the owner's recorded lifetime. It does not infer historical suspensions
from a snapshot status.

Equipment and location histories determine actual changes in realization. Each
subscriber realization ends at the next equipment, location or SIM change. The next
realization starts at the same timestamp. This keeps access-node commissioning,
component lifetimes, assignment intervals and SIM replacements consistent. Fixed
services use the equipment and access technologies declared by their rules. The SID
configuration represents FWA premises equipment with an FWA gateway and its access
node as Ethernet backhaul. That node does not represent the wireless air interface.

Opting in replaces ordinary SIM inventory, CFS/RFS bridges, assignments and SIM-swap
rows with ordinary generated skeletons from the shared reservation plan. Existing
shared RFS records remain present. Their access histories remain separate from the
subscriber-specific histories. Mobile-usage identities and timestamps remain on
their normal generation path, with the SIM reference resolved at event time.

Readback reconstructs public product, component, RFS, assignment and SIM intervals.
It rejects missing coverage, cross-product SIM sharing, incompatible technology,
wrong equipment or location histories, stale usage references and inconsistent
replacement chains. It checks rows after normal reconciliation and never repairs
them. The existing consistency checks and realism evaluation still run separately.

The complete SID mapping is in `examples/sid_telco_template/source/generation.json`.
Inventory stock, profile mix and swap probability are synthetic scenario assumptions.
Customer measurements are needed to calibrate them.

### Commercial purchase and campaign funnel

`parameters.commercial_funnel` is an optional companion to
`commercial_promotions`. It reuses that component's public customer, inventory,
offering history, price, order and item mappings. With the option absent or null,
generation is unchanged.

The planner adds sales quotes and marketing contacts through ordinary generation.
It retains event-backed activation orders and source-backed start orders, replaces
independent generic order skeletons and removes generic unbacked order items.
Unsuccessful quote opportunities and unconverted contacts retain negative cases.
An accepted quote references an actual completed activation, priced upgrade or
paid supplementary purchase. Its order links back to that quote. Other quotes
remain pending, rejected or expired. Assisted quote and contact exposure is bounded
by both the customer relationship and the referenced party's admitted lifetime.
A purchase outside that party lifetime retains its purchase records with no
optional accepted-quote link or attributed campaign contact. Campaign conversions require a completed
order and item for the same customer and an eligible campaign active at both the
contact and completion times. Campaign selection also requires its ordinary
admission interval to cover the contact and completion. An inclusive public end
date does not extend a shorter generated parent interval. Contacts may remain unopened, receive clicks or be
declined without a purchase. Campaign attribution describes an observed purchase.
It does not estimate the campaign's incremental revenue or force responders to
have higher average revenue.

Supply these mappings in the `commercial_funnel` object:

| Field | Required mapping |
|---|---|
| `party_path` | Customer relationship path ending at its public party key, such as `party_role_id.party_id` |
| `order_quote` | Nullable order column referencing the quote primary key |
| `quote_order_fields` | Optional object mapping order columns to quote columns, for example `{"sales_channel_id":"sales_channel_id"}` |
| `quote` | `table`, `party`, `created`, `expires`, `status`, `monthly`, `one_time` |
| `campaign` | `table`, `kind`, `start`, `end`, `segment_path` |
| `response` | `table`, `campaign`, `party`, `customer`, `order`, `kind`, `time` |

Each mapped table must have one primary key. The party, customer, campaign, quote
and order columns must have direct foreign keys to their mapped public keys.
`segment_path` follows explicit campaign relationships to its target segment. A
null target segment allows any segment. Quote states are `accepted`, `pending`,
`rejected` and `expired`. Contact states are `sent`, `opened`, `clicked`,
`offer_accepted`, `offer_declined` and `converted`.

For a purchase linked to an accepted quote, `quote_order_fields` copies the
specified values from that generated quote into the order before it is emitted.
This keeps the SID example's sales channel consistent across its quote and order.
Omitting the mapping, or using an empty object, leaves ordinary order fields
unchanged. Orders without a quote are also unchanged. Source and destination
columns must exist, have the same type and allow compatible null values.
A nullable quote value is copied as null rather than sampled again. A mapped
column missing from a generated quote raises an error. The mapping cannot replace
the order's key, customer, quote link, status or event times.

The remaining fields state model assumptions explicitly:

| Field | Meaning and bounds |
|---|---|
| `quote_segments` | Nonempty list of customer segments using assisted quotes |
| `quotes_per_customer_year` | Annual rate of unsuccessful or unfinished quote opportunities, 0–365 |
| `quote_valid_days` | Quote validity, 1–365 days |
| `price_period_months` | Positive month count for each price period, for example `{"month":1,"year":12}`. Quotes normalize prices to a monthly amount |
| `contacts_per_customer_year` | Annual contact opportunity rate during the effective customer relationship, 0–365 |
| `engagement_probability` | Chance a background contact is opened, 0–1 |
| `attribution_probability` | Chance an actual purchase is attributed to an eligible campaign, 0–1 |
| `retention_purchase_kinds` | Optional unique list containing `upgrade`, `attachment`, or both. An eligible retention campaign may be credited for these completed purchases after the customer's `new_customer_days` period. Omitted or `[]` keeps acquisition/upsell attribution unchanged |
| `new_customer_days` | Number of days after joining when background acquisition outreach remains eligible, 0–365 |
| `attachments` | Optional object with `core_families`, `paid_families`, `annual_hazard` and optional `exposure_start` |

Attachment opportunities require an existing core holding in `core_families`.
They use an exponential waiting time during that holding's exposure in the
reporting window and a stable customer propensity. `annual_hazard` is a
nonnegative annual rate no greater than 10. Existing supplementary holdings
suppress an additional opportunity for the same customer. A purchase requires an
available supplementary offering in `paid_families` with a unique positive
recurring price. Opportunity exposure starts only after the core holding's mandatory
public parents, such as its customer's billing account, admit the holding. A paid
attachment retains those required references and cannot predate their availability. Its inventory, history, completed order, item and later billing
use the existing mapped generation path. Core and supplementary families must be
disjoint. Inventory must be directly anchored to the mapped customer.

`attachments.exposure_start` defaults to `window`. Set it to `core_activation` to
start the same keyed waiting clock at the core holding's admitted start, including
history before the reporting window. Exposure counts only intervals with an
available supplementary offering and a unique positive public recurring price.
Unavailable, withdrawn, zero-priced and ambiguous-price intervals do not consume
waiting time. The SID example enables this mode. Historical purchases create
ordinary public holding, offering-history, order and billing records. Moving the
reporting start alone does not restart their opportunity clock. Existing holdings
still suppress another attachment, and the configured hazard stays unchanged.

The SID example assumes 0.5 unfinished quote opportunities per assisted customer
year, four contact opportunities per customer year, 28% opening probability,
35% purchase attribution and a 1.4 annual supplementary-purchase hazard. These
are configurable synthetic model inputs. They are not measured customer rates or
business acceptance targets. Heterogeneity, unsuccessful contacts, unconverted
quotes and customers without a supplementary purchase remain possible.

Set generic quote and campaign-response volumes to zero and remove independent
quote-to-order or order-to-random-campaign follow-up effects when enabling the
planner. Setting their `share` to zero retains their keyed positions while disabling
the duplicate path. Otherwise those independent mechanisms can create duplicate or
unsupported outcomes. Generation adds the required dependency edges and verifies
its owned public fields and purchase provenance after all ordinary processing.
Only funnel-owned fields bypass generic relative-date offsets. Other rows retain
their existing offset behavior. This preserves the configured quote validity.

### Demand-backed exclusive stock

`parameters.exclusive_supply` optionally adds one typed inventory unit for each
eligible public demand row, commissioned at that demand's actual start. Ordinary
spare inventory remains present. This is an explicit supply assumption for scenarios
that require complete, exclusive equipment coverage. It does not infer procurement
rates from customer data. When absent or null, the option changes nothing.

The object requires these mappings:

| Field | Meaning |
|---|---|
| `table`, `kind`, `start` | Inventory table, string equipment-type column and timestamp commissioning column |
| `demand` | Demand `table`, string `kind_path`, and timestamp `start` and `end` columns |
| `catalog` | Catalog `table`, string `kind` column and inventory foreign-key `reference` to its primary key |
| `rules` | Demand-kind to equipment-kind mapping, such as `{"fixed_wireless":"fwa_gateway"}` |
| `preset` | Additional declared inventory values, or `{}` when existing projections own all other fields |

Mapped tables need one public primary key. The inventory primary key must be a
string. `kind_path` may follow unambiguous direct primary-key foreign keys, for
example `service_specification_id.service_type`. The inventory's normal anchor
must be its mapped catalog reference. A compatible catalog specification must
cover the demand interval through the observation snapshot for ongoing demand.

The planner uses stable inventory identifiers derived from the demand key and type.
It adds ordinary generation skeletons before inventory rows are built. It does not
edit published inventory or assignment rows. Unmapped demand kinds, empty intervals
and starts after the observation snapshot do not create stock. Existing exclusive
assignment and required-coverage checks remain enabled. Missing compatible catalog
coverage raises an error. Final readback rejects changes to planned public stock
fields or the demand's public type and dates.

The SID recipe commissions ONTs for fiber, gateways for fixed wireless and routers
for DSL, dedicated internet and Ethernet. Its configured inventory ratio supplies
additional spare stock rather than determining whether mandatory historical
services can obtain compatible equipment. Current equipment status continues to follow
the existing assignment snapshot: installed when assigned and in the warehouse
when unused or released. The supply mapping does not preset that status. Do not
preset equipment status when an assignment snapshot projection owns it.

### Care credits and contact-experience feedback

The complete SID example creates outage credits from tickets with a recorded no-service problem. It follows the ticket's service and product to the billing account. Resolved billing contacts can produce dispute credits, and technical or cancellation contacts can produce goodwill credits. Missing service ownership or an inactive billing route suppresses the credit. General corrections and debits have a separate background rate.

Ticket-creating contacts can receive CSAT responses during the initiating interaction. These scores describe the contact experience. Post-resolution ticket feedback uses the separate relationship and lifecycle contract described below. SLA violations record capped credit accruals pending a posting process.

### Outstanding commercial ADD requests

`parameters.commercial_funnel.pending_requests` is optional. It adds outstanding product-order and service-order request chains alongside inventory-backed completed purchases. All four request records share mapped ownership and item references. Product and CFS links remain null, actual completion dates remain null, and requests create no inventory, campaign conversions, promotional benefits or billing.

The mapping requires `annual_rate`, positive ordered `lead_hours`, `in_progress_after_hours`, eligible offering `families`, two nonterminal `states`, the product order's `order_requested` timestamp, `offering_eligibility`, and explicit `service_order` and `service_item` mappings. The requested date must have role `planned_end`. Inventory and quote links, and every actual lifecycle end in the four request tables, must be nullable. All actual lifecycle ends remain null even if the completed-order recipe has an end-date preset. All mappings are checked before generation.

`offering_eligibility` declares public `start` and `end` columns, a `where` object mapping offering relationship paths to allowed value lists, and a `customer_match` object mapping customer relationship paths to offering relationship paths of the same type. Each non-null offering scope must match the customer's value. A null offering scope means unrestricted eligibility. Filters and paths are explicit schema mappings. The framework does not infer sale states, standalone types or segment eligibility from column names or product-family labels. The SID example admits active or launched standalone plans, excludes bundles, and matches a non-null catalogue target segment to the customer.

Arrivals are sampled over valid customer exposure. Only requests whose sampled requested completion lies after the snapshot are retained. Their age determines pending versus in-progress state. Closed customers, offerings outside their public sale interval or configured eligibility scope, and offerings without an available recurring price are excluded. The SID example assumes two arrivals per customer-year, fulfillment leads of 24 to 336 hours and work starting after 24 hours for five fixed-service families. These are scenario assumptions, not observed customer rates. The extension generates an outstanding-request snapshot. It does not activate a prior request when a later snapshot is generated. Completed purchases continue to use the existing inventory-backed event planner. Failed and cancelled request outcomes are outside this option.

Omitting the option preserves ordinary generation. An annual rate of zero produces no request rows. Final readback rejects changed request fields rather than repairing generated records.


### Post-resolution care feedback

The optional `binding.repair_feedback` mapping appends ticket-linked CSAT after native
care events are finalized. The SID example maps response, ticket, customer, repair work
and appointment fields explicitly. Ordinary contact surveys keep their existing timing
rules and leave `trouble_ticket_id` null.

A repair response retains its exact ticket and customer, occurs strictly after known
resolution, and has a CSAT score from 1 to 5. Dispatched repairs require completed native
work and recorded attendance. Unknown outcomes, unavailable evidence, inactive customers,
nonrespondents and responses beyond the snapshot produce no response. Native evidence
and output are checked again without repairing rows. The four additional SQL checks
retain every previous check, including contact-end validation.

Scenario assumptions are a 55% response share, a 4–72 hour delay, base score weights
`[0.05, 0.1, 0.2, 0.35, 0.3]`, a waiting penalty of 0.1 per day capped at 1.5, and a repeat
attendance penalty of 0.5 capped at 1. Public resolution, work completion and arrival events
are assumed available at their event times. Keyed draws preserve replay. Dispatch itself
has no score penalty. These settings are illustrative and have no customer calibration
claim. Response rows provide no invitation denominator. Outcome analysis joins responses
by `trouble_ticket_id`; contact analysis continues using `customer_interaction_id`.

### Catalog-backed proposed deals

`parameters.commercial_funnel.proposed_deals` optionally gives unfinished quotes
an explicit proposed offering and quantity. Each quote proposes one offering for
multiple lines, sites or circuits. It creates no order, installed product,
service, invoice or accepted sale. Accepted quotes continue to use their existing
completed purchase events. Their proposal fields are null. Absent or null
`proposed_deals` preserves existing generation.

The object requires these fields:

| Field | Meaning |
|---|---|
| `fields` | Quote-column mappings for `offering`, `quantity`, `unit`, `unit_monthly` and `unit_one_time` |
| `offering_eligibility` | Public offering `start` and `end` columns, `where` filters and `customer_match` relationship paths |
| `one_time_value` | Price-kind label for a one-time catalog charge, such as `one_time` |
| `segments` | Customer-segment rules containing `valid_days` and `deals` |

The five quote columns must be distinct, nullable and separate from the existing
quote mappings and carried order fields. The offering column must reference the
mapped catalog's public primary key. Quantity must be integer, unit must be
string, and both unit amounts must be numeric. No table or column name is fixed
by the implementation. Eligibility uses the same explicit public boundary,
filter and segment-match semantics as outstanding requests. A null offering
segment means unrestricted eligibility.

Each segment rule provides inclusive integer `valid_days` bounds from 1 to 365
and a nonempty `deals` list. Each deal has `families`, positive integer `quantity`
bounds up to 1,000,000, a public `unit` label and a positive finite `weight`.
For example, a business rule can offer 40–400 mobile lines or 4–40 dedicated
internet sites. These are synthetic workload assumptions, not measured customer
sizes or aggregate revenue targets. Deal weights apply among choices with
eligible offerings. If none is available, the proposal is omitted. Segments
without a proposed-deal rule retain the original quote behavior.

For each proposal, the planner selects a deal type, an eligible offering, an
integer quantity and a validity period using stable semantic random keys.
Selection requires a unique current recurring catalog price at quote creation.
Annual prices are normalized using `price_period_months`, then rounded to cents
per unit. Monthly and one-time totals each equal their public unit amount times
quantity. A unique applicable one-time price is used in the same currency as the
recurring price. An absent one-time price means zero. Ambiguous or invalid prices
make an offering ineligible. Future prices never determine an earlier quote.

`quote_valid_days` continues to apply to accepted event quotes and segments using
the original behavior. Proposed-deal segments use their own `valid_days` range.
The expiry date is inclusive. Nonaccepted quotes remain pending, rejected or
expired according to their decision and public expiry date. Longer validity can
leave older proposals open without manufacturing a successful conversion.

The SID example exposes `proposed_product_offering_id`, `proposed_quantity`,
`proposed_quantity_unit`, `proposed_unit_monthly_amount` and
`proposed_unit_one_time_amount` on `commercial.quote`. Its assumptions are:

| Segment | Validity, days | Mobile lines | Connectivity sites or circuits |
|---|---|---|---|
| Small business | 30–75 | 2–20 | 1–3 sites |
| Enterprise | 60–180 | 40–400 | 4–40 sites |
| Government | 90–240 | 15–250 | 3–25 sites |
| Wholesale | 60–180 | None | 2–30 circuits |

The example admits saleable standalone plans whose non-null target segment
matches the customer. Enterprise, government and wholesale connectivity proposals
use dedicated internet or Ethernet. Catalog-backed one-time charges remain zero
where the catalog declares none. The model represents a single-offering proposal
and does not claim to represent a negotiated multi-product contract.

Final readback verifies every public proposal field and recomputes its eligible
catalog choice and prices from the final public inputs. A discrepancy fails the
run. The planner never repairs published rows or changes the existing evaluation
questions, checks or business thresholds.

### Actual visit execution

A `visits` behavior can opt into [independent actual execution](visit_execution.md) through its `execution` object. Planned windows remain fixed while delayed attendance, duration overruns, missed slots and snapshot-open work follow the configured assumptions. Omission preserves existing generation.

An actual-execution `visits` behavior may also declare `ticket_completion` to jointly
plan a dispatched ticket's completion and its linked work. The mapping requires:

| Field | Meaning |
| --- | --- |
| `table`, `reference` | Ticket table and the work table's single-column foreign key to its primary key |
| `resolved`, `closed` | Distinct nullable TIMESTAMP `end_time` columns, covering every ticket end column |
| `state`, `resolution` | Ticket status and nullable resolution-code columns |
| `values`, `done` | Qualifying field-resolution codes and successful ticket statuses |
| `pending`, `cancelled` | Declared statuses for incomplete work and an ended independent reference lifetime |

The sampled resolution supplies readiness. During private planning, qualifying tickets
reserve only the lifetime allowed by their independent references. Successful resolution
occurs at the later of readiness and all linked actual work completions, preserving the
sampled resolution-to-closure delay. All completion and closure timestamps must fit the
snapshot and the independent customer/service lifetime bounds. Missed, cancelled or
unfinished work leaves the ticket pending without a resolution code. If an independent
lifetime ends first, the ticket is cancelled at that boundary without successful resolution.
Tickets without generated linked work retain their exact original plan. Ticket readers,
including status histories and closure-driven follow-ups, wait for the visit boundary.
Invalid ownership, dependency cycles and later closure or evidence rewrites fail generation.
Omitting `ticket_completion` preserves the existing behavior. The SID example's
`source/field_completion.py` activates this mapping after `source/visit_execution.py`.

### Optional support-channel and fiber-price scenarios

The SID example's [support-channel and consumer-fiber helpers](care_fiber_scenarios.md) provide separate opt-ins for problem-contact channel selection and a monthly fiber catalogue price band. They use existing follow-up presets, conditional numeric ranges and conditional category weights. Outcomes, KPI formulas and quality controls retain their existing definitions.

### Temporal roles in generated SQL

The SQL writer receives each column's declared role alongside its type, allowed values
and description. An `end_time` is actual lifecycle closure. A `planned_end` is a plan
known in advance and may lie after the snapshot. This distinction helps questions about
upcoming renewals use scheduled dates without inventing future actual closures.
Role-free columns keep their original descriptions. Existing frozen SQL is unchanged.

### Explicit frozen-SQL revisions

`QuestionLoop.request_sql_revision(question_id, *, reason, expected_query_hash)` queues one nonholdout measurement correction for the next round. The same function is available in `evaluate.query_revisions` with a local store path as its first argument. `query_hash(question)` binds the full ordered frozen query list. [SQL revision details](sql_revisions.md) describe archival, retries, versioning and comparison attribution. The operation invokes no model and leaves prior verdicts intact.

### SID reference scenario preparation

From the repository root, run `python examples/sid_telco_template/source/reference_recipe.py --out PROJECT`. The output directory must be new or empty. Optional `--customers`, `--start`, `--end` and `--seed` arguments override the scenario's population, inclusive ISO dates and deterministic seed. The command prepares inputs without opening an engine or connection.

`examples/sid_telco_template/scenarios/reference.json` stores the recipe version, synthetic world assumptions, enabled helpers, sparse parameter overrides, effect selectors and volume overrides. An override declares the expected existing value or requires that the field is absent. Unexpected mappings, duplicate selectors and duplicate activations fail explicitly. The recipe composes monthly fiber pricing, declared care channels, actual visits, cash-backed collections and evidence-backed SLA credit posting from the shared schema. Generic drafting and other examples retain their own defaults.

The output contains `schema_spec.json`, `binding.json`, `world.json`, `scenario.json` and `recipe.json`. The receipt records the generator version and SHA-256 hashes of the scenario and three prepared inputs. Hashes use sorted-key compact JSON. The Python helper `prepare(spec=None, *, customers=None, start=None, end=None, seed=None)` returns independent specification, binding and world dictionaries. `write_project(output, **options)` writes those inputs and returns the receipt. Connection settings, generated data and evaluation configuration remain caller-supplied. See the [reference generation guide](../examples/sid_telco_template/README.md#generation) for workload assumptions and limits.


### Analytical meaning of a foreign key

A foreign key may include an optional `description` string. The SQL writer sees
this text beside the relationship. Use it to distinguish an event's direct
outcome evidence from contextual links, such as an account or an earlier
contact. Include the observation stage and measurement scale when relevant.
For example, feedback after a completed repair differs from feedback about the
initial contact. The metadata does not change reference selection, generated
rows or compiled checks. Without a description, relationship rendering stays
unchanged.

The SID source build attaches survey relationship meanings from
`care_credit.REFERENCE_DESCRIPTIONS`. Rebuilding preserves the direct ticket
link for post-resolution CSAT and the contact link for contact experience.
NPS remains a separate operator-level measurement.

## Persistent event-category preferences

`parameters.event_category_preferences` optionally models repeated choices by the
same entity. It is absent by default. Each mapping contains:

```json
{
  "table": "charging.balance_top_up",
  "column": "top_up_channel",
  "entity": "prepay_balance_id.product_id",
  "independent_share": 0.1
}
```

The entity path follows required single-column foreign keys and ends at a required
identifier or reference. The output must be a required, non-key string category
with declared values and static weights. The mapped table uses ordinary row
generation, with one primary key. Derived tables, behavior-owned tables and
self-copy follow-ups are rejected. Conditional weights and competing category
rewrites are unsupported.

A keyed entity draw selects a preferred value using the column's existing weights.
Each event uses that preference unless its independently keyed choice selects the
ordinary event draw. `independent_share` is a probability from zero to one. An
independent draw can select the preferred value again. Zero gives a stable entity
preference and one retains the ordinary event values. This bounds the switching
opportunity rather than imposing a count or a target share of observed channels.
Entity and event keys make selection independent of input order.

Selection happens after ordinary fields are drawn and before conditional values
and row finalization. Explicit presets remain authoritative. Event production and
identities retain their original draws. Other field draws remain equal when their
declarations do not depend on the selected category. Category-dependent fields
follow their declared rules and may therefore change. Final readback rejects
changed entity references or selected categories.

The SID reference scenario enables this mapping for prepaid product identity,
including multiple balance buckets on the same line. The 0.1 independent-choice
probability is a synthetic scenario assumption. The ordinary SID defaults remain
unchanged. Every SID top-up channel has the same amount range, so activation also
preserves each original top-up amount.

## Benefit application order provenance

`parameters.commercial_promotions.alteration.order` optionally maps a separate,
nullable string foreign key to the mapped order table. It records the exact
completed order that produced a managed benefit application. Omitting the mapping
preserves existing generation. Unproven ordinary applications explicitly retain a
null reference. A sampled order, campaign response or matching timestamp alone
does not establish this provenance.

The mapped alteration table must declare the order table in its existing
`completion_independent_of` setting. The benefit starts at order completion, and
its validity may continue after that order has finished. Product and other parent
bounds remain in force. Final readback checks the exact order, its owner,
completion, status and completed product item against the existing source event.

The SID example maps `originating_product_order_id` on
`commercial.product_price_alteration`. A converted campaign response can be
joined through this order to identify actual campaign attribution for a benefit.
The promotion catalog's `marketing_campaign_id` describes a catalog program and
may be null even when the purchase has campaign attribution. Keep applications
with unproven provenance distinct, and deduplicate customers and applications
before comparing promotion types. Historical receipts have different follow-up
times, so any later-cancellation comparison must state its observation window.

### Explicit arithmetic within a generated row

`binding.row_calculations` optionally maps table names to calculation lists. Each calculation
has `column`, numeric `terms` (source column to coefficient), and optional `offset`, default
zero. The output is the sum of its weighted terms and offset. Dependencies between calculated
outputs are ordered automatically. Cycles, keys, foreign keys, alternate keys, nonnumeric
inputs and nonfinite coefficients fail validation. Calculated tables may use generic generation or mapped `records` builders. A records
builder must leave every calculated output unassigned, including presets, rules, variants,
additional inputs, ranges, transforms and observation copies. Competing producers fail
validation. Concept packs, other behavior builders and derived SQL remain excluded.

```json
{"row_calculations":{"billing.bill":[
  {"column":"gross","terms":{"net":1.075}},
  {"column":"remaining","terms":{"gross":1},"cases":[
    {"where":{"state":["settled"]},"terms":{},"offset":0}
  ]}
]}}
```

A case has nonempty `where` conditions on direct string or boolean columns, its own `terms`,
and optional `offset`. A matching case replaces the base calculation. More than one matching
case is an error. Null inputs produce null only when the output permits it. Results use the
ordinary numeric casts and must satisfy declared bounds and allowed values. Generation
calculates these fields before dependent tables read them. Final readback verifies the
relationships again and rejects later conflicting changes. Omitting the mapping preserves
ordinary generation. Coefficients are explicit model decisions, not measured calibration.

`generation.binding.infer_concepts: false` disables automatic concept guesses when drafting a
binding. Explicit `concepts`, parameters and other generation defaults are still copied.
The default is true, preserving inference for existing schemas. This is useful for abstract
multi-domain schemas whose business attributes live in separate satellites.

A fixed-count root volume can set `in_window: true` to generate its records inside the
reporting period. Historical root generation remains the default. `in_window` cannot combine
with historical `age_days` on that root.

`TELCO_SYNTHETIC_DATA_CHECK_BATCH_SIZE` sets the number of checks submitted to the engine's
batch executor at once. It must be a positive integer and defaults to 40. A larger value can
keep the engine's configured SQL workers occupied across large schemas. This does not change
individual SQL or results. A failed group retains the existing individual-check fallback.

`evaluate --parallel-questions` optionally evaluates the business-question bank concurrently
with schema checks, concept checks, benchmarks and profiling. It uses the same persisted
world, question bank, SQL agent, judges and release criteria. Every stage must finish before
the report is written. A failed consistency gate still prevents release, and exceptions
still propagate. This option can reduce elapsed time on large schemas. Backends and optional
progress callbacks must support calls from multiple threads. The default remains sequential.
Phase timings measure actual execution intervals, which can overlap when enabled.

With `--phase-timings`, the question loop also prints metadata-only progress for question
generation, SQL writing, query execution, judging, query retries and final persistence.
Messages contain elapsed time and counts, without question text, SQL, results or individual
holdout details. Python callers can pass `progress=callback` to `QuestionLoop` for the same
events. Omitting the callback preserves the silent API and does not read the timing clock.
Callback errors propagate.


### Unique mapped references and root closure rates

A `records` behavior can set `reference_choices.<column>.unique: true` when the output
column is a declared single-column primary or alternate key. Choices use existing,
lifetime-compatible referenced rows without replacement. A required choice with no
unused eligible row raises an error. Suppressed records do not reserve a choice.
Unique choices cannot combine with record augmentation or choice expansion. This is a
deterministic greedy allocator, so a more restrictive population may require adjusted
reference supply or an explicit ownership mapping.

A fixed-count root volume can set `churn_share` between zero and one to override the
world's 90-day closure probability for that population. For example,
`{"rows": 650, "age_days": [2600, 3000], "churn_share": 0}` keeps the reference
population open. Omit the setting to retain the existing world policy. It cannot combine
with table `end_share`. The setting also applies to private lifetimes when a root has no
public date fields. Public closure dates still follow parent and temporal constraints.

New SQL writing rejects equality joins between demonstrably different declared entity
identities. The writer follows single-column foreign keys through direct columns,
aliases, casts, simple CTEs and subqueries. Unknown provenance is left unclassified.
The writer retries using the declared relationships. Existing frozen queries retain
their versions. Correct an identified nonholdout query explicitly with the versioned
SQL revision API, and report those outcomes separately from generated-data improvements.


### Reusing validation reads for unchanged public tables

`evaluate --query-cache PATH` optionally reuses deterministic check, benchmark and
profile SQL results. Every table's current persisted public contents and actual schema
are hashed before evaluation and verified again before its report is written. Hashes
retain nulls, row multiplicity, complete scalar values and microsecond timestamp
precision. Row order does not affect the fingerprint.

Each entry includes the exact SQL, all referenced table fingerprints, the SQL dialect,
reader operation and Spark version. Changed inputs rerun the query. Unknown tables,
unknown or session-dependent functions, SQL parameters and tables over 100,000 rows
bypass reuse. Errors and incomplete batches are never cached. A public-table change
during evaluation aborts report publication and commits no new entries.

Business-question SQL execution and all judges run through their original readers each
round. Checks, detector thresholds, benchmark ranges, judges and release criteria remain
active. The report adds `query_cache` execution counts and snapshot verification evidence.
Omit the flag or use a new empty path to execute every validation query afresh. Cache
files contain measurement results and belong outside the framework repository. Use a
private project directory under the same access controls as the evaluated data.


### Retrying incomplete schema context

On a large schema, a no-SQL answer receives a bounded retry with expanded
relevant definitions. Explicitly named table definitions take priority over generic
word matches. A complete small schema retains the existing no-SQL decision.
Retry prompts require declared columns and allow an unanswerable result.

While the loop is idle, use
`evaluate.query_revisions.request_context_retry(store, question_id, reason=...,
expected_query_hash=...)` to retry an existing nonholdout no-SQL decision after
confirming a context retrieval defect. It requires `sql_status=unanswerable` and
no executable queries. The original decision is archived, the question and its
expectation are unchanged, and resulting gains are recorded as query corrections.
Holdouts cannot use this API. The executable-query revision API remains separate.


### Normalized cash receipts and bill balances

Optional `binding.bill_cashflow` generates payments, applications and allocation
associations from actual bills. It is intended for schemas where payment ownership
and bill ownership use distinct account identities linked through a common party.
Omit it to retain ordinary generation.

The mapping has seven objects. Every `table` names a declared table. `bill` maps
`account`, `issued`, `due`, `net`, `total`, `remaining`, `state` and `method`, plus
allowed state values `paid`, `partial` and `unpaid`. `payment` maps `time`, `status`,
`amount`, `tax`, `total` and `method`, plus its allowed `completed` status value.
`application` maps its `payment` reference and `amount`. `allocation` maps its
`bill` and `application` references. `method` names the existing method table.

`ownership` names `bill_links`, its `bill_account` and `bill_party` references,
and `account_links`, its `account` and `account_party` references. The two party
references must identify the same declared entity. `payment_account` names the
payment column that references the inventory account. A missing owner match fails
instead of equating unrelated keys.

`policy` requires `on_time_share`, `late_share`, `partial_share`,
`partial_balance_share`, `on_time_days` and `late_days`. Shares are finite fractions,
the first two sum to at most one, and day ranges are ordered whole days. Late delays
are positive. Payer tendencies are keyed by account. Partial balances are strictly
between zero and the bill total. Receipts after the world snapshot are absent.
The remaining balance and bill state reflect only actual generated receipts.
Dates must be TIMESTAMP, money DECIMAL or DOUBLE, and entity keys single-column.
Output tables cannot have competing producers or calculated output fields.
The complete mapping is shown in the multi-domain reference binding.

### Events with separate ownership associations

Optional `binding.association_events` is a list of causal event mappings. Each has
`source`, `target`, `share` and an ordered nonnegative `after_hours` range.
Each side maps an event `table`, its TIMESTAMP lifecycle `time`, an association
`links` table, that association's `event` and `owner` references, and an `owner_key`
foreign key on the referenced owner wrapper. Source and target owner keys must
reference the same identity. Events need single-column primary keys.

An eligible source can add a target event after its source time. The target retains
the same identity through its own declared wrapper. Independent ordinary target
events remain. Events after the snapshot are omitted. Each causal source must have
one unambiguous identity and an effective target wrapper. Ambiguity fails generation.
The target event uses ordinary root generation without required references or a
competing event producer. Its association retains the ordinary one-link-per-event
records behavior. Final validation verifies the source time, target time and both
ownership paths. All causal receipt metadata stays private.


### Reference weights through ownership associations

Optional `binding.associated_reference_weights` selects a reference using actual
owner identities reached through a separate association table. Each entry maps
`table`, its reference `column`, the referenced table's string label `value`,
`context`, subtype `groups` and label `weights`. One mapping per output table is
supported. Omit it to retain ordinary reference selection.

`context` maps the output's owner-reference `column`, an `association` table,
that association's `owner` reference to the same owner entity, and an `identity`
path such as `customer_id.engaged_party_id`. Each path hop must be a declared
single-column primary-key reference. The output's volume must explicitly use the
context owner as `per`, with the context reference as `via`.

`groups` maps cohort labels to shared-key subtype tables on that identity. `weights`
must provide a nonnegative, finite label-to-weight dictionary for each cohort and
for `mixed` and `unknown` ownership. Each dictionary needs a positive total.
These are scenario preferences, not guaranteed population shares. Only existing,
lifetime-compatible referenced rows can be chosen. A missing supply fails.
Final readback verifies both the ownership classification and selected reference.
See the multi-domain reference binding for a complete example.


### Distinct record references

A records behavior's `reference_choices.<column>.without_replacement` boolean
reserves each selected reference at most once across that output table. It expresses
a generation policy without adding a schema uniqueness constraint. The default is
`false`, preserving ordinary sampling. Eligibility, match filters and lifetimes
still apply. A suppressed row does not consume a reservation. If a required choice
has no unused eligible reference, generation fails. Optional choices follow the
ordinary missing-reference behavior. Augmentation and expanded choices are not
supported with this option. The existing `unique` option retains its requirement
for a declared primary or alternate key.


### Monthly portfolio billing

Optional `binding.portfolio_billing` creates monthly bills and product charge lines
through the ownership mappings in `bill_cashflow`. Omit it to retain ordinary
bill generation. Each billing account must have one declared owner. Inventory and
billing account keys stay distinct. Only that owner's live products are charged.

The mapping requires `product` (`table`, `account`), `price` (`links`, `product`,
`amount_path`), `line`, `bill_period` and `tax_rate`. `price.links` is the declared
product-to-price association. `amount_path` follows its declared foreign keys to
a numeric recurring price, such as
`product_price_id.product_offering_price_id.price_value`. Map monthly recurring
prices only. This behavior does not distinguish one-time charges or prorate a
partial service month.

`product.start` and `product.end` optionally map public activation and retirement
columns of type DATE or TIMESTAMP. With `start`, a product is chargeable only
after its nonnull activation date. A null mapped end remains open. These public
boundaries apply in addition to its generated lifetime. Map activation when a
product can be created before service starts.

`line` maps `table`, `bill`, `account`, `product`, `time`, `net`, `total`, `billed`
and `period`. The bill and product must have single-column keys. References must
identify the exact declared entity. Times are TIMESTAMP, amounts are DECIMAL or
DOUBLE, the billed flag is BOOLEAN and period outputs are strings. `bill_period`
names the bill's period column. Periods are compact UTC JSON objects containing
`startDateTime` and `endDateTime` for the calendar month. Column constraints must
allow those actual values. `tax_rate` is a finite fraction between zero and one.

An account has a stable keyed billing day from 1 through 28. Bill dates stay
inside the generation window and account lifetime. No bill is created without a
positive charge from a live product. Each product's associated recurring price
components form one charge line. Tax rounds per line to cents and the bill equals
the sum of its actual net and gross lines. The schema's existing due-date settings
remain active. `bill_cashflow` then derives receipts and remaining balances from
those totals and the world snapshot.

The behavior owns bill and charge-line generation, so its output tables cannot
have another concept or behavior producer. Calculations cannot assign the same
output fields. Supporting source tables precede bill generation. Missing prices
fail instead of producing random charges. Final validation checks the original
plans, public account ownership, current product prices, product lifetimes and
exact cent conservation. The complete normalized mapping appears in the
multi-domain reference example.

### Components owned through an association

Optional `binding.association_children` produces exactly one component for each
eligible parent and its exact two-column ownership association. Use this when the
component has no direct foreign key to its owner. Omission preserves normal generation.
Each mapping requires `parent`, `table` (component), `association`, `parent_column`,
`child_column`, `after_hours` (nonnegative ordered bounds), `where` (direct parent
column to nonempty literal list), `preset` and `references`. Parent and component
require single-column keys. The association consists of its two declared foreign-key
columns and uses them as its composite primary key.

`references` maps a component foreign-key column to
`{"table":"catalog.offering","where":{"kind":["hardware"]},"distinct":false}`.
Reference tables require single keys and must retain the declared FK identity.
Candidates must exist at the generated time. `distinct:true` reserves each selected
reference once within the mapping. Missing required supply fails generation. Nullable
unmapped foreign keys are explicitly null. Do not combine an output table with another
concept, record behavior, derived-table producer or row calculation.

The component is scheduled after its parent by `after_hours`. Parents outside `where`
and times beyond the parent's lifetime or snapshot produce no component. Every admitted
parent must produce exactly one component and one association. Generation validates
original ownership, selected references and assigned values after finalization. An
undated component acquires no public timestamp. Its owning parent's public timestamp
provides chronological context through the association.

### Record counts from parent evidence

A `records` behavior may set `repeat_from` to an integer column path on its
parent, such as `"repeat_from":"affected_number_of_services"`. It emits that many
copies of each configured variant for each eligible parent. Paths follow declared
single-column foreign keys. Counts must resolve to integers from zero through 1000.
Missing, fractional, negative or excessive values fail explicitly. Zero emits no
records. `repeat_from` cannot combine with `repeat` or `expand_choice`. Reference
eligibility and required-evidence rules still apply to every copy. Omission retains
the default one record or the existing constant `repeat` behavior.


### Follow-ups through normalized account ownership

Optional `binding.associated_followups` generates causal target events when source
ownership and target-account ownership live in separate associations. Each mapping
contains `source`, `target`, `bridge`, `share` and `after_hours`:

```json
{
  "source": {"table":"sales.quote", "time":"issued_at",
    "association":"sales.quote_party", "event":"quote_id", "identity":"role_id.party_id"},
  "target": {"table":"sales.orders", "time":"created_at", "column":"account_id",
    "association":"billing.account_party", "owner":"account_id", "identity":"role_id.party_id"},
  "bridge": {"table":"sales.order_quote", "source":"quote_id", "target":"order_id"},
  "share":0.45, "after_hours":[24,120]
}
```

Both identity paths follow declared single-column primary-key references and must
resolve to the same entity. Each source and account must have one unambiguous
party. Ownership evidence must be effective at the source or target event time.
Assignments to different parties require a separate temporal ownership model
and are rejected by this mapping.

Source and target events have single keys and lifecycle TIMESTAMP clocks. The
target's account column retains its exact declared account key. The bridge has
only its two declared event foreign keys, together forming the primary key. Its
ordinary volume must be zero. The behavior generates one bridge row for every
causal target and preserves the original source identity. Independent base
target events can coexist. Other behavior or derived-table producers cannot own
the same target or bridge.

`share` is an illustrative conversion probability between zero and one. Delays
are finite nonnegative ordered hours. Draws use stable source keys. Events after
the snapshot are omitted. Missing effective accounts or ambiguous ownership
fail generation rather than selecting another party's account.

Optional `identity_aliases` maps an abstract identity table to an explicit
specialization. The specialization's primary key must also be a declared foreign
key to the abstract table's primary key. Path resolution then reads that exact
same-key specialization. This supports normalized role attributes without
comparing unrelated identifiers.

Optional `source_outcome` maps `status`, `converted` and `time`. For selected
conversions within the snapshot, the source receives its declared converted
status and actual end TIMESTAMP at the target creation time. This is planned
before dependent ownership associations are generated. Omission preserves
ordinary source outcomes. Final validation checks the original conversion
clock, source outcome, effective shared ownership and exact bridge membership.
The complete mapping appears in the ODA multi-domain reference example.

### Attached inventory records

Optional `binding.record_attachments` generates an additional inventory record
from an actual parent record in the same table. Each mapping declares `table`,
its account or owner foreign key `owner`, the public activation timestamp `time`,
the public retirement timestamp `end`, a `bridge` and nonempty `rules`.
The bridge maps `table`, `parent` and `child`. Its only columns must be the two
inventory foreign keys, together forming its primary key. Set its ordinary row
volume to zero and remove any other bridge producer.

Each rule contains `where` (direct source-column value lists), `share` (zero to
one), `after_hours` (nonnegative ordered bounds) and `preset` (component fields).
Sources cannot match multiple rules. Component generation is not recursive.
The component receives a new keyed identity, keeps the actual owner's key, starts
after activation and shares the parent's retirement. Actual references must exist
and cover its lifetime. Presets cannot replace the primary key, owner or dates.
The bridge retains the original source and component identities. Final readback
requires those exact links, fields, ownership and lifetimes.

The ODA example uses this mechanism for mobile roaming and fixed security add-ons.
Its 32% mobile and 18% fixed attachment probabilities and one-to-thirty-day delays
are illustrative assumptions. Omission or an empty list retains ordinary output.

### References through shared ownership

`binding.associated_references` optionally fills a foreign key through a shared
identity in two normalized association tables. It keeps inventory and billing
account keys distinct. Each configured output requires an existing preset context reference or the exact
ordinary generation anchor, plus one unambiguous effective owner. Missing supply raises an
error rather than selecting another customer's record.

```json
{
  "associated_references": [{
    "table": "sales.item",
    "column": "billing_account_id",
    "context": {
      "path": "product_id.account_id",
      "association": "inventory.account_owner",
      "owner": "account_id",
      "identity": "party_id"
    },
    "reference": {
      "association": "billing.account_owner",
      "owner": "account_id",
      "identity": "party_id"
    },
    "coverage": "record"
  }]
}
```

Paths follow declared single-column primary-key foreign keys. Both `identity`
columns must reference the same table and key. `coverage: "instant"` requires
ownership and reference availability at the planned start. `"record"` also
requires them throughout the planned record lifetime. `"undated"` resolves identity
only and is permitted when the output, both ownership associations and both
account entities have no declared lifecycle clocks. Ingestion timestamps do not
establish account activation. When inherited records reference such undated
entities, declare those entities in the records `historical_references` list so
generation does not turn an ingestion time into a relationship start. Selection is keyed and
deterministic. The output may have a null preset but cannot share an explicit
value or reference producer. Final validation verifies the original context,
selected reference and effective common owner. Omitting the option preserves
ordinary generation.

With `lifetime_ownership` records, only `coverage: "undated"` is supported.
The resolver preselects the actual reference before lifetime planning. The owned
record then retains the same identity and effective-lifetime checks as every
other preselected reference. Dated ownership resolution cannot be combined with
that planner and is rejected before generation.


Independent `associated_followups` source streams may append events to the same
target table when each has its own source-to-target bridge. Every event retains
one original source and owner. Bridges cannot be shared or used as target event
tables. Ordinary target rows and each source stream retain their own deterministic
random keys.


A stream may set `where` to direct source-column filters with nonempty literal
lists. Only matching opportunities can convert. `on_missing_account` defaults
to `"error"`. The optional `"skip"` leaves an opportunity unconverted when its
customer has no effective target account. Generation diagnostics report these
omissions under `associated_followups.skipped_missing_accounts`, by stream index.
A stream with `source_outcome` cannot skip missing accounts or filter the fields
that outcome updates, so source conversion status cannot claim an absent sale.


### Optional mapped-record admission and reference weights

A `records` behavior may set `share` to a finite probability from zero to one.
The keyed draw admits or omits a parent before emitting its repeats and variants.
It does not change source records. Omission and `share: 1` retain the original
output. Additional input streams keep separate admission keys.

A `reference_choices` entry may set `weights: {"path": "name", "values":
{"phone": 0.5, "online": 0.4, "store": 0.1}}`. The path follows declared
references to a string column. Values are finite nonnegative relative weights
with at least one positive value. An unlisted candidate has zero weight. Owner,
category, effective-date and uniqueness filters still apply before selection.
No positive eligible supply raises an error. Omitting weights retains ordinary
selection and keyed values.


Explicit `catalog_entries` represent reusable definitions when selected through optional
foreign keys. They retain ordinary lifetime eligibility even if the table name contains an
event word such as `ticket`. Ordinary optional event references retain their recent,
related-event selection policy. Omitting catalog entries preserves that behavior.


### Additional generation options

`intake-ddl --preserve-checks` retains complete source CHECK predicates as approved
hard SQL rules. The Python equivalent is `spec_from_ddl(..., preserve_checks=True)`.
Predicates retain SQL NULL semantics and are translated to Spark SQL.

Direct `match` effects accept JSON boolean and numeric outputs. Values retain their
physical types and must fit the declared bounds, allowed values and integer ranges.

`start_order.via` routes an inventory source through declared foreign keys to the
order parent. `source_paths` and `parent_paths` copy typed source and parent values.
`where` filters sources by direct columns or foreign-key paths. A copied lifecycle
end supplies the completion boundary. Root orders can use `source_paths` without
`via`. `records.exclude_start_orders: true` excludes those acquisition orders from
ordinary record generation.

A record reference can use `reference_choices.<column>.ownership_match` to resolve
ownership through association tables:

```json
{"ownership_match": {
  "parent": {"path": "billing_account_id", "association": "billing.owners",
             "owner": "billing_account_id", "identity": "party_id"},
  "candidate": {"path": "account_id", "association": "inventory.owners",
                "owner": "account_id", "identity": "party_id"},
  "coverage": "instant"
}}
```

Declare the path and association tables in `needs`. Both sides must reach the same
identity key. `instant` checks ownership at admission; `record` covers the inherited
lifetime. This option uses one ordinary records input. References selected with
`lifetime_ownership` must share a valid admission instant with their parent.

A demand-backed inventory mapping can declare `end` to copy the demand's nullable
lifecycle end into each dedicated instance.

A table's `lifecycle_states` declares exact completion and abandonment statuses,
for example `{"done": ["accepted"], "abandoned": ["rejected", "cancelled"]}`.
The lists must be disjoint and use the table's allowed status values.

`binding.encoded_temporals` maps table names to objects with `column`, `format`,
`start` and optional `end`. Source dates belong to the same row. `iso8601` emits a
UTC timestamp; `time_period` emits JSON with `startDateTime` and `endDateTime`.
Default postal, authorization and tracking codes use deterministic digit strings.

`binding.contained_references` creates a distinct identity wrapper per parent
event. Each entry maps `parent`, wrapper `table`, association `links`,
`parent_column`, `reference_column` and `identity_column`. Its `context` supplies
an owner `path`, ownership `association`, `owner` column and `identity` path.
Additional wrapper fields use explicit string or null `preset` values.

An event records behavior can declare `processing` with status `state`, timestamp
`updated`, duration `hours: [low, high]`, and `pending` and `completed` states.
`fields.start` provides creation time. Use this for records without a public
completion column and put the parent in `historical_references`.
Reference choices also honor their table's `historical_references` when no explicit
effective interval is supplied.

`records.repeat_range: [low, high]` draws an inclusive count per parent. Bounds are
integers from zero to 1,000. It replaces `repeat` or `repeat_from` and uses ordinary
reference eligibility for each generated row.
`records.parent_has: {"table": "sales.order_item", "column": "order_id"}` requires
an actual parent association. Declare that table in `needs`.

Optional `bill_cashflow.payer_signal` maps a generated numeric baseline to payment
probabilities. `context` names an ownership `association`, account `owner` column
and `identity` path. `source` names an `association`, `identity` path and numeric
`value` path. `bands` contains increasing inclusive `maximum` values,
`on_time_share` and `late_share`. Both sides resolve the same identity. Missing
signals use the ordinary policy. The scale and probabilities are workload inputs.

A generic parent-based volume can set `churn_share`, for example
`{"per":"inventory.account","via":["account_id"],"total":1000,"churn_share":0.04}`.
This gives each admitted child a 4% independent closure probability per 90 active
days, bounded by its referenced lifetimes and snapshot. Required parent closures
still apply. Use generic generation with nullable public lifecycle ends and no
competing `end_share`, `expiry` or `durations` policy.
