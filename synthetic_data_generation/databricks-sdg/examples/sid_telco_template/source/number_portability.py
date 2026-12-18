"""Owned number-port attempts and completed ports tied to service evidence."""

TABLES = []
COLUMNS = {'network.number_portability_request': [
    'source_service_order_item_id STRING -> service.service_order_item | Completed telephone ADD item attributed to an incoming port in the synthetic scenario. Empty for other requests',
]}
ATTEMPT_STATES = {'submitted': .45, 'confirmed': .15, 'rejected': .25, 'cancelled': .15}
TELEPHONE_SERVICES = ['mobile_voice', 'mobile_data', 'messaging', 'voip']

SETTINGS = {'network.number_portability_request': {'columns': {
    'customer_id': {'null_share': 0},
    'customer_facing_service_id': {'null_share': 0},
    'source_service_order_item_id': {'role': 'foreign_key', 'null_share': 1},
    'request_status': {'weights_by': {'by': 'direction',
                                   'values': {'port_in': ATTEMPT_STATES, 'port_out': ATTEMPT_STATES}}},
    'completed_at': {'null_when': {'request_status': list(ATTEMPT_STATES)}},
    'rejection_reason': {'null_when': {'request_status': ['submitted', 'confirmed', 'completed', 'cancelled']}},
}}}
VOLUMES = {'network.number_portability_request': {
    'per': 'service.customer_facing_service', 'via': ['customer_facing_service_id'],
    'mean': 1.2,
    'where': {'service_specification_id.service_type': TELEPHONE_SERVICES},
    'where_not': {'phone_number_id': [None]},
}}

ADDITIONAL_EFFECTS = [{
    'type': 'follow_up', 'from': 'service.service_order_item', 'to': 'network.number_portability_request',
    'via': ['service.service_order_item.customer_facing_service_id'],
    'from_time': 'end', 'after_hours': [-48, -2], 'share': .25,
    'where': {'action': ['add'], 'item_status': ['completed']},
    'preset': {'direction': 'port_in', 'request_status': 'completed', 'rejection_reason': None},
    'source_paths': {'completed_at': 'completed_at'},
    'parent_paths': {'customer_id': 'product_id.customer_id', 'phone_number_id': 'phone_number_id'},
    'distinct_by': ['phone_number_id'], 'order_by': ['completed_at'],
}, {
    'type': 'follow_up', 'from': 'commercial.product', 'to': 'network.number_portability_request',
    'via': ['service.customer_facing_service.product_id'],
    'from_time': 'end', 'after_hours': [-48, -2], 'share': 1,
    'where': {'termination_reason': ['port_out'], 'product_status': ['terminated']},
    'parent_where': {'service_status': ['terminated', 'inactive']},
    'parent_where_not': {'end_date': [None]},
    'preset': {'direction': 'port_out', 'request_status': 'completed', 'rejection_reason': None,
               'source_service_order_item_id': None},
    'source_paths': {'completed_at': 'termination_date'},
    'parent_paths': {'customer_id': 'product_id.customer_id', 'phone_number_id': 'phone_number_id'},
    'distinct_by': ['phone_number_id'], 'order_by': ['completed_at'],
}]
