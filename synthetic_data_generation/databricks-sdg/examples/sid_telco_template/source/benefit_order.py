"""Exact completed-order provenance for commercial benefit applications."""

TABLES = []
COLUMNS = {'commercial.product_price_alteration': [
    'originating_product_order_id STRING -> commercial.product_order | Completed order that produced this benefit application; null when no causal order is proven',
]}
SETTINGS = {'commercial.product_price_alteration': {
    'table': {'completion_independent_of': ['commercial.product_order']},
    'columns': {'originating_product_order_id': {'role': 'foreign_key', 'null_share': 1.0}},
}}
REFERENCE_DESCRIPTIONS = {'commercial.product_price_alteration': {
    'originating_product_order_id': (
        'The completed order that caused this exact benefit application. Its completion_date equals '
        'the benefit valid_from, its customer owns the benefited product, and its completed item '
        'names that product. Benefit validity can continue after order completion. '
        'Join a converted campaign_response through this order to measure actual campaign attribution; '
        'promotion.marketing_campaign_id describes the catalog program and can be null. '
        'A null originating order leaves the application provenance unproven.'),
}}
