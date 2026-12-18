"""Illustrative catalog packages, separate from single-line installed products."""
from copy import deepcopy
from fixed_catalog import BEHAVIORS as FIXED_BEHAVIORS

TABLES = []
PACKAGES = {
    'PS-FIXED-FIBER-BROADBAND': {
        'name': 'Home Resilience',
        'components': ['PS-FIXED-FIBER-BROADBAND', 'PS-FIXED-FIXED-WIRELESS'],
    },
    'PS-FIXED-DEDICATED-INTERNET': {
        'name': 'Connected Office',
        'components': ['PS-FIXED-DEDICATED-INTERNET', 'PS-FIXED-ETHERNET'],
    },
}

ADDITIONAL_EFFECTS = [{
    'type': 'follow_up', 'from': 'commercial.product_specification',
    'to': 'commercial.product_offering', 'share': 1.0, 'after_hours': [0, 0],
    'lifetime': 'inherit', 'fields': {'start': 'valid_from', 'end': 'valid_to'},
    'where': {'product_specification_id': [identifier]},
    'preset': {'name': package['name'], 'offering_type': 'bundle', 'is_bundle': True,
               'payment_type': 'postpaid', 'lifecycle_status': 'active',
               'market_segment_id': None},
} for identifier, package in PACKAGES.items()]
# Existing line-family matches run first. The explicit package flag then retains
# its declared commercial type without changing any standalone offering.
ADDITIONAL_EFFECTS.append({
    'type': 'match', 'table': 'commercial.product_offering', 'column': 'offering_type',
    'by': 'commercial.product_offering.is_bundle', 'map': {'True': ['bundle']},
})

BEHAVIORS = [{
    'kind': 'records', 'table': 'commercial.bundled_product_offering',
    'parent': 'commercial.product_offering', 'parent_column': 'bundle_product_offering_id',
    'needs': ['commercial.product_offering'], 'fields': {}, 'lifetime': 'inherit',
    'where': {'is_bundle': [True]}, 'preset': {'min_quantity': 1, 'max_quantity': 1},
    'expand_choice': 'component_product_offering_id',
    'reference_choices': {'component_product_offering_id': {
        'table': 'commercial.product_offering', 'where': {'is_bundle': [False]},
        'required': True, 'select_one_per': 'product_specification_id',
        'effective_interval': {'start': 'valid_from', 'end': 'valid_to'},
        'rules': [{'where': {'product_specification_id': [identifier]},
                   'choice_where': {'product_specification_id': package['components']}}
                  for identifier, package in PACKAGES.items()],
    }},
}]

# Package list-price inputs use the same USD/month shaping and line factors as
# the rest of the example. They do not imply a discount or a sold package.
_price = deepcopy(FIXED_BEHAVIORS[2])
_price['rules'] = [{'where': {'is_bundle': [True]}, 'preset': {'amount': 100.0}}]
REPLACE_BEHAVIORS = {'commercial.product_offering_price': _price}
