# SID telco template

A SID-aligned model for a convergent US operator with mobile, broadband, fixed voice and business connectivity. Customer holdings connect to physical and logical network inventory, care, field work, charging, revenue assurance and simulated autonomous operations.

The model contains 16 schemas, 199 tables and 1,556 columns. It covers the 127 reference entities listed in [schema_coverage.json](schema_coverage.json), plus supporting catalogues, source records, histories and analytical summaries. SID and TM Forum API names guide the model. This example does not claim formal SID certification.

| File | Contents |
|---|---|
| `data_model.html` | Interactive model overview and every table, column, key and allowed value |
| `schema.databricks.sql` | Unity Catalog DDL with comments, informational keys, clustering and Delta constraints |
| `schema.sql` | Equivalent DDL for framework intake |
| `schema_spec.json` | Generated specification, column settings and optional generation defaults |
| `description.md` | Operator context for the realism judges |
| `source/model.py` | Base table definitions, assembled with the domain modules |
| `source/full_schema.py` | Namespace mapping and assembly of the complete model |
| `source/network_inventory.py`, `source/business_projections.py`, `source/autonomous_operations.py`, `source/source_observations.py` | Physical inventory, business projections, autonomous operations and source observations |
| `source/campaign_eligibility.py` | Customer relationship context for campaign contacts at their original event time |
| `text2sql/campaign_eligibility_audit.py` | Public event-time eligibility, conversion provenance and observed audience audit |
| `source/commercial_integrity.py` | Contract settlement accounts and requested fixed-service offering context |
| `source/agreement_terms.py` | Current contractual terms and scheduled expiry, separate from actual closure |
| `text2sql/commercial_integrity_audit.py` | Independent ownership, currency, public-date and qualification catalogue audit |
| `schema_coverage.json` | Table-by-table coverage of the 127 named reference entities |
| `source/spec_settings.json` | Column roles, distributions and other specification settings |
| `source/generation.json` | Mapped business behaviors, effects and default volumes |
| `text2sql/suite.json` | 22 SQL correctness questions with counting definitions, paraphrases and reference SQL |
| `text2sql/oracle.py` | Independent Python expected-answer calculations |

The schemas are `commercial`, `service`, `network`, `operations`, `usage`, `charging`, `billing`, `revenue_assurance`, `analytics`, `intent`, `policy`, `automation`, `ai`, `agentic`, `knowledge` and `reference`.

Commercial tables retain party, customer, account, product, agreement, sales and supplier relationships. Service tables provide the CFS/RFS foundation, a shared service identity, directed dependencies, activation and quality. Network tables describe site-to-card physical containment, LTE and NR inventory, fixed access, transport circuits and network cloud workloads. Operations connects alarms and incidents to care, root causes, problems and actual field attendance.

Canonical usage and its session, call, message and roaming details project the existing source events. Charging and revenue assurance retain their links to tariffs, bill items and reconciliation. Derived tables preserve source identities rather than creating independent copies with unrelated values. The prepaid ledger includes an explicitly identified inferred opening entry because earlier debits are outside the generated event window.

Intent, policy, automation, AI, agent and knowledge tables describe recorded simulations. Decisions reference the applicable policy and incident. Model versions, predictions and recommendations connect to the action evidence. Failed actions can lead to a supervisor handover. These records support analytical testing and do not execute network changes or represent a trained operational model.

`source/namespace.json` records the explicit migration from the earlier domain names. Entity keys remain stable in structure, but table names and the larger dependency graph have changed. Existing consuming projects must migrate their schema, mappings and SQL together. Generated rows should be rebuilt and evaluated when adopting the new model.

## Generation

Prepare the complete reference scenario from the repository root:

```bash
python examples/sid_telco_template/source/reference_recipe.py --out /path/to/new-project
```

The command writes `schema_spec.json`, `binding.json`, `world.json`, the scenario assumptions and a hash receipt into a new or empty project directory. It enables the declared care-channel mix, monthly consumer-fiber pricing, actual field execution, cash-backed collections and explicit SLA credit posting. [The scenario manifest](scenarios/reference.json) also declares the business, payment and background commercial workload settings. Optional `--customers`, `--start`, `--end` and `--seed` arguments change the sample dimensions. Customer-ratio volumes scale with the requested population. Other event means describe the configured window and need review when its duration changes.

