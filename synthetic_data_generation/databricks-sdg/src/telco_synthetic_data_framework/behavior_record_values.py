"""Optional mapped response models and contextual record text."""
from __future__ import annotations

from decimal import Decimal
from math import isfinite
from string import Formatter


NUMERIC = {'int', 'long', 'bigint', 'double', 'decimal', 'float'}


def _finite_number(value):
    try:
        return type(value) in {int, float, Decimal} and isfinite(value)
    except (ValueError, OverflowError):
        return False


def validate_values(cfg, parent, table, target, path_column, at):
    """Validate optional value producers using the record builder's path checks."""
    errors = []

    def bounds(value, label):
        valid = (isinstance(value, list) and len(value) == 2 and
                 all(type(v) in {int, float} and _finite_number(v) for v in value) and
                 value[0] <= value[1])
        if not valid:
            errors.append(f'{at}: {label} requires finite ordered bounds')
        return valid

    def filters(root, value, label, categorical=False):
        if not isinstance(value, dict):
            errors.append(f'{at}: {label} must be an object')
            return
        for path, values in value.items():
            column = path_column(root, path)
            if categorical and column and column['type'] not in {'string', 'boolean'}:
                errors.append(f'{at}: numeric_transforms response filters require categorical paths')
            if not isinstance(values, list) or not values:
                errors.append(f'{at}: {label} values must be nonempty lists')

    transforms = cfg.get('numeric_transforms', {})
    if not isinstance(transforms, dict):
        errors.append(f'{at}: records numeric_transforms must be an object')
        transforms = {}
    templates = cfg.get('text_templates', {})
    if not isinstance(templates, dict):
        errors.append(f'{at}: records text_templates must be an object')
        templates = {}
    protected = set()
    for key in ('preset', 'source_paths', 'numeric_ranges', 'reference_choices'):
        if isinstance(cfg.get(key, {}), dict):
            protected.update(cfg.get(key, {}))
    for variant in cfg.get('variants', []) if isinstance(cfg.get('variants', []), list) else []:
        if isinstance(variant, dict):
            protected.update(variant)
    for rule in cfg.get('rules', []) if isinstance(cfg.get('rules', []), list) else []:
        if isinstance(rule, dict) and isinstance(rule.get('preset', {}), dict):
            protected.update(rule.get('preset', {}))
    for ranges in cfg.get('variant_numeric_ranges', []) if isinstance(cfg.get('variant_numeric_ranges'), list) else []:
        if isinstance(ranges, dict):
            protected.update(ranges)
    for output in set(transforms) | set(templates):
        if output in protected or output == cfg.get('parent_column'):
            errors.append(f'{at}: records computed output {output} has another value producer')
    for output, model in transforms.items():
        column = target(output)
        if column and column['type'].lower().split('(')[0] not in {'double', 'float', 'decimal'}:
            errors.append(f'{at}: numeric_transforms output must be a floating numeric column')
        if not isinstance(model, dict):
            errors.append(f'{at}: numeric_transforms model must be an object')
            continue
        if set(model) - {'baseline', 'responses', 'residual', 'clip'}:
            errors.append(f'{at}: unknown numeric_transforms model option')
        mapping = model.get('baseline')
        if not isinstance(mapping, dict) or len(mapping) != 1 or not set(mapping) <= {'parent_path', 'record_path'}:
            errors.append(f'{at}: numeric_transforms baseline requires exactly one parent_path or record_path')
        else:
            side, path = next(iter(mapping.items()))
            baseline = path_column(parent if side == 'parent_path' else table, path)
            if baseline and baseline['type'].lower().split('(')[0] not in NUMERIC:
                errors.append(f'{at}: numeric_transforms baseline must be numeric')
            if side == 'record_path' and isinstance(path, str) and path.split('.')[0] in set(transforms) | set(templates):
                errors.append(f'{at}: numeric_transforms cannot depend on computed output columns')
        clip_ok = bounds(model.get('clip'), 'numeric_transforms clip')
        if clip_ok and column and (model['clip'][0] < column.get('minimum', float('-inf')) or
                                   model['clip'][1] > column.get('maximum', float('inf'))):
            errors.append(f'{at}: numeric_transforms clip exceeds column bounds')
        if clip_ok and column and column['type'].lower().split('(')[0] in {'double', 'float', 'decimal'}:
            from .generate import _cast
            if any(_cast(column, endpoint) != endpoint for endpoint in model['clip']):
                errors.append(f'{at}: numeric_transforms clip endpoints must match output precision')
        bounds(model.get('residual', [0, 0]), 'numeric_transforms residual')
        responses = model.get('responses')
        if not isinstance(responses, list) or not responses:
            errors.append(f'{at}: numeric_transforms responses must be a nonempty list')
            continue
        for response in responses:
            if not isinstance(response, dict) or set(response) != {'where', 'factor'}:
                errors.append(f'{at}: numeric_transforms response requires where and factor')
                continue
            filters(parent, response['where'], 'numeric_transforms response where', categorical=True)
            if bounds(response['factor'], 'numeric_transforms factor') and response['factor'][0] < 0:
                errors.append(f'{at}: numeric_transforms factors must be nonnegative')
    for output, configurations in templates.items():
        column = target(output)
        if column and column['type'] != 'string':
            errors.append(f'{at}: text_templates output must be a string column')
        configurations = configurations if isinstance(configurations, list) else [configurations]
        if not configurations:
            errors.append(f'{at}: text_templates cases must be nonempty')
        for template in configurations:
            if (not isinstance(template, dict) or not isinstance(template.get('template'), str)
                    or not template['template'].strip()):
                errors.append(f'{at}: text_templates require a nonempty template')
                continue
            if set(template) - {'template', 'parent_paths', 'record_paths', 'where'}:
                errors.append(f'{at}: unknown records text_templates option')
            filters(table, template.get('where', {}), 'text_templates where')
            keys = set()
            for root, side in ((parent, 'parent_paths'), (table, 'record_paths')):
                paths = template.get(side, {})
                if not isinstance(paths, dict):
                    errors.append(f'{at}: text_templates {side} must be an object')
                    continue
                if keys & paths.keys():
                    errors.append(f'{at}: text_templates variable names must be unique')
                keys.update(paths)
                for key, path in paths.items():
                    if not isinstance(key, str) or not key.isidentifier():
                        errors.append(f'{at}: invalid text_templates variable')
                    path_column(root, path)
            try:
                parsed = list(Formatter().parse(template['template']))
                fields = {field for _, field, _, _ in parsed if field is not None}
                if fields != keys or any(field is not None and
                        (not field.isidentifier() or fmt or conversion) for _, field, fmt, conversion in parsed):
                    raise ValueError('use exactly mapped variables without attributes, conversions or formats')
            except ValueError as error:
                errors.append(f'{at}: invalid records text_templates template: {error}')
    # Templates read fully resolved scalar fields and references, never another
    # template. This makes rendering independent of dictionary insertion order.
    for configurations in templates.values():
        for template in configurations if isinstance(configurations, list) else [configurations]:
            if not isinstance(template, dict):
                continue
            for path in list(template.get('record_paths', {}).values()) if isinstance(template.get('record_paths', {}), dict) else []:
                if isinstance(path, str) and path.split('.')[0] in templates:
                    errors.append(f'{at}: text_templates cannot depend on another template output')
            if isinstance(template.get('where', {}), dict) and any(
                    isinstance(path, str) and path.split('.')[0] in templates for path in template.get('where', {})):
                errors.append(f'{at}: text_templates conditions cannot depend on template outputs')
    return errors


