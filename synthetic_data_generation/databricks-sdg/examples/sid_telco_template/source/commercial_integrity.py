"""Contract settlement accounts and offered fixed-service qualification context."""
from copy import deepcopy

from network_inventory import VOLUMES as NETWORK_VOLUMES

FIXED_FAMILIES = ['fiber_broadband', 'dsl_broadband', 'fixed_wireless', 'dedicated_internet', 'ethernet']

TABLES = []

COLUMNS = {
    'commercial.settlement_account': [
        'valid_from TIMESTAMP nn | Account effective from this instant',
        'valid_to TIMESTAMP | Account effective through this instant; null while ongoing',
    ],
    'commercial.partner_agreement': [
        'settlement_account_id STRING nn -> commercial.settlement_account | Account designated by the partner agreement',
    ],
    'service.service_qualification': [
        'product_specification_id STRING nn -> commercial.product_specification | Product specification requested at the address',
        'product_offering_id STRING nn -> commercial.product_offering | Fixed-service offering requested at the address',
        'product_spec_service_spec_id STRING nn -> commercial.product_spec_service_spec | Catalog realization connecting the requested product and service specifications',
    ],
}

SETTINGS = {
    'commercial.settlement_account': {
        'table': {'temporal_order': [['valid_from', 'valid_to']]},
        'columns': {'valid_from': {'role': 'start_time'}, 'valid_to': {'role': 'end_time'}},
    },
    'commercial.partner_agreement': {
        'columns': {'settlement_account_id': {'role': 'foreign_key'}},
    },
    'commercial.partner_settlement': {
        'table': {'reporting_intervals': [{
            'start': 'period_start', 'end': 'period_end', 'duration_days': [1, 31],
            'within': [
                {'start': 'partner_agreement_id.start_date', 'end': 'partner_agreement_id.end_date'},
                {'start': 'settlement_account_id.valid_from', 'end': 'settlement_account_id.valid_to'},
            ],
        }]},
        'columns': {'period_start': {'role': 'event_date'}, 'period_end': {'role': 'event_date'},
                    'settlement_status': {'role': 'category'},
                    'direction': {'weights_by': {
                        'by': ['partner_agreement_id.agreement_type',
                               'partner_agreement_id.partner_id.partner_type'],
                        'values': {
                            'supply|device_manufacturer': {'payable': 1},
                            'supply|network_vendor': {'payable': 1},
                            'field_services|field_contractor': {'payable': 1},
                            'dealer_commission|authorized_dealer': {'payable': 1},
                            'wholesale_mvno|mvno': {'receivable': 1},
                        },
                    }}},
    },
    'service.service_qualification': {
        'table': {'description': 'An address check for a requested fixed-service offering and its compatible customer-facing service specification (SID ServiceQualification; TMF645).'},
        'columns': {
            'product_specification_id': {'role': 'foreign_key'},
            'product_offering_id': {'role': 'foreign_key'},
            'product_spec_service_spec_id': {'role': 'foreign_key'},
            'max_download_mbps': {
                'null_when': {'qualification_result': ['unqualified']},
            },
        },
    },
}

VOLUMES = {
    'commercial.settlement_account': {'per': 'commercial.partner', 'via': ['partner_id'], 'mean': 0},
    'service.service_qualification': {
        'per': 'commercial.product_specification', 'via': ['product_specification_id'],
        'where': {'product_family': FIXED_FAMILIES},
        'per_customer': 2.4, 'in_window': True,
    },
    'service.service_specification': deepcopy(NETWORK_VOLUMES['service.service_specification']),
}
VOLUMES['service.service_specification']['catalog_entries'].extend([
    {'service_specification_id': 'SS-CFS-' + family.upper().replace('_', '-'),
     'name': family.replace('_', ' ').title() + ' Customer Service',
     'specification_type': 'customer_facing', 'service_type': family, 'lifecycle_status': 'active'}
    for family in FIXED_FAMILIES
])

BEHAVIORS = [{
    'kind': 'records', 'table': 'commercial.settlement_account',
    'parent': 'commercial.partner', 'parent_column': 'partner_id',
    'fields': {'start': 'valid_from', 'end': 'valid_to'},
    'needs': ['commercial.partner'], 'lifetime': 'inherit',
    'preset': {'account_status': 'active'},
}]

ADDITIONAL_EFFECTS = [
    {
        'type': 'match', 'table': 'commercial.product_spec_service_spec',
        'column': 'service_specification_id', 'attribute': 'service_type',
        'by': 'commercial.product_specification.product_family',
        'map': {family: [family] for family in FIXED_FAMILIES},
        'among': {'specification_type': ['customer_facing'], 'lifecycle_status': ['active']},
    },
    {
        'type': 'match', 'table': 'commercial.product_offering', 'column': 'offering_type',
        'by': 'commercial.product_specification.product_family',
        'map': {family: ['plan'] for family in FIXED_FAMILIES},
    },
    {
        'type': 'match', 'table': 'commercial.partner_agreement',
        'column': 'settlement_account_id', 'attribute': 'partner_id',
        'by': 'commercial.partner.partner_id', 'same_value': True,
    },
    {
        'type': 'match', 'table': 'commercial.partner_agreement',
        'column': 'settlement_currency',
        'by': 'commercial.settlement_account.settlement_currency', 'same_value': True,
    },
    {
        'type': 'match', 'table': 'commercial.partner_settlement',
        'column': 'settlement_account_id', 'attribute': 'settlement_account_id',
        'by': 'commercial.partner_agreement.settlement_account_id', 'same_value': True,
    },
    {
        'type': 'match', 'table': 'service.service_qualification',
        'column': 'product_offering_id', 'attribute': 'product_specification_id',
        'by': 'commercial.product_specification.product_specification_id', 'same_value': True,
        'among': {'offering_type': ['plan']},
    },
    {
        'type': 'match', 'table': 'service.service_qualification',
        'column': 'product_spec_service_spec_id', 'attribute': 'product_specification_id',
        'by': 'commercial.product_specification.product_specification_id', 'same_value': True,
    },
    {
        'type': 'match', 'table': 'service.service_qualification',
        'column': 'service_specification_id', 'attribute': 'service_specification_id',
        'by': 'commercial.product_spec_service_spec.service_specification_id', 'same_value': True,
        'among': {'specification_type': ['customer_facing']},
    },
    {
        'type': 'match', 'table': 'commercial.product_price_alteration',
        'column': 'promotion_id', 'attribute': 'product_offering_id',
        'by': 'commercial.product_offering_history.product_offering_id', 'same_value': True,
        'history_match': {
            'source': 'product_id', 'entity': 'product_id',
            'start': 'valid_from', 'end': 'valid_to', 'time_column': 'valid_from',
            'target_interval': {'start': 'valid_from', 'end': 'valid_to'},
            'allow_null_attribute': True, 'unmatched': 'null',
        },
    },
    {
        'type': 'match', 'table': 'commercial.quote',
        'column': 'sales_channel_id', 'attribute': 'channel_type',
        'by': 'commercial.party.party_type',
        'map': {'organization': ['business_sales', 'online', 'telesales']},
        'weights': {'business_sales': 0.7, 'online': 0.2, 'telesales': 0.1},
    },
]
