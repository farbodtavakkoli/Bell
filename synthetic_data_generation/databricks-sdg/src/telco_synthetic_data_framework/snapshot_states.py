"""Derive current inventory states from explicitly mapped assignment intervals."""
from __future__ import annotations

from datetime import datetime, time

from .spec import is_final, table_index


def validate(spec, binding):
    """Reject invalid snapshot mappings before generating any rows."""
    tables = table_index(spec)
    configs = (binding or {}).get('snapshot_states', [])
    if not isinstance(configs, list):
        return ['snapshot_states: must be a list']
    errors, outputs = [], set()
    for index, cfg in enumerate(configs):
        at = f'snapshot_states[{index}]'
        if not isinstance(cfg, dict):
            errors.append(f'{at}: must be an object')
            continue
        if any(not isinstance(cfg.get(field), str) or not cfg[field]
               for field in ('table', 'key', 'state', 'history', 'reference', 'start', 'end')):
            errors.append(f'{at}: table, key, state, history, reference, start and end must be nonempty column or table names')
            continue
        target, history = tables.get(cfg.get('table')), tables.get(cfg.get('history'))
        if target is None or history is None:
            errors.append(f'{at}: table and history must exist in the spec')
            continue
        derived = (binding or {}).get('derived', {})
        if cfg['table'] in derived or cfg['history'] in derived:
            errors.append(f'{at}: table and history must be generated source tables, not derived tables')
        columns = {c['name']: c for c in target['columns']}
        source = {c['name']: c for c in history['columns']}
        key, state = cfg.get('key'), cfg.get('state')
        if target.get('primary_key') != [key]:
            errors.append(f'{at}: key must name the target single-column primary key')
        if state not in columns or columns[state].get('role') != 'status' or columns[state]['type'] != 'string':
            errors.append(f'{at}: state must name a string status column')
        output = (cfg['table'], state)
        if output in outputs:
            errors.append(f'{at}: duplicate snapshot state target')
        outputs.add(output)
        reference = cfg.get('reference')
        if not any(f['columns'] == [reference] and f['references_table'] == cfg['table']
                   and f['references_columns'] == [key] for f in history.get('foreign_keys', [])):
            errors.append(f'{at}: reference must be a history foreign key to the target key')
        for field in ('start', 'end'):
            if source.get(cfg.get(field), {}).get('type') not in {'date', 'timestamp'}:
                errors.append(f'{at}: {field} must name a history date or timestamp column')
        if cfg.get('start') == cfg.get('end'):
            errors.append(f'{at}: start and end must be distinct columns')
        assigned = cfg.get('assigned')
        if not isinstance(assigned, str) or not assigned:
            errors.append(f'{at}: assigned must be a nonempty status value')
        states = [assigned] if isinstance(assigned, str) else []
        for field in ('unassigned', 'released'):
            if field == 'released' and field not in cfg:
                continue
            values = cfg.get(field)
            if not isinstance(values, list) or not values or any(not isinstance(v, str) or not v for v in values):
                errors.append(f'{at}: {field} must be a nonempty list of status values')
                continue
            if len(values) != len(set(values)):
                errors.append(f'{at}: {field} values must be unique')
            if assigned in values:
                errors.append(f'{at}: assigned must differ from {field} states')
            states.extend(values)
        allowed = columns.get(state, {}).get('allowed_values')
        if allowed and any(value not in allowed for value in states):
            errors.append(f'{at}: states must use the declared allowed values')
        if any(is_final(value, table=target) for value in states):
            errors.append(f'{at}: snapshot states must be ongoing states, not terminal lifecycle states')
    return errors


def _ts(value):
    return value if value is None or isinstance(value, datetime) else datetime.combine(value, time())


def apply(binding, data, snapshot, rng):
    """Synchronize live targets using half-open public history intervals at the snapshot.

    Released targets have a completed assignment by the snapshot. Future assignments
    do not count as prior use. Ended or not-yet-created targets keep their lifecycle state.
    """
    for cfg in (binding or {}).get('snapshot_states', []):
        active, used = set(), set()
        for history in data.get(cfg['history'], []):
            start, end = _ts(history.get(cfg['start'])), _ts(history.get(cfg['end']))
            if start is None or start > snapshot:
                continue
            key = history.get(cfg['reference'])
            if end is None or snapshot < end:
                active.add(key)
            else:
                used.add(key)
        for row in data.get(cfg['table'], []):
            if row['__start'] > snapshot or row['__end'] is not None and row['__end'] <= snapshot:
                continue
            key = row[cfg['key']]
            if key in active:
                row[cfg['state']] = cfg['assigned']
            else:
                phase = 'released' if key in used and 'released' in cfg else 'unassigned'
                row[cfg['state']] = rng.choice(cfg[phase], cfg['table'], key, cfg['state'], 'snapshot_state', phase)