Use those project inputs with the normal `generate` and `evaluate` commands, supplying the desired engine and connection separately. Generic `draft-world` remains available for a custom scenario and copies the shared schema defaults without these reference activations. Foundational service specifications predate the customer's modeled history. Inputs, generated data, workspace configuration and evaluation results belong outside this repository.

The reference scenario assumes 40 geographic areas and a small convergent network footprint. The recipe targets 80 sites, 160 access nodes, 60 supplier partners, 12 technicians and 75 resource specifications. Eligible supplier relationships determine the generated partner count. Each area receives two fiber access nodes, one DSL node and one Ethernet node. Site containment, physical equipment, ports, interfaces and cloud workloads follow their parent inventory. Customer holdings scale separately. Adjust the inventory recipe and incident rate together when modeling a different operator. Supplier relationships use a synthetic 50:1 organization-to-individual propensity before partner categories are sampled. This gives organization-only categories a suitable source population while retaining the existing partner-category weights. Organization quotes select business sales, online and telesales with relative weights 70:20:10. These are scenario assumptions, not measured operator rates or guaranteed outcome quotas.

Business account counts use a synthetic base count parameter of 1.2 per customer. The existing count sampler scales that parameter by 2 for small business, 4 for enterprise and 3 for government. Consumer and wholesale parameters stay unchanged. These factors illustrate separate department or site accounts and are not measured operator rates or guaranteed account totals. Account relationships stay within the same customer, select an earlier account and require that account to cover the full child-account lifetime. More organizational accounts allow a parent or payer to serve several child accounts. The relationship labels do not implement consolidated billing or payment allocation across those accounts.

The reference sampling scenario uses 1,000 customers, seed 5 and January 1 through March 31, 2026, with `churn_share=0.035`, `history_years=6.0` and `net_growth_share=0.015`. Churn and growth are base shares per 90 days. These are synthetic sampling assumptions, not measured operator rates. The preparation command applies them explicitly.

Fixed-service performance retains an assumed eight-percent background throughput
impairment share. Availability, latency and drop-rate impairment require a recorded
same-service incident impact overlapping the day. Healthy latency is assumed to be 8 ms,
below the existing 10–50 ms latency promises. These are synthetic measurement assumptions,
not measured operator statistics. SLA breaches and credit accruals continue to use the
observed quality evidence and the existing contract targets, billed basis and caps.

The default recipe provides:

