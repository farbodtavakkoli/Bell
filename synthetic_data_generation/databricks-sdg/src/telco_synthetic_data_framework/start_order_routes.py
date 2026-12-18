"""Optional ownership routing for inventory-backed acquisition orders."""


def routed_effect(effect):
    return {**effect, 'to': effect['order']}


def validate_route(tables, effect, where):
    from .effects import _follow_up_path, _valid_column_path
    from .followup_values import validate_copies

    errors = []
    filters = effect.get('where', {})
    if not isinstance(filters, dict):
        errors.append(f'{where}: start_order where must be an object')
    else:
        for path, values in filters.items():
            if not _valid_column_path(tables, effect['from'], path):
                errors.append(f'{where}: unknown start_order source filter path {path!r}')
            if not isinstance(values, list) or not values:
                errors.append(f'{where}: start_order filter values must be nonempty lists')
    if 'via' in effect:
        try:
            parent, _ = _follow_up_path(tables, routed_effect(effect))
        except ValueError as error:
            return errors + [f'{where}: {error}']
    else:
        parent = None
        if any(option in effect for option in ('source_paths', 'parent_paths')):
            if tables[effect['order']].get('foreign_keys'):
                return errors + [f'{where}: start_order mapped values require an explicit via path for a parented order']
            if effect.get('parent_paths'):
                errors.append(f'{where}: root start_order cannot copy parent_paths')
    errors.extend(validate_copies(tables, routed_effect(effect), parent, where))
    copied = set()
    for option in ('source_paths', 'parent_paths'):
        if isinstance(effect.get(option), dict):
            copied.update(effect[option])
    if any(c['name'] in copied and c.get('role') in {'created_at', 'start_time'}
           for c in tables[effect['order']]['columns']):
        errors.append(f'{where}: copied values cannot replace the scheduled order creation clock')
    if 'via' in effect and not any(f['references_table'] == parent and len(f['columns']) == 1
               for f in tables[effect['order']].get('foreign_keys', [])):
        errors.append(f'{where}: routed start_order parent requires a single-column order foreign key')
    return errors


def route_dependencies(effect):
    return [(effect['order'], path.rpartition('.')[0]) for path in effect.get('via', [])]


def prepare_order(packs, data, effect, source, parent, parent_table, at, preset, snapshot):
    from .followup_values import copy_values

    if not copy_values(packs, data, routed_effect(effect), parent_table, source, parent or {}, preset, at, snapshot):
        return None
    columns = packs.tables[effect['order']]['columns']
    ends = [preset[c['name']] for c in columns if c.get('role') == 'end_time'
            and any(c['name'] in effect.get(option, {}) for option in ('source_paths', 'parent_paths'))
            and preset.get(c['name']) is not None]
    return {'__end': ends[0]} if ends else {}


def validate_readback(data):
    for name, rows in data.items():
        for row in rows:
            for column, expected in row.get('__meta', {}).get('start_order_copies', {}).items():
                if row.get(column) != expected:
                    raise ValueError(f'{name}.{column}: acquisition source copy changed during generation')
