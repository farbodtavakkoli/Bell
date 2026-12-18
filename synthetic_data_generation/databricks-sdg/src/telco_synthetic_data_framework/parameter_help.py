"""What each behaviour parameter in ``packs.DEFAULT_PARAMETERS`` controls, from the table in
docs/reference.md (tests/test_effects.py keeps the two in step). Used by ``draft-settings``."""

PARAMETER_HELP: dict[str, str] = {'bill_cycle_days': 'Days of the month bills are issued',
 'bill_jump_contact_multiplier': 'After a bill 30% above the last',
 'cell_event_days_per_cell': 'Event days per cell in the window (a match, a concert); share of nearby lines that '
                             'visit and add data sessions (with cell_event_visitor_share)',
 'cell_event_visitor_share': 'Event days per cell in the window (a match, a concert); share of nearby lines that '
                             'visit and add data sessions (with cell_event_days_per_cell)',
 'channel_resolution_multiplier': 'Resolution time by channel (your channel values, matched by word)',
 'commercial_promotions': 'Optional mapped activation/upgrade orders, explicitly eligible offers and shared effective-dated bill benefits. Default null.',
 'collection_timeline': 'Optional cash-backed collection episodes with explicit case columns, states and escalation delays. Requires financial_timeline. Default null.',
 'contact_propensity_spread': 'How unequal customers are (repeat callers)',
 'line_cancel_contact_share': 'Share of line cancellations that start with a contact about the line 1 to 14 days before',
 'contacts_before_churn_days': 'Contact rate multiplier in the days before a customer leaves (with '
                               'contacts_before_churn_multiplier)',
 'contacts_before_churn_multiplier': 'Contact rate multiplier in the days before a customer leaves (with '
                                     'contacts_before_churn_days)',
 'data_session_mb': 'Median data per session in MB. Mobile-sized by default; fixed broadband households use several '
                    'GB a day, so raise it (or the data events per day)',
 'degraded_cell_share': 'Cells with a degraded period whose traffic moves to a neighbour',
 'discount_share_of_price': 'Size of a discount line as a share of the plan price',
 'dormant_line_share': 'Lines that are never used (spare SIMs, unused prepaid); how much likelier for prepaid (with '
                       'prepaid_dormancy_multiplier)',
 'extra_line_cancel_share': 'Share of lines cancelled on their own per 90 days',
 'subscription_cancellation_exposure': 'Optional admitted_time scales independent line cancellation risk by actual active days after relationship admission. Null keeps the existing window-based behavior. Inherited closures remain authoritative.',
 'bundle_churn_factor': 'Line cancellations of a customer holding two or more product lines, against one',
 'extra_line_median': 'Chance a bill carries an extra one-off line (fees, add-ons) per line; its median amount (with '
                      'extra_line_probability)',
 'extra_line_probability': 'Chance a bill carries an extra one-off line (fees, add-ons) per line; its median amount '
                           '(with extra_line_median)',
 'first_months_churn': 'Churn multiplier in the first 90 days (contracts, onboarding)',
 'home_cell_share': 'Cells a line usually uses; share of its usage on them (with home_cells_per_line)',
 'home_cells_per_line': 'Cells a line usually uses; share of its usage on them (with home_cell_share)',
 'invoice_due_days': 'Days from bill to due date',
 'late_payer_billing_contact_multiplier': 'Late payers about bills',
 'late_payer_churn_multiplier': 'Late and non-paying accounts churn more',
 'mobile_line_share': 'Lines on the move all day',
 'new_line_contact_multiplier': 'First 30 days of a line',
 'successor_offerings': 'New plans replace a plan already off sale: same allowance and payment type, the old one slightly cheaper and retired the day the new one launches',
 'newest_offerings': 'Plans launched within the last year',
 'newest_technology_capable_share': 'Devices that can use the newest technology',
 'newest_technology_dense_region_weight': 'Regions with more sites (big cities) get more recent sites and more of the newest technology: density = (sites / mean sites per region) ** weight',
 'newest_technology_share_of_new_sites': 'Sites commissioned since this year mostly carry the newest technology (5G) '
                                         '(with newest_technology_since_year)',
 'newest_technology_since_year': 'Sites commissioned since this year mostly carry the newest technology (5G) (with '
                                 'newest_technology_share_of_new_sites)',
 'newest_technology_volume_multiplier': 'Data per session on the newest technology',
 'offering_price_tiers': 'The range catalog prices span, cheapest to dearest plan (also the fallback when the '
                         'catalog has no price column). Consumer-sized by default: set enterprise or wholesale tiers '
                         'for business schemas, e.g. [500, 1000, 2500, 5000, 10000]',
 'outage_hours_median': 'Outages per network element per month (fragile elements more); median outage length in '
                        'hours (with outages_per_element_month)',
 'outage_ticket_multiplier': "Contact lift while the customer's element is down",
 'outages_per_element_month': 'Outages per network element per month (fragile elements more); median outage length '
                              'in hours (with outage_hours_median)',
 'overage_billable_gb_max': 'Overage price per GB over the allowance; most one bill charges; billable GB taper off '
                            'towards this many (with overage_charge_per_gb, overage_cap)',
 'older_technology_coverage_exponent': 'Customers mostly on older-technology cells raise more network contacts: 15% network share times (their older-cell share / mean) ** exponent, at most 60%',
 'overage_cap': 'Overage price per GB over the allowance; most one bill charges; billable GB taper off towards this '
                'many (with overage_charge_per_gb, overage_billable_gb_max)',
 'overage_charge_per_gb': 'Overage price per GB over the allowance; most one bill charges; billable GB taper off '
                          'towards this many (with overage_cap, overage_billable_gb_max)',
 'overage_plan_contact_multiplier': 'After an overage bill or a trip (with roaming_contact_multiplier)',
 'partial_payment_probability': 'Base share of partial payments (higher for late payers)',
 'failed_payment_share': 'Share of bills whose first payment attempt fails (declined card, returned debit) before the '
                         'payment that settles it, by payer profile; accounts that stop paying only have failed attempts',
 'payer_risk': 'Payer profiles that follow a rating held elsewhere, such as a party\'s credit profile: {table, column, '
               'factors: {rating: {profile: factor}}}',
 'financial_timeline': 'Optional {history_months: 6}, 1 to 36 opening calendar months. Enables as-of payment/risk history and residual collection balances.',
 'payer_mix': 'Per payer type: [share, on-time probability, on-time lag low, high, late lag low, high] in days',
 'payment_method_channels': 'Optional mapping of each allowed payment method to its compatible allowed channels. Default null.',
 'payment_method_words': 'Which method and channel values each payer type uses',
 'plan_change_contact_share': 'Plan changes preceded by a contact',
 'plan_change_group': 'Optional table.column reachable from an offering. Plan changes stay within this family or technology group.',
 'plan_change_share_per_quarter': 'Lines changing plan per 90 days (60% up, 40% down)',
 'prepaid_churn_multiplier': 'Prepaid lines are cancelled more',
 'prepaid_dormancy_multiplier': 'Lines that are never used (spare SIMs, unused prepaid); how much likelier for '
                                'prepaid (with dormant_line_share)',
 'prepaid_data_stops_at_allowance': 'Prepaid data stops for the rest of the month once the plan allowance is used',
 'prepaid_offering_share': 'Share of plans that are prepaid',
 'prepaid_preference': 'Weight of prepaid plans by segment',
 'promo_discount_share_new_lines': 'Chance a line in its first 120 days carries a promotional discount (older lines '
                                   "use the segment's discount_share)",
 'resolution_hours': 'Lognormal medians and spread; share of complex cases, higher in outages and for network faults, lower for billing questions',
 'retired_offering_share': 'Share of older offerings withdrawn from sale before the window (needs an offering end '
                           'column); earlier lines stay on them',
 'roaming_by_segment': 'Share of lines that take a trip in the window; how much more often each segment travels '
                       '(with roaming_traveller_share)',
 'roaming_charge_per_gb': 'Roaming prices on the bill (with roaming_charge_per_minute)',
 'roaming_charge_per_minute': 'Roaming prices on the bill (with roaming_charge_per_gb)',
 'roaming_contact_multiplier': 'After an overage bill or a trip (with overage_plan_contact_multiplier)',
 'exclusive_supply': 'Optional mapped demand-backed typed inventory commissioned at public service starts. Retains ordinary spare stock and strict exclusive coverage. Default null.',
 'subscriber_resources': 'Optional mapped subscriber-owned SIM reservations and technology-compatible service realization. Default null.',
 'roaming_trips': 'Optional mapped generic roaming event table, customer FK path, traveler probability and trip duration; care uses actual generated events. Default null.',
 'roaming_traveller_share': 'Share of lines that take a trip in the window; how much more often each segment travels '
                            '(with roaming_by_segment)',
 'segment_mix': 'Share of customers per segment (matched to your segment values by word)',
 'segment_profiles': 'Per segment: subscriptions (lines multiplier), plan_tier_preference, churn, autopay, '
                     'discount_share',
 'subscriptions_per_customer': 'Average lines per consumer customer',
 'tax_rate': 'Base tax rate, varied by customer region',
 'segment_tenure_exponent': 'Customers in segments that churn less have longer tenure: tenure times (segment churn) ** -exponent',
 'tenure_churn': 'Churn multiplier for tenure under 1 year, 1-2 years, longer',
 'tickets_per_customer_month': 'Base contact rate',
 'usage_events_per_day': 'Events per line per day by type (your type values); a usage table without a type column '
                         'uses data',
 'offering_mix': 'Share of new lines by a column of a row the offering references (a product line): '
                 '{"by": "table.column", "shares": {value: share}, "by_segment": {"enterprise": {...}}}',
 'single_line_offering_where': 'Optional direct offering-column filters for standalone shaping, subscriptions, implicit offering/price references, characteristic tiers and tariffs, such as {"is_bundle": [false]}. Explicit catalog records and preset references retain the complete catalog.',
 'usage_lines': 'Which lines get usage records when the subscription table also holds other products: '
                '{"by": "table.column", "values": [...]} on a row the line references (default: every line)',
 'young_age': 'Customers under this age prefer prepaid more and leave more often (needs a birth date) (with '
              'young_prepaid_preference, young_churn_multiplier)',
 'young_churn_multiplier': 'Customers under this age prefer prepaid more and leave more often (needs a birth date) '
                           '(with young_age, young_prepaid_preference)',
 'young_prepaid_preference': 'Customers under this age prefer prepaid more and leave more often (needs a birth date) '
                             '(with young_age, young_churn_multiplier)',
 'zero_usage_share': 'Failed calls and signalling-only sessions'}
