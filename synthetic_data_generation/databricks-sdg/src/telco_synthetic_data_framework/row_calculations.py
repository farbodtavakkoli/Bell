"""Explicit deterministic arithmetic over public fields of one generated row."""
from decimal import Decimal
from math import isfinite


def numeric(column):
    return column['type'].split('(')[0] in {'int', 'long', 'double', 'decimal'}


def number(value):
    return type(value) in {int, float, Decimal} and isfinite(value)


def record_outputs(cfg):
    """Find explicit mapped-record producers before allowing arithmetic composition."""
    from .evidence import output_columns
    assigned = set()
    for option in ('preset', 'source_paths', 'parent_paths', 'numeric_ranges',
                   'numeric_transforms', 'reference_choices', 'text_templates'):
        if isinstance(cfg.get(option), dict):
            assigned.update(cfg[option])
    if isinstance(cfg.get('fields'), dict):
        assigned.update(value for value in cfg['fields'].values() if isinstance(value, str))
    for option in ('variants', 'variant_numeric_ranges'):
        for value in cfg.get(option, []) if isinstance(cfg.get(option, []), list) else []:
            if isinstance(value, dict):
                assigned.update(value)
    for rule in cfg.get('rules', []) if isinstance(cfg.get('rules', []), list) else []:
        if isinstance(rule, dict) and isinstance(rule.get('preset'), dict):
            assigned.update(rule['preset'])
    assigned.update(output_columns(cfg.get('latest_available', {})))
    for source in cfg.get('additional_inputs', []) if isinstance(cfg.get('additional_inputs', []), list) else []:
        if isinstance(source, dict):
            assigned.update(record_outputs(source))
    return assigned


class RowCalculations:
    def __init__(self, spec, binding):
        tables = {table['name']: table for table in spec['tables']}
        configured = (binding or {}).get('row_calculations', {})
        if not isinstance(configured, dict):
            raise ValueError('row_calculations must map table names to calculation lists')
        bound = {entry.get('table') for entry in (binding or {}).get('concepts', {}).values() if isinstance(entry, dict)}
        builders = [entry for entry in (binding or {}).get('behaviors', []) if isinstance(entry, dict)]
        bound.update(entry.get('table') for entry in builders if entry.get('kind') != 'records')
        bound.update((binding or {}).get('derived', {}))
        self.configs, self.columns = {}, {}
        for name, models in configured.items():
            if name not in tables or not isinstance(models, list):
                raise ValueError(f'row_calculations: unknown table or invalid calculation list: {name}')
            if name in bound:
                raise ValueError(f'row_calculations {name}: requires a generic output table without a competing builder')
            columns = {column['name']: column for column in tables[name]['columns']}
            protected = set(tables[name]['primary_key'])
            protected.update(column for fk in tables[name].get('foreign_keys', []) for column in fk['columns'])
            protected.update(column for key in tables[name].get('unique_keys', []) for column in key)
            outputs, dependencies = {}, {}
            for model in models:
                if not isinstance(model, dict) or set(model) - {'column', 'terms', 'offset', 'cases'}:
                    raise ValueError(f'row_calculations {name}: invalid calculation options')
                output = model.get('column')
                if not isinstance(output, str) or output not in columns or output in protected or not numeric(columns[output]):
                    raise ValueError(f'row_calculations {name}: output must be a non-key numeric column: {output}')
                if output in outputs or columns[output].get('null_when'):
                    raise ValueError(f'row_calculations {name}: duplicate or conditionally nulled output: {output}')
                cases = model.get('cases', [])
                if not isinstance(cases, list):
                    raise ValueError(f'row_calculations {name}: cases must be a list')
                required = set()
                for case in [model, *cases]:
                    if case is not model:
                        if not isinstance(case, dict) or set(case) - {'where', 'terms', 'offset'} or not isinstance(case.get('where'), dict) or not case['where']:
                            raise ValueError(f'row_calculations {name}: a case requires categorical where conditions')
                        for column, values in case['where'].items():
                            if (column not in columns or columns[column]['type'] not in {'string', 'boolean'}
                                    or not isinstance(values, list) or not values):
                                raise ValueError(f'row_calculations {name}: invalid categorical case')
                    terms = case.get('terms')
                    if not isinstance(terms, dict) or not number(case.get('offset', 0)):
                        raise ValueError(f'row_calculations {name}: terms and a finite offset are required')
                    for source, factor in terms.items():
                        if source not in columns or not numeric(columns[source]) or not number(factor):
                            raise ValueError(f'row_calculations {name}: terms require numeric columns and finite coefficients')
                    required.update(terms)
                outputs[output], dependencies[output] = model, required
            ordered = []
            pending = set(outputs)
            while pending:
                ready = sorted(output for output in pending if not dependencies[output] & pending)
                if not ready:
                    raise ValueError(f'row_calculations {name}: cyclic calculation dependencies')
                ordered.extend(outputs[output] for output in ready)
                pending.difference_update(ready)
            for builder in builders:
                if builder.get('table') == name and builder.get('kind') == 'records':
                    overlap = set(outputs) & record_outputs(builder)
                    if overlap:
                        raise ValueError(f'row_calculations {name}: competing record output: {sorted(overlap)}')
            self.configs[name], self.columns[name] = ordered, columns

    def expected(self, name, row, model):
        from .generate import _cast
        cases = [case for case in model.get('cases', [])
                 if all(row.get(column) in values for column, values in case['where'].items())]
        if len(cases) > 1:
            raise ValueError(f'row_calculations {name}: overlapping cases for {model["column"]}')
        case = cases[0] if cases else model
        output = model['column']
        column = self.columns[name][output]
        if any(row.get(source) is None for source in case['terms']):
            if not column.get('nullable', True):
                raise ValueError(f'row_calculations {name}: null input for required {output}')
            return None
        if any(not number(row[source]) for source in case['terms']):
            raise ValueError(f'row_calculations {name}: nonfinite input for {output}')
        value = Decimal(str(case.get('offset', 0))) + sum(
            (Decimal(str(row[source])) * Decimal(str(factor)) for source, factor in case['terms'].items()), Decimal(0))
        if not value.is_finite():
            raise ValueError(f'row_calculations {name}: nonfinite result for {output}')
        result = _cast(column, value)
        if (not number(result) or result < column.get('minimum', float('-inf'))
                or result > column.get('maximum', float('inf'))
                or column.get('allowed_values') and result not in column['allowed_values']):
            raise ValueError(f'row_calculations {name}: result outside declared bounds for {output}')
        return result

    def apply(self, name, rows):
        for row in rows:
            for model in self.configs.get(name, []):
                row[model['column']] = self.expected(name, row, model)

    def validate_readback(self, data):
        for name, models in self.configs.items():
            for row in data.get(name, []):
                for model in models:
                    if row.get(model['column']) != self.expected(name, row, model):
                        raise ValueError(f'row_calculations {name}: generated calculation changed: {model["column"]}')
