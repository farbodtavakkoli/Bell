"""Mapped parent projections and correlated event records.

Every reference is resolved through declared keys. Missing evidence suppresses a
required record rather than substituting an unrelated entity.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from math import isfinite


def _temporal_preset(value, kind):
    """Decode JSON dates and UTC timestamps into the generator's native types."""
    from .behaviors import ts
    if kind == 'date':
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        if isinstance(value, str):
            return date.fromisoformat(value)
    elif kind == 'timestamp':
        if isinstance(value, str):
            value = datetime.fromisoformat(value[:-1] + '+00:00' if value.endswith('Z') else value)
        if isinstance(value, date):
            parsed = ts(value)
            return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo is not None else parsed
    raise ValueError(f'expected an ISO {kind} string or native date/time value')


def _additional_input(cfg, source):
    """Inherit shared record options, then replace one parent mapping explicitly."""
    base = {key: value for key, value in cfg.items() if key != 'additional_inputs'}
    return {**base, **source,
            'preset': {**base.get('preset', {}), **source.get('preset', {})}}


def _reference_covers(builder, data, name, candidate, choice, at, end, inherit, historical=False):
    """Use declared business dates when recording time differs from effectiveness."""
    interval = choice.get('effective_interval')
    if interval:
        start = builder.path_value(data, name, candidate, interval['start'])
        stop = builder.path_value(data, name, candidate, interval['end'])
        if start is None:
            return False
        start = _temporal_preset(start, 'timestamp')
        inclusive = isinstance(stop, date) and not isinstance(stop, datetime)
        stop = (datetime.combine(stop, time(23, 59, 59)) if inclusive else
                _temporal_preset(stop, 'timestamp') if stop is not None else None)
    else:
        start, stop, inclusive = candidate['__start'], candidate.get('__end'), False
        if historical:
            return start <= at
    return (start <= at and (stop is None or (at <= stop if inclusive else at < stop))
            and (not inherit or stop is None or end is not None and end <= stop))


