"""Product-owned telephone allocations and separate never-assigned inventory."""

TABLES = []
COLUMNS = {'network.msisdn': [
    'allocation_product_id STRING -> commercial.product | Product whose telephone line allocated this number. Empty for spare inventory',
]}
TELEPHONE_SERVICES = ['mobile_voice', 'mobile_data', 'messaging', 'voip']
TELEPHONE_FAMILIES = ['mobile', 'voip']
SETTINGS = {'network.msisdn': {'columns': {
    'allocation_product_id': {'role': 'foreign_key', 'null_share': 1},
}}}
# Allocation count follows real generated product demand. Spare stock is an
# illustrative inventory setting, with one available number of each type per area.
VOLUMES = {'network.msisdn': {'per': 'commercial.product', 'via': ['allocation_product_id'], 'mean': 0}}
BEHAVIORS = [{
    'kind': 'records', 'table': 'network.msisdn',
    'parent': 'commercial.product', 'parent_column': 'allocation_product_id',
    'needs': ['commercial.product', 'reference.geographic_area'], 'fields': {},
    'where': {'product_offering_id.offering_type': ['plan'],
              'product_offering_id.product_specification_id.product_family': TELEPHONE_FAMILIES},
    'preset': {'geographic_area_id': None, 'number_type': 'mobile', 'number_status': 'assigned'},
    'source_paths': {'assigned_at': 'start_date'},
    'rules': [
        {'where': {'product_offering_id.product_specification_id.product_family': ['voip']},
         'preset': {'number_type': 'geographic'}},
        {'where': {'product_status': ['terminated']}, 'preset': {'number_status': 'quarantined'}},
        {'where': {'product_status': ['terminated'], 'termination_reason': ['port_out']},
         'preset': {'number_status': 'ported_out'}},
    ],
    'additional_inputs': [{
        'parent': 'reference.geographic_area', 'parent_column': 'geographic_area_id',
        'where': {}, 'source_paths': {}, 'rules': [],
        'preset': {'allocation_product_id': None, 'assigned_at': None, 'number_status': 'available'},
        'variants': [{'number_type': kind} for kind in ['mobile', 'geographic', 'toll_free']],
    }],
}]
ADDITIONAL_EFFECTS = [{
    'type': 'match', 'table': 'network.msisdn', 'column': 'geographic_area_id',
    'attribute': 'geographic_area_id', 'by': 'commercial.customer.home_geographic_area_id',
    'same_value': True, 'fill_absent': True,
}, {
    'type': 'match', 'table': 'service.customer_facing_service', 'column': 'phone_number_id',
    'attribute': 'allocation_product_id', 'by': 'service.customer_facing_service.product_id',
    'same_value': True, 'fill_absent': True, 'on_missing': 'null',
}]
