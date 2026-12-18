"""Known current contractual terms, separate from actual agreement closure."""
TABLES = []
COLUMNS = {'commercial.agreement': [
    'current_term_start_date DATE | Start of the known current contractual term',
    'scheduled_end_date DATE | Last covered date of the known current term, before renewal or expiry',
]}
SETTINGS = {'commercial.agreement': {
    'table': {'contract_terms': {
        'start': 'start_date', 'signed': 'signed_date', 'actual_end': 'end_date',
        'months': 'term_months', 'auto_renew': 'auto_renew', 'status': 'agreement_status',
        'current_start': 'current_term_start_date', 'scheduled_end': 'scheduled_end_date',
        'active_values': ['active'], 'policy': 'automatic_at_boundary',
    }},
    'columns': {'current_term_start_date': {'role': 'other'}, 'scheduled_end_date': {'role': 'planned_end'}},
}}