- Explicit product families for mobile, fiber, DSL, fixed wireless, fixed voice and business access. Service realization and routine plan changes stay within a compatible family. Advertised characteristics and tariffs use the same price-ranked family tiers. Account classifications follow the owning customer's segment.
- Effective-dated offering, premises, equipment and access-node history. Fiber, DSL and fixed-wireless realizations follow the service's effective location, including market changes. A configured ten-percent fiber cohort has two simultaneous compatible resource-facing realizations with distinct access anchors. This does not establish protected physical routes. Dedicated internet and Ethernet realizations have no geographic constraint. Serialized equipment assignments are exclusive, with reuse permitted after release. Inventory supplies every active eligible fixed service. Mobile serving associations change during the day, favor the home area and wider region, and retain an explicit travel share. Mobile usage references the cell serving the event at its timestamp.
- Resource catalogues cover each modeled inventory family. Explicit resource-facing service specifications cover all nine service types alongside the sampled catalog. Five explicit customer-facing specifications cover the fixed-service families. Customer-facing services and product-to-service specification mappings use customer-facing specifications. Hardware characteristic defaults follow the selected model. CPE specifications match their equipment type, SIM profiles match physical SIM or eSIM specifications, and replacement events require both an old and a distinct new asset owned by the same customer. Customers without eligible inventory do not borrow another customer's assets. Equipment procurement matches supplier categories, equipment quantities and category-specific purchase prices. Supplier settlement transaction counts scale with the customer sample.
- Each partner agreement names a settlement account owned by the same partner and carries that account's currency. Settlements use the agreement's designated account. Public account effective dates cover the agreement and settlement periods. Settlement periods contain 1–31 inclusive calendar days within those public dates and need not be complete calendar months. They describe coverage. The calculated, invoiced, disputed and paid stages are sampled independently of the reporting-period end. One default account is generated per partner. Multiple settlement currencies for one partner require additional accounts and explicit contract selection rules.
- An address qualification records the requested product specification, a fixed-service plan for that product, its exact product-to-service catalogue mapping and the mapped customer-facing specification with the same service family. All three catalogue entities must be effective at the check time. It can concern a prospect without installed service. Unqualified checks have no attainable download speed. The default synthetic workload targets a mean of 2.4 address qualification opportunities per customer over the configured generation window. Opportunities are allocated across eligible fixed product specifications, with addresses selected independently of installed service. Counts vary with native sampling. Requests are suppressed when required references are unavailable. Fixed-family offerings are plans, and their catalogue mappings use active customer-facing specifications. Qualification outcomes and speed samples are scenario inputs. They do not establish measured network footprint or geographic serviceability.
- Each alarm references either a radio cell or a fixed-access node. It reaches services through active fixed dependencies or mobile associations. Outages and degradation create distinct service problems, related care contacts, tickets and repair work. A ticket can continue after its initiating conversation has ended. Selected service cancellations have preceding care conversations. Installation work references the service and its premises. Appointments distinguish bookings from arrivals and include cancelled, failed and repeat visits.
- Device purchases use one-time catalogue prices. Physical devices belong to compatible mobile or device holdings, and SIM profiles reference device inventory. Financed purchases generate a monthly schedule tied to their asset, product and billing account. Each installment bill item references its payment plan. A financed purchase does not also incur an upfront retail charge. The final installment settles cent rounding, and early termination bills the remaining principal when a statement covers that period.
- Sales channels serve unrelated customer parties even when linked to a vendor's party. Accepted quotes can create orders for the same customer and channel. Completed service-order modifications can create equipment work, resolved conversations can produce linked satisfaction surveys, and selected completed orders carry campaign conversion records. Repeat quotes and in-window campaign responses support funnel analysis.
- Campaign contacts record the customer relationship eligible at `responded_at`. Retention and upsell need an effective same-party relationship matching the declared target segment. Win-back needs a previously closed matching relationship. Acquisition and awareness can concern prospects, with null customer context when no effective relationship exists. A completed order fixes the conversion's customer context. Unsupported contacts are suppressed without moving their timestamps. Repeated contacts remain valid. A contact or outcome row is not a linked exposure-to-response cohort, so row counts alone do not establish a conversion rate.
- A tariff calculation for each available canonical usage record. Demand varies with the sold allowance before rating. Monthly allowances are consumed chronologically by product and category. Rejected records consume no allowance. Roaming can arrive later. Positive charges aggregate into bill items with record-level allocations.
- Reconciliation that distinguishes included usage, zero charges, billed usage, billing still pending and missing charges after a deadline. The example deliberately omits a configurable share of eligible bill items to exercise revenue assurance.
- Broadband measurements compared with the tier sold on that day, with dated equipment and premises context. Network impacts increase the likelihood of impaired measurements.
- Sites, buildings, rooms, racks, chassis, shelves, slots and cards. Network-facing ports cover access, routing, switching and server chassis. Interfaces and circuit endpoints reference those physical ports. LTE/NR cell subtypes retain their serving-cell identities. Fixed-access subtypes retain actual node and premises-equipment identities. Each assigned ONT's current splitter follows its service's active resource-facing access dependency. Spare ONTs have no current attachment. The ONT inventory interval retains the equipment start, while `connected_at` records creation of the current optical attachment. Network functions, virtual machines and containers reference their hosting inventory and capacity.
- Intent targets, policy decisions, simulated automation workflows, model evidence, agent tasks and knowledge provenance. Congestion policies allow observation, recommendations or simulated execution. Only execution policies authorize actions, and actions must match the allowed action. Successful execution does not guarantee the intent target was met.

A 31-day usage lookback supplies closed-period usage for opening bills. Ordinary sessions and cell-event bursts cover that prior period. Dated mobile associations cover the same lookback. The configured reporting window stays unchanged, so reporting queries should filter their intended dates.

These defaults demonstrate the scenarios. Calibrate them against the customer workload before relying on their rates. Assumptions include a calendar-month allowance, USD charging, synthetic sampling rates, zero-interest device financing with 24-, 30- or 36-month terms, a 35-day post-month billing deadline and a 2.5% omission probability per eligible aggregated usage item. The tariff's sold speed is the measurement reference. Fit rates, prices, service mix and thresholds to the operator, then run the existing consistency and realism loop. Sampling canonical usage changes billed totals and must be considered when comparing with real-world volumes.

