"""Independent public-field audit of declared historical matches and conditional nulls."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone


def _timestamp(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value
    if isinstance(value, date):
        return datetime.combine(value, time())
    return _timestamp(datetime.fromisoformat(value.replace('Z', '+00:00')))


def audit_public(data, spec, binding):
    tables = {table['name']: table for table in spec['tables']}
    indices, errors, historical = {}, [], []
    nulls = {'declared_fields': 0, 'matching_rows': 0, 'violations': 0, 'by_field': {}}

    def resolve(table, row, path):
        for index, column in enumerate(path.split('.')):
            if row is None:
                return None
            value = row.get(column)
            if index == len(path.split('.')) - 1:
                return value
            fk = next(f for f in tables[table].get('foreign_keys', []) if f['columns'] == [column])
            if value is None:
                return None
            table, columns = fk['references_table'], tuple(fk['references_columns'])
            key = (table, columns)
            if key not in indices:
                lookup = defaultdict(list)
                for candidate in data[table]:
                    lookup[tuple(candidate.get(c) for c in columns)].append(candidate)
                indices[key] = lookup
            candidates = indices[key].get((value,), [])
            if len(candidates) != 1:
                raise ValueError('unresolved or ambiguous public reference in ' + table)
            row = candidates[0]

    def interval(table, row, start_path, end_path):
        start = _timestamp(resolve(table, row, start_path))
        raw = resolve(table, row, end_path)
        end = _timestamp(raw)
        if (isinstance(raw, date) and not isinstance(raw, datetime)) or isinstance(raw, str) and len(raw) == 10:
            end += timedelta(days=1)
        if start is None or end is not None and end <= start:
            raise ValueError('invalid public interval in ' + table)
        return start, end

    for table in spec['tables']:
        for column in table['columns']:
            rule = column.get('null_when')
            if not rule or not column.get('nullable', True):
                continue
            name = table['name'] + '.' + column['name']
            matching = [row for row in data.get(table['name'], [])
                        if all(row.get(field) in values for field, values in rule.items())]
            violations = sum(row.get(column['name']) is not None for row in matching)
            nulls['declared_fields'] += 1
            nulls['matching_rows'] += len(matching)
            nulls['violations'] += violations
            nulls['by_field'][name] = {'matching_rows': len(matching), 'violations': violations}

    for index, effect in enumerate(binding.get('effects', [])):
        if effect.get('type') != 'match' or 'history_match' not in effect:
            continue
        cfg, source = effect['history_match'], effect['table']
        history, _, history_value = effect['by'].rpartition('.')
        fk = next(f for f in tables[source]['foreign_keys'] if f['columns'] == [effect['column']])
        target, target_key = fk['references_table'], fk['references_columns'][0]
        summary = {'effect_index': index, 'table': source, 'events': len(data[source]),
                   'selected': 0, 'unmatched_null': 0, 'violations': 0}
        try:
            versions = defaultdict(list)
            for row in data[history]:
                start, end = interval(history, row, cfg['start'], cfg['end'])
                versions[resolve(history, row, cfg['entity'])].append((start, end, row))
            choices = []
            for row in data[target]:
                if not all(str(row.get(field)) in {str(v) for v in (values if isinstance(values, list) else [values])}
                           for field, values in effect.get('among', {}).items()):
                    continue
                start, end = interval(target, row, cfg['target_interval']['start'], cfg['target_interval']['end'])
                choices.append((start, end, row, resolve(target, row, effect['attribute'])))
            keys, seen = tables[source].get('primary_key', []), set()
            if not keys:
                raise ValueError('historical event has no public primary key')
            for row in data[source]:
                identity = tuple(row.get(column) for column in keys)
                try:
                    if any(value is None for value in identity) or identity in seen:
                        raise ValueError('null or duplicate public event key')
                    seen.add(identity)
                    entity, at = resolve(source, row, cfg['source']), _timestamp(resolve(source, row, cfg['time_column']))
                    if entity is None or at is None:
                        raise ValueError('missing public source or time')
                    active = [version for start, end, version in versions.get(entity, [])
                              if start <= at and (end is None or at < end)]
                    if len(active) != 1:
                        raise ValueError('public event does not have exactly one effective history')
                    value = resolve(history, active[0], history_value)
                    if value is None:
                        raise ValueError('missing public historical value')
                    eligible = {candidate[target_key] for start, end, candidate, attribute in choices
                                if start <= at and (end is None or at < end)
                                and (attribute == value or attribute is None and cfg.get('allow_null_attribute', False))}
                    selected = row.get(effect['column'])
                    if selected is None and not eligible and cfg.get('unmatched', 'error') == 'null':
                        summary['unmatched_null'] += 1
                    elif selected in eligible:
                        summary['selected'] += 1
                    else:
                        raise ValueError('selected public reference is historically ineligible')
                except (KeyError, TypeError, ValueError) as error:
                    summary['violations'] += 1
                    if len(errors) < 20:
                        errors.append({'table': source, 'event_key': identity, 'error': str(error)})
        except (KeyError, TypeError, ValueError) as error:
            summary['violations'] += 1
            errors.append({'table': source, 'error': str(error)})
        historical.append(summary)
    return {'passed': not errors and nulls['violations'] == 0, 'public_fields_only': True,
            'scope': 'Declared public eligibility, event keys and conditional nulls. Saved generation context is verified by the runtime.',
            'historical_matches': historical, 'conditional_nulls': nulls, 'errors': errors}
