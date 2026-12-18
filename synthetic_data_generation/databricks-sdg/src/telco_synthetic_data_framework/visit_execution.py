"""Optional planned windows and independently simulated field execution."""
from collections import Counter
from datetime import datetime, timedelta
import math


OPTIONS = {'arrival_minutes', 'work_minutes', 'disruption_share', 'disruption_hours', 'missed_share'}


def policy_errors(policy):
    errors = []
    if not isinstance(policy, dict) or set(policy) != OPTIONS:
        return ['execution requires arrival_minutes, work_minutes, disruption_share, disruption_hours and missed_share']
    for key in ('arrival_minutes', 'work_minutes', 'disruption_hours'):
        value = policy[key]
        if (not isinstance(value, list) or len(value) != 2 or
                any(type(v) not in (int, float) or not math.isfinite(v) for v in value) or
                value[0] < 0 or value[1] < value[0] or key == 'work_minutes' and value[0] <= 0):
            errors.append('execution ' + key + ' requires an ordered nonnegative pair, positive for work_minutes')
    for key in ('disruption_share', 'missed_share'):
        value = policy[key]
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
            errors.append('execution ' + key + ' requires a probability from zero to one')
    return errors


def configuration_errors(tables, cfg):
    if cfg.get('execution') is None:
        return []
    errors = policy_errors(cfg['execution'])
    if cfg.get('kind') != 'visits':
        return errors + ['execution is available only for visits']
    parent = tables.get(cfg.get('parent'), {})
    columns = {column['name']: column for column in parent.get('columns', [])}
    for field in ('order_end', 'order_outcome'):
        column = columns.get(cfg.get(field), {})
        if not column.get('nullable', True):
            errors.append('execution requires nullable work completion and outcome fields')
    target = tables.get(cfg.get('table'), {})
    target_columns = {column['name']: column for column in target.get('columns', [])}
    for field in ('start', 'end', 'arrival'):
        column = target_columns.get(cfg.get('fields', {}).get(field), {})
        if column.get('type') != 'timestamp':
            errors.append('execution requires TIMESTAMP planned start/end and actual arrival fields')
        if any(key in column for key in ('offset', 'null_when', 'durations')):
            errors.append('execution fields cannot have deferred timestamp transformations')
    if not target_columns.get(cfg.get('fields', {}).get('arrival'), {}).get('nullable', True):
        errors.append('execution requires nullable arrival for missed or unattempted visits')
    if target.get('durations') or target.get('expiry'):
        errors.append('execution visit table cannot have duration or expiry rewrites')
    return errors


def _state(table, column, choices):
    allowed = next((c.get('allowed_values', []) for c in table['columns'] if c['name'] == column), [])
    result = next((value for value in choices if not allowed or value in allowed), None)
    if result is None:
        raise ValueError('visit execution: mapped state has no declared ' + '/'.join(choices))
    return result


def _outcome(table, column, value):
    definition = next(c for c in table['columns'] if c['name'] == column)
    if value is None or not definition.get('allowed_values') or value in definition['allowed_values']:
        return value
    if definition.get('nullable', True):
        return None
    raise ValueError('visit execution: mapped outcome cannot represent this attendance result')


