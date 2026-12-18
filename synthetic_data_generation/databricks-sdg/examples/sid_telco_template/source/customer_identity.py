"""Synthetic party population and eligible customer-role relationships."""

TABLES = []
SETTINGS = {
    'commercial.party': {'columns': {'party_type': {
        'value_weights': {'individual': .82, 'organization': .18}}}},
    'commercial.customer': {'columns': {'customer_segment': {
        'weights_by': {'by': 'party_role_id.party_id.party_type', 'values': {
            'individual': {'consumer': 75, 'small_business': 7},
            'organization': {'small_business': 10, 'enterprise': 8 / 3,
                             'government': 8 / 3, 'wholesale': 8 / 3}}}}}},
}

IDENTITY_RELATIONSHIPS = [{
    'table': 'commercial.customer', 'reference': 'party_role_id',
    'start': 'customer_since', 'end': 'closed_at', 'start_precision': 'calendar_day',
    'key_namespace': 'sid-customer-role-v1',
    'identity': {'table': 'commercial.party', 'key': 'party_id', 'start': 'created_at', 'end': None},
    'roles': {'table': 'commercial.party_role', 'key': 'party_role_id', 'identity': 'party_id',
              'kind': 'role_type', 'required_value': 'customer', 'start': 'valid_from', 'end': 'valid_to'},
}]

# Synthetic public-sector display names are chosen from the privately planned
# customer segment before the identity group captures its immutable public rows.
IDENTITY_PROFILES = [{
    'table': 'commercial.customer', 'category': 'customer_segment',
    'identity_name': 'party_name',
    'identity_kind': {'column': 'party_type', 'values': ['organization']},
    'aliases': [{'table': 'commercial.organization', 'reference': 'party_id',
                 'columns': ['legal_name', 'trading_name'],
                 'assignments': {'organization_type': {'government': 'government'}}}],
    'cases': {'government': {
        'templates': ['{place} County Council', '{place} Public Health Department',
                      '{place} Department of Transportation', '{place} Public Education Authority',
                      '{place} Municipal Services Authority', '{place} Regional Water Authority'],
        'pools': {'place': ['Riverton', 'Lakeside', 'Fairview', 'Cedar Valley', 'Northfield',
                            'Brookhaven', 'Westhaven', 'Maple Grove', 'Clearwater', 'Pine Ridge',
                            'Oakridge', 'Meadowbrook', 'Silver Lake', 'Hillcrest', 'Stonebridge',
                            'Willow Creek', 'Ashford', 'Elmwood', 'Briarwood', 'Highland']},
    }},
}]
