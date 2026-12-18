"""Evidence-linked care credits and contact-experience survey coverage.

Credits use the billing account of the contact or ticket's actual service product.
Outage credits require a recorded no-service problem. SLA records remain unposted
contractual accruals; this recipe does not simulate settlement or payment.
"""
TABLES = []
TABLE_DESCRIPTIONS = {"operations.nps_survey":
    "Survey answers: NPS, CSAT and effort scores. Contact-linked answers measure contact experience. Ticket-linked CSAT measures a known completed outcome."}
COLUMNS = {"operations.nps_survey": [
    "trouble_ticket_id STRING -> operations.trouble_ticket | Exact resolved ticket for post-resolution CSAT, empty for contact surveys"]}
REPAIR_FEEDBACK = {
    "response": {"table": "operations.nps_survey", "ticket": "trouble_ticket_id", "customer": "customer_id",
                 "contact": "customer_interaction_id", "kind": "survey_type", "score": "score", "time": "responded_at"},
    "ticket": {"table": "operations.trouble_ticket", "customer": "customer_id", "service": "customer_facing_service_id",
               "created": "created_at", "completed": "resolved_at", "status": "ticket_status", "done": ["resolved", "closed"],
               "resolution": "resolution_code", "dispatch_values": ["technician_dispatched"]},
    "work": {"table": "operations.work_order", "ticket": "trouble_ticket_id", "service": "customer_facing_service_id",
             "kind": "work_order_type", "repair_values": ["repair"], "status": "work_order_status",
             "done": ["completed"], "completed": "completed_at"},
    "attendance": {"table": "operations.appointment", "work": "work_order_id", "arrived": "arrived_at"},
    "customer": {"table": "commercial.customer"},
    "response_share": 0.55, "delay_hours": [4, 72], "score_weights": [0.05, 0.1, 0.2, 0.35, 0.3],
    "wait_penalty_per_day": 0.1, "repeat_penalty": 0.5,
}

_BASE_WEIGHTS = {"credit": 0.6, "debit": 0.4, "dispute_credit": 0,
                 "goodwill_credit": 0, "outage_credit": 0, "sla_credit": 0}
SETTINGS = {
    "billing.adjustment": {"columns": {"adjustment_type": {
        "value_weights": dict(_BASE_WEIGHTS),
        "weights_by": {"by": "billing_account_id.customer_account_id.customer_id.customer_segment",
                       "values": {segment: dict(_BASE_WEIGHTS) for segment in
                                  ["consumer", "small_business", "enterprise", "government", "wholesale"]}}
    }}},
    "operations.nps_survey": {"columns": {"trouble_ticket_id": {"role": "foreign_key"}}}
}
VOLUMES = {"billing.adjustment": {"per": "commercial.billing_account",
    "via": ["billing_account_id"], "in_window": True, "per_customer": 0.03}}
# Appended after existing contributions, preserving all previous effects' keyed positions.
ADDITIONAL_EFFECTS = [{'type': 'follow_up',
  'from': 'operations.customer_interaction',
  'to': 'operations.nps_survey',
  'share': 0.45,
  'from_time': 'end',
  'after_hours': [-0.001, 0],
  'where': {'interaction_outcome': ['ticket_created']},
  'preset': {'survey_type': 'csat'}},
 {'type': 'follow_up',
  'from': 'operations.trouble_ticket',
  'to': 'billing.adjustment',
  'via': ['operations.trouble_ticket.customer_facing_service_id',
          'service.customer_facing_service.product_id',
          'commercial.product.billing_account_id'],
  'share': 0.55,
  'after_hours': [0.1, 1],
  'where': {'ticket_type': ['technical'], 'service_problem_id.problem_category': ['no_service']},
  'preset': {'adjustment_type': 'outage_credit', 'customer_bill_id': None},
  'numeric_ranges': {'amount': [2, 30]}},
 {'type': 'follow_up',
  'from': 'operations.customer_interaction',
  'to': 'billing.adjustment',
  'via': ['operations.customer_interaction.customer_facing_service_id',
          'service.customer_facing_service.product_id',
          'commercial.product.billing_account_id'],
  'share': 0.28,
  'after_hours': [0.1, 2],
  'where': {'interaction_reason': ['billing'], 'interaction_outcome': ['resolved']},
  'preset': {'adjustment_type': 'dispute_credit', 'customer_bill_id': None, 'trouble_ticket_id': None},
  'numeric_ranges': {'amount': [10, 90]}},
 {'type': 'follow_up',
  'from': 'operations.customer_interaction',
  'to': 'billing.adjustment',
  'via': ['operations.customer_interaction.customer_facing_service_id',
          'service.customer_facing_service.product_id',
          'commercial.product.billing_account_id'],
  'share': 0.18,
  'after_hours': [0.1, 2],
  'where': {'interaction_reason': ['technical', 'cancellation'],
            'interaction_outcome': ['resolved', 'ticket_created']},
  'preset': {'adjustment_type': 'goodwill_credit', 'customer_bill_id': None, 'trouble_ticket_id': None},
  'numeric_ranges': {'amount': [5, 25]}}]


# Analytical relationship meanings do not alter the generated reference values.
REFERENCE_DESCRIPTIONS = {"billing.adjustment": {
    "billing_account_id": "Account that owns this adjustment. Outage, dispute and goodwill care credits "
        "are account-level grants and keep customer_bill_id empty. A grant alone does not prove that a bill "
        "was reduced or that its value entered the noncash ledger.",
    "customer_bill_id": "Originating bill when the adjustment has an explicit bill basis. Account-level "
        "outage, dispute and goodwill care grants leave this reference empty. A shared account does not "
        "establish a bill origin. For actual debt reduction, use net allocation and release events in "
        "billing.account_credit_event. The current posting activation funds SLA credits only.",
    "trouble_ticket_id": "Exact causal technical ticket for an outage care grant. The ticket's no-service "
        "problem and service product establish outage evidence and account ownership. This reference "
        "does not establish an originating bill or a financial allocation.",
}, "operations.nps_survey": {
    "trouble_ticket_id": "Direct ticket outcome: post-resolution CSAT on a 1-5 scale. "
        "Join this reference for satisfaction after ticket resolution. The contact reference is deliberately empty "
        "on these responses. Operator-level NPS uses a separate 0-10 scale and is not repair feedback.",
    "customer_interaction_id": "Contact experience at the referenced interaction. These responses do not "
        "measure the later repair outcome. Use the direct ticket reference for post-resolution satisfaction; "
        "keep survey types and score scales separate.",
}}
