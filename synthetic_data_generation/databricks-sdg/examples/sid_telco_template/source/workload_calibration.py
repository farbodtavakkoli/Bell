"""Prepaid refill, plan pricing and fiber workload assumptions for the reference scenario."""
TABLES = []

SETTINGS = {'charging.balance_top_up': {'columns': {'top_up_status': {'value_weights': {'confirmed': 96,
                                                                             'failed': 3,
                                                                             'cancelled': 1,
                                                                             'requested': 1}},
                                         'top_up_channel': {'value_weights': {'card_online': 0.28,
                                                                              'auto_refill': 0.3,
                                                                              'app': 0.22,
                                                                              'retail_voucher': 0.12,
                                                                              'store': 0.05,
                                                                              'partner_retailer': 0.03}}}}}

VOLUMES = {'charging.balance_top_up': {'per': 'charging.balance',
                             'via': ['prepay_balance_id'],
                             'mean': 5.0,
                             'in_window': True}}

BEHAVIORS = [{'kind': 'records',
  'table': 'charging.balance',
  'parent': 'commercial.product',
  'parent_column': 'product_id',
  'needs': ['commercial.product', 'commercial.product_offering'],
  'fields': {'start': 'valid_from', 'end': 'valid_to'},
  'lifetime': 'inherit',
  'where': {'product_offering_id.payment_type': ['prepaid']},
  'preset': {'balance_type': 'monetary', 'unit_of_measure': 'usd'},
  'numeric_ranges': {'remaining_amount': [2, 70]}}]

ADDITIONAL_EFFECTS = [{'type': 'scale',
  'table': 'commercial.product_offering_price',
  'column': 'amount',
  'by': 'commercial.product_offering.payment_type',
  'factors': {'prepaid': 0.45}},
 {'type': 'scale',
  'table': 'usage.broadband_usage_daily',
  'column': 'download_gb',
  'by': 'charging.usage_tariff.sold_download_mbps',
  'among': {'usage_kind': ['broadband']},
  'exponent': 0.25},
 {'type': 'scale',
  'table': 'usage.broadband_usage_daily',
  'column': 'upload_gb',
  'by': 'charging.usage_tariff.sold_download_mbps',
  'among': {'usage_kind': ['broadband']},
  'exponent': 0.25}]
