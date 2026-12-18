"""Event-time customer context for campaign contacts and outcomes."""
TABLES = []
COLUMNS = {'commercial.campaign_response': [
    'customer_id STRING -> commercial.customer | Customer relationship used for event-time campaign eligibility. Null for prospects without an effective relationship',
]}
SETTINGS = {'commercial.campaign_response': {
    'columns': {'customer_id': {'role': 'foreign_key'}},
}}

REFERENCE_ELIGIBILITY = [{
    'table': 'commercial.campaign_response', 'column': 'customer_id', 'time_column': 'responded_at',
    'source_reference': 'product_order_id.customer_id',
    'match': {'party_role_id.party_id': 'party_id'},
    'cases': [
        {'when': {'marketing_campaign_id.campaign_type': ['retention', 'upsell']},
         'mode': 'effective', 'required': True,
         'effective_interval': {'start': 'customer_since', 'end': 'closed_at'},
         'match_when_present': {'customer_segment': 'marketing_campaign_id.market_segment_id.segment_type'}},
        {'when': {'marketing_campaign_id.campaign_type': ['win_back']},
         'mode': 'closed_before', 'required': True,
         'effective_interval': {'start': 'customer_since', 'end': 'closed_at'},
         'match_when_present': {'customer_segment': 'marketing_campaign_id.market_segment_id.segment_type'}},
        {'when': {'marketing_campaign_id.campaign_type': ['acquisition', 'awareness']},
         'mode': 'effective', 'required': False,
         'effective_interval': {'start': 'customer_since', 'end': 'closed_at'}},
    ],
}]
