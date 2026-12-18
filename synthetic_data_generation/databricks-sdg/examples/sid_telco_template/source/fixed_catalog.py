"""Reference fixed-service products with continuously available catalog paths."""

TABLES = []
FAMILIES = ('fiber_broadband', 'dsl_broadband', 'fixed_wireless', 'dedicated_internet', 'ethernet')
PRODUCT_IDS = ['PS-FIXED-' + family.upper().replace('_', '-') for family in FAMILIES]

VOLUMES = {'commercial.product_specification': {
    'rows': 30,
    'catalog_entries': [
        {'product_specification_id': identifier,
         'name': family.replace('_', ' ').title() + ' Service',
         'product_line': 'business_connectivity' if family in {'dedicated_internet', 'ethernet'} else 'home_internet',
         'product_family': family,
         'brand': 'business' if family in {'dedicated_internet', 'ethernet'} else 'main',
         'lifecycle_status': 'active'}
        for identifier, family in zip(PRODUCT_IDS, FAMILIES)],
}}

BEHAVIORS = [
    {'kind': 'records', 'table': 'commercial.product_offering',
     'parent': 'commercial.product_specification', 'parent_column': 'product_specification_id',
     'needs': ['commercial.product_specification'], 'augment': True, 'lifetime': 'inherit',
     'fields': {'start': 'valid_from', 'end': 'valid_to'},
     'where': {'product_specification_id': PRODUCT_IDS},
     'preset': {'offering_type': 'plan', 'payment_type': 'postpaid', 'is_bundle': False,
                'lifecycle_status': 'active', 'market_segment_id': None}},
    {'kind': 'records', 'table': 'commercial.product_spec_service_spec',
     'parent': 'commercial.product_specification', 'parent_column': 'product_specification_id',
     'needs': ['commercial.product_specification', 'service.service_specification'],
     'augment': True, 'lifetime': 'inherit', 'fields': {},
     'where': {'product_specification_id': PRODUCT_IDS},
     'reference_choices': {'service_specification_id': {
         'table': 'service.service_specification', 'required': True,
         'match': {'service_type': 'product_family'},
         'where': {'specification_type': ['customer_facing'], 'lifecycle_status': ['active']},
         'effective_interval': {'start': 'valid_from', 'end': 'valid_to'}}}},
    {'kind': 'records', 'table': 'commercial.product_offering_price',
     'parent': 'commercial.product_offering', 'parent_column': 'product_offering_id',
     'needs': ['commercial.product_offering'], 'augment': True, 'lifetime': 'inherit',
     'fields': {'start': 'valid_from', 'end': 'valid_to'},
     'where': {'product_specification_id': PRODUCT_IDS},
     'preset': {'price_type': 'recurring', 'recurring_period': 'month',
                'unit_of_measure': None, 'currency_code': 'USD'}},
]