def build(builder, cfg, data, world, rng):
    result = []
    parent_table, visit_table = builder.tables[cfg['parent']], builder.tables[cfg['table']]
    parent_key = builder.key(cfg['parent'])
    for parent in builder.parents(cfg, data):
        identity = parent[parent_key]
        timing = dict(cfg)
        for rule in cfg.get('timing_rules', []):
            if all(builder.path_value(data, cfg['parent'], parent, path) in values
                   for path, values in rule.get('where', {}).items()):
                timing.update({key: value for key, value in rule.items() if key != 'where'})
        policy = timing['execution']
        def draw(option, default, attempt=0):
            low, high = timing.get(option, default)
            return low + (high - low) * rng.uniform(cfg['table'], identity, option, attempt)
        def execution_draw(option, attempt):
            low, high = policy[option]
            return low + (high - low) * rng.uniform(cfg['table'], identity, 'execution', option, attempt)
        reference_end = None
        for fk in parent_table.get('foreign_keys', []):
            if len(fk['columns']) != 1:
                continue
            for linked in builder.lookup(data, fk['references_table'], fk['references_columns'][0], parent.get(fk['columns'][0])):
                if linked['__end'] is not None:
                    reference_end = min(reference_end, linked['__end']) if reference_end is not None else linked['__end']
        if reference_end is not None and reference_end < parent['__start']:
            raise ValueError('visit execution: work starts after a referenced lifetime ends')
        plan_start = parent['__start'] + timedelta(hours=draw('lead_hours', [4, 72]))
        slot_duration = timedelta(hours=draw('slot_hours', [1.5, 3]))
        repeat = rng.uniform(cfg['table'], identity, 'execution-repeat') < cfg.get('repeat_share', .15)
        cancelled = rng.uniform(cfg['table'], identity, 'execution-cancel') < cfg.get('cancel_share', .05)
        pending = _state(parent_table, cfg['order_state'], ('pending', 'held', 'acknowledged', 'queued', 'open'))
        work_state, work_end, work_outcome, private_end = pending, None, None, None
        appointments = []
        for attempt in range(2 if repeat else 1):
            if plan_start > world.end_ts:
                break
            plan_end = plan_start + slot_duration
            values = {'start': plan_start, 'end': plan_end, 'arrival': None}
            if reference_end is not None and plan_start >= reference_end:
                work_state = _state(parent_table, cfg['order_state'], ('cancelled', 'canceled', 'rejected'))
                private_end = reference_end
                break
            actual_arrival = plan_start + timedelta(minutes=execution_draw('arrival_minutes', attempt))
            if rng.uniform(cfg['table'], identity, 'execution-disruption', attempt) < policy['disruption_share']:
                actual_arrival += timedelta(hours=execution_draw('disruption_hours', attempt))
            actual_end = actual_arrival + timedelta(minutes=execution_draw('work_minutes', attempt))
            missed = rng.uniform(cfg['table'], identity, 'execution-missed', attempt) < policy['missed_share']
            visit_end = None
            if cancelled:
                work_state = _state(parent_table, cfg['order_state'], ('cancelled', 'canceled', 'rejected'))
                work_outcome = _outcome(parent_table, cfg['order_outcome'], 'customer_not_home')
                values['state'] = _state(visit_table, cfg['fields']['state'], ('cancelled', 'canceled'))
                visit_end = plan_start
            elif missed and plan_end <= world.end_ts and (reference_end is None or plan_end <= reference_end):
                values['state'] = _state(visit_table, cfg['fields']['state'], ('failed', 'missed'))
                visit_end = min(plan_end, reference_end) if reference_end is not None else plan_end
                # No attendance reason or completed work is inferred from a missed slot.
            elif reference_end is not None and reference_end <= world.end_ts and actual_end > reference_end:
                work_state = _state(parent_table, cfg['order_state'], ('cancelled', 'canceled', 'rejected'))
                private_end = reference_end
                values['state'] = _state(visit_table, cfg['fields']['state'], ('failed', 'cancelled', 'canceled'))
                values['arrival'] = actual_arrival if not missed and actual_arrival < reference_end else None
                visit_end = reference_end
            elif actual_end > world.end_ts:
                values['state'] = _state(visit_table, cfg['fields']['state'], ('confirmed', 'scheduled', 'initialized', 'pending'))
                if actual_arrival <= world.end_ts:
                    values['arrival'] = actual_arrival
                    work_state = _state(parent_table, cfg['order_state'], ('in_progress', 'working', 'active', 'pending', 'held'))
            else:
                values['arrival'] = actual_arrival
                visit_end = actual_end
                if repeat and attempt == 0:
                    values['state'] = _state(visit_table, cfg['fields']['state'], ('failed',))
                else:
                    values['state'] = _state(visit_table, cfg['fields']['state'], ('completed', 'resolved', 'closed'))
                    work_state = _state(parent_table, cfg['order_state'], ('completed', 'resolved', 'closed'))
                    work_end = private_end = actual_end
                    work_outcome = _outcome(parent_table, cfg['order_outcome'],
                        'repeat_visit_needed' if attempt else 'completed_first_visit')
            if missed and plan_end > world.end_ts:
                values['state'] = _state(visit_table, cfg['fields']['state'], ('confirmed', 'scheduled', 'initialized', 'pending'))
                values['arrival'] = None
                visit_end = None
                work_state, work_end, work_outcome, private_end = pending, None, None, None
            appointments.append((values, visit_end))
            if cancelled or missed or work_end is not None or visit_end is None or private_end is not None:
                break
            # A retry is booked only after the failed attendance has actually ended.
            plan_start = actual_end + timedelta(hours=draw('repeat_after_hours', [24, 120], attempt))
        parent[cfg['order_state']] = work_state
        parent[cfg['order_outcome']] = work_outcome
        parent[cfg['order_end']] = work_end
        parent['__end'] = private_end
        expected = []
        for sequence, (values, visit_end) in enumerate(appointments):
            values['sequence'] = sequence + 1
            skeleton = builder.skeleton(cfg, parent, values['start'], values,
                f'execution.{identity}.{sequence}', visit_end,
                meta={'visit_execution': True})
            expected.append({**skeleton['__preset'], '__start': values['start'], '__end': visit_end})
            result.append(skeleton)
        parent.setdefault('__meta', {})['visit_execution'] = {
            'table': cfg['table'], 'parent_state': work_state, 'parent_outcome': work_outcome,
            'parent_end': work_end, 'private_end': private_end, 'appointments': expected}
    return result


def validate(tables, data, binding):
    for cfg in (binding or {}).get('behaviors', []):
        if cfg.get('kind') != 'visits' or cfg.get('execution') is None:
            continue
        parent_key = tables[cfg['parent']]['primary_key'][0]
        ref = cfg.get('parent_column') or next(fk['columns'][0] for fk in tables[cfg['table']]['foreign_keys']
            if fk['references_table'] == cfg['parent'] and len(fk['columns']) == 1)
        rows = data.get(cfg['table'], [])
        for parent in data.get(cfg['parent'], []):
            receipt = parent.get('__meta', {}).get('visit_execution')
            if receipt is None or receipt['table'] != cfg['table']:
                continue
            if (parent.get(cfg['order_state']) != receipt['parent_state'] or
                    parent.get(cfg['order_outcome']) != receipt['parent_outcome'] or
                    parent.get(cfg['order_end']) != receipt['parent_end'] or parent.get('__end') != receipt['private_end']):
                raise ValueError('visit execution: final work outcome or actual completion differs from execution evidence')
            actual = [row for row in rows if row.get(ref) == parent[parent_key]]
            keys = sorted({key for expected in receipt['appointments'] for key in expected})
            signature = lambda row: tuple(row.get(key) for key in keys)
            if Counter(signature(row) for row in actual) != Counter(signature(row) for row in receipt['appointments']):
                raise ValueError('visit execution: finalized attendance or planned window differs from execution evidence')
