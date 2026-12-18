"""Explicit support-channel and monthly fiber catalogue scenario choices."""
from copy import deepcopy


FIBER_RECURRING_SOURCE_AMOUNT = [50, 200]
FIBER_FAMILY_PATH = 'product_offering_id.product_specification_id.product_family'


def activate_care(binding):
    """Use the declared channel mix for actual problem-triggered contacts.

    Contact causes, counts, timing and unresolved outcomes remain unchanged.
    """
    result = deepcopy(binding)
    contacts = [effect for effect in result.get('effects', [])
        if effect.get('type') == 'follow_up' and effect.get('from') == 'service.service_problem'
        and effect.get('to') == 'operations.customer_interaction'
        and effect.get('preset', {}).get('interaction_reason') == 'technical'
        and effect.get('preset', {}).get('interaction_outcome') == 'ticket_created']
    if len(contacts) != 2:
        raise ValueError('Expected the two fixed/mobile service-problem contact mappings')
    for effect in contacts:
        if effect['preset'].get('channel') != 'call_center':
            raise ValueError('Review the existing problem-contact channel mapping explicitly')
        del effect['preset']['channel']
    return result


def _merge_setting(column, name, by, key, value):
    existing = column.get(name)
    if existing is not None and existing.get('by') != by:
        raise ValueError('Review the existing ' + name + ' mapping explicitly')
    setting = deepcopy(existing) if existing is not None else {'by': by, 'values': {}}
    if key in setting['values']:
        raise ValueError('Review the existing fiber scenario mapping explicitly')
    setting['values'][key] = deepcopy(value)
    column[name] = setting


def activate_fiber(spec):
    """Return an illustrative monthly consumer-fiber price scenario.

    Source charges are uniform in USD50–200 before the existing .9 home-internet
    scale and price rounding. Speed tiers keep the existing within-family price
    ranking. These are scenario assumptions rather than measured operator prices.
    """
    result = deepcopy(spec)
    table = next(table for table in result['tables'] if table['name'] == 'commercial.product_offering_price')
    columns = {column['name']: column for column in table['columns']}
    _merge_setting(columns['amount'], 'ranges', ['price_type', FIBER_FAMILY_PATH],
                   'recurring|fiber_broadband', FIBER_RECURRING_SOURCE_AMOUNT)
    _merge_setting(columns['recurring_period'], 'weights_by', FIBER_FAMILY_PATH,
                   'fiber_broadband', {'month': 1, 'year': 0})
    return result
