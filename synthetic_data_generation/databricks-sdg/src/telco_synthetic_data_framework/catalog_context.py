"""Compatibility of optional catalog context with an authoritative parent."""
from datetime import date, datetime, time, timedelta


def compatible_context(owner, context, scope_pairs, row, *, admission_only=False,
                       start_column=None, end_column=None):
    """Keep declared scope and the source interval without moving business facts.

    An empty scope does not declare a restriction. Explicit public dates take
    precedence over internal residency. Date-only ends include the final day.
    """
    if context is None:
        return False
    for owner_column, context_column in scope_pairs:
        wanted, actual = owner.get(owner_column), context.get(context_column)
        if wanted is not None and actual is not None and wanted != actual:
            return False
    start, end = row.get('__start'), row.get('__end')
    if start is None:
        return False
    opened = context.get(start_column or '__start')
    closed = context.get(end_column or '__end')
    if isinstance(opened, date) and not isinstance(opened, datetime):
        opened = datetime.combine(opened, time())
    date_end = isinstance(closed, date) and not isinstance(closed, datetime)
    if date_end:
        closed = datetime.combine(closed + timedelta(days=1), time())
    if start is not None and (opened is None or opened > start or closed is not None and closed < start):
        return False
    if date_end and start is not None and closed <= start:
        return False
    if not admission_only and closed is not None and (end is None or end > closed):
        return False
    return True
