"""Illustrative setup fees for standalone physical business-access offerings."""
from copy import deepcopy


# Synthetic USD inputs before the reference scenario's business-connectivity
# factor of 16 and ordinary catalog rounding: 1,000 and 2,000 per access unit.
# The existing proposal mapping declares that unit as a site or circuit.
# These represent access provisioning, not SIM, app or consumer activation fees.
SOURCE_FEES = {'dedicated_internet': 62.5, 'ethernet': 125.0}


def activate(binding):
    """Append ordinary mapped catalog rows without changing existing effects."""
    result = deepcopy(binding)
    for family, amount in SOURCE_FEES.items():
        result.setdefault('effects', []).append({
            'type': 'follow_up', 'from': 'commercial.product_offering',
            'to': 'commercial.product_offering_price', 'share': 1.0,
            'after_hours': [0, 0], 'lifetime': 'inherit',
            'fields': {'start': 'valid_from', 'end': 'valid_to'},
            'where': {'product_specification_id': ['PS-FIXED-' + family.upper().replace('_', '-')],
                      'product_specification_id.product_family': [family],
                      'product_specification_id.product_line': ['business_connectivity'],
                      'offering_type': ['plan'], 'is_bundle': [False],
                      'payment_type': ['postpaid'], 'lifecycle_status': ['active']},
            'preset': {'price_type': 'one_time', 'amount': amount,
                       'currency_code': 'USD', 'recurring_period': None,
                       'unit_of_measure': None},
        })
    return result
