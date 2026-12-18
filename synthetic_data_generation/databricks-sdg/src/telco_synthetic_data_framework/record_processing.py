"""Snapshot-censored processing for records with an observation update clock."""
from datetime import timedelta
from math import isfinite


def validate(table, cfg, label):
    policy = cfg.get('processing')
    if policy is None:
        return []
    errors = []
    columns = {c['name']: c for c in table['columns']}
    def fail(message):
        errors.append(f'{label}: records processing {message}')
    if not isinstance(policy, dict) or set(policy) != {'state', 'updated', 'hours', 'pending', 'completed'}:
        return [f'{label}: records processing requires state, updated, hours, pending and completed']
    if cfg.get('lifetime', 'event') != 'event' or cfg.get('augment') or cfg.get('additional_inputs'):
        fail('requires one ordinary event records input')
    if any(c.get('role') == 'end_time' for c in columns.values()):
        fail('requires a record without an actual public completion column')
    state, updated = columns.get(policy['state'], {}), columns.get(policy['updated'], {})
    if state.get('type') != 'string' or state.get('role') != 'status':
        fail('state requires a string status column')
    if updated.get('type') != 'timestamp' or updated.get('role') != 'event_time':
        fail('updated requires an observation timestamp')
    start = columns.get(cfg.get('fields', {}).get('start'), {})
    if start.get('type') != 'timestamp' or start.get('role') not in {'created_at','start_time'}:
        fail('requires an explicit creation clock')
    hours = policy['hours']
    if not isinstance(hours, list) or len(hours) != 2 or any(type(v) not in {int,float} or not isfinite(v) for v in hours) or not 0 < hours[0] <= hours[1]:
        fail('hours requires finite positive ordered bounds')
    from .spec import is_final
    if not isinstance(policy['pending'], str) or not isinstance(policy['completed'], str):
        fail('requires named pending and completed states')
    else:
        if is_final(policy['pending'], table=table) or not is_final(policy['completed'], table=table):
            fail('states must be nonterminal and terminal respectively')
        if state.get('allowed_values') and any(policy[k] not in state['allowed_values'] for k in ('pending', 'completed')):
            fail('states must respect the declared vocabulary')
    for output in (policy['state'], policy['updated']):
        if any(output in cfg.get(k, {}) for k in ('preset','source_paths','numeric_ranges','reference_choices','text_templates','numeric_transforms')):
            fail('outputs cannot have competing producers')
        if any(output in v for v in cfg.get('variants', [])) or any(output in r.get('preset', {}) for r in cfg.get('rules', [])):
            fail('outputs cannot have competing variant or rule producers')
        if any(output in values for values in cfg.get('variant_numeric_ranges', [])):
            fail('outputs cannot have competing numeric producers')
        if any(k in columns.get(output,{}) for k in ('offset','weights_by','null_when')):
            fail('outputs cannot have competing column shaping')
    if cfg['parent'] not in cfg.get('historical_references', []):
        fail('parent must be a historical reference so processing may continue after it ends')
    return errors


def apply(skeleton, cfg, world, rng, key):
    policy = cfg.get('processing')
    if policy is None:
        return
    at = skeleton['__start']
    hours = policy['hours']
    completed = at + timedelta(hours=hours[0] + (hours[1] - hours[0])*rng.uniform(*key, 'processing-hours'))
    ended = completed if completed <= world.end_ts else None
    values = {policy['state']: policy['completed'] if ended else policy['pending'],
              policy['updated']: ended if ended else at}
    skeleton['__preset'].update(values)
    skeleton['__end'] = ended
    skeleton['__meta']['records_processing'] = {'values':values, 'start':at, 'end':ended}


def validate_readback(data):
    for rows in data.values():
        for row in rows:
            owned = row.get('__meta', {}).get('records_processing')
            if owned and (row['__start'] != owned['start'] or row.get('__end') != owned['end'] or any(
                    row.get(k) != value for k,value in owned['values'].items())):
                raise ValueError('records processing: actual observation or completion changed')
