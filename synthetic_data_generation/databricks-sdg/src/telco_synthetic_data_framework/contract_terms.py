"""Calendar terms under an explicit inception-time automatic renewal policy."""
from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, timedelta


FIELDS = ('start', 'signed', 'actual_end', 'months', 'auto_renew', 'status', 'current_start', 'scheduled_end')


def validate(spec, binding=None):
    errors = []
    for table in spec['tables']:
        cfg = table.get('contract_terms')
        if cfg is None:
            continue
        at = table['name'] + '.contract_terms'
        if not isinstance(cfg, dict):
            errors.append(at + ': must be an object')
            continue
        if set(cfg) != set(FIELDS) | {'active_values', 'policy'}:
            errors.append(at + ': requires exactly the mapped fields, active_values and policy')
            continue
        if any(not isinstance(cfg[field], str) or not cfg[field] for field in FIELDS):
            errors.append(at + ': mapped columns must be nonempty strings')
            continue
        if len({cfg[field] for field in FIELDS}) != len(FIELDS):
            errors.append(at + ': mapped columns must be distinct')
        if cfg['policy'] != 'automatic_at_boundary':
            errors.append(at + ': policy must be automatic_at_boundary')
        columns = {column['name']: column for column in table['columns']}
        expected = {'start': ('date', 'start_time'), 'signed': ('date', 'created_at'),
                    'actual_end': ('date', 'end_time'), 'auto_renew': ('boolean', 'flag'),
                    'status': ('string', 'status'), 'current_start': ('date', 'other'),
                    'scheduled_end': ('date', 'planned_end')}
        for field, (kind, role) in expected.items():
            column = columns.get(cfg[field], {})
            if column.get('type') != kind or column.get('role') != role:
                errors.append(f'{at}: {field} must map to a {kind} column with role {role}')
        if columns.get(cfg['months'], {}).get('type') not in {'int', 'long'}:
            errors.append(at + ': months must map to an integral term column')
        values = cfg['active_values']
        allowed = columns.get(cfg['status'], {}).get('allowed_values', [])
        from .spec import is_final
        if (not isinstance(values, list) or not values or any(not isinstance(v, str) or v not in allowed for v in values)
                or any(is_final(v, table=table) for v in values if isinstance(v, str))):
            errors.append(at + ': active_values must name declared nonterminal statuses')
        outputs = {cfg['current_start'], cfg['scheduled_end']}
        for output in outputs:
            column = columns.get(output, {})
            if not column.get('nullable', True):
                errors.append(at + ': term outputs must be nullable')
            if set(column) & {'default', 'offset', 'weights_by', 'value_weights', 'null_when', 'allowed_values'}:
                errors.append(at + ': term outputs cannot have another value producer')
        if table.get('expiry') or table['name'] in (binding or {}).get('derived', {}):
            errors.append(at + ': cannot combine with expiry or a derived table')
        for effect in (binding or {}).get('effects', []):
            if effect.get('table') == table['name'] and effect.get('column') in outputs:
                errors.append(at + ': an effect cannot manage a term output')
        def assigned(config):
            if not isinstance(config, dict):
                return False
            for key in ('preset', 'source_paths', 'parent_paths', 'numeric_ranges', 'numeric_transforms', 'text_templates', 'reference_choices'):
                if outputs & set(config.get(key, {})):
                    return True
            if outputs & set(config.get('fields', {}).values()):
                return True
            return any(assigned(child) for key in ('rules', 'variants', 'cases') for child in config.get(key, []))
        builders = [item for item in (binding or {}).get('behaviors', []) if item.get('table') == table['name']]
        builders += [item for item in (binding or {}).get('effects', []) if item.get('to') == table['name']]
        if any(assigned(item) for item in builders):
            errors.append(at + ': a builder cannot manage a term output')
    return errors


def add_months(origin, months):
    """Clamp each anniversary from the original date, without accumulating day drift."""
    number = origin.year * 12 + origin.month - 1 + months
    year, month = divmod(number, 12)
    month += 1
    if not 1 <= year <= 9999:
        raise ValueError('contract terms: calendar boundary is outside supported dates')
    return date(year, month, min(origin.day, monthrange(year, month)[1]))


