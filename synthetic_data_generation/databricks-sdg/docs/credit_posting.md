# Post-derived credit posting

`parameters.credit_posting` optionally turns calculated noncash credits into
posted account credit. It requires `financial_timeline` and `collection_timeline`.
The accounting core uses mapped public keys, ownership, amounts and timestamps.
It has no telecom table names or SLA policy built into its allocation rules.

The first SID activation posts evidence-backed SLA credits. Other adjustment
records keep their existing meaning and amounts. Goodwill, dispute, outage and
background adjustments do not fund this ledger automatically.

An outage care grant is tied to its exact technical ticket and service billing
account. Its originating bill reference is empty. It does not currently reduce a
bill's debt. Joining the grant to every bill on that account cannot establish a
bill reduction. Actual debt reduction requires net allocation and release events
from `billing.account_credit_event` at the requested snapshot. An allocated bill
identifies where credit was used, which can differ from its originating bill.
The current activation therefore cannot demonstrate bills reduced by native
outage care credits. Their settlement would require an additional funding source
with explicit posting state, source provenance and equally strict validation.

## Generation and publication

With the option enabled, `generate` privately materializes native data and the
existing derived projections. Those materialized financial facts fix the inputs
to credit valuation. Posting then adds adjustments and a noncash credit ledger,
recalculates later opening debt and collection episodes, and refreshes downstream
reports. The calculated-credit source stays frozen during that refresh. This
prevents an adjustment from changing the financial basis used to calculate itself.

Unity Catalog staging uses run-specific internal Delta tables. Each logical table
version has a unique UUID-qualified name and is materialized before dependent
views change. Native rows are written in the ordinary writer's bounded batches,
so Spark Connect requests do not contain a union of the entire Python dataset.
This path does not use cache or persist. The OSS warehouse path keeps local
Spark caching. Cleanup attempts to drop only exact internal tables successfully
created by the current run.

The existing `TELCO_SYNTHETIC_DATA_WRITE_PARALLELISM` setting also controls
independent native staging, changed-table staging and final public writes.
`TELCO_SYNTHETIC_DATA_DERIVE_PARALLELISM` controls each independent derived layer.
Both default to one worker. Every phase and dependency layer waits for all its
workers before proceeding. After a worker fails, the remaining submitted workers
finish before the failed marker is written or staging cleanup begins. The
accounting calculation stays ordered, and row values do not depend on scheduling.
Progress callbacks are serialized.

All original hard schema and concept checks, plus additive credit checks, must
pass before public table writes begin. The stored tables are checked again before
the publication marker reports `complete`.

`_telco_publication_state` lives beside the first output table. It contains the
publication ID, status, phase, timestamps and failure detail. Its status is
`incomplete` while processing, `failed` after a caught failure, and `complete` only
after stored validation succeeds. Readers must require `complete` before using
the published world. Delta commits each table separately. A failure during final
writes can leave a partial set of new tables with a failed or incomplete marker.
Re-run the full generation to recover. The marker is not a multi-table transaction. Run one publisher per destination.

The CLI, `SparkEngine.publish_staged`, and the Databricks generation-job template
use this path only when `credit_posting` is enabled. Omitted or null configuration
retains the existing write and derive behavior.

## Mapping

The parameter requires these explicit mapping sections. The SID configuration in
`examples/sid_telco_template/source/credit_posting.py` is a complete example.

| Section | Fields |
|---|---|
| `source` | `table`, `amount`, `status`, `priced_value`, `period`, `window_end`, `adjustment`, `posted_at`, `posting_status`, `account_path`, `product_path`, `evidence`, `finalize_month` |
| `account` | Public `opened`, `closed`, and nullable `credit_balance` columns on the billing-account concept |
| `adjustment` | `table`, `account`, `bill`, `kind`, `credit_value`, `amount`, `created`, `preset` |
| `line` | `table`, `bill`, `account`, `product`, `kind`, `recurring_value`, `amount`, `start`, `end`, `charged` |
| `ledger` | `table`, `account`, `adjustment`, `bill`, `kind`, `amount`, `posted` |
| `invoice_outputs` | Distinct nullable `applied_credit`, `cash_received`, `outstanding` columns, separate from original gross and cash fields |
| Other fields | Nullable `collection_output`, public `cash_allocation_time`, `posting_lag_hours`, `posting_probability` |

The account, invoice, payment and payment-allocation concepts retain their existing
mappings. Relationship paths follow exact single-column foreign keys. The ledger
must have one public primary key and exact account, bill and adjustment references.
It cannot also have a derived or behavior producer. Native row-volume settings
cannot create ledger events while posting is enabled.

A source credit is eligible only when it has a positive priced amount, an owned
positive recurring source-bill basis, available observations, and a posting time
inside its account lifetime and the world snapshot. `finalize_month=true` waits
until the valuation month ends. Posting also waits for all contributing public
observation and billed-charge timestamps in the source account/product/month,
then applies the configured lag. The probability uses the framework's keyed
random generator, so retries and input ordering preserve the selection.

## Financial behavior

Amounts use integer cents. A posted credit funds its owner's wallet once. The
allocator first applies it to its source bill, then the oldest issued unpaid bill
on that account. It never crosses account ownership or allocates more credit than
remaining bill debt. Unused value stays available for a future bill.

Later cash may displace credit already applied to a bill. A release returns that
credit to the account wallet, where it can fund another owned unpaid bill. The
core also supports explicit credit reversals and releases allocations when needed.
The SID source does not generate reversal events in this activation.

Ledger amounts describe changes to the credit wallet:

| Event | Wallet sign | Bill effect |
|---|---|---|
| `credit` | Positive | Makes posted credit available |
| `allocation` | Negative | Reduces the referenced bill's debt |
| `release` | Positive | Restores debt previously reduced by credit |
| `reversal` | Negative | Removes credit from the wallet after any required releases |

Gross invoices and bill items retain their original amounts. Payments and cash
allocations retain their actual amounts. Separate invoice outputs report net
applied credit, successful allocated cash known by the snapshot, and outstanding
debt. Each later statement's opening balance uses only cash and credit settlement
known when that statement was issued. A later credit cannot rewrite an earlier
statement's opening debt.

Collection episodes use the same dated settlement history. `closure_method`
distinguishes `cash`, `credit` and `mixed` settlement. Credit and mixed closures
leave the original cash-paid outcome empty. Open cases have no closure method.
The existing cash-only collection behavior remains available without this option.

## SID activation

Load `activate` from `examples/sid_telco_template/source/credit_posting.py` and
write its returned binding into the project. It copies the supplied binding. If
cash-backed collection episodes are not already enabled, it activates their
existing configuration and removes the one declared legacy collection-amount
scale that conflicts with exact debt.

The example assumes month-finalized valuation, a 24-hour posting lag and an 85%
posting probability. These are synthetic scenario assumptions. Calculated
credits retain their original monthly caps, source evidence and `accrued` or
`unpriced` valuation state. Separate posting fields record whether and when an
adjustment was created. The example adds `billing.account_credit_event` and
nullable account, invoice, collection and source-posting outputs. Those outputs
remain empty on the legacy path.
