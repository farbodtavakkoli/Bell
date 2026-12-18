"""Explicit exclusive, exhaustive partitions of shared-primary-key subtypes."""
from math import isfinite


def configs(binding):
    return (binding or {}).get('subtype_partitions', [])


def validate(spec, binding):
    tables = {t['name']: t for t in spec['tables']}
    items = configs(binding)
    if not isinstance(items, list):
        return ['subtype_partitions must be a list']
    errors, parents, children = [], set(), set()
    generated = {c.get('table') for c in (binding or {}).get('behaviors', [])}
    generated |= {c.get('table') for c in (binding or {}).get('concepts', {}).values()}
    for index, cfg in enumerate(items):
        at = f'subtype_partitions[{index}]'
        if not isinstance(cfg, dict) or set(cfg) != {'parent', 'key', 'types'}:
            errors.append(f'{at}: requires parent, key and types')
            continue
        parent, key, types = cfg['parent'], cfg['key'], cfg['types']
        if not isinstance(parent, str) or parent not in tables or tables[parent].get('primary_key') != [key]:
            errors.append(f'{at}: parent key must be its single-column primary key')
            continue
        if parent in parents:
            errors.append(f'{at}: parent already has a partition')
        parents.add(parent)
        if not isinstance(types, list) or len(types) < 2:
            errors.append(f'{at}: requires at least two subtypes')
            continue
        for item in types:
            if not isinstance(item, dict) or not {'table', 'column', 'weight'} <= set(item) <= {'table', 'column', 'weight', 'where'}:
                errors.append(f'{at}: each subtype requires table, column and weight')
                continue
            name, column, weight = item['table'], item['column'], item['weight']
            where = item.get('where', {})
            parent_columns = {c['name']: c for c in tables[parent]['columns']}
            if not isinstance(where, dict) or any(
                    c not in parent_columns or not isinstance(values, list) or not values
                    or any(v is not None and type(v) not in {str, int, float, bool}
                           or isinstance(v, float) and not isfinite(v) for v in values)
                    for c, values in where.items()):
                errors.append(f'{at}: subtype where requires parent columns and nonempty literal lists')
            if not isinstance(name, str) or name not in tables or name == parent:
                errors.append(f'{at}: subtype must be a distinct existing table')
                continue
            if name in children or name in generated or name in (binding or {}).get('derived', {}):
                errors.append(f'{at}: subtype has a competing generator or partition')
            children.add(name)
            if type(weight) not in {int, float} or not isfinite(weight) or weight <= 0:
                errors.append(f'{at}: weights must be finite positive numbers')
            expected = {'columns': [column], 'references_table': parent, 'references_columns': [key]}
            if (tables[name].get('primary_key') != [column] or not any(
                    all(f.get(k) == v for k, v in expected.items()) for f in tables[name].get('foreign_keys', []))):
                errors.append(f'{at}: subtype key must be an exact shared-primary-key foreign key')
            columns = {c['name']: c for c in tables[name]['columns']}
            for fk in tables[name].get('foreign_keys', []):
                if fk['columns'] != [column] and any(not columns[c].get('nullable', True) for c in fk['columns']):
                    errors.append(f'{at}: additional subtype references must be optional')
    if parents & children:
        errors.append('subtype_partitions: nested partitions are not supported')
    return errors


class SubtypePartitions:
    def __init__(self, spec, binding):
        errors = validate(spec, binding)
        if errors:
            raise ValueError('; '.join(errors))
        self.items = configs(binding)
        self.by_table = {item['table']: (cfg, item) for cfg in self.items for item in cfg['types']}

    def parent(self, name):
        return self.by_table[name][0]['parent'] if name in self.by_table else None

    def skeletons(self, name, data, rng):
        cfg, item = self.by_table[name]
        out = []
        for parent in data[cfg['parent']]:
            key = parent[cfg['key']]
            eligible = [t for t in cfg['types'] if self.matches(parent, t)]
            if not eligible:
                raise ValueError(f"{cfg['parent']}: no eligible subtype for {key}")
            names = [t['table'] for t in eligible]
            weights = [t['weight'] for t in eligible]
            if rng.choice(names, 'subtype-partition', cfg['parent'], key, weights=weights) == name:
                out.append({'__parent': parent, '__start': parent['__start'], '__end': parent.get('__end'),
                            '__i': str(key), '__preset': {item['column']: key}})
        return out

    @staticmethod
    def matches(parent, item):
        return all(parent.get(column) in values for column, values in item.get('where', {}).items())

    def validate_readback(self, data):
        from collections import Counter
        for cfg in self.items:
            parents = {row[cfg['key']] for row in data[cfg['parent']]}
            parent_rows = {row[cfg['key']]: row for row in data[cfg['parent']]}
            counts = Counter(row[item['column']] for item in cfg['types'] for row in data[item['table']])
            if set(counts) != parents or any(value != 1 for value in counts.values()):
                raise ValueError(f"{cfg['parent']}: subtype partition must cover every parent exactly once")
            for item in cfg['types']:
                if any(not self.matches(parent_rows[row[item['column']]], item) for row in data[item['table']]):
                    raise ValueError(f"{cfg['parent']}: subtype no longer matches its parent filter")


def compile_contracts(spec, binding, table_ref):
    errors = validate(spec, binding)
    if errors:
        raise ValueError('; '.join(errors))
    checks = []
    for cfg in configs(binding):
        parts = ' UNION ALL '.join(f"SELECT `{item['column']}` AS subtype_key FROM {table_ref(item['table'])}"
                                   for item in cfg['types'])
        parent, key = cfg['parent'], cfg['key']
        checks.append({'check_id': f'subtype_partition:{parent}', 'kind': 'subtype_partition', 'table': parent,
                       'severity': 'hard', 'inferred': False,
                       'description': f'{parent}: every parent belongs to exactly one declared subtype',
                       'sample_sql': None,
                       'sql': f'SELECT count(*) FROM (SELECT p.`{key}` FROM {table_ref(parent)} p '
                              f'LEFT JOIN ({parts}) s ON p.`{key}` = s.subtype_key '
                              f'GROUP BY p.`{key}` HAVING count(s.subtype_key) <> 1) violations'})
    return checks
