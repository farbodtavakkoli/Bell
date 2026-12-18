"""Explicit coverage periods sampled within mapped public relationship dates."""
from datetime import date, datetime, time, timedelta, timezone
from math import isfinite


def configurations(table):
    return table.get('reporting_intervals', [])


def validate(spec):
    tables = {table['name']: table for table in spec['tables']}
    errors = []
    for table in spec['tables']:
        configs = configurations(table)
        if not isinstance(configs, list):
            errors.append(f'{table["name"]}: reporting_intervals must be a list')
            continue
        if configs and not table.get('primary_key'):
            errors.append(f'{table["name"]}: reporting intervals require a public primary key')
        used = set()
        columns = {c['name']: c for c in table['columns']}
        for index, cfg in enumerate(configs):
            at = f'{table["name"]}.reporting_intervals[{index}]'
            if not isinstance(cfg, dict) or set(cfg) != {'start', 'end', 'duration_days', 'within'}:
                errors.append(f'{at}: start, end, duration_days and within are required')
                continue
            fields = [cfg.get('start'), cfg.get('end')]
            if any(not isinstance(name, str) or name not in columns for name in fields):
                errors.append(f'{at}: start and end must name output columns')
                continue
            if fields[0] == fields[1] or used.intersection(fields):
                errors.append(f'{at}: output interval columns must be distinct and managed once')
            used.update(fields)
            kinds = {columns[name]['type'] for name in fields}
            if len(kinds) != 1 or not kinds <= {'date', 'timestamp'}:
                errors.append(f'{at}: output columns must both be date or both timestamp')
            if any(columns[name].get('role') not in {'event_date', 'event_time', 'other'} for name in fields):
                errors.append(f'{at}: reporting columns cannot have lifecycle roles')
            if any(name in table.get('primary_key', []) or any(name in f['columns'] for f in table.get('foreign_keys', []))
                   for name in fields):
                errors.append(f'{at}: reporting outputs cannot be key columns')
            if any(any(key in columns[name] for key in ('offset', 'null_when', 'set_when')) for name in fields):
                errors.append(f'{at}: reporting outputs cannot also have offsets or conditional settings')
            bounds = cfg['duration_days']
            if (not isinstance(bounds, list) or len(bounds) != 2 or
                any(type(v) not in {int, float} or not isfinite(v) or v <= 0 for v in bounds) or
                bounds[1] < bounds[0] or kinds == {'date'} and any(int(v) != v for v in bounds)):
                errors.append(f'{at}: duration_days needs positive ordered bounds, integral for dates')
            within = cfg['within']
            if not isinstance(within, list) or not within:
                errors.append(f'{at}: within must be a nonempty list of public start/end paths')
                continue
            for interval in within:
                if not isinstance(interval, dict) or set(interval) != {'start', 'end'}:
                    errors.append(f'{at}: each public interval needs start and end paths')
                    continue
                for path in interval.values():
                    current = table
                    if not isinstance(path, str) or '.' not in path:
                        errors.append(f'{at}: public bound paths must follow a foreign key')
                        continue
                    for i, part in enumerate(path.split('.')):
                        col = next((c for c in current['columns'] if c['name'] == part), None)
                        if col is None:
                            errors.append(f'{at}: unknown public bound path {path}')
                            break
                        if i == len(path.split('.')) - 1:
                            if col['type'] not in {'date', 'timestamp'}:
                                errors.append(f'{at}: public bounds must be dates or timestamps')
                        else:
                            fk = next((f for f in current.get('foreign_keys', []) if f['columns'] == [part]
                                       and len(f['references_columns']) == 1), None)
                            if not fk or fk['references_table'] not in tables:
                                errors.append(f'{at}: public bound path must follow single-column foreign keys')
                                break
                            current = tables[fk['references_table']]
                            if current['name'] == table['name']:
                                errors.append(f'{at}: public bound paths cannot cycle through the output table')
                                break
    return errors


def timestamp(value):
    if value is None:
        return None
    parsed = value if isinstance(value, datetime) else datetime.combine(value, time()) if isinstance(value, date) else datetime.fromisoformat(str(value))
    return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed


def upper(value):
    result = timestamp(value)
    if result is not None and (isinstance(value, date) and not isinstance(value, datetime) or
                               isinstance(value, str) and len(value) == 10):
        result += timedelta(days=1)
    return result


