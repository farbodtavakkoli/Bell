# TM Forum ODA multi-domain example

A 1,596-table synthetic telco reference example based on the TM Forum ODA v1.2
multi-domain model. It covers 18 domains across 21 schema layers and sits alongside
the SID convergent example as a separate workload.

The model preserves the source table names, 6,598 columns, 2,394 declared foreign
keys, 265 alternate unique keys and all 141 PostgreSQL CHECK expressions. Tables
use isolated `oda_*` namespaces. The original [PostgreSQL DDL](schema.postgres.sql)
and required [source notices](NOTICE.md) are included.

## Run it

Install the framework's Databricks environment as described in the repository
[README](../../README.md). Copy `schema_spec.json`, `world.json` and `binding.json`
into a project directory outside the framework repository. From that directory:

```sh
telco-synthetic-data-framework validate schema_spec.json

telco-synthetic-data-framework generate schema_spec.json world.json \
  --binding binding.json --engine databricks \
  --catalog YOUR_CATALOG --profile YOUR_PROFILE

telco-synthetic-data-framework evaluate schema_spec.json \
  --world world.json --binding binding.json --round-id 1 --out rounds \
  --engine databricks --catalog YOUR_CATALOG --profile YOUR_PROFILE \
  --questions /PATH/TO/FRAMEWORK/config/questions.databricks.json
```

Generation writes the `oda_*` schemas into the selected catalog. Configure model
endpoints in the questions file for your workspace. For repeated improvement,
follow the framework [playbook](../../PLAYBOOK.md).

Every output row comes from framework generation or its declared SQL projections.
The supplied sample database is not used as generated output. The configuration
uses explicit mappings for normalized entities and associations rather than
applying concept packs to unrelated tables with similar names.

## Workload assumptions

The example assumes 500 customers over August through October 2026. Its volumes,
prices, rates and product mix are illustrative assumptions, not customer profiles.

| Area | Generation behavior and assumptions |
|---|---|
| Ownership | One inventory account per customer and one billing account per party role. Distinct account keys resolve through actual shared party ownership. |
| Products | Varied customer portfolios, with business-labelled offers restricted to organizations. Main plans and add-ons retain their actual account, service, specification and resource links. |
| Add-ons | Mobile roaming attaches to eligible mobile plans with a 32% opportunity and fixed security to eligible fixed plans with an 18% opportunity. Activation follows the parent by one to thirty days. |
| Sales | Original quotes have a 45% order opportunity after one to five days. Qualifications have a separate 55% opportunity after one to seven days, bounded by expiry. Another 60 independent orders occur in the quarter. |
| Billing | Monthly recurring charges follow actual active holdings and prices. Lines reconcile to bills, with 7.5% tax rounded per line. Billing days range from 1 to 28. Completed, late, partial and unpaid outcomes remain visible at the snapshot. |
| Payments and refunds | Cash receipts retain the billed customer's ownership. Completed payments have a 3.5% refund opportunity after one to seven days. Refund principal is 10–50% of the actual payment, with reconciled tax and total. |
| Usage | Approximately 90 sampled events per main product in the quarter. Typed characteristics record data sessions of 1–750 MB, voice calls of 30–600 seconds and SMS counts. Rated amounts remain USD. |
| Care | Ticket/product links retain a live product owned by the customer. Public specifications identify outage, billing, equipment and activation subjects. Support-channel weights are 50% contact centre, 40% online self-service and 10% retail. |
| Network | Physical and logical resources follow their specifications and actual locations. Products share eligible core or aggregation equipment. Alarms, incident exposure and customer attribution follow those public relationships. |
| Incidents | Service problems affect one to eight services. Ticket/incident links require an actual affected service and overlapping event time. Shared exposure does not imply that every contact was caused by the incident. |
| Service orders | An illustrative 95% closure opportunity and processing times of one to ten days replace customer-style churn. Completed, cancelled and failed outcomes have 90/5/5 weights among ended orders. Results after the snapshot remain open. |
| Service tests | Fixed-access services have a 65% test opportunity at activation. Each admitted test retains its service and completes after 0.2–2 hours. Mobile services have no formal test in this scenario. |
| Logistics | Each admitted shipping order has its own hardware component and exact order link. Items are neither shared nor orphaned. |

Held products carry a typed `access_technology` characteristic from their actual
offering: 5G, FTTP, fixed 5G, DSL, PSTN or dedicated Ethernet. Compatible add-ons
inherit their main plan's access family. Business and premium offerings carry
illustrative service commitments. Agreement participation depends on actual
customer type and eligible premium holdings.

Source package SHA-256:
`f4cfd79244b95afcbd268cdb9ed63776da8fb74b2a23d4a1943a06b70dc23bcb`.
The source classifies 67 APIs as accepted, eight as reused, one as shallow, two as
excluded and two as mapping only.