def validate_records(spec, binding, cfg, at):
    """Return configuration errors without generating or changing any records."""
    tables = {t['name']: t for t in spec['tables']}
    errors = []
    table, parent = cfg.get('table'), cfg.get('parent')
    if table not in tables or parent not in tables:
        return [f'{at}: records table and parent must be in the spec']
    from .record_processing import validate as validate_processing
    errors.extend(validate_processing(tables[table], cfg, at))
    if 'parent_has' in cfg:
        required = cfg['parent_has']
        if (not isinstance(required, dict) or set(required) != {'table','column'}
                or any(not isinstance(v,str) or not v for v in required.values())):
            errors.append(f'{at}: records parent_has requires table and column')
        else:
            endpoint = tables.get(required['table'], {})
            if required['table'] == table or required['table'] not in cfg.get('needs', []) or not any(
                    f['columns'] == [required['column']] and f['references_table'] == parent
                    and f['references_columns'] == tables[parent].get('primary_key')
                    for f in endpoint.get('foreign_keys', [])):
                errors.append(f'{at}: records parent_has requires a declared dependency with an exact parent reference')
    columns = {c['name']: c for c in tables[table]['columns']}
    if 'share' in cfg and (type(cfg['share']) not in {int, float} or not isfinite(cfg['share']) or not 0 <= cfg['share'] <= 1):
        errors.append(f'{at}: records share must be a finite probability from zero to one')
    additions = cfg.get('additional_inputs', [])
    if not isinstance(additions, list):
        errors.append(f'{at}: records additional_inputs must be a list')
        additions = []
    if additions and not cfg.get('parent_column'):
        errors.append(f'{at}: multiple records inputs require an explicit primary parent_column')
    inputs = [(parent, cfg.get('parent_column'))]
    for index, source in enumerate(additions):
        here = f'{at}.additional_inputs[{index}]'
        if not isinstance(source, dict) or 'parent' not in source or 'parent_column' not in source:
            errors.append(f'{here}: each records input requires parent and parent_column')
            continue
        if set(source) & {'table', 'kind', 'additional_inputs', 'needs', 'augment'}:
            errors.append(f'{here}: records input cannot change the output or shared dependencies')
        identity = (source['parent'], source['parent_column'])
        if identity in inputs:
            errors.append(f'{here}: duplicate records parent input')
        inputs.append(identity)
        if source['parent'] not in cfg.get('needs', []):
            errors.append(f'{here}: records input parent must be declared in needs')
        errors.extend(validate_records(spec, binding, _additional_input(cfg, source), here))
    if additions:
        # Each row has one declared owner. An absent alternative must stay null
        # instead of falling back to the generator's ordinary FK selection.
        alternatives = [cfg, *[_additional_input(cfg, source) for source in additions
                               if isinstance(source, dict) and 'parent_column' in source]]
        for candidate in alternatives:
            for _, inactive in inputs:
                if not inactive or inactive == candidate.get('parent_column'):
                    continue
                if candidate.get('preset', {}).get(inactive, object()) is not None or any(
                        inactive in candidate.get(option, {}) for option in ('source_paths', 'reference_choices', 'numeric_ranges',
                                                                           'numeric_transforms', 'text_templates')):
                    errors.append(f'{at}: each records input must explicitly clear inactive parent columns')
                if any(isinstance(ranges, dict) and inactive in ranges for ranges in
                       (candidate.get('variant_numeric_ranges', []) if isinstance(candidate.get('variant_numeric_ranges'), list) else [])):
                    errors.append(f'{at}: variant numeric ranges cannot assign inactive parent columns')
                variants = candidate.get('variants', [])
                rules = candidate.get('rules', [])
                overrides = list(variants) if isinstance(variants, list) else []
                if isinstance(rules, list):
                    overrides.extend(rule.get('preset', {}) for rule in rules if isinstance(rule, dict))
                if any(isinstance(value, dict) and value.get(inactive) is not None for value in overrides):
                    errors.append(f'{at}: records rules and variants cannot assign inactive parent columns')
                if not columns.get(inactive, {}).get('nullable', True):
                    errors.append(f'{at}: alternate records parent columns must be nullable')

    def path_column(name, path):
        if not isinstance(path, str) or not path:
            errors.append(f'{at}: records path must be a nonempty string')
            return None
        parts = path.split('.')
        for index, column in enumerate(parts):
            found = next((c for c in tables.get(name, {}).get('columns', []) if c['name'] == column), None)
            if found is None:
                errors.append(f'{at}: unknown records path {name}.{path}')
                return None
            if index == len(parts) - 1:
                return found
            fk = next((f for f in tables[name].get('foreign_keys', []) if f['columns'] == [column]), None)
            if not fk or len(fk['references_columns']) != 1:
                errors.append(f'{at}: records path {path!r} must follow single-column foreign keys')
                return None
            name = fk['references_table']
        return None

    def compatible(left, right):
        numeric = {'int', 'long', 'double', 'decimal', 'bigint', 'float'}
        ltype = str(left.get('type', '')).lower().split('(')[0]
        rtype = str(right.get('type', '')).lower().split('(')[0]
        return ltype == rtype or ltype in numeric and rtype in numeric

    def target(column):
        if column not in columns:
            errors.append(f'{at}: unknown records output column {table}.{column}')
            return None
        return columns[column]

    def presets(value, label):
        if not isinstance(value, dict):
            errors.append(f'{at}: records {label} must be an object')
            return
        for name, item in value.items():
            col = target(name)
            if col is None:
                continue
            if item is None:
                if not col.get('nullable', True):
                    errors.append(f'{at}: null preset for required records column {name}')
                continue
            ctype = str(col.get('type', '')).lower().split('(')[0]
            valid = ((ctype == 'string' and isinstance(item, str)) or
                     (ctype == 'boolean' and isinstance(item, bool)) or
                     (ctype in {'int', 'long', 'bigint'} and type(item) is int) or
                     (ctype in {'double', 'decimal', 'float'} and type(item) in {int, float} and isfinite(item)))
            if ctype in {'date', 'timestamp'}:
                try:
                    _temporal_preset(item, ctype)
                    valid = True
                except (ValueError, TypeError, OverflowError):
                    valid = False
            if not valid:
                errors.append(f'{at}: incompatible records preset type for {name}')
            if col.get('allowed_values') and item not in col['allowed_values']:
                errors.append(f'{at}: records preset outside allowed values for {name}')
            if type(item) in {int, float} and (item < col.get('minimum', float('-inf')) or item > col.get('maximum', float('inf'))):
                errors.append(f'{at}: records preset outside numeric bounds for {name}')

    def filters(name, where):
        if not isinstance(where, dict):
            errors.append(f'{at}: records where must be an object')
            return
        for path, values in where.items():
            path_column(name, path)
            if not isinstance(values, list) or not values:
                errors.append(f'{at}: records filter values must be nonempty lists')

    parent_fks = [f for f in tables[table].get('foreign_keys', [])
                  if f['references_table'] == parent and len(f['columns']) == 1]
    anchor = cfg.get('parent_column')
    if not parent_fks or (anchor and not any(f['columns'] == [anchor] for f in parent_fks)) or (len(parent_fks) > 1 and not anchor):
        errors.append(f'{at}: records require one explicit parent foreign key')
    if len(tables[parent].get('primary_key', [])) != 1:
        errors.append(f'{at}: records parent must have a single-column primary key')
    if cfg.get('lifetime', 'event') not in {'event', 'inherit'}:
        errors.append(f'{at}: records lifetime must be event or inherit')
    if 'exclude_start_orders' in cfg and type(cfg['exclude_start_orders']) is not bool:
        errors.append(f'{at}: records exclude_start_orders must be boolean')
    if 'augment' in cfg and type(cfg['augment']) is not bool:
        errors.append(f'{at}: records augment must be boolean')
    if cfg.get('augment') and (additions or cfg.get('expand_choice')):
        errors.append(f'{at}: records augmentation does not support additional_inputs or expand_choice')
    repeat = cfg.get('repeat', 1)
    if type(repeat) is not int or repeat < 1:
        errors.append(f'{at}: records repeat must be a positive integer')
    if 'repeat_range' in cfg:
        bounds = cfg['repeat_range']
        if (not isinstance(bounds, list) or len(bounds) != 2
                or any(type(v) is not int for v in bounds) or not 0 <= bounds[0] <= bounds[1] <= 1000):
            errors.append(f'{at}: records repeat_range requires integer bounds from zero to 1000')
        if 'repeat' in cfg or 'repeat_from' in cfg or cfg.get('expand_choice'):
            errors.append(f'{at}: records repeat_range cannot combine with another count or expansion')
    if 'repeat_from' in cfg:
        count_column = path_column(parent, cfg['repeat_from'])
        if count_column and count_column.get('type') not in {'int', 'long', 'bigint'}:
            errors.append(f'{at}: records repeat_from requires an integer parent path')
        if 'repeat' in cfg or cfg.get('expand_choice'):
            errors.append(f'{at}: records repeat_from cannot combine with repeat or expansion')
    hours = cfg.get('after_hours', [0, 0])
    if (not isinstance(hours, list) or len(hours) != 2 or
            any(type(v) not in {int, float} or not isfinite(v) for v in hours) or
            hours[0] < 0 or hours[1] < hours[0]):
        errors.append(f'{at}: records after_hours require ordered nonnegative hours')
    if cfg.get('lifetime') == 'inherit' and hours != [0, 0]:
        errors.append(f'{at}: records inherited lifetimes cannot have a delay')
    if 'age_days' in cfg:
        ages = cfg['age_days']
        if (not isinstance(ages, list) or len(ages) != 2 or
                any(type(value) is not int for value in ages) or ages[0] < 0 or ages[1] < ages[0]):
            errors.append(f'{at}: records age_days require ordered nonnegative integer days')
        if cfg.get('lifetime', 'event') != 'event' or hours != [0, 0] or cfg.get('expand_choice'):
            errors.append(f'{at}: records age_days require event lifetime without after_hours or expansion')
        fields = cfg.get('fields') if isinstance(cfg.get('fields'), dict) else {}
        start_column = fields.get('start')
        clock = columns.get(start_column, {})
        if clock.get('type') not in {'date', 'timestamp'} or clock.get('role') not in {'created_at', 'start_time'}:
            errors.append(f'{at}: records age_days require an explicit lifecycle fields.start mapping')
        overrides = [cfg.get('preset', {})]
        if isinstance(cfg.get('variants'), list):
            overrides.extend(cfg['variants'])
        if isinstance(cfg.get('rules'), list):
            overrides.extend(rule.get('preset', {}) for rule in cfg['rules'] if isinstance(rule, dict))
        if any(isinstance(override, dict) and start_column in override for override in overrides) or any(
                isinstance(cfg.get(option), dict) and start_column in cfg[option] for option in
                ('source_paths', 'numeric_ranges', 'numeric_transforms', 'text_templates')) or any(
                isinstance(ranges, dict) and start_column in ranges
                for ranges in (cfg.get('variant_numeric_ranges', []) if isinstance(cfg.get('variant_numeric_ranges'), list) else [])):
            errors.append(f'{at}: records age_days cannot combine with explicit assignments to fields.start')
    sources = cfg.get('source_paths', {})
    if not isinstance(sources, dict):
        errors.append(f'{at}: records source_paths must be an object')
        sources = {}
    for name, path in sources.items():
        out, source = target(name), path_column(parent, path)
        if out and source and not compatible(out, source):
            errors.append(f'{at}: incompatible records source type for {name}')
    def validate_ranges(ranges, label):
        if not isinstance(ranges, dict):
            errors.append(f'{at}: records {label} must be an object')
            ranges = {}
        for name, bounds in ranges.items():
            col = target(name)
            if col and str(col.get('type', '')).lower().split('(')[0] not in {'int', 'long', 'bigint', 'double', 'decimal', 'float'}:
                errors.append(f'{at}: records {label} require numeric columns')
            if (not isinstance(bounds, list) or len(bounds) != 2 or
                    any(type(v) not in {int, float} or not isfinite(v) for v in bounds) or bounds[0] > bounds[1]):
                errors.append(f'{at}: records {label} require finite ordered bounds')
            elif col:
                if str(col.get('type', '')).lower() in {'int', 'long', 'bigint'} and any(value != int(value) for value in bounds):
                    errors.append(f'{at}: records integer {label} require integral endpoints')
                if bounds[0] < col.get('minimum', float('-inf')) or bounds[1] > col.get('maximum', float('inf')):
                    errors.append(f'{at}: records {label} exceed column bounds')

    validate_ranges(cfg.get('numeric_ranges', {}), 'numeric_ranges')
    if 'variant_numeric_ranges' in cfg:
        variant_ranges = cfg['variant_numeric_ranges']
        variants = cfg.get('variants', [{}])
        if (not isinstance(variant_ranges, list) or not isinstance(variants, list)
                or len(variant_ranges) != len(variants)):
            errors.append(f'{at}: records variant_numeric_ranges must match the variants list')
        else:
            for index, ranges in enumerate(variant_ranges):
                validate_ranges(ranges, f'variant_numeric_ranges[{index}]')
    presets(cfg.get('preset', {}), 'preset')
    filters(parent, cfg.get('where', {}))
    variants = cfg.get('variants', [{}])
    if not isinstance(variants, list) or not variants:
        errors.append(f'{at}: records variants must be a nonempty list')
    else:
        for variant in variants:
            presets(variant, 'variant')
    rules = cfg.get('rules', [])
    if not isinstance(rules, list):
        errors.append(f'{at}: records rules must be a list')
    else:
        for rule in rules:
            if not isinstance(rule, dict):
                errors.append(f'{at}: records rule must be an object')
                continue
            filters(parent, rule.get('where', {}))
            presets(rule.get('preset', {}), 'rule preset')
    choices = cfg.get('reference_choices', {})
    if not isinstance(choices, dict):
        errors.append(f'{at}: records reference_choices must be an object')
        choices = {}
    for output, choice in choices.items():
        target(output)
        if not isinstance(choice, dict) or choice.get('table') not in tables:
            errors.append(f'{at}: records choice must name an existing table')
            continue
        name = choice['table']
        fks = [f for f in tables[table].get('foreign_keys', []) if f['columns'] == [output] and f['references_table'] == name]
        if not fks or len(tables[name].get('primary_key', [])) != 1:
            errors.append(f'{at}: records choice {output} must reference its declared table key')
        if name not in cfg.get('needs', []):
            errors.append(f'{at}: records choice table {name} must be declared in needs')
        if 'unique' in choice:
            if type(choice['unique']) is not bool:
                errors.append(f'{at}: records unique choice must be boolean')
            if choice.get('unique') is True:
                if tables[table].get('primary_key') != [output] and [output] not in tables[table].get('unique_keys', []):
                    errors.append(f'{at}: records unique choice needs a declared single-column primary or alternate key')
                if cfg.get('augment') or cfg.get('expand_choice'):
                    errors.append(f'{at}: unique choices do not support augmentation or expansion')
        if 'without_replacement' in choice:
            if type(choice['without_replacement']) is not bool:
                errors.append(f'{at}: records without_replacement must be boolean')
            if choice.get('without_replacement') and (cfg.get('augment') or cfg.get('expand_choice')):
                errors.append(f'{at}: without_replacement does not support augmentation or expansion')
        if 'required' in choice and not isinstance(choice['required'], bool):
            errors.append(f'{at}: records choice required must be boolean')
        if 'earlier_only' in choice and not isinstance(choice['earlier_only'], bool):
            errors.append(f'{at}: records choice earlier_only must be boolean')
        if choice.get('earlier_only') and name != parent:
            errors.append(f'{at}: records choice earlier_only requires the parent table')
        if choice.get('earlier_only') and cfg.get('expand_choice') == output:
            errors.append(f'{at}: records expand_choice cannot select an earlier_only reference')
        if 'effective_interval' in choice:
            interval = choice['effective_interval']
            if not isinstance(interval, dict) or set(interval) != {'start', 'end'}:
                errors.append(f'{at}: records choice effective_interval requires start and end paths')
            else:
                for path in interval.values():
                    column = path_column(name, path)
                    if column and column['type'] not in {'date', 'timestamp'}:
                        errors.append(f'{at}: records choice effective_interval paths must be date or timestamp columns')
        matching = choice.get('match', {})
        if not isinstance(matching, dict):
            errors.append(f'{at}: records choice match must be an object')
            continue
        for candidate_path, parent_path in matching.items():
            left, right = path_column(name, candidate_path), path_column(parent, parent_path)
            if left and right and not compatible(left, right):
                errors.append(f'{at}: incompatible records match path types')
        record_matching = choice.get('match_record', {})
        if not isinstance(record_matching, dict):
            errors.append(f'{at}: records choice match_record must be a path mapping')
        else:
            for candidate_path, record_path in record_matching.items():
                left, right = path_column(name, candidate_path), path_column(table, record_path)
                if left and right and not compatible(left, right):
                    errors.append(f'{at}: incompatible records match_record path types')
        filters(name, choice.get('where', {}))
        from .behavior_reference_ownership import validate_ownership_match
        errors.extend(validate_ownership_match(tables, cfg, choice, at))
        if 'weights' in choice:
            weights=choice['weights']
            if not isinstance(weights,dict) or set(weights)!={'path','values'}:
                errors.append(f'{at}: reference weights require path and values')
            else:
                leaf=path_column(name,weights['path'])
                if leaf and leaf['type']!='string':
                    errors.append(f'{at}: reference weight path must be a string column')
                values=weights['values']
                if (not isinstance(values,dict) or not values or any(not isinstance(k,str) or
                    type(v) not in {int,float} or not isfinite(v) or v<0 for k,v in values.items()) or
                    not any(type(v) in {int,float} and isfinite(v) and v>0 for v in values.values())):
                    errors.append(f'{at}: reference weights require finite nonnegative values and positive supply')
    from .behavior_record_ownership import validate_ownership
    errors.extend(validate_ownership(spec, cfg, at))
    from .behavior_coverage import validate_coverage
    from .behavior_record_values import validate_values
    errors.extend(validate_values(cfg, parent, table, target, path_column, at))
    key_columns = set(tables[table].get('primary_key', [])) | {
        column for fk in tables[table].get('foreign_keys', []) for column in fk['columns']}
    if key_columns & (set(cfg.get('numeric_transforms', {})) if isinstance(cfg.get('numeric_transforms', {}), dict) else set()):
        errors.append(f'{at}: numeric_transforms cannot assign key columns')
    if key_columns & (set(cfg.get('text_templates', {})) if isinstance(cfg.get('text_templates', {}), dict) else set()):
        errors.append(f'{at}: text_templates cannot assign key columns')
    if 'latest_available' in cfg:
        from .evidence import validate_lookup, validate_outputs
        errors.extend(validate_lookup(spec, binding, table, parent, cfg['latest_available'], at))
        errors.extend(validate_outputs(cfg, cfg['latest_available'], at, tables))
        if cfg.get('lifetime') == 'inherit' or cfg.get('expand_choice'):
            errors.append(f'{at}: latest_available requires ordinary event records')
    errors.extend(validate_coverage(spec, cfg, at))
    return errors