def apply(table, row, resolve, rng, key, snapshot):
    """Generate coverage dates before a row enters its output table. False suppresses it."""
    by_name = {c['name']: c for c in table['columns']}
    for cfg in configurations(table):
        date_output = by_name[cfg['start']]['type'] == 'date'
        lower = None
        stop = datetime.combine(snapshot.date() + timedelta(days=1), time()) if date_output else snapshot
        try:
            for bound in cfg['within']:
                left, right = timestamp(resolve(bound['start'])), upper(resolve(bound['end']))
                if left is None or right is not None and right <= left:
                    return False
                lower = max(lower, left) if lower is not None else left
                stop = min(stop, right) if right is not None else stop
            anchor = timestamp(row.get(cfg['start']))
        except (ValueError, TypeError, OverflowError):
            return False
        if anchor is None or lower is None or stop <= lower:
            return False
        low, high = cfg['duration_days']
        if date_output:
            # DATE outputs cover whole calendar days, including the final day.
            first = max(anchor.date(), lower.date() + timedelta(days=lower.time() != time()))
            last_exclusive = stop.date()
            available = (last_exclusive - first).days
            if available < low:
                return False
            days = rng.integer(int(low), min(int(high), available), *key, cfg['start'], 'report-days')
            row[cfg['start']] = first
            row[cfg['end']] = first + timedelta(days=days - 1)
        else:
            first = max(anchor, lower)
            available = (stop - first).total_seconds() / 86400
            if available < low:
                return False
            days = low + (min(high, available) - low) * rng.uniform(*key, cfg['start'], 'report-days')
            end = min(stop, first + timedelta(days=days))
            if end <= first:
                return False
            row[cfg['start']], row[cfg['end']] = first, end
    return True


def compile_contracts(spec, table_ref, quote='`'):
    tables = {t['name']: t for t in spec['tables']}
    q = lambda name: quote + name.replace(quote, quote * 2) + quote
    checks = []
    for table in spec['tables']:
        for ci, cfg in enumerate(configurations(table)):
            joins, aliases = [], {}
            def path(value):
                current, alias, prefix = table, 'c', []
                for part in value.split('.')[:-1]:
                    prefix.append(part)
                    token = tuple(prefix)
                    fk = next(f for f in current['foreign_keys'] if f['columns'] == [part])
                    target = tables[fk['references_table']]
                    if token not in aliases:
                        new = 'j' + str(len(aliases))
                        aliases[token] = new
                        joins.append(f' LEFT JOIN {table_ref(target["name"])} {new} ON '
                                     f'{new}.{q(fk["references_columns"][0])} = {alias}.{q(part)}')
                    alias, current = aliases[token], target
                column = next(c for c in current['columns'] if c['name'] == value.split('.')[-1])
                return alias + '.' + q(column['name']), column['type']
            def as_time(expr, kind, end=False):
                result = f'CAST({expr} AS TIMESTAMP)' if kind == 'date' else expr
                return '(' + result + ' + INTERVAL 1 DAY)' if kind == 'date' and end else result
            start, kind = path(cfg['start']); end, _ = path(cfg['end'])
            left, right = as_time(start, kind), as_time(end, kind, True)
            if kind == 'date':
                duration = f'(DATEDIFF({end}, {start}) + 1)'
            else:
                duration = f'((UNIX_MICROS({end}) - UNIX_MICROS({start})) / 86400000000.0)'
            low, high = cfg['duration_days']
            shape = f'{start} IS NULL OR {end} IS NULL OR {right} <= {left} OR {duration} < {low} OR {duration} > {high}'
            predicates = []
            for bi, bound in enumerate(cfg['within']):
                a, ak = path(bound['start']); b, bk = path(bound['end'])
                a_time, b_time = as_time(a, ak), as_time(b, bk, True)
                predicates.extend([
                    (bi, 'start', f'({shape}) OR {a} IS NULL OR ({b} IS NOT NULL AND {b_time} <= {a_time}) OR {left} < {a_time}'),
                    (bi, 'end', f'({shape}) OR ({b} IS NOT NULL AND {right} > {b_time})')])
            base = f'SELECT count(*) AS violations FROM {table_ref(table["name"])} c' + ''.join(joins) + ' WHERE '
            for bi, side, predicate in predicates:
                checks.append({'check_id': f'reporting_interval:{table["name"]}:{ci}:within{bi}:{side}',
                    'table': table['name'], 'sql': base + predicate,
                    'description': f'{table["name"]}.{cfg["start"]}/{cfg["end"]}: positive configured duration and public {side} coverage for {cfg["within"][bi][side]}'})
    return checks
