"""Optional typed synthetic numeric ranges for causal follow-up rows."""
from decimal import Decimal, localcontext
from math import isfinite
import re


INTEGERS = {'int': (-(2**31), 2**31 - 1),
            'long': (-(2**63), 2**63 - 1), 'bigint': (-(2**63), 2**63 - 1)}


def _decimal_type(column):
    match = re.fullmatch(r'decimal\(\s*(\d+)\s*,\s*(\d+)\s*\)', column['type'].lower())
    if not match:
        return None
    precision, scale = map(int, match.groups())
    return (precision, scale) if 1 <= precision <= 38 and 0 <= scale <= precision else None


def _representable(column, value):
    kind = column['type'].lower().split('(')[0]
    if kind in INTEGERS:
        low, high = INTEGERS[kind]
        return max(low, -(2**53)) <= value <= min(high, 2**53) and value == int(value)
    if kind == 'decimal':
        shape = _decimal_type(column)
        if shape is None:
            return False
        precision, scale = shape
        if precision > 15 or scale > 2:
            return False
        with localcontext() as context:
            context.prec = 80
            units = Decimal(str(value)).scaleb(scale)
            return (units == units.to_integral_value() and abs(units) <= 10**precision - 1
                    and Decimal(str(round(float(value), 2))) == Decimal(str(value)))
    if kind == 'float':
        return False  # the publication path supports DOUBLE, not a physical FLOAT column
    try:
        typed = float(value)
        return isfinite(typed) and Decimal(str(value)) == Decimal(str(typed)) and round(typed, 4) == typed
    except (OverflowError, ValueError):
        return False


def validate_ranges(tables, effect, where):
    ranges = effect['numeric_ranges']
    if not isinstance(ranges, dict):
        return [f'{where}: follow-up numeric_ranges must be an object']
    table = tables[effect['to']]
    columns = {column['name']: column for column in table['columns']}
    keys = set(table.get('primary_key', [])) | {name for fk in table.get('foreign_keys', []) for name in fk['columns']}
    assigned = {name for option in ('preset', 'source_paths', 'parent_paths', 'text_templates')
                if isinstance(effect.get(option), dict) for name in effect[option]}
    from .evidence import output_columns
    assigned |= output_columns(effect.get('latest_available'))
    errors = []
    for name, bounds in ranges.items():
        column = columns.get(name)
        kind = str((column or {}).get('type', '')).lower().split('(')[0]
        if column is None or name in keys or kind not in {*INTEGERS, 'float', 'double', 'decimal'}:
            errors.append(f'{where}: follow-up numeric_ranges require existing numeric non-key outputs')
            continue
        if name in assigned:
            errors.append(f'{where}: follow-up numeric_ranges cannot overlap another output assignment')
        if column.get('allowed_values'):
            errors.append(f'{where}: follow-up numeric_ranges cannot replace allowed-value enumerations')
        if (not isinstance(bounds, list) or len(bounds) != 2 or
                any(type(value) not in {int, float} or type(value) is float and not isfinite(value)
                    for value in bounds) or bounds[0] > bounds[1]):
            errors.append(f'{where}: follow-up numeric_ranges require finite ordered numeric bounds')
            continue
        if any(not _representable(column, value) for value in bounds):
            errors.append(f'{where}: follow-up numeric_ranges must survive native and publication coercion: '
                          'integers within 2**53, DOUBLE endpoints at most four decimal places, '
                          'DECIMAL precision at most 15 and scale at most 2, and no physical FLOAT outputs')
        if bounds[0] < column.get('minimum', float('-inf')) or bounds[1] > column.get('maximum', float('inf')):
            errors.append(f'{where}: follow-up numeric_ranges exceed declared column bounds')
    return errors


def sample_ranges(columns, ranges, rng, key, preset):
    for name, (low, high) in ranges.items():
        column = columns[name]
        kind = column['type'].lower().split('(')[0]
        token = ('effect-value', *key, name)
        if kind in INTEGERS:
            value = min(int(high), max(int(low), rng.integer(int(low), int(high), *token)))
        elif kind == 'decimal':
            _, scale = _decimal_type(column)
            with localcontext() as context:
                context.prec = 80
                first, last = int(Decimal(str(low)).scaleb(scale)), int(Decimal(str(high)).scaleb(scale))
                units = min(last, max(first, rng.integer(first, last, *token)))
                value = float(Decimal(units).scaleb(-scale))
        else:
            share = rng.uniform(*token)
            value = min(high, max(low, round((1 - share) * low + share * high, 4)))
            value = float(value)
        preset[name] = value