def build_records(builder, cfg, data, world, rng):
    """Build deterministic skeletons using only mapped parent and evidence values."""
    if cfg.get('additional_inputs'):
        base = {key: value for key, value in cfg.items() if key != 'additional_inputs'}
        out = build_records(builder, base, data, world, rng)
        for source in cfg['additional_inputs']:
            alternative = _additional_input(cfg, source)
            alternative['_input_key'] = (source['parent'], source['parent_column'])
            for skeleton in build_records(builder, alternative, data, world, rng):
                # The generator's primary anchor refers to the main input. Each
                # alternative already carries its exact FK in its preset.
                skeleton['__parent'] = None
                skeleton['__i'] = f"input.{source['parent']}.{source['parent_column']}.{skeleton['__i']}"
                out.append(skeleton)
        return out
    if cfg.get('expand_choice'):
        return _expand_records(builder, cfg, data, world, rng)
    out = []
    reservations = builder.__dict__.setdefault('_records_unique_choices', {})
    table, parent_table = cfg['table'], cfg['parent']
    columns = {c['name']: c for c in builder.tables[table]['columns']}
    parent_column = cfg.get('parent_column') or builder.fk(table, parent_table)
    parent_key = builder.key(parent_table)
    inherit = cfg.get('lifetime') == 'inherit'
    low, high = cfg.get('after_hours', [0, 0])
    cache = builder.__dict__.setdefault('_records_choice_indexes', {})
    base_ranges = cfg.get('numeric_ranges', {})
    variant_ranges = cfg.get('variant_numeric_ranges')

    def matches(name, row, where):
        return all(builder.path_value(data, name, row, path) in values for path, values in where.items())

    for parent in data[parent_table]:
        if cfg.get('exclude_start_orders') and 'start_order_of' in parent.get('__meta', {}):
            continue
        if not matches(parent_table, parent, cfg.get('where', {})):
            continue
        identity = parent[parent_key]
        required = cfg.get('parent_has')
        if required and not any(row.get(required['column']) == identity for row in data[required['table']]):
            continue
        if cfg.get('share',1)<1 and rng.uniform(table,cfg.get('_input_key'),identity,'record-admission')>=cfg['share']:
            continue
        count = cfg.get('repeat', 1)
        if 'repeat_range' in cfg:
            count = rng.integer(*cfg['repeat_range'], table, cfg.get('_input_key'), identity, 'record-repeat-count')
        if 'repeat_from' in cfg:
            count = builder.path_value(data, parent_table, parent, cfg['repeat_from'])
            if type(count) is not int or not 0 <= count <= 1000:
                raise ValueError(f'records {table}: repeat_from must resolve to an integer from zero to 1000')
        for repeat in range(count):
            for variant_index, variant in enumerate(cfg.get('variants', [{}])):
                key = ((table, cfg['_input_key'], identity, repeat, variant_index)
                       if '_input_key' in cfg else (table, identity, repeat, variant_index))
                if 'age_days' in cfg:
                    at = _age_start(parent, world, cfg['age_days'], rng, key)
                    if at is None:
                        continue
                else:
                    at = parent['__start'] + timedelta(hours=low + (high - low) * rng.uniform(*key, 'delay'))
                if not inherit and (at > world.end_ts or parent.get('__end') is not None and at >= parent['__end']):
                    continue
                preset = {**cfg.get('preset', {}), **variant}
                preset.update({name: builder.path_value(data, parent_table, parent, path)
                               for name, path in cfg.get('source_paths', {}).items()})
                ranges = {**base_ranges, **variant_ranges[variant_index]} if variant_ranges is not None else base_ranges
                for name, bounds in ranges.items():
                    integer = str(columns[name]['type']).lower() in {'int', 'long', 'bigint'}
                    preset[name] = (rng.integer(int(bounds[0]), int(bounds[1]), *key, name) if integer else
                                    bounds[0] + (bounds[1] - bounds[0]) * rng.uniform(*key, name))
                for rule in cfg.get('rules', []):
                    if matches(parent_table, parent, rule.get('where', {})):
                        preset.update(rule.get('preset', {}))
                preset[parent_column] = identity
                for name, value in preset.items():
                    kind = str(columns[name]['type']).lower()
                    if value is not None and kind in {'date', 'timestamp'}:
                        preset[name] = _temporal_preset(value, kind)
                keep = not any(value is None and not columns[name].get('nullable', True)
                               for name, value in preset.items())
                selected_unique = []
                for output, choice in cfg.get('reference_choices', {}).items():
                    name = choice['table']
                    matching = choice.get('match', {})
                    record_matching = choice.get('match_record', {})
                    paths = tuple(matching) + tuple(record_matching)
                    signature = (table, cfg.get('_input_key'), output, id(data[name]))
                    if signature not in cache:
                        index = defaultdict(list)
                        for candidate in data[name]:
                            if matches(name, candidate, choice.get('where', {})):
                                index[tuple(builder.path_value(data, name, candidate, path) for path in paths)].append(candidate)
                        cache[signature] = index
                    values = tuple(builder.path_value(data, parent_table, parent, path) for path in matching.values())
                    values += tuple(builder.path_value(data, table, preset, path) for path in record_matching.values())
                    candidates = [] if any(value is None for value in values) else cache[signature].get(values, [])
                    if 'ownership_match' in choice:
                        from .behavior_reference_ownership import filter_owned_candidates
                        candidates = filter_owned_candidates(builder, cfg, choice, parent, candidates, data,
                                                             at, parent.get('__end') if inherit else None)
                    if cfg.get('lifetime_ownership'):
                        from .behavior_record_ownership import overlaps_selected
                        candidates = [candidate for candidate in candidates if overlaps_selected(
                            builder, cfg, data, output, candidate, parent, preset)]
                    else:
                        candidates = [candidate for candidate in candidates
                                      if _reference_covers(builder, data, name, candidate, choice, at,
                                                           parent.get('__end'), inherit,
                                                           name in cfg.get('historical_references', []))]
                    if choice.get('earlier_only'):
                        rank = (parent['__start'], str(identity))
                        candidates = [candidate for candidate in candidates
                                      if (candidate['__start'], str(candidate[parent_key])) < rank]
                    if choice.get('unique') or choice.get('without_replacement'):
                        used = reservations.setdefault((table, output), set())
                        candidates = [candidate for candidate in candidates if candidate[builder.key(name)] not in used]
                    if not candidates:
                        if (choice.get('unique') or choice.get('without_replacement')) and choice.get('required'):
                            raise ValueError(f"records {table}: unique reference {output} has no unused eligible choice")
                        preset[output] = None
                        if not columns[output].get('nullable', True) or choice.get('required', False):
                            if cfg.get('lifetime_ownership'):
                                raise ValueError(f"records {table}: owned reference {output} has no compatible interval; reference intervals do not overlap")
                            keep = False
                    else:
                        candidates=sorted(candidates, key=lambda row: str(row[builder.key(name)]))
                        weights=None
                        if 'weights' in choice:
                            policy=choice['weights']
                            weights=[policy['values'].get(builder.path_value(data,name,row,policy['path']),0)
                                     for row in candidates]
                            if not any(weights):
                                raise ValueError(f'records {table}: reference {output} has no positive weighted supply')
                        chosen = rng.choice(candidates, *key, output, weights=weights)
                        preset[output] = chosen[builder.key(name)]
                        if choice.get('unique') or choice.get('without_replacement'):
                            selected_unique.append((output, preset[output]))
                evidence_receipt = None
                if keep and 'latest_available' in cfg:
                    from .evidence import apply_lookup, bind_context
                    diagnostics = builder.__dict__.setdefault('evidence_diagnostics', {})
                    evidence_receipt = apply_lookup(cfg['latest_available'], data, at,
                        lambda path: builder.path_value(data, parent_table, parent, path),
                        preset, diagnostics, table, builder.tables,
                        builder.__dict__.setdefault('evidence_indexes', {}), table)
                    keep = evidence_receipt is not None
                    bind_context(evidence_receipt, cfg['latest_available'], parent_table, parent,
                                 {parent_column: parent_key}, builder.tables)
                if keep and (cfg.get('numeric_transforms') or cfg.get('text_templates')):
                    from .behavior_record_values import computed_values
                    keep = computed_values(builder, cfg, data, parent, preset, rng, key)
                if keep:
                    ownership = None
                    owned_end = parent.get('__end')
                    reference_metadata = {}
                    if cfg.get('lifetime_ownership'):
                        resolver = getattr(builder, 'associated_references', None)
                        if resolver is not None and any(c['table'] == table for c in resolver.configs):
                            provisional = {'__start': at, '__end': owned_end, '__preset': preset,
                                           '__i': f'behavior.{identity}.{repeat}.{variant_index}'}
                            resolver.extend(table, [provisional], data)
                            reference_metadata = provisional.get('__meta', {})
                        from .behavior_record_ownership import plan_ownership
                        at, owned_end, ownership = plan_ownership(builder, cfg, data, parent, preset)
                    skeleton = builder.skeleton(cfg, parent, at, {}, f'{identity}.{repeat}.{variant_index}',
                                                end=owned_end if inherit else None)
                    skeleton['__preset'] = preset
                    if required:
                        skeleton['__meta']['records_parent_has'] = {**required, 'identity':identity, 'parent_column':parent_column}
                    skeleton['__meta'].update(reference_metadata)
                    if any('ownership_match' in choice for choice in cfg.get('reference_choices', {}).values()):
                        # Undated child rows have no public admission clock. Retain
                        # the parent's event instant used for ownership selection.
                        skeleton['__meta']['records_ownership_admission'] = {
                            'start': at, 'end': owned_end if inherit else None}
                    if evidence_receipt is not None:
                        skeleton['__meta']['evidence_receipt'] = evidence_receipt
                    owned = inherited_lifecycle(builder.tables[table], cfg, preset, at, owned_end)
                    if ownership is not None:
                        owned.update(__start=at, __end=owned_end)
                        for field, instant in [('start', at), ('end', owned_end)]:
                            column_name = cfg.get('fields', {}).get(field)
                            if column_name and columns[column_name].get('role') in {'start_time', 'end_time'}:
                                public = (instant - timedelta(microseconds=1) if instant is not None and
                                          field == 'end' and columns[column_name]['type'] == 'date' else instant)
                                owned[column_name] = None if public is None else _temporal_preset(public, columns[column_name]['type'])
                                preset[column_name] = owned[column_name]
                        skeleton['__meta']['records_owned_references'] = ownership
                        skeleton['__meta']['records_reference_policies'] = cfg['lifetime_ownership']['references']
                    if owned:
                        skeleton['__meta']['records_lifecycle'] = owned
                    for output, value in selected_unique:
                        reservations[(table, output)].add(value)
                    from .record_processing import apply as apply_processing
                    apply_processing(skeleton, cfg, world, rng, key)
                    out.append(skeleton)
    return out