def projection(table, row, snapshot):
    """Return the known current interval, or unknown without changing lifecycle state."""
    cfg = table['contract_terms']
    as_of = snapshot.date() if isinstance(snapshot, datetime) else snapshot
    start, signed, ended = (row.get(cfg[key]) for key in ('start', 'signed', 'actual_end'))
    if ended is not None:
        if not isinstance(ended, date) or isinstance(ended, datetime):
            raise ValueError('contract terms: actual closure must be a date value')
        if ended > as_of:
            raise ValueError('contract terms: actual closure must be observed by the snapshot')
    if row.get(cfg['status']) not in cfg['active_values'] or ended is not None:
        return None, None
    if start is None or signed is None:
        return None, None
    if not isinstance(start, date) or isinstance(start, datetime) or not isinstance(signed, date) or isinstance(signed, datetime):
        raise ValueError('contract terms: source dates must be date values')
    if signed > start or start > as_of:
        return None, None
    term, renew = row.get(cfg['months']), row.get(cfg['auto_renew'])
    if term is None or term == 0 or renew is None:
        return None, None
    if isinstance(term, bool) or not isinstance(term, int) or term < 0 or not isinstance(renew, bool):
        raise ValueError('contract terms: invalid term length or automatic renewal flag')
    first_boundary = add_months(start, term)
    if not renew and as_of >= first_boundary:
        return None, None
    elapsed_months = (as_of.year - start.year) * 12 + as_of.month - start.month
    index = elapsed_months // term if renew else 0
    if add_months(start, index * term) > as_of:
        index -= 1
    current = add_months(start, index * term)
    # The published end is inclusive. Renewal starts at midnight on the next anniversary.
    scheduled = add_months(start, (index + 1) * term) - timedelta(days=1)
    return current, scheduled


def apply(table, row, snapshot):
    cfg = table['contract_terms']
    row[cfg['current_start']], row[cfg['scheduled_end']] = projection(table, row, snapshot)


def validate_readback(spec, data, snapshot):
    """Fail if later transforms changed a published term or its authoritative inputs."""
    for table in spec['tables']:
        cfg = table.get('contract_terms')
        if not cfg:
            continue
        for row in data.get(table['name'], []):
            actual = row.get(cfg['current_start']), row.get(cfg['scheduled_end'])
            if actual != projection(table, row, snapshot):
                raise ValueError('contract terms: final public term projection is inconsistent for ' + table['name'])


def compile_contracts(spec, table_ref, quote):
    """Add public shape and calendar arithmetic checks without replacing lifecycle checks."""
    for table in spec['tables']:
        cfg = table.get('contract_terms')
        if not cfg:
            continue
        q = lambda key: quote + cfg[key] + quote
        current, scheduled, start, months = (q(key) for key in ('current_start', 'scheduled_end', 'start', 'months'))
        values = ', '.join("'" + value.replace("'", "''") + "'" for value in cfg['active_values'])
        source = table_ref(table['name'])
        months_since = f'((year({current}) - year({start})) * 12 + month({current}) - month({start}))'
        shape = (f'({current} IS NULL AND {scheduled} IS NOT NULL) OR ({current} IS NOT NULL AND {scheduled} IS NULL)'
                 f' OR ({current} IS NOT NULL AND ({q("status")} NOT IN ({values}) OR {q("actual_end")} IS NOT NULL'
                 f' OR {q("signed")} IS NULL OR {q("signed")} > {start} OR {months} IS NULL OR {months} <= 0'
                 f' OR {q("auto_renew")} IS NULL))')
        calendar = (f'{current} IS NOT NULL AND ({current} < {start} OR {scheduled} < {current}'
                    f' OR CASE WHEN {months} > 0 THEN pmod({months_since}, {months}) <> 0 ELSE FALSE END'
                    f' OR {current} <> add_months({start}, {months_since})'
                    f' OR {scheduled} <> date_sub(add_months({start}, {months_since} + {months}), 1)'
                    f' OR ({q("auto_renew")} = FALSE AND {current} <> {start}))')
        for name, predicate in [('shape', shape), ('calendar', calendar)]:
            yield {'check_id': f'contract_terms:{table["name"]}:{name}', 'table': table['name'],
                   'sql': f'SELECT count(*) AS violations FROM {source} WHERE {predicate}',
                   'description': f'{table["name"]}: {name} consistency of known calendar term dates'}
