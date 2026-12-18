"""Optional literal entries for unreferenced root catalogs."""
from datetime import date, datetime, timedelta
from math import isfinite
import json


def _literal(column, value):
    if value is None:
        if not column.get('nullable', True):
            raise ValueError('required catalog literal cannot be null')
        return None
    kind = column['type'].lower().split('(')[0]
    if kind == 'string':
        if not isinstance(value, str) or not value and not column.get('nullable', True):
            raise ValueError('catalog string literal must be a nonempty string when required')
    elif kind == 'boolean':
        if type(value) is not bool:
            raise ValueError('catalog boolean literal must be boolean')
    elif kind in {'int', 'long', 'bigint'}:
        if type(value) is not int:
            raise ValueError('catalog integer literal must be an integer')
        bits = 32 if kind == 'int' else 64
        if not -(2 ** (bits - 1)) <= value < 2 ** (bits - 1):
            raise ValueError('catalog integer literal exceeds its declared type')
    elif kind in {'double', 'float', 'decimal'}:
        if type(value) not in {int, float} or not isfinite(value):
            raise ValueError('catalog numeric literal must be finite')
    elif kind == 'date':
        if isinstance(value, str):
            value = date.fromisoformat(value)
        if type(value) is not date:
            raise ValueError('catalog date literal must be an ISO date')
    elif kind == 'timestamp':
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        if type(value) is not datetime or value.tzinfo is not None:
            raise ValueError('catalog timestamp literal must be a naive ISO timestamp')
    else:
        raise ValueError(f'unsupported catalog literal type {kind}')
    if column.get('allowed_values') and value not in column['allowed_values']:
        raise ValueError('catalog literal is outside allowed values')
    if type(value) in {int, float} and not column.get('minimum', float('-inf')) <= value <= column.get('maximum', float('inf')):
        raise ValueError('catalog literal is outside numeric bounds')
    return value


def validate_catalog_entries(spec, volumes, binding=None):
    tables = {table['name']: table for table in spec['tables']}
    from .spec import is_final
    errors = []
    binding = binding or {}
    bound = {entry.get('table') for entry in binding.get('concepts', {}).values() if isinstance(entry, dict)}
    bound.update(entry.get('table') for entry in binding.get('behaviors', []) if isinstance(entry, dict))
    bound.update(binding.get('derived', {}))
    usage = binding.get('concepts', {}).get('usage_event', {})
    element = usage.get('columns', {}).get('element')
    if element and usage.get('table') in tables:
        bound.update(fk['references_table'] for fk in tables[usage['table']].get('foreign_keys', [])
                     if fk['columns'] == [element])
    for name, volume in volumes.items():
        if not isinstance(volume, dict) or 'catalog_entries' not in volume:
            continue
        table = tables.get(name)
        if table is None:
            errors.append(f'{name}: catalog_entries table is absent from the spec')
            continue
        if table.get('foreign_keys') or 'rows' not in volume or 'per' in volume:
            errors.append(f'{name}: catalog_entries requires an unreferenced root table with rows volume')
        if name in bound:
            errors.append(f'{name}: catalog_entries requires a generic root outside pack, behavior and derived bindings')
        primary = table.get('primary_key', [])
        if not primary:
            errors.append(f'{name}: catalog_entries requires an explicit primary key')
        columns = {column['name']: column for column in table['columns']}
        boundaries = {column['name'] for column in table['columns']
                      if column.get('role') in {'start_time', 'created_at', 'end_time'}}
        required = {column['name'] for column in table['columns']
                    if not column.get('nullable', True)} - boundaries | set(primary)
        if any(column.get('role') == 'end_time' and not column.get('nullable', True) for column in table['columns']):
            errors.append(f'{name}: catalog_entries requires nullable lifetime ends')
        entries = volume['catalog_entries']
        if not isinstance(entries, list):
            errors.append(f'{name}: catalog_entries must be a list of literal row objects')
            continue
        seen = set()
        for index, entry in enumerate(entries):
            here = f'{name}.catalog_entries[{index}]'
            if not isinstance(entry, dict):
                errors.append(f'{here}: catalog entry must be a literal row object')
                continue
            if required - entry.keys():
                errors.append(f'{here}: missing required catalog literals {sorted(required - entry.keys())}')
            if boundaries & entry.keys():
                errors.append(f'{here}: catalog lifetime columns are generated from age_days')
            clean = {}
            for key, value in entry.items():
                if key not in columns:
                    errors.append(f'{here}: unknown catalog column {key}')
                    continue
                try:
                    clean[key] = _literal(columns[key], value)
                    if columns[key].get('role') == 'status' and is_final(clean[key], table=table):
                        errors.append(f'{here}.{key}: ongoing catalog entries cannot use a final lifecycle status')
                except (ValueError, TypeError, OverflowError) as exc:
                    errors.append(f'{here}.{key}: {exc}')
            if primary and all(key in clean and clean[key] is not None for key in primary):
                identity = tuple(clean[key] for key in primary)
                if identity in seen:
                    errors.append(f'{here}: duplicate catalog primary key')
                seen.add(identity)
        ages = volume.get('age_days')
        if ages is not None and (not isinstance(ages, (list, tuple)) or len(ages) != 2 or
                any(type(value) is not int or value < 0 for value in ages) or ages[1] < ages[0]):
            errors.append(f'{name}: catalog age_days requires a nonnegative ordered integer pair')
    return errors


def catalog_skeletons(table, volume, world):
    """Add catalog entries after ordinary keyed skeletons, without rewriting rows."""
    columns = {column['name']: column for column in table['columns']}
    age = volume.get('age_days', [0, max(1, round(world.history_years * 365 + 366))])[1]
    start = world.start_ts - timedelta(days=age)
    out = []
    for entry in volume.get('catalog_entries', []):
        clean = {key: _literal(columns[key], value) for key, value in entry.items()}
        identity = json.dumps([clean[key] for key in table['primary_key']], separators=(',', ':'), default=str)
        out.append({'__parent': None, '__start': start, '__end': None,
                    '__preset': clean, '__i': 'catalog.' + identity,
                    '__fixed_start': True, '__catalog_entry': True})
    return out


def validate_catalog_readback(spec, volumes, data):
    errors = []
    tables = {table['name']: table for table in spec['tables']}
    for name, volume in volumes.items():
        if not isinstance(volume, dict) or not volume.get('catalog_entries'):
            continue
        table = tables[name]
        columns = {column['name']: column for column in table['columns']}
        primary = table['primary_key']
        index = {tuple(row[key] for key in primary): row for row in data[name]}
        for entry in volume['catalog_entries']:
            clean = {key: _literal(columns[key], value) for key, value in entry.items()}
            identity = tuple(clean[key] for key in primary)
            row = index.get(identity)
            if row is None or any(row.get(key) != value for key, value in clean.items()):
                errors.append(f'{name}: catalog entry literals changed or disappeared during generation: {identity!r}')
    return errors
