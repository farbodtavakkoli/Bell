# Operational scenarios

The SID template provides the commercial and service chain used to exercise reusable
generator behavior. Operational scenarios connect records across that chain and check
their meaning as well as their keys. Each scenario needs an explicit counting unit,
time window and expected relationships before adding tables or generation behavior.

| Scenario | Counting unit and definition | Required evidence |
|---|---|---|
| Network failure and revenue exposure | Distinct affected services and customers per incident. Recurring revenue is counted once per affected product at the snapshot date | Resource assignments and service dependencies valid when the failure occurred, incident impacts, products and recurring prices |
| Customer care after degradation | Distinct affected customers who contact care within seven days. Several alarms or tickets must not multiply the customer count | A service problem or impact, its customer, and a subsequent related contact or ticket |
| Installation and repeat visits | Actual arrivals at the same premises within 30 days after installation, with cancelled appointments excluded | Work type, premises, technician, appointment status and arrival time |
| Usage and missing charges | Chargeable usage whose expected charge is missing after its billing deadline | Allowance and tariff rules, usage-to-charge allocation, billing state, and legitimate zero-charge or delayed cases |
| Broadband performance against the offer | Measured service throughput compared with the speed tier sold for the same service and measurement period | Product characteristics, service identity, dated tier changes and performance measurements |

For revenue exposure, retain product identifiers when removing duplicates. Summing distinct
amounts would incorrectly merge products with the same price. Daily network performance
describes a measured day, so questions about current congestion must define the measurement
date relative to the dataset snapshot.

## Dependency routing

The optional `via` field on a `follow_up` effect selects the relationship path used to reach
affected parents. The fixed-access path is:

Access-node alarm → access node → dated resource assignment → resource-facing service →
dated CFS/RFS bridge → customer-facing service.

An incident-impact row can then cause a service problem. The problem reaches its customer
through the customer-facing service and product. A repair order can use the affected
service's address. Existing follow-up effects create appointments for those work orders.
See [the effects reference](reference.md#effects) for the configuration format.

Routing uses relationships valid at the source trigger time. It selects each distinct
endpoint once per source event, including when several dependency records reach it.
The target's volume can suppress independent rows when every target row must have a cause.
An alarm with no incident cannot create an impact that requires an incident reference.

The routing tests cover expired and future relationships, exact validity boundaries,
duplicate paths, missing links, alternate schema names and the SID chain through care and
field work. Their small deterministic datasets exercise relationships. They do not establish
realistic outage frequencies, contact rates or dispatch rates for an operator.

## Scenario implementation

The SID template's generation defaults connect these scenarios through explicit relationships. Fixed access uses `resource_access_history`. Mobile alarms use time-bounded serving-cell associations. Service problems distinguish no service from slow speed. Linked care contacts can open tickets and lead to repair work. Field work records its service, dated premises and installed equipment. A cancelled appointment has no arrival, while a failed attended visit can lead to another visit on the same work order.

`rated_usage` retains a canonical source reference, the effective tariff, quantity, included quantity, calculated charge and billing deadline. `usage_charge_allocation` maps each billed calculation to an aggregated item. Reconciliation compares those allocations at the snapshot. A zero-priced or included event is legitimate, a positive charge before its deadline is pending, and only an overdue difference is a missing charge.

Offering histories preserve plan changes used in rating. Premises and equipment histories supply field-work and performance context. Resource histories supply incident routing. Mobile associations supply the serving cell at each event time. Source-delivery envelopes can add late, duplicate and out-of-order arrivals without multiplying canonical usage.

Radio busy-hour load ranks sampled traffic per active observation day and per Mbps of cell capacity. Voice contributes an assumed equivalent of 0.0005 GiB per minute. The rank drives the existing load range, daily variation and weekend factor. This is a relative workload proxy. It does not estimate absolute PRB occupancy from the sampled customer population, and it does not impose an LTE-versus-NR ordering or a monthly growth trend.

Ports and transport links support endpoint-connectivity questions. The optional congestion scenario connects an access-node alarm to an intent and policy. The SID recipe records a policy decision for each incident-specific proposal. Observe-mode proposals receive a denial. Recommendation and execution proposals must meet the rule's confidence threshold, and execution requires a recorded permit for the same proposal. Simulated execution can fail. Measured outcomes compare utilization with the linked intent target.

The separate Text2SQL suite defines 22 questions, reference SQL and paraphrases. Its Python oracle independently computes expected answers from the actual rows and binds them to a dataset fingerprint. Tests deliberately submit bad joins and inflated counts. The existing business-realism loop remains the judge of data plausibility.

## Interpretation

Several alarms can reach the same service, and several affected services can belong to one customer or product. Remove duplicates at the identity relevant to the question. For revenue exposure, choose one effective monthly recurring price per product at the snapshot. This is exposure, not recognized revenue or a measured financial loss.

The example assumes calendar-month allowances, a configurable billing deadline after month close and a small intentional charge omission share. These values exercise analytical cases. They require operator calibration before use as workload estimates. Arrival imperfections are optional and apply to the mobile source-envelope example. Continuous generation is a separate future extension.