def _age_start(parent, world, ages, rng, key):
    """Sample a UTC start day inside the requested ages and actual parent lifetime."""
    first = world.start - timedelta(days=ages[1])
    parent_start = parent['__start']
    parent_first = parent_start.date() + timedelta(days=parent_start.time() != time())
    first = max(first, parent_first)
    last = min(world.start - timedelta(days=ages[0]), world.end)
    if parent.get('__end') is not None:
        last = min(last, (parent['__end'] - timedelta(microseconds=1)).date())
    if first > last:
        return None
    day = first + timedelta(days=rng.integer(0, (last - first).days, *key, 'age-days'))
    return datetime.combine(day, time())


def inherited_lifecycle(table, cfg, preset, start, end):
    """Explicit inherited boundaries and preset status remain owned by records."""
    if cfg.get('lifetime') != 'inherit':
        return {}
    columns = {column['name']: column for column in table['columns']}
    from .spec import is_final
    life_ends = ('closed', 'terminated', 'ceased', 'disconnected', 'churned', 'expired',
                 'retired', 'decommissioned', 'inactive', 'ended', 'obsolete', 'withdrawn', 'revoked')
    # Administrative states and review outcomes do not describe catalog lifetime.
    lifecycle = {name for name, column in columns.items() if column.get('role') == 'status'
                 and any(is_final(value, life_ends) for value in column.get('allowed_values', []))
                 and any(not is_final(value, table=table) for value in column.get('allowed_values', []))}
    owned = {name: value for name, value in preset.items() if name in lifecycle}
    for field, instant, roles, internal in (
            ('start', start, {'start_time', 'created_at'}, '__start'),
            ('end', end, {'end_time'}, '__end')):
        name = cfg.get('fields', {}).get(field)
        if name in columns and columns[name].get('role') in roles:
            column = columns[name]
            owned[name] = None if instant is None else _temporal_preset(instant, column['type'])
            owned[internal] = instant
    return owned


