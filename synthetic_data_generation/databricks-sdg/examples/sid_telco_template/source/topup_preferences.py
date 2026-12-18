"""Reference assumption: prepaid lines usually reuse their top-up channel."""
from copy import deepcopy

PREFERENCES = [{'table': 'charging.balance_top_up', 'column': 'top_up_channel',
                'entity': 'prepay_balance_id.product_id', 'independent_share': .1}]


def activate(binding):
    result = deepcopy(binding)
    parameters = result.setdefault('parameters', {})
    existing = parameters.get('event_category_preferences')
    if existing is not None and existing != PREFERENCES:
        raise ValueError('Reference top-up preference mapping conflicts with existing configuration')
    parameters['event_category_preferences'] = deepcopy(PREFERENCES)
    return result
