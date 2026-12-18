# Collection episodes

`parameters.collection_timeline` is optional and defaults to `null`. It requires `financial_timeline` and explicit invoice, billing-account, payment and case mappings. Cases pass through ordinary native row construction and final validation.

An invoice enters collections when it still has debt after its due time plus `reminder_after_days`. Date-only due values mean the end of that day. Posted allocated cash received at or before that threshold prevents collection. Overlapping aged debts merge into one account episode. Only actual allocated cash clearing every aged balance closes it. Later or unallocated cash cannot pay another invoice.

```json
{
  "table": "billing.collection_case",
  "columns": {
    "account": "billing_account_id",
    "opened": "opened_at",
    "closed": "closed_at",
    "amount": "overdue_amount",
    "stage": "collection_stage",
    "outcome": "case_outcome"
  },
  "states": {"open": "open", "paid": "paid", "resolved": "resolved"},
  "reminder_after_days": 30,
  "stages": [
    {"after_days": 0, "value": "reminder"},
    {"after_days": 15, "value": "soft_suspend"},
    {"after_days": 45, "value": "hard_suspend"},
    {"after_days": 75, "value": "agency"}
  ]
}
```

Escalation delays count from episode opening. These delays are synthetic assumptions. The native case count follows financial evidence and ignores the generic case row budget. Case keys remain stable for the same account and opening debt. Open cases carry remaining aged debt at the snapshot. Paid historical cases retain the peak aged balance observed during that episode.

For the SID example, `source/collection_timeline.py:activate` returns an opt-in binding. It removes exactly one declared amount-scale effect because scaling debt would contradict the cash ledger. It does not change schema checks or allowed values. The ordinary example recipe remains disabled until this activation is explicitly applied.

The case table needs a single STRING key, one account foreign key and TIMESTAMP opening/closure fields. Competing builders, incoming case references and transformations of mapped fields are rejected. A final readback fails if published rows differ from the cash-backed episode plan.

No payment arrangement or writeoff is inferred. Returned and reversed receipts are excluded. Separate dated reversal accounting is outside this model. Unresolved debt on an account that has closed cannot receive an invented settlement date, so that episode is suppressed and counted in diagnostics. Earlier paid episodes remain available. Events before the supplied invoice and payment history cannot be reconstructed.