The sample recipe selects an 8% quarterly opportunity for compatible plan changes. Its roaming scenario assumes an 8% base customer traveler probability per reporting window, multiplied by 1.5 for small business, government and wholesale and by 2.0 for enterprise. Each selected customer has one shared trip lasting 3–12 days. Eligible mobile services generate a mean of five partner-network records within that trip, with a Poisson-lognormal spread of 2.0 and the existing segment event-rate factors. Customer, product and service lifetimes bound the dates and mapped call duration in seconds. Care uses actual roaming-event dates for its existing contact uplift. These traveler probabilities, durations and event rates are illustrative synthetic assumptions, not measured operator statistics or outcome quotas. Daily download and upload ranges depend on access family. The ordinary CPE spare-stock target is 1.6 assets per customer, weighted toward routers for DSL and business access. Demand-backed stock adds one compatible unit at each required fixed-service start, including historical starts. These are generation decisions rather than measured operator rates. Pre-closure care uses the ordinary channel distribution. Fixed-access service problems have a 25% chance of generating a linked care interaction. Mobile and fixed-voice problems use 15%. These are explicit scenario settings, not measured customer response rates. The lower mobile and fixed-voice share represents fewer contacts per detected problem than fixed access. Contacts follow the actual affected service and problem time. Ticket creation and dispatch are separate stages, so not every problem leads to a visit.

The commercial promotion scenario uses actual activations and more expensive,
comparable offering-history transitions. Completed add/modify orders create bounded
price alterations, and bills use the same benefit dates and values. Consumer
acquisition assumes a 35% per-event acceptance probability for a free first month.
Consumer upgrades assume 20% acceptance of a 20% discount for three months. Separate
negotiated business concessions assume 25% acceptance of a 10% discount for twelve
months and reference a separate public negotiated-concession program. These are illustrative commercial
assumptions. Recipient shares and monthly counts are outputs. Historical benefits
can expire before the reporting window. The option preserves the existing
recurring-charge, tax and payment reconciliation semantics.

Incident exposure can cause contacts, problems and repair work in this recipe. Customer and service churn are sampled separately, so an outage does not causally change the later churn probability. A calibrated outage-to-churn model requires an additional longitudinal scenario.

Repeat support contacts can create new tickets for the same customer. Reopening a resolved ticket under the same ticket identifier requires a separate state-transition workflow.

The financing recipe assumes earlier installments were paid as scheduled. `paid_off` reflects scheduled maturity. It does not calculate loan delinquency from payment receipts. Payment arrangements and trade-ins need separate generation rules. Device-offering principal uses an effective catalogue price. Asset-level financing attached to a mobile holding uses its configured financed-amount range.

Source imperfections are optional. In `binding.json`, change the `observations` behavior's `duplicate_share` and `max_delay_hours` to exercise duplicate and out-of-order arrivals. Deliveries retain a canonical usage key and do not create extra charges. Mobile rating waits for the first processed delivery. Undelivered events remain unrated at the snapshot. The example also includes alarm and ticket-lifecycle delivery envelopes. Alarm correlation records identify primary, related and suppressed same-resource/cause notifications within ten-minute windows. Canonical events retain their original identities. Other usage source families have configurable mediation delay in their rating-source mappings.

The framework remains schema-agnostic. Other schemas need their own mappings. Omitting `generation`, `behaviors` and `temporal_references` uses the generic generation path. Shared relationship and lifecycle corrections still apply, so older recipes can produce different row counts when required related records are unavailable. This example enables the extensions to demonstrate them. To omit an optional domain from a schema, remove its tables and the associated behavior, effect, volume and benchmark mappings together.

## Scheduled agreement expiry

`commercial.agreement.current_term_start_date` and `scheduled_end_date` describe a
known current term. `end_date` retains actual closure. The recipe models automatic
renewal as a standing policy established at inception. Calendar anniversaries
execute only when reached by the snapshot. Nonrenewing agreements beyond their
initial term keep unknown current-term dates. Missing signature or term evidence
also leaves these fields null. Use `scheduled_end_date` for planned-expiry analysis.
Historical changes to renewal policy require their own dated events.

