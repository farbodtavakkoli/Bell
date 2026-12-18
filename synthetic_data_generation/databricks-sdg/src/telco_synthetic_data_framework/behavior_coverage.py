"""Validation and non-null equality for mapped coverage generation."""


def matches_paths(builder, data, left_table, left, right_table, right, mapping):
    """Missing evidence never establishes equality between two coverage paths."""
    for left_path, right_path in mapping.items():
        left_value = builder.path_value(data, left_table, left, left_path)
        right_value = builder.path_value(data, right_table, right, right_path)
        if left_value is None or right_value is None or left_value != right_value:
            return False
    return True


def validate_coverage(spec, cfg, at):
    """Validate the optional mapped expansion and effective-interval extensions."""
    tables = {table['name']: table for table in spec['tables']}
    errors = []
    parent, table, choices = cfg.get('parent'), cfg.get('table'), cfg.get('choices')

    def path(name, value):
        if not isinstance(value, str) or not value:
            errors.append(f'{at}: coverage path must be a nonempty string')
            return None
        if not isinstance(name, str) or name not in tables:
            errors.append(f'{at}: coverage table must be in the spec')
            return None
        parts = value.split('.')
        for index, part in enumerate(parts):
            definition = tables.get(name, {})
            column = next((c for c in definition.get('columns', []) if c['name'] == part), None)
            if column is None:
                errors.append(f'{at}: unknown coverage path {name}.{value}')
                return None
            if index == len(parts) - 1:
                return column
            fk = next((f for f in definition.get('foreign_keys', [])
                       if f['columns'] == [part] and len(f['references_columns']) == 1), None)
            if not fk:
                errors.append(f'{at}: coverage path {value!r} must follow single-column foreign keys')
                return None
            name = fk['references_table']

    def compatible(left, right):
        if left and right:
            numeric = {'int', 'long', 'bigint', 'double', 'decimal', 'float'}
            ltype, rtype = (str(c['type']).lower().split('(')[0] for c in (left, right))
            if ltype != rtype and not (ltype in numeric and rtype in numeric):
                errors.append(f'{at}: incompatible coverage match path types')

    def filters(name, value):
        if not isinstance(value, dict):
            errors.append(f'{at}: coverage filters must be objects')
            return
        for key, values in value.items():
            column = path(name, key)
            if not isinstance(values, list) or not values:
                errors.append(f'{at}: coverage filter values must be nonempty lists')
            elif column and column.get('allowed_values') and any(
                    item not in column['allowed_values'] for item in values if item is not None):
                errors.append(f'{at}: coverage filter value outside declared allowed values')

    version_options = {'choice_validity', 'require_current'} & cfg.keys()
    if version_options:
        if cfg.get('kind') != 'versions' or cfg.get('exclusive_choices') or 'source_intervals' in cfg:
            errors.append(f'{at}: choice_validity and require_current require ordinary nonexclusive versions')
        if 'choice_validity' in cfg and cfg['choice_validity'] not in ('interval', 'at_start'):
            errors.append(f'{at}: choice_validity must be interval or at_start')
        if 'require_current' in cfg:
            if not isinstance(cfg['require_current'], bool):
                errors.append(f'{at}: require_current must be a boolean')
            if not isinstance(cfg.get('current_column'), str) or not cfg.get('current_column'):
                errors.append(f'{at}: require_current requires current_column')
            elif not any(f['columns'] == [cfg['current_column']] and f['references_table'] == choices
                         and f['references_columns'] == tables.get(choices, {}).get('primary_key')
                         for f in tables.get(parent, {}).get('foreign_keys', [])):
                errors.append(f'{at}: current_column must reference the choices key')

    if 'choice_matches' in cfg:
        mapping = cfg['choice_matches']
        if cfg.get('metadata') and cfg.get('choice_validity') != 'at_start':
            errors.append(f'{at}: choice_matches with explicit metadata requires choice_validity=at_start')
        if cfg.get('kind') != 'versions' or not isinstance(mapping, dict):
            errors.append(f'{at}: choice_matches requires a versions path mapping')
        else:
            for left, right in mapping.items():
                compatible(path(choices, left), path(parent, right))
    if 'source_intervals' in cfg:
        history = cfg['source_intervals']
        required = {'table', 'entity', 'start', 'end', 'value', 'choice'}
        if cfg.get('kind') != 'versions' or not isinstance(history, dict):
            errors.append(f'{at}: source_intervals requires a versions interval mapping')
        elif required - history.keys() or history.keys() - (required | {'where', 'additional_choice'}):
            errors.append(f'{at}: source_intervals requires table, entity, start, end, value and choice mappings')
        else:
            source = history['table']
            if not isinstance(source, str) or source not in tables:
                errors.append(f'{at}: source_intervals table must be in the spec')
                source = None
            for dependency in (source, choices, parent):
                if dependency not in cfg.get('needs', []):
                    errors.append(f'{at}: source_intervals dependency {dependency!r} must be declared in needs')
            path(source, history['entity'])
            if not any(f['columns'] == [history['entity']] and f['references_table'] == parent
                       and f['references_columns'] == tables.get(parent, {}).get('primary_key')
                       for f in tables.get(source, {}).get('foreign_keys', [])):
                errors.append(f'{at}: source_intervals entity must reference its parent key')
            for key in ('start', 'end'):
                column = path(source, history[key])
                if column and column['type'] not in {'date', 'timestamp'}:
                    errors.append(f'{at}: source_intervals {key} must be a date or timestamp')
                if isinstance(history[key], str) and '.' in history[key]:
                    errors.append(f'{at}: source_intervals interval boundaries must be direct columns')
            compatible(path(source, history['value']), path(choices, history['choice']))
            filters(parent, history.get('where', {}))
            if 'additional_choice' in history:
                extra = history['additional_choice']
                if (not isinstance(extra, dict) or {'share', 'distinct_by'} - extra.keys() or
                        extra.keys() - {'share', 'distinct_by', 'where'}):
                    errors.append(f'{at}: source_intervals additional_choice requires share and distinct_by, with optional where')
                else:
                    from math import isfinite
                    share = extra['share']
                    if type(share) not in {int, float} or not isfinite(share) or not 0 <= share <= 1:
                        errors.append(f'{at}: source_intervals additional_choice share must be between zero and one')
                    distinct = path(choices, extra['distinct_by'])
                    if distinct and str(distinct['type']).lower() not in {'string', 'int', 'long', 'bigint'}:
                        errors.append(f'{at}: source_intervals additional_choice distinct_by must identify a string or integer group')
                    filters(parent, extra.get('where', {}))
            if cfg.get('include_history') is not True:
                errors.append(f'{at}: source_intervals requires include_history=true')
            unsupported = {'metadata', 'interval_hours', 'change_share', 'current_column',
                           'choice_preferences', 'unrestricted_share'} & cfg.keys()
            if unsupported or cfg.get('exclusive_choices'):
                names = sorted(unsupported | ({'exclusive_choices'} if cfg.get('exclusive_choices') else set()))
                errors.append(f'{at}: source_intervals does not support {", ".join(names)}')
            filters(choices, cfg.get('choice_where', {}))
            for rule in cfg.get('choice_rules', []) if isinstance(cfg.get('choice_rules', []), list) else []:
                if isinstance(rule, dict):
                    filters(parent, rule.get('where', {}))
                    filters(choices, rule.get('choice_where', {}))
            output = cfg.get('fields', {}).get('value')
            if not any(f['columns'] == [output] and f['references_table'] == choices
                       and f['references_columns'] == tables.get(choices, {}).get('primary_key')
                       for f in tables.get(table, {}).get('foreign_keys', [])):
                errors.append(f'{at}: source_intervals value must reference the choices key')

    from .behavior_expanded_lifetime import validate_expanded_lifetime
    errors.extend(validate_expanded_lifetime(spec, cfg, at))
    expansion = cfg.get('expand_choice')
    references = cfg.get('reference_choices', {})
    if 'expand_choice' in cfg:
        if cfg.get('kind') != 'records' or not isinstance(expansion, str) or not expansion:
            errors.append(f'{at}: expand_choice must name a records reference choice')
        elif not isinstance(references, dict) or expansion not in references:
            errors.append(f'{at}: expand_choice must name a declared reference choice')
        if cfg.get('lifetime') != 'inherit':
            errors.append(f'{at}: expand_choice requires lifetime=inherit')
        assignments = [cfg.get('preset', {}), cfg.get('source_paths', {}), cfg.get('numeric_ranges', {})]
        assignments += cfg.get('variants', []) if isinstance(cfg.get('variants', []), list) else []
        assignments += [r.get('preset', {}) for r in cfg.get('rules', []) if isinstance(r, dict)] if isinstance(cfg.get('rules', []), list) else []
        if isinstance(expansion, str) and any(isinstance(values, dict) and expansion in values for values in assignments):
            errors.append(f'{at}: expanded choice cannot also have a preset, source path or numeric range')
    for output, choice in references.items() if isinstance(references, dict) else []:
        if not isinstance(choice, dict):
            continue
        if {'when', 'rules'} & choice.keys() and output != expansion:
            errors.append(f'{at}: reference choice when/rules require expand_choice for that output')
        if 'select_one_per' in choice and output != expansion:
            errors.append(f'{at}: select_one_per requires expand_choice for that output')
        if output != expansion:
            continue
        if 'select_one_per' in choice:
            grouping = path(choice.get('table'), choice['select_one_per'])
            if grouping and str(grouping['type']).lower() not in {'string', 'int', 'long', 'bigint'}:
                errors.append(f'{at}: select_one_per must identify a string or integer group')
        filters(parent, choice.get('when', {}))
        if choice.get('when'):
            column = path(table, output)
            if column and (not column.get('nullable', True) or choice.get('required')):
                errors.append(f'{at}: conditional expansion requires a nullable, non-required output')
        rules = choice.get('rules', [])
        if not isinstance(rules, list):
            errors.append(f'{at}: expanded choice rules must be a list')
        else:
            for rule in rules:
                if not isinstance(rule, dict) or set(rule) != {'where', 'choice_where'}:
                    errors.append(f'{at}: expanded choice rules require where and choice_where objects')
                    continue
                filters(parent, rule['where'])
                filters(choice.get('table'), rule['choice_where'])
    return errors
