"""Lifecycle ownership for implicit, unversioned characteristic instance values."""
from datetime import datetime, time
import re


def implicit_value_lifecycle(table):
    """Return the one optional interval pair, excluding explicit lifecycle policies."""
    if any(table.get(setting) is not None for setting in ('end_share', 'expiry', 'durations')):
        return None
    if 'history' in table['name'].split('.')[-1].lower().split('_'):
        return None
    temporal = [c for c in table['columns'] if c.get('role') in {'created_at', 'start_time', 'end_time', 'planned_end'}]
    starts = [c for c in temporal if c.get('role') in {'created_at', 'start_time'}]
    ends = [c for c in temporal if c.get('role') == 'end_time']
    if len(starts) != 1 or len(ends) != 1 or any(c.get('role') == 'planned_end' for c in temporal):
        return None
    if not ends[0].get('nullable', True) or any(c['type'] not in {'date', 'timestamp'} for c in temporal):
        return None
    if any(c['name'] in table.get('primary_key', []) for c in temporal):
        return None
    if any(re.search(r'(^|_)(version|revision|sequence)(_|$)', c['name'], re.I) for c in table['columns']):
        return None
    settings = ('offset', 'ranges', 'weights_by', 'value_weights', 'null_when', 'null_share', 'allowed_values')
    if any(any(c.get(setting) is not None for setting in settings) for c in temporal):
        return None
    return starts[0], ends[0]


def assigned_value_references(table, parents, chosen, preset, anchor, optional_shares, rng, key):
    """Resolve existing keyed assignments before deriving an implicit value interval.

    Parent selection and eligibility have already run. This only applies the same optional
    null and one-of choices used by ordinary row construction, without choosing new parents.
    """
    assigned = {}
    for index, fk in enumerate(parents):
        parent = chosen[index]
        assigned.update({child: parent[target] if parent is not None else None
                         for child, target in zip(fk['columns'], fk['references_columns'])})
    for fk in parents:
        share = optional_shares.get(id(fk))
        if share and fk is not anchor and rng.uniform(*key, fk['columns'][0], 'optional') < share:
            assigned.update({column: None for column in fk['columns']})
    assigned.update(preset)
    for group in table.get('one_of', []):
        columns = [column for column in group['columns'] if column in assigned]
        present = [column for column in columns if assigned.get(column) is not None]
        if len(present) < 2:
            continue
        salt = assigned.get(anchor['columns'][0]) if anchor is not None and len(anchor['columns']) == 1 else key
        pick = rng.choice(columns, table['name'], 'one-of', str(salt),
                          weights=[float(weight) for weight in group.get('weights') or [1.0] * len(columns)])
        pick = pick if assigned.get(pick) is not None else present[0]
        assigned.update({column: None for column in columns if column != pick})
    effective = {index: parent if parent is not None and all(
        assigned.get(child) == parent[target] for child, target in zip(parents[index]['columns'], parents[index]['references_columns'])) else None
        for index, parent in chosen.items()}
    return assigned, effective


def capture_value_lifecycle(table, row, start, end, parents, tables):
    """Record expected boundaries before finalization, including parent identity and intervals."""
    pair = implicit_value_lifecycle(table)
    if pair is None:
        raise ValueError(f"{table['name']}: implicit characteristic lifecycle is explicitly configured")
    start_column, end_column = pair
    first = start.date() if start_column['type'] == 'date' else start
    last = None if end is None else end.date() if end_column['type'] == 'date' else end
    values = {start_column['name']: first, end_column['name']: last,
              '__start': datetime.combine(first, time()) if start_column['type'] == 'date' else first,
              '__end': datetime.combine(last, time(23, 59, 59)) if last is not None and end_column['type'] == 'date' else last}
    snapshots = []
    for fk, parent in parents:
        values.update({child: row.get(child) for child in fk['columns']})
        if parent is None:
            continue
        if any(row.get(child) != parent[target] for child, target in zip(fk['columns'], fk['references_columns'])):
            continue  # an optional reference was deliberately left empty during row construction
        parent_table = tables[fk['references_table']]
        keys = parent_table.get('primary_key', [])
        if not keys:
            raise ValueError(f"{table['name']}: characteristic owner reference requires a primary key")
        boundaries = {c['name']: parent.get(c['name']) for c in parent_table['columns']
                      if c.get('role') in {'created_at', 'start_time', 'end_time'} and c['type'] in {'date', 'timestamp'}}
        boundaries.update({name: parent.get(name) for name in ('__start', '__end')})
        snapshots.append({'table': fk['references_table'], 'key': {k: parent[k] for k in keys}, 'boundaries': boundaries})
    return {'values': values, 'parents': snapshots}


def validate_value_lifecycles(data):
    """Reject changed value or parent intervals after shaping. Never modify rows."""
    errors, indexes = [], {}
    for table, rows in data.items():
        for row in rows:
            receipt = row.get('__meta', {}).get('characteristic_lifecycle')
            if not receipt:
                continue
            for column, expected in receipt['values'].items():
                if row.get(column) != expected:
                    errors.append(f'{table}.{column}: inherited characteristic lifecycle changed during generation')
            for parent in receipt['parents']:
                keys = tuple(parent['key'])
                identity = parent['table'], keys
                if identity not in indexes:
                    index = {}
                    for candidate in data.get(parent['table'], []):
                        index.setdefault(tuple(candidate.get(k) for k in keys), []).append(candidate)
                    indexes[identity] = index
                matches = indexes[identity].get(tuple(parent['key'][k] for k in keys), [])
                if len(matches) != 1 or any(matches[0].get(k) != v for k, v in parent['boundaries'].items()):
                    errors.append(f'{table}: characteristic parent lifecycle changed during generation')
    return errors