## Customer identity model

The reference model assigns party-kind weights of 82 percent individual and 18 percent
organization. These are synthetic population decisions. The generator uses its existing
declarative root-weight allocation. They do not describe a measured customer population.

Individuals are eligible for consumer and small-business segments with relative weights
75:7. Organizations are eligible for small-business, enterprise, government and wholesale
segments with weights 10:8/3:8/3:8/3. Individual small businesses represent sole proprietors.
If customer selection reflects the party mix, these choices imply expected customer shares
of 75 percent consumer, 17 percent small business and 8 percent combined enterprise,
government and wholesale. Role selection and temporal eligibility can change realized
shares. The recipe applies no customer balancing pass or outcome quota.

Each customer reserves a distinct customer role on its existing party before other role
consumers run. A uniquely compatible role is reused when it covers the full relationship.
Otherwise an additional customer role is generated. Existing roles, customer keys, underlying
parties and completed private business-date plans are preserved. Added roles expand the
initial role population. Date-only customer starts retain calendar-day precision, with
same-day creation uncertainty reported. Public end coverage remains exact.

`text2sql/customer_identity_audit.py` checks public ownership, role kinds, full coverage,
segment eligibility and realized distributions. An optional reservation-free comparison
also verifies source-row preservation and customer business dates. Changes to segment
weights can affect normal segment-dependent churn in newly generated worlds.

## Partner identity eligibility

Device manufacturers, network vendors, roaming operators, interconnect carriers and
MVNOs require organization parties. Authorized dealers and field contractors can be
organizations or individual sole proprietors. The partner type uses conditional weights
through `party_id.party_type`, retaining the existing positive relative weights within
each eligible set. These are synthetic model choices and do not guarantee global shares.

The rule preserves existing party references and ordinary business dates. One party can
have multiple partner records. It adds no identity uniqueness requirement and changes no
customer roles. Party supply can limit the partner types represented in a sample.

`text2sql/partner_identity_audit.py` checks public partner and party types, reports the
available and referenced organization contexts, and follows settlement accounts,
agreements and settlements to their counterparties. Missing organization-only types are
reported as limited sample coverage. They do not trigger invented parties or type quotas.

## SQL correctness evaluation

The SQL benchmark is separate from the existing realism judges. It measures whether submitted or model-generated SQL returns the correct answer for a particular dataset. It cannot establish that the dataset resembles a real operator.

From a consuming project, prepare expected answers with `text2sql/oracle.py`, selecting an existing generated warehouse and its snapshot. Run `benchmark-text2sql` with `--reference` to verify the reference SQL against those answers. Use `--candidates` for a JSON object mapping question IDs to SQL, or `--llm` for a model configuration. The report identifies the mode, exact dataset fingerprint and each result. Reference verification is not a model accuracy score.

