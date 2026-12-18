"""Optional canonical causal follow-ups for shared physical resources."""
from math import isfinite


def validate_distinct(tables, effect, where):
    """Require explicit copied group/order values and stable causal identities."""
    errors = []
    if 'distinct_by' not in effect:
        return [f'{where}: order_by requires distinct_by']
    if 'via' not in effect:
        errors.append(f'{where}: distinct_by requires an explicit via path')
    from .effects import _follow_up_path
    try:
        parent, _ = _follow_up_path(tables, effect)
    except (KeyError, ValueError):
        return errors + [f'{where}: distinct_by requires a valid routed parent']
    for name in (effect['from'], parent):
        if not tables[name].get('primary_key'):
            errors.append(f'{where}: distinct_by requires source and parent primary keys')
    copied = set()
    for option in ('source_paths', 'parent_paths'):
        if isinstance(effect.get(option), dict):
            copied.update(effect[option])
    target = {c['name']: c for c in tables[effect['to']]['columns']}
    for option in ('distinct_by', 'order_by'):
        paths = effect.get(option)
        if (not isinstance(paths, list) or not paths or
                any(not isinstance(path, str) for path in paths) or
                len(set(paths)) != len(paths)):
            errors.append(f'{where}: {option} must be a nonempty unique list of copied output columns')
            continue
        for output in paths:
            column = target.get(output)
            kind = column['type'].lower().split('(')[0] if column else None
            if output not in copied or kind not in {'string', 'int', 'long', 'bigint', 'float', 'double', 'decimal', 'boolean', 'date', 'timestamp'}:
                errors.append(f'{where}: {option} requires copied scalar output columns')
    return errors


def identity(table, row):
    """A sortable stable identity, independent of the input row order."""
    values = tuple(row.get(column) for column in table['primary_key'])
    if any(value is None for value in values):
        raise ValueError('distinct_by requires nonnull source and parent primary keys')
    return tuple((type(value).__name__, str(value)) for value in values)


def prevalidate_identities(table, rows):
    keys = [identity(table, row) for row in rows]
    if len(keys) != len(set(keys)):
        raise ValueError('distinct_by requires unique source and parent primary keys')


def select(candidates, effect, e_index, rng):
    """Choose a causal row once per group, then sample the group once."""
    groups = {}
    for row, source_key, parent_key in candidates:
        values = row['__preset']
        for column in effect['distinct_by'] + effect['order_by']:
            value = values.get(column)
            if value is None or isinstance(value, float) and not isfinite(value):
                raise ValueError(f'distinct_by/order_by requires nonnull finite copied value {column!r}')
        group = tuple(values[column] for column in effect['distinct_by'])
        order = tuple(values[column] for column in effect['order_by']) + (source_key, parent_key)
        if group not in groups or order < groups[group][0]:
            groups[group] = (order, row)
    result = []
    for group in sorted(groups, key=lambda values: tuple((type(value).__name__, str(value)) for value in values)):
        if rng.uniform('effect-distinct', e_index, group) < float(effect.get('share', 1.0)):
            result.append(groups[group][1])
    return result