def computed_values(builder, cfg, data, parent, preset, rng, key):
    """Return false when required mapped evidence is missing or ambiguous."""
    table, parent_table = cfg['table'], cfg['parent']
    if not cfg.get('numeric_transforms') and not cfg.get('text_templates'):
        return True
    from .generate import _cast
    columns = {column['name']: column for column in builder.tables[table]['columns']}
    # A response and its text must use the same scalar representation that the
    # generic filler publishes. Apply its normal casts before reading the row.
    for name, value in list(preset.items()):
        if columns[name]['type'].lower().split('(')[0] in NUMERIC and not _finite_number(value):
            continue
        preset[name] = _cast(columns[name], value)

    def matches(root, row, filters):
        return all(builder.path_value(data, root, row, path) in values for path, values in filters.items())

    for output, model in cfg.get('numeric_transforms', {}).items():
        side, path = next(iter(model['baseline'].items()))
        baseline = builder.path_value(data, parent_table if side == 'parent_path' else table,
                                      parent if side == 'parent_path' else preset, path)
        if not _finite_number(baseline):
            return False
        responses = [response for response in model['responses']
                     if matches(parent_table, parent, response['where'])]
        if len(responses) != 1:
            return False
        low, high = responses[0]['factor']
        factor = low + (high - low) * rng.uniform(*key, output, 'response-factor')
        low, high = model.get('residual', [0, 0])
        residual = low + (high - low) * rng.uniform(*key, output, 'response-residual')
        value = float(baseline) * factor + residual
        if not isfinite(value):
            return False
        preset[output] = _cast(columns[output], min(model['clip'][1], max(model['clip'][0], value)))
    rendered = {}
    for output, configurations in cfg.get('text_templates', {}).items():
        configurations = configurations if isinstance(configurations, list) else [configurations]
        selected = [template for template in configurations if matches(table, preset, template.get('where', {}))]
        if len(selected) != 1:
            return False
        template = selected[0]
        values = {name: builder.path_value(data, parent_table, parent, path)
                  for name, path in template.get('parent_paths', {}).items()}
        values.update({name: builder.path_value(data, table, preset, path)
                       for name, path in template.get('record_paths', {}).items()})
        if any(value is None or isinstance(value, (float, Decimal)) and not _finite_number(value)
               for value in values.values()):
            return False
        rendered[output] = template['template'].format_map(values)
    preset.update(rendered)
    return True
