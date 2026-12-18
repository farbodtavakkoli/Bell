"""Map private joint ticket/work/attendance completion for SID field repairs."""
from copy import deepcopy


TICKET_COMPLETION = {
    'table': 'operations.trouble_ticket',
    'reference': 'trouble_ticket_id',
    'resolved': 'resolved_at',
    'closed': 'closed_at',
    'state': 'ticket_status',
    'resolution': 'resolution_code',
    'values': ['technician_dispatched', 'device_replaced'],
    'done': ['resolved', 'closed'],
    'pending': 'pending',
    'cancelled': 'cancelled',
}


def activate(binding):
    """Return explicit completion ownership without changing field timing draws."""
    result = deepcopy(binding)
    matching = [cfg for cfg in result.get('behaviors', [])
                if cfg.get('kind') == 'visits' and cfg.get('table') == 'operations.appointment']
    if len(matching) != 1 or matching[0].get('execution') is None:
        raise ValueError('SID field completion requires exactly one appointment actual-execution behavior')
    if matching[0].get('ticket_completion') is not None:
        raise ValueError('SID ticket completion already has an owner')
    matching[0]['ticket_completion'] = deepcopy(TICKET_COMPLETION)
    return result
