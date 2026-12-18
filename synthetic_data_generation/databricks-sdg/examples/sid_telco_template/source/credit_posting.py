"""Optional posting of evidence-backed SLA credits into an explicit noncash ledger."""
from copy import deepcopy

TABLES = [('billing.account_credit_event',
 'Noncash credit funding, application, release and reversal events. Positive amounts fund the account wallet; negative amounts consume it. Cash payments remain separate.', [
 'account_credit_event_id STRING nn | Deterministic noncash ledger event identifier',
 'billing_account_id STRING nn -> commercial.billing_account | Owner of the credit wallet',
 'customer_bill_adjustment_id STRING nn -> billing.adjustment | Original posted credit adjustment',
 'customer_bill_id STRING -> billing.customer_bill | Bill affected by an allocation or release',
 'event_type STRING nn in(credit,allocation,release,reversal) | Wallet funding, debt allocation, released allocation or reversed credit',
 'amount DECIMAL(12,2) nn range(-10000000,10000000) | Signed change to the account credit wallet, in USD',
 'posted_at TIMESTAMP nn | Time the noncash ledger event becomes effective',
])]
COLUMNS = {
 'commercial.sla_violation': [
   'posting_status STRING in(unposted,posted) | Whether this calculated credit was explicitly posted to the account',
   'posted_at TIMESTAMP | Credit posting time after observation and billed-basis availability',
 ],
 'commercial.billing_account': ['available_credit_balance DECIMAL(12,2) range(0,10000000) | Remaining explicitly posted noncash credit available for future bills'],
 'billing.customer_bill': [
   'applied_credit_amount DECIMAL(12,2) range(0,10000000) | Net explicitly posted noncash credits applied to this bill',
   'allocated_cash_amount DECIMAL(12,2) range(0,10000000) | Actual successful cash allocated to this bill by the snapshot',
   'outstanding_amount DECIMAL(12,2) range(0,10000000) | Gross amount due less allocated cash and applied noncash credit, floored at zero',
 ],
 'billing.collection_case': ['closure_method STRING in(cash,credit,mixed) | Settlement source for a closed collection episode, empty while open'],
}
COLUMN_OVERRIDES = {'commercial.sla_violation': {
 'credit_status': 'credit_status STRING nn in(accrued,unpriced) | Accrual valuation state, separate from whether a calculated credit has been posted',
 'credit_amount': 'credit_amount DECIMAL(12,2) range(0,10000000) | Capped contractual credit calculation, empty when no observed billed basis exists',
 'customer_bill_adjustment_id': 'customer_bill_adjustment_id STRING -> billing.adjustment | Explicitly posted adjustment for this exact breach, empty while unposted',
}}
TABLE_DESCRIPTIONS = {'commercial.sla_violation': 'One observed daily quality breach or completed outage repair breach, with source evidence, capped contractual credit calculation and optional posting lineage.'}
SETTINGS = {
 'commercial.sla_violation': {'columns': {'posting_status': {'role': 'category'}, 'posted_at': {'role': 'other'}}},
 'billing.account_credit_event': {'table': {'temporal_order': []}, 'columns': {'posted_at': {'role': 'event_time'}}},
 'billing.collection_case': {'columns': {'closure_method': {'role': 'category'}}},
}
# Post-derived outputs are unavailable during native generation. These predicates
# cover every native state, including nullable collection outcomes.
_NATIVE_STATES = {
 'commercial.sla_violation': ('credit_status', ['accrued', 'unpriced', None]),
 'commercial.billing_account': ('account_status', ['active', 'suspended', 'in_collections', 'closed', None]),
 'billing.customer_bill': ('bill_status', ['new', 'on_hold', 'validated', 'sent', 'partially_paid', 'settled', None]),
 'billing.collection_case': ('case_outcome', ['paid', 'payment_arrangement', 'written_off', 'open', None]),
}
for _table, _columns in COLUMNS.items():
    _state, _values = _NATIVE_STATES[_table]
    for _definition in _columns:
        SETTINGS.setdefault(_table, {}).setdefault('columns', {}).setdefault(_definition.split()[0], {})['null_when'] = {_state: _values}
VOLUMES = {'billing.account_credit_event': {'rows': 0}}
REFERENCE_DESCRIPTIONS = {'billing.account_credit_event': {
 'customer_bill_adjustment_id': 'Exact posted adjustment that funds this noncash ledger event. The current '
   'posting activation admits evidence-backed SLA credits only. Native outage, dispute and goodwill care '
   'grants are retained outside this ledger and do not reduce bill debt through this activation.',
 'customer_bill_id': 'Bill whose debt changes through an allocation or release. Funding and reversal events '
   'leave this reference empty. For each bill and credit, negative allocation amounts reduce debt and '
   'positive release amounts undo that reduction. Net both event types at the requested snapshot. '
   'An allocated bill is the use of account credit and need not be its originating bill.',
}}
CONFIGURATION = {
 'source': {'table': 'commercial.sla_violation', 'amount': 'credit_amount', 'status': 'credit_status',
   'priced_value': 'accrued', 'period': 'credit_month', 'window_end': 'window_end',
   'adjustment': 'customer_bill_adjustment_id', 'posted_at': 'posted_at', 'posting_status': 'posting_status',
   'account_path': 'customer_facing_service_id.product_id.billing_account_id',
   'product_path': 'customer_facing_service_id.product_id',
   'evidence': ['service_quality_measurement_id.processed_at', 'network_incident_impact_id.impact_end'],
   'finalize_month': True},
 'account': {'opened': 'opened_at', 'closed': 'closed_at', 'credit_balance': 'available_credit_balance'},
 'adjustment': {'table': 'billing.adjustment', 'account': 'billing_account_id', 'bill': 'customer_bill_id',
   'kind': 'adjustment_type', 'credit_value': 'sla_credit', 'amount': 'amount', 'created': 'created_at',
   'preset': {'trouble_ticket_id': None}},
 'line': {'table': 'billing.bill_item', 'bill': 'customer_bill_id', 'account': 'billing_account_id',
   'product': 'product_id', 'kind': 'rate_type', 'recurring_value': 'recurring', 'amount': 'amount',
   'start': 'period_start', 'end': 'period_end', 'charged': 'charge_date'},
 'ledger': {'table': 'billing.account_credit_event', 'account': 'billing_account_id',
   'adjustment': 'customer_bill_adjustment_id', 'bill': 'customer_bill_id', 'kind': 'event_type',
   'amount': 'amount', 'posted': 'posted_at'},
 'invoice_outputs': {'applied_credit': 'applied_credit_amount', 'cash_received': 'allocated_cash_amount', 'outstanding': 'outstanding_amount'},
 'collection_output': 'closure_method', 'cash_allocation_time': 'allocated_at',
 'posting_lag_hours': 24, 'posting_probability': 0.85,
}


def activate(binding):
    """Return a binding with explicit SLA posting enabled.

    Scenario assumptions: close each valuation month, wait 24 hours after every
    contributing observation and billed charge is available, and post 85% of
    eligible calculated credits. Remaining credits stay unposted. Other native
    adjustments remain independent records and do not fund this ledger.
    """
    from collection_timeline import activate as activate_collections
    result = deepcopy(binding)
    if result.get('parameters', {}).get('collection_timeline') is None:
        result = activate_collections(result)
    result.setdefault('parameters', {})['credit_posting'] = deepcopy(CONFIGURATION)
    return result
