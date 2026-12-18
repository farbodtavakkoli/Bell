"""Explicit interval ownership for expanded mapped records.

Admission permits creation while a parent is available. Residency bounds the
created row's lifetime. Existing inherited-record coverage is unchanged.
"""
from datetime import timedelta


def validate_expanded_lifetime(spec, cfg, at):
    if 'expanded_lifetime' not in cfg:
        return []
    errors = []
    policy = cfg['expanded_lifetime']
    if (not isinstance(policy, dict) or set(policy) != {'parent', 'choice'} or
            policy.get('parent') not in ('admission', 'residency') or policy.get('choice') != 'residency'):
        errors.append(f'{at}: expanded_lifetime requires explicit parent admission or residency and choice residency')
    if cfg.get('kind') != 'records' or not isinstance(cfg.get('expand_choice'), str) or not cfg.get('expand_choice') or cfg.get('lifetime') != 'inherit':
        errors.append(f'{at}: expanded_lifetime requires records with expand_choice and lifetime=inherit')
    unsupported = {'additional_inputs', 'augment', 'latest_available', 'historical_references'} & cfg.keys()
    if unsupported:
        errors.append(f'{at}: expanded_lifetime does not support {", ".join(sorted(unsupported))}')
    tables = {table['name']: table for table in spec['tables']}
    columns = {column['name']: column for column in tables.get(cfg.get('table'), {}).get('columns', [])}
    from .behavior_record_ownership import validate_lifecycle_mappings
    errors.extend(validate_lifecycle_mappings(tables.get(cfg.get('table'), {}), cfg, at))
    fields = cfg.get('fields', {})
    for field, role in [('start', 'start_time'), ('end', 'end_time')]:
        column = columns.get(fields.get(field))
        if not column or column.get('type') not in {'date', 'timestamp'} or column.get('role') != role:
            errors.append(f'{at}: expanded_lifetime requires mapped {field} {role} date or timestamp field')
    return errors


def expanded_interval(builder, data, name, candidate, choice, parent, policy):
    """Return a nonempty half-open effective interval, or no eligible overlap."""
    from .behavior_record_ownership import reference_bounds
    start, end = reference_bounds(builder, data, name, candidate, choice)
    if start is None:
        return None
    begin = max(parent['__start'], start)
    if parent.get('__end') is not None and begin >= parent['__end']:
        return None
    if policy['parent'] == 'residency':
        end = min((value for value in (end, parent.get('__end')) if value is not None), default=None)
    if end is not None and begin >= end:
        return None
    return begin, end, start, end


def own_expanded_interval(builder, cfg, row, parent, interval, data, candidate, choice):
    """Plan exact field values and metadata before shaping. Never repair finished rows."""
    from .behavior_records import inherited_lifecycle, _temporal_preset
    start, end, choice_start, choice_end = interval
    table = builder.tables[cfg['table']]
    columns = {column['name']: column for column in table['columns']}
    owned = inherited_lifecycle(table, cfg, row['__preset'], start, end)
    for field, instant in [('start', start), ('end', end)]:
        name = cfg['fields'][field]
        # DATE ends are inclusive public dates. Internal endpoints stay half-open.
        public = instant - timedelta(microseconds=1) if instant is not None and field == 'end' and columns[name]['type'] == 'date' else instant
        owned[name] = None if public is None else _temporal_preset(public, columns[name]['type'])
        row['__preset'][name] = owned[name]
    row['__meta']['records_lifecycle'] = owned
    from .behavior_record_ownership import _receipt
    parent_column = cfg.get('parent_column') or builder.fk(cfg['table'], cfg['parent'])
    row['__meta']['records_owned_references'] = [
        _receipt(builder, data, cfg['parent'], parent, parent_column, cfg['expanded_lifetime']['parent'], {}),
        _receipt(builder, data, choice['table'], candidate, cfg['expand_choice'], 'residency', choice)]
    row['__meta']['expanded_lifetime'] = {
        'parent_column': cfg.get('parent_column') or builder.fk(cfg['table'], cfg['parent']),
        'parent_policy': cfg['expanded_lifetime']['parent'],
        'choice_column': cfg['expand_choice'], 'choice_start': choice_start, 'choice_end': choice_end}


def selected_intervals(parents, chosen, policy, reference_policies=None):
    """Project declared business intervals without altering selected reference rows."""
    intervals = {i: (row['__start'], row.get('__end')) for i, row in chosen.items() if row is not None}
    admission = {i for i, fk in enumerate(parents) if len(fk['columns']) == 1
                 and (reference_policies or {}).get(fk['columns'][0]) == 'admission' and chosen[i] is not None}
    if policy:
        for i, fk in enumerate(parents):
            if chosen[i] is None:
                continue
            if fk['columns'] == [policy['choice_column']]:
                intervals[i] = (policy['choice_start'], policy['choice_end'])
            if fk['columns'] == [policy['parent_column']] and policy['parent_policy'] == 'admission':
                admission.add(i)
    return intervals, admission
