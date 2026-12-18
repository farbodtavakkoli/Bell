"""Explicit optional activation of cash-backed SID collection episodes."""
from copy import deepcopy


CONFIGURATION = {
    'table': 'billing.collection_case',
    'columns': {'account': 'billing_account_id', 'opened': 'opened_at', 'closed': 'closed_at',
                'amount': 'overdue_amount', 'stage': 'collection_stage', 'outcome': 'case_outcome'},
    'states': {'open': 'open', 'paid': 'paid', 'resolved': 'resolved'},
    'reminder_after_days': 30,
    'stages': [{'after_days': 0, 'value': 'reminder'}, {'after_days': 15, 'value': 'soft_suspend'},
               {'after_days': 45, 'value': 'hard_suspend'}, {'after_days': 75, 'value': 'agency'}],
}
LEGACY_AMOUNT_EFFECT = {
    'type': 'scale', 'table': 'billing.collection_case', 'column': 'overdue_amount',
    'by': 'billing.collection_case.collection_stage',
    'factors': {'reminder': 0.6, 'soft_suspend': 0.9, 'hard_suspend': 1.4,
                'agency': 2.4, 'written_off': 3.0, 'resolved': 0.8},
}


def activate(binding):
    """Return an opt-in binding without a scale that would alter cash-derived debt.

    The 30-day reminder lag and later escalation delays are synthetic scenario
    assumptions. Existing schema columns, checks, judges and outcomes are retained.
    """
    result = deepcopy(binding)
    if result.get('parameters', {}).get('financial_timeline') is None:
        raise ValueError('SID collection episodes require financial_timeline')
    effects = result.get('effects', [])
    found = effects.count(LEGACY_AMOUNT_EFFECT)
    if found != 1:
        raise ValueError('Expected exactly one declared SID collection amount scale; review activation explicitly')
    result['effects'] = [effect for effect in effects if effect != LEGACY_AMOUNT_EFFECT]
    result.setdefault('parameters', {})['collection_timeline'] = deepcopy(CONFIGURATION)
    return result