def validate_inherited_lifecycle(data):
    """Reject conflicts after shaping. Never restore or rewrite generated rows."""
    errors = []
    for table, rows in data.items():
        for row in rows:
            for column, expected in row.get('__meta', {}).get('records_lifecycle', {}).items():
                if row.get(column) != expected:
                    errors.append(f'{table}.{column}: inherited records lifecycle changed during generation')
    from .behavior_record_ownership import validate_owned_references
    errors.extend(validate_owned_references(data))
    return errors


def _expand_records(builder, cfg, data, world, rng):
    """One inherited record for every eligible mapped coverage choice."""
    from copy import deepcopy
    from .behavior_coverage import matches_paths, validate_coverage
    errors = validate_coverage({'tables': list(builder.tables.values())}, cfg, cfg['table'])
    if errors:
        raise ValueError('; '.join(errors))
    output = cfg['expand_choice']
    choice = cfg['reference_choices'][output]
    parent_table, name = cfg['parent'], choice['table']
    from .behavior_expanded_lifetime import expanded_interval, own_expanded_interval
    policy = cfg.get('expanded_lifetime')
    result = []
    def match(table, row, filters):
        return all(builder.path_value(data, table, row, path) in values for path, values in filters.items())
    for parent in data[parent_table]:
        if not match(parent_table, parent, cfg.get('where', {})):
            continue
        applies = match(parent_table, parent, choice.get('when', {}))
        filters = [choice.get('where', {})] + [r['choice_where'] for r in choice.get('rules', [])
            if match(parent_table, parent, r['where'])]
        candidates = [r for r in data[name] if all(match(name, r, part) for part in filters)
            and matches_paths(builder, data, name, r, parent_table, parent, choice.get('match', {}))
            and (expanded_interval(builder, data, name, r, choice, parent, policy) is not None if policy else
                 _reference_covers(builder, data, name, r, choice, parent['__start'],
                                   parent.get('__end'), True))] if applies else [None]
        if not candidates:
            raise ValueError(f"records {cfg['table']}: no coverage choices for {parent[builder.key(parent_table)]}")
        if choice.get('select_one_per') and applies:
            grouped = defaultdict(list)
            for candidate in candidates:
                group = builder.path_value(data, name, candidate, choice['select_one_per'])
                if group is None:
                    raise ValueError(f"records {cfg['table']}: missing select_one_per group")
                grouped[group].append(candidate)
            candidates = [rng.choice(sorted(grouped[group], key=lambda row: str(row[builder.key(name)])),
                                      cfg['table'], parent[builder.key(parent_table)], output, group)
                          for group in sorted(grouped, key=str)]
        for candidate in sorted(candidates,key=lambda r:str(r[builder.key(name)]) if r else ''):
            selected = candidate[builder.key(name)] if candidate else None
            one = deepcopy(cfg)
            one.pop('expand_choice')
            one.pop('expanded_lifetime', None)
            one['reference_choices'].pop(output)
            one.setdefault('preset', {})[output] = selected
            interval = expanded_interval(builder, data, name, candidate, choice, parent, policy) if policy and candidate else None
            projected = {**parent, '__start': interval[0], '__end': interval[1]} if interval else parent
            for row in build_records(builder, one, {**data,parent_table:[projected]},world,rng):
                row['__parent'] = parent
                row['__i'] += '.' + str(selected)
                if interval:
                    own_expanded_interval(builder, cfg, row, parent, interval, data, candidate, choice)
                result.append(row)
    return result


def validate_parent_links(data):
    for rows in data.values():
        for row in rows:
            required = row.get('__meta', {}).get('records_parent_has')
            if required and (row.get(required['parent_column']) != required['identity'] or not any(
                    source.get(required['column']) == required['identity'] for source in data[required['table']])):
                raise ValueError('records parent_has: required source association changed')
