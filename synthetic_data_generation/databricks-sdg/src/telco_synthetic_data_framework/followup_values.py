"""Typed public values copied into a causally routed follow-up event."""
from math import isfinite


def validate_copies(tables, effect, parent, where):
    from .effects import _path_column, _valid_column_path
    target = tables[effect['to']]
    columns = {c['name']: c for c in target['columns']}
    target_fks = {f['columns'][0]: f for f in target.get('foreign_keys', []) if len(f['columns']) == 1}
    templates, presets = effect.get('text_templates', {}), effect.get('preset', {})
    errors = []
    if not isinstance(presets, dict):
        errors.append(f'{where}: follow-up preset must be an object')
        presets = {}
    assigned = set(presets) | (set(templates) if isinstance(templates, dict) else set())
    widths = {'int': 1, 'long': 2, 'bigint': 2, 'float': 3, 'double': 4}
    for option, table in [('source_paths', effect['from']), ('parent_paths', parent)]:
        paths = effect.get(option, {})
        if not isinstance(paths, dict):
            errors.append(f'{where}: follow-up {option} must be an object')
            continue
        for output, path in paths.items():
            column = columns.get(output)
            if column is None or output in target.get('primary_key', []):
                errors.append(f'{where}: follow-up copied output must be an existing non-primary-key column')
                continue
            if output in assigned:
                errors.append(f'{where}: follow-up copied outputs and presets must not overlap')
            assigned.add(output)
            if not isinstance(path, str) or not _valid_column_path(tables, table, path):
                errors.append(f'{where}: unknown follow-up {option} path {path!r}')
                continue
            source = _path_column(tables, table, path)
            left, right = column['type'].lower().split('(')[0], source['type'].lower().split('(')[0]
            integer_widening = left in {'int', 'long', 'bigint'} and right in {'int', 'long', 'bigint'} and widths[left] >= widths[right]
            float_widening = left == 'double' and right == 'float'
            if column['type'].lower() != source['type'].lower() and not (integer_widening or float_widening):
                errors.append(f'{where}: incompatible follow-up copied types for {output}')
            if output in target_fks:
                if (target_fks[output]['references_table'] == parent or
                        effect.get('link', True) and target_fks[output]['references_table'] == effect['from']):
                    errors.append(f'{where}: copied values cannot override a routed parent or source reference')
                owner = table
                pieces = path.split('.')
                for piece in pieces[:-1]:
                    owner = next(f['references_table'] for f in tables[owner].get('foreign_keys', [])
                                 if f['columns'] == [piece])
                source_fk = next((f for f in tables[owner].get('foreign_keys', []) if f['columns'] == [pieces[-1]]), None)
                fk = target_fks[output]
                if source_fk is None or any(source_fk[k] != fk[k] for k in ('references_table', 'references_columns')):
                    errors.append(f'{where}: copied foreign key {output} requires the same declared referenced key')
    copied = set(effect.get('source_paths', {})) if isinstance(effect.get('source_paths', {}), dict) else set()
    copied |= set(effect.get('parent_paths', {})) if isinstance(effect.get('parent_paths', {}), dict) else set()
    if sum(columns[name].get('role') == 'end_time' for name in copied if name in columns) > 1:
        errors.append(f'{where}: follow-up copies support at most one lifecycle end_time output')
    return errors


def copy_values(packs, data, effect, parent_table, source, parent, preset, at, snapshot):
    from .behavior_records import _temporal_preset
    from .effects import _path_value
    columns = {c['name']: c for c in packs.tables[effect['to']]['columns']}
    for option, table, row in [('source_paths', effect['from'], source), ('parent_paths', parent_table, parent)]:
        for output, path in effect.get(option, {}).items():
            value = _path_value(packs, data, table, row, path)
            column = columns[output]
            if value is None:
                if not column.get('nullable', True):
                    return False
            else:
                kind = column['type'].lower().split('(')[0]
                if kind in {'date', 'timestamp'}:
                    value = _temporal_preset(value, kind)
                    if column.get('role') == 'end_time':
                        end = _temporal_preset(value, 'timestamp')
                        if end < at or end > snapshot or (parent.get('__end') is not None and end > parent['__end']):
                            return False
                elif kind in {'int', 'long', 'bigint', 'float', 'double', 'decimal'}:
                    if isinstance(value, bool) or not isfinite(value) or value < column.get('minimum', float('-inf')) or value > column.get('maximum', float('inf')):
                        return False
                if column.get('allowed_values') and value not in column['allowed_values']:
                    return False
            preset[output] = value
    return True