See [the command reference](../../docs/reference.md#sql-correctness-benchmark) for commands and file formats and [operational scenarios](../../docs/operational-scenarios.md) for counting rules.

## Rebuild

From the repository root:

```sh
python examples/sid_telco_template/source/build.py
python examples/sid_telco_template/source/build_page.py
```

The first command validates the model and regenerates both DDL variants, the specification, model metadata and named-table coverage. The second regenerates the rendered model page. Generation defaults and column settings are included automatically. Re-running raw intake over the output DDL alone does not carry those settings.


## Incident-scoped autonomous records

Eligible alarms create incident-specific action proposals. Recommendation summaries name
the incident, cause, policy mode and suggested action. Observation-mode proposals receive
a denial. Recommendation and execution modes must meet the recorded rule's minimum
confidence. Every denial creates one linked exception after evaluation. Agent decisions
retain the exact authorization result, and execution requires the same proposal's permit.
The default confidence is a scenario input of 0.9 against a 0.8 rule threshold. These
values are not a calibrated model assessment. The framework generates all operational
records locally and performs no external network changes.

## Evidence-backed SLA accruals

SLA violations are derived from direct service-level daily availability or latency observations and completed outage repair intervals. Each row retains its exact quality-measurement or incident-impact reference. The owning agreement, customer, service specification and effective intervals must match. Availability is compared with the promised minimum, and latency or repair time with the promised maximum. Packet-loss promises remain valid contracts but produce no breach without packet-loss observations. Overlapping same-metric contracts are ambiguous and produce no breach for that observation.

The scenario treats each daily observation or completed repair as one breach. `credit_amount` is an unposted accrual. `credit_status=unpriced` and a null amount mean that no recurring billed basis was available at the snapshot. A priced zero is distinct. The basis uses positive recurring product bill items, prorated to the observation month and divided equally among covered active customer-facing services on the product. Taxes, usage charges, discounts and unrelated adjustments do not enter that basis. Each SLA's monthly cap applies, and multiple breached metrics share the strictest service/month cap. Amounts are truncated to cents to preserve the caps. `credit_month` records the daily quality observation month or the completed repair month, which can differ from the beginning of a repair interval.

The shared schema supports credit accrual without posting. The reference preparation command additionally enables the explicit posting scenario described below. Independently sampled bill adjustments remain separate. Contract precedence, customer claim eligibility and net-of-discount credit bases still need explicit commercial rules. Serving-cell proxies do not establish contractual breaches. Missing direct mobile observations remain a coverage limitation. Unsupported and ambiguous coverage should be reported alongside breach totals.

The default SLA contract recipe models one promise per eligible business customer-facing service at service activation. It copies that service's exact specification, selects an effective agreement owned by the same customer and inherits the service interval only when the agreement covers it completely. Draft, unrelated and insufficient-duration agreements cannot supply promises. The metric remains sampled from the declared SLA metric mix, including packet loss. `service_level_agreement.customer_facing_service_id` makes the scope explicit. A null scope still supports a specification-wide promise for that customer's matching services. Overlapping same-metric promises still require explicit commercial precedence rather than an arbitrary choice.


## Mobile quality evidence

`service.mobile_quality_sample` records the exact serving association, radio cell and performance day for each observed exposure. It clips the association interval to the service lifetime and day, preserves microseconds and uses exclusive interval ends. A service/day with overlapping observed associations is ambiguous and produces no samples or proxy. Adjacent associations remain valid. Missing cell-day records create no exposure.

`service.mobile_service_performance_daily` weights the available cell metrics by observed exposure. Each metric has its own known-value denominator. Daily exposure and metric denominators accumulate integer microseconds before conversion to seconds. Metric averages use those same exposure weights. Availability applies to mobile data and mobile voice, throughput to mobile data and dropped-call ratio to mobile voice. Unknown values remain null. The window spans the first and last exposure, while `observed_seconds` excludes any gaps. The model assumes one unambiguous serving association at each observed instant. It neither extrapolates a partial day nor supplies latency, packet loss or a per-line throughput promise.

`service.service_quality_measurement.measurement_scope` distinguishes direct `service` measurements from `serving_cell_proxy` context. Each observation retains its exact source reference. Direct measurements and proxies can coexist for one mobile service/day. Proxy availability and voice drop ratios use the example's 99 percent and 0.02 reference thresholds, not customer-specific contractual guarantees. Throughput remains available in the proxy table without an invented per-line breach threshold. Only direct service measurements support measured degradation events and SLA credits. Fixed-service measurements retain their original values and identities, with dropped-call metrics limited to voice services.

`text2sql/mobile_quality_audit.py` independently reconstructs exposure, weights, applicability and quality lineage from public source records. `audit_mobile_quality(data)` returns coverage counts when every assertion passes and rejects missing, extra or inconsistent evidence. It also rejects proxy-backed degradation or SLA records.

## Fixed-service reference catalog

The example supplies active reference products for fiber broadband, DSL, fixed wireless,
dedicated internet and Ethernet. Each has a plan offering, a compatible customer-facing
service specification and a monthly recurring USD price available throughout the reporting
window. These catalog entries supplement ordinary sampled products and their launch and
retirement histories. The reference plans inherit their product's business-effective dates.
Their prices use the existing price generator, catalog rounding and product-line factors.

This recipe assumes the reference catalog predates the generated customer history. The
default six-year history fits the existing service catalog's 3000-day age. Longer histories
need compatible effective intervals across the catalog. `valid_from` and `valid_to` describe
business effectiveness. They do not represent recording or ingestion times.

`text2sql/fixed_catalog_audit.py` checks public product, offering, realization, service and
price rows. It requires a common valid path for every supported fixed family across the
whole reporting window, including both boundaries. Adding available plans can change
customer selections and downstream usage or billing totals.

## Number portability

Number-port requests belong to an exact customer-facing service, its phone number and its product owner. Ordinary requests remain submitted, confirmed, rejected or cancelled. Completed outbound ports use existing terminated products with `termination_reason=port_out` and services in the declared final states `terminated` or `inactive`. An actual public service end is required. Completion equals both the product's allocation release and the referenced service end. Unsupported handoffs are omitted without moving either source date. Other retained products can keep the customer active.

For incoming ports, the synthetic scenario attributes 25 percent of eligible physical telephone allocations to porting an existing number. This share is an illustrative assumption that can be configured in `source/number_portability.py`. One incoming and one outgoing carrier handoff are supported per allocation lifetime. Number recycling and intervening carrier handoff history are not modeled. Multiple CFS and repeated ADD items on the same allocated number cannot create additional completed imports. The incoming request uses the earliest eligible ADD completion, with source-item and CFS primary keys breaking ties. The outgoing request uses the actual product release, with a stable CFS key selecting its service evidence. Ordinary submitted, confirmed, rejected and cancelled attempts remain separate records.

Each completed incoming request records `source_service_order_item_id`, the exact service, owner, number and actual provisioning completion time. Requests precede completion by 2 to 48 hours. The generator omits cases that cannot fit the real service interval. `text2sql/number_portability_audit.py` checks public ownership, request chronology, completion provenance and physical allocation multiplicity in both directions.

## Telephone inventory

Each mobile or VoIP plan product receives one number with an explicit
`network.msisdn.allocation_product_id`. Mobile voice, data and messaging CFS on the
same product may share its mobile number. Ordinary VoIP uses geographic numbers.
Broadband and connectivity CFS have no direct phone reference. A separate voice
CFS can carry the number in a converged offering.

Allocated numbers inherit the product's assignment start. Live allocations are
assigned, terminated outward ports are ported out, and other released allocations
remain quarantined. Separate spare stock stays available without a fabricated
assignment date. The scenario assumes that mobile data uses an MSISDN and that
numbers are not recycled between products during the generated world. Spare
quantities are illustrative inventory settings. These are scenario assumptions,
not measured operator ratios. `text2sql/number_inventory_audit.py` checks the public
allocation, service type, port identity and current custody relationships.

Product offering history preserves the offering held by each product. Catalogue dates govern enrollment, so retirement from sale does not terminate an installed holding. Explicit histories remain within the product family, and the last assignment must match the product's current offering. A missing or incompatible current offering fails generation instead of selecting an unrelated plan.

The outstanding ADD-request scenario assumes two arrivals per customer-year, requested fulfillment after 24 to 336 hours, and work starting after 24 hours. It covers fiber, DSL, fixed wireless, dedicated internet and Ethernet. Requests select effective, priced, active or launched standalone plans whose target segment matches the customer or is unrestricted. Each outstanding request has one product order/item and one service order/item with null inventory and actual completion fields. It creates no installed service, conversion or bill. Rates and lead times are synthetic scenario assumptions. This is a snapshot of outstanding requests, rather than an engine that activates earlier requests in later runs.

## Catalog packages

The catalog contains two illustrative packages. Home Resilience combines fiber
broadband and fixed wireless. Connected Office combines dedicated internet and
Ethernet. Each package has one eligible, dated standalone offering per component
specification, with quantities fixed at one and a positive USD monthly list
price. Package composition and price inputs are scenario assumptions.

Packages remain catalog entries. Installed products and their plan histories
select standalone offerings through `single_line_offering_where`. The scope
also preserves implicit commercial references, standalone prices, characteristic
tiers and tariffs when unsold packages are added. Purchased package expansion
is unsupported. `text2sql/bundle_catalog_audit.py` checks
public package flags, distinct components, interval coverage, quantities, prices
and the absence of package IDs in single-line products and offering history.
`text2sql/standalone_world_audit.py` compares every public noncatalog table,
including materialized service metrics, while allowing the declared catalog
additions.

Prepaid holdings receive one monetary balance each. The reference quarter assumes five top-up attempts per balance, with a 96:3:1:1 mix of confirmed, failed, cancelled and requested attempts. Card, automatic refill and app channels account for most attempts. This event count describes the configured quarter and should be scaled for a different reporting duration. The example assumes prepaid catalogue prices are 45% of otherwise comparable prices. Fiber traffic scales with the sold download speed raised to 0.25, with other household variation retained. These are scenario assumptions for calibration, rather than measured customer rates.

The commercial scenario assumes eight mapped quote opportunities per customer-year, a 1.4 annual paid add-on purchase hazard, and an enterprise subscription multiplier of eighteen. Business-connectivity pricing uses a factor of sixteen relative to the generic base. Additional background quotes use a mean of 0.65 per eligible party over the reporting window, a spread of 1.1 and relative organization/individual factors of 3/0.35. Background campaign responses use a mean of two and a spread of one. Eligible retention campaigns can be attributed to completed upgrades and paid add-on purchases by established customers. These are synthetic calibration assumptions. Generated quotes, holdings, prices and conversions remain measured outcomes.

### Physical network scenario assumptions

The reference inventory uses six numbered sectors per site. Each sector's azimuth is
sampled within the first 30 degrees of its 60-degree neighborhood, and electrical downtilt
ranges from 2 to 10 degrees. These illustrative engineering bounds preserve sector order
and cell correspondence while allowing site-specific antenna settings.

GPON OLTs support a maximum split of 64 and XGS-PON OLTs 128. The deployed splitters use
16, 32 or 64 branches. Insertion-loss assumptions are 13–14 dB, 16–17.5 dB and 19–21 dB,
respectively, representing ideal splitting loss plus passive-component excess loss.
These values are synthetic scenario settings, not measured customer characteristics.

Network-facing ports use 10 Gbps on access chassis and servers, 25 Gbps on radio basebands
and switches, and 100 Gbps on aggregation routers. Interfaces inherit their actual port
rating. Physical links use the lower endpoint rating, and circuits inherit that link
capacity. Technology labels, sector numbers and other logical constants retain their
business meaning.

### Contact and repair satisfaction

`operations.nps_survey` distinguishes contact experience from completed-ticket CSAT.
Contact responses link to `customer_interaction_id`. Post-resolution responses link to
`trouble_ticket_id`, leave the contact reference empty, and retain the ticket's customer.
Repair feedback uses finalized native work orders and actual appointment arrivals.
Deferred field-visit projections are not score inputs. Scores and response timing use the
illustrative settings documented under post-resolution care feedback in the framework
reference. Contact-experience analysis joins the contact reference. Repair-outcome analysis joins the ticket reference.

### Proposed business deals

Unfinished quotes expose their proposed catalog offering, quantity of lines, sites
or circuits, and unit recurring and one-time prices. Quote totals come from those
public quantities and catalog prices. Segment-compatible offerings and explicit
segment size and validity assumptions distinguish small business, enterprise,
government and wholesale proposals. Accepted quotes retain their completed-sale
source and leave these proposal fields null. No additional sales or installed
services are created by a proposal. The optional `commercial_funnel.proposed_deals`
mapping is documented in [the framework reference](../../docs/reference.md#catalog-backed-proposed-deals).

### Optional posted SLA credits

The schema includes `billing.account_credit_event` for explicitly posted noncash
credits. The reference preparation command activates `source/credit_posting.py`.
Other scenarios can leave this optional feature disabled. It assumes month
close, a 24-hour posting lag, and an 85% selection probability for eligible positive
calculated credits. These are synthetic scenario assumptions. Contractual credit
amounts retain their existing service/month caps and observed billed basis.

Posted credits retain exact breach, account and source-bill lineage. Available
credit is allocated to owned bill debt and tracked separately from cash. Later
opening balances and collection episodes use the actual posting times. Credit or
mixed collection settlement has a separate closure method and does not claim a
cash-paid outcome. Gross bills, bill items, actual cash and unrelated native
adjustments keep their amounts. Goodwill, dispute and other adjustment types are
not financially applied by this first activation.

Posting validates a private world before writing public tables. Consumers must
require the publication marker to report `complete`. Individual Delta table
commits can leave partial output after a final-write failure. See
[credit posting](../../docs/credit_posting.md) for mappings, ledger signs,
activation and recovery. Nullable posting outputs remain empty without activation.
