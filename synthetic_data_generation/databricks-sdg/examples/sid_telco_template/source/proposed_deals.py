"""Public quantities and unit prices for unfinished sales proposals."""
TABLES = []
COLUMNS = {'commercial.quote': [
    'proposed_product_offering_id STRING -> commercial.product_offering | Proposed catalog offering, absent on event-backed accepted quotes',
    'proposed_quantity INT range(1,1000000) | Number of lines, sites or circuits proposed',
    'proposed_quantity_unit STRING in(line,site,circuit) | What one proposed quantity represents',
    'proposed_unit_monthly_amount DECIMAL(12,2) range(0,100000000) | Public catalog price per proposed unit, normalized to one month',
    'proposed_unit_one_time_amount DECIMAL(12,2) range(0,100000000) | Public catalog one-time charge per proposed unit, zero when absent',
]}
SETTINGS = {'commercial.quote': {'columns': {
    'proposed_quantity': {'role': 'other'},
    'proposed_quantity_unit': {'role': 'category'},
    'proposed_unit_monthly_amount': {'role': 'amount'},
    'proposed_unit_one_time_amount': {'role': 'amount'},
}}}
