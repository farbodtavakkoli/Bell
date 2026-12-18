"""Optional exclusions on a generated row's declared parent."""


def validate_where_not(tables, parent, volume):
    if 'where_not' not in volume:
        return
    excluded = volume['where_not']
    if not isinstance(excluded, dict):
        raise ValueError('volume where_not must map parent paths to nonempty value lists')
    if parent not in tables:
        raise ValueError('volume where_not requires a declared parent')
    for path, values in excluded.items():
        if not isinstance(path, str) or not path or not isinstance(values, list) or not values:
            raise ValueError('volume where_not must map parent paths to nonempty value lists')
        target = tables[parent]
        parts = path.split('.')
        for index, column in enumerate(parts):
            if not any(c['name'] == column for c in target['columns']):
                raise ValueError(f'volume where_not has unknown parent path {path}')
            if index < len(parts) - 1:
                fk = next((f for f in target.get('foreign_keys', []) if f['columns'] == [column]), None)
                if fk is None:
                    raise ValueError(f'volume where_not must follow single-column foreign keys: {path}')
                target = tables[fk['references_table']]
