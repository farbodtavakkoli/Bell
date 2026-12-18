"""Explicit active-time cancellation risk for the SID subscription recipe."""
from copy import deepcopy


def activate(binding):
    """Return a binding that scales independent cancellations by admitted time.

    Existing per-90-day rates, prepaid, price, segment and bundle factors are
    retained. This changes product-cancellation exposure, not customer churn
    definitions or the mapping of product events to customer exits.
    """
    result=deepcopy(binding)
    result.setdefault('parameters',{})['subscription_cancellation_exposure']='admitted_time'
    return result
