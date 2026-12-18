"""Explicit optional actual field execution independent of promised windows."""
from copy import deepcopy


EXECUTION = {
    'arrival_minutes': [0, 90],
    'work_minutes': [135, 240],
    'disruption_share': 0.08,
    'disruption_hours': [12, 72],
    'missed_share': 0.03,
}


def activate(binding):
    """Return a binding with illustrative, uncalibrated field timing assumptions.

    The work-duration floor covers the example's independently inferred attendance
    labor range. The recipe does not impose an on-time performance quota.
    """
    result = deepcopy(binding)
    matching = [cfg for cfg in result.get('behaviors', [])
                if cfg.get('kind') == 'visits' and cfg.get('table') == 'operations.appointment']
    if len(matching) != 1:
        raise ValueError('Expected exactly one SID appointment visits behavior')
    if matching[0].get('execution') is not None:
        raise ValueError('Visit execution is already configured; review its existing assumptions explicitly')
    matching[0]['execution'] = deepcopy(EXECUTION)
    return result
