"""Optional institutional identity profiles finalized before reservation-group capture."""
from __future__ import annotations

from collections import defaultdict
from string import Formatter


FIELDS = {'table', 'category', 'identity_name', 'identity_kind', 'cases'}


def configs(binding):
    return (binding or {}).get('identity_profiles', [])


def group_edges(spec, binding):
    result = []
    for cfg in configs(binding):
        for alias in cfg.get('aliases', []):
            result.append((cfg['table'], alias['table']))
            for table in spec['tables']:
                if table['name'] not in {cfg['table'], alias['table']} and any(
                        fk['references_table'] == alias['table'] for fk in table.get('foreign_keys', [])):
                    result.append((table['name'], cfg['table']))
    return result


def validate(spec, binding):
    items = configs(binding)
    if not isinstance(items, list):
        return ['identity_profiles must be a list']
    if not items:
        return []
    groups = {cfg.get('table'): cfg for cfg in (binding or {}).get('identity_relationships', [])
              if isinstance(cfg, dict) and isinstance(cfg.get('table'), str)}
    tables = {table['name']: table for table in spec['tables']}
    errors, outputs = [], set()
    for index, cfg in enumerate(items):
        at = f'identity_profiles[{index}]'
        if not isinstance(cfg, dict) or not FIELDS <= set(cfg) or set(cfg) - FIELDS - {'aliases'}:
            errors.append(at + ': requires exactly the mapped fields, identity_kind and cases')
            continue
        source = cfg['table']
        group = groups.get(source) if isinstance(source, str) else None
        if group is None or source not in tables or not isinstance(group.get('identity'), dict):
            errors.append(at + ': table must name an identity_relationships reservation group')
            continue
        target = group['identity'].get('table')
        if target not in tables:
            errors.append(at + ': identity table is missing')
            continue
        if sum(isinstance(g.get('identity'), dict) and g['identity'].get('table') == target for g in groups.values()) != 1:
            errors.append(at + ': named identities cannot be shared by multiple reservation groups')
        columns = {c['name']: c for c in tables[target]['columns']}
        source_columns = {c['name']: c for c in tables[source]['columns']}
        category = source_columns.get(cfg['category']) if isinstance(cfg['category'], str) else None
        if not category or category['type'] != 'string' or category.get('role') != 'category' or not category.get('allowed_values'):
            errors.append(at + ': category must name a declared source string category')
        output = columns.get(cfg['identity_name']) if isinstance(cfg['identity_name'], str) else None
        foreign = {c for fk in tables[target].get('foreign_keys', []) for c in fk['columns']}
        unique = {c for keys in tables[target].get('unique_keys', []) for c in keys}
        if (not output or output['type'] != 'string' or output.get('role') != 'name'
                or cfg['identity_name'] in set(tables[target].get('primary_key', [])) | foreign | unique
                or set(output) & {'allowed_values', 'default', 'weights_by', 'value_weights', 'null_when'}):
            errors.append(at + ': identity_name must name an unconstrained non-key display-name column')
        marker = (target, str(cfg['identity_name']))
        if marker in outputs:
            errors.append(at + ': an identity name may have only one naming rule')
        outputs.add(marker)
        aliases = cfg.get('aliases', [])
        if not isinstance(aliases, list):
            errors.append(at + ': aliases must be a list')
            aliases = []
        for alias in aliases:
            if (not isinstance(alias, dict) or not {'table', 'reference', 'columns'} <= set(alias)
                    or set(alias) - {'table', 'reference', 'columns', 'assignments'}):
                errors.append(at + ': aliases require table, reference and columns, with optional assignments')
                continue
            alias_table = tables.get(alias['table']) if isinstance(alias['table'], str) else None
            if (not alias_table or alias['table'] in {target, source, group.get('roles', {}).get('table')}
                    or alias_table.get('primary_key') != [alias['reference']]
                    or not any(fk['columns'] == [alias['reference']] and fk['references_table'] == target
                               and fk['references_columns'] == [group['identity'].get('key')]
                               for fk in alias_table.get('foreign_keys', []))):
                errors.append(at + ': an alias requires an exact one-to-one primary/foreign key to the identity')
                continue
            if alias['table'] in (binding or {}).get('derived', {}):
                errors.append(at + ': aliases cannot use derived tables')
            alias_columns = {c['name']: c for c in alias_table['columns']}
            names = alias['columns']
            if not isinstance(names, list) or not names or any(not isinstance(n, str) for n in names):
                errors.append(at + ': alias columns must be nonempty display-name columns')
                continue
            blocked = {c for fk in alias_table.get('foreign_keys', []) for c in fk['columns']}
            blocked.update(c for keys in alias_table.get('unique_keys', []) for c in keys)
            for name in names:
                col = alias_columns.get(name)
                marker = (alias['table'], name)
                if (not col or col['type'] != 'string' or col.get('role') != 'name' or name in blocked
                        or set(col) & {'allowed_values', 'default', 'weights_by', 'value_weights', 'null_when'}
                        or marker in outputs):
                    errors.append(at + ': alias outputs must be unique unconstrained non-key display names')
                outputs.add(marker)
            assignments = alias.get('assignments', {})
            if not isinstance(assignments, dict):
                errors.append(at + ': alias assignments must map category columns to case values')
                continue
            for name, mapping in assignments.items():
                col = alias_columns.get(name)
                marker = (alias['table'], name)
                if (not col or col['type'] != 'string' or col.get('role') != 'category' or name in blocked
                        or not col.get('allowed_values') or marker in outputs
                        or set(col) & {'default', 'weights_by', 'null_when'}
                        or not isinstance(mapping, dict) or not mapping
                        or not isinstance(cfg['cases'], dict)
                        or any(case not in cfg['cases'] or not isinstance(value, str) or value not in col['allowed_values']
                               for case, value in mapping.items())):
                    errors.append(at + ': alias assignments require unique non-key category columns and declared case values')
                outputs.add(marker)
        guard = cfg['identity_kind']
        if not isinstance(guard, dict) or set(guard) != {'column', 'values'}:
            errors.append(at + ': identity_kind requires column and values')
        else:
            definition = columns.get(guard['column']) if isinstance(guard['column'], str) else None
            values = guard['values']
            if (not definition or definition['type'] != 'string' or definition.get('role') != 'category'
                    or not isinstance(values, list) or not values or len(set(map(str, values))) != len(values)
                    or any(not isinstance(v, str) or v not in definition.get('allowed_values', []) for v in values)):
                errors.append(at + ': identity_kind must restrict a declared identity category')
        cases = cfg['cases']
        if not isinstance(cases, dict) or not cases:
            errors.append(at + ': cases must be a nonempty category-to-template mapping')
            continue
        for value, rule in cases.items():
            if not isinstance(value, str) or category and value not in category.get('allowed_values', []):
                errors.append(at + ': case must name a declared source category')
            if not isinstance(rule, dict) or set(rule) != {'templates', 'pools'}:
                errors.append(at + ': each case requires templates and pools')
                continue
            templates, pools = rule['templates'], rule['pools']
            if (not isinstance(templates, list) or not templates
                    or any(not isinstance(t, str) or not t.strip() for t in templates)):
                errors.append(at + ': templates must be nonempty strings')
                continue
            if (not isinstance(pools, dict) or not pools or any(not isinstance(key, str) or not key.isidentifier()
                    or not isinstance(values, list) or not values or any(not isinstance(v, str) or not v.strip() for v in values)
                    for key, values in pools.items())):
                errors.append(at + ': pools must map simple variable names to nonempty string lists')
                continue
            for template in templates:
                try:
                    fields = [(name, form, conversion) for _, name, form, conversion in Formatter().parse(template) if name is not None]
                    if not fields or {name for name, _, _ in fields} != set(pools) or any(
                            not name.isidentifier() or form or conversion for name, form, conversion in fields):
                        raise ValueError('use exactly the pool names without formats, attributes or conversions')
                except ValueError as error:
                    errors.append(at + ': invalid name template: ' + str(error))
    return errors


def _index(rows, key):
    indexed = {}
    for row in rows:
        value = row.get(key)
        if type(value) not in {str, int} or value in indexed:
            raise ValueError('identity_profiles: missing or duplicate immutable key')
        indexed[value] = row
    return indexed


class IdentityProfiles:
    def __init__(self, spec, binding):
        self.tables = {table['name']: table for table in spec['tables']}
        self.groups = {cfg['table']: cfg for cfg in (binding or {}).get('identity_relationships', [])}
        self.by_table = defaultdict(list)
        for cfg in configs(binding):
            self.by_table[cfg['table']].append(cfg)
        self.expected, self.reports = {}, {}
        self.edges = group_edges(spec, binding)

    def check_order(self, order):
        positions = {name: index for index, name in enumerate(order)}
        if any(positions[parent] >= positions[child] for child, parent in self.edges):
            raise ValueError('identity_profiles: alias publication group has cyclic or unsupported dependencies')

    def prepare(self, name, plans, data, rng):
        """Finalize declared presentation/category outputs before unchanged identity capture."""
        if name not in self.by_table:
            return
        if name in data or name in self.expected:
            raise ValueError('identity_profiles: source plans must be private and finalized only once')
        group = self.groups[name]
        identity, roles = group['identity'], group['roles']
        people = _index(data.get(identity['table'], []), identity['key'])
        sources = _index(data.get(roles['table'], []), roles['key'])
        key = self.tables[name]['primary_key'][0]
        owners = defaultdict(list)
        for plan in _index(plans, key).values():
            role = sources.get(plan.get(group['reference']))
            owner = role.get(roles['identity']) if role else None
            if owner is None or owner not in people:
                raise ValueError('identity_profiles: source plan has no exact identity owner')
            owners[owner].append(plan)
        changes, receipts, alias_indexes = [], [], {}
        for cfg in self.by_table[name]:
            planned = []
            for owner, rows in owners.items():
                values = {row.get(cfg['category']) for row in rows}
                matching = values & cfg['cases'].keys()
                if matching:
                    if len(values) != 1:
                        raise ValueError('identity_profiles: conflicting categories on a shared identity')
                    value = next(iter(matching))
                    person = people[owner]
                    guard = cfg['identity_kind']
                    if person.get(guard['column']) not in guard['values']:
                        raise ValueError('identity_profiles: source category is incompatible with identity kind')
                    rule = cfg['cases'][value]
                    token = ('identity-name', identity['table'], owner, cfg['identity_name'], value)
                    template = rng.choice(rule['templates'], *token, 'template')
                    variables = {variable: rng.choice(pool, *token, 'pool', variable)
                                 for variable, pool in sorted(rule['pools'].items())}
                    rendered = template.format_map(variables)
                    changes.append((identity['table'], identity['key'], person, cfg['identity_name'], rendered))
                    for alias in cfg.get('aliases', []):
                        if alias['table'] not in data:
                            raise ValueError('identity_profiles: alias rows must exist before the private naming boundary')
                        if alias['table'] not in alias_indexes:
                            alias_indexes[alias['table']] = _index(data[alias['table']], alias['reference'])
                        aliases = alias_indexes[alias['table']]
                        row = aliases.get(owner)
                        if row is None:
                            raise ValueError('identity_profiles: named identity requires its exact alias row')
                        changes.extend((alias['table'], alias['reference'], row, column, rendered) for column in alias['columns'])
                        changes.extend((alias['table'], alias['reference'], row, column, mapping[value])
                                       for column, mapping in alias.get('assignments', {}).items() if value in mapping)
                    planned.append((owner, rendered))
                receipts.extend((row[key], owner, cfg['category'], row.get(cfg['category'])) for row in rows)
            self.reports[name] = self.reports.get(name, 0) + len(planned)
        # Commit only declared outputs after the complete private profile plan is valid.
        for _, _, person, column, rendered in changes:
            person[column] = rendered
        self.expected[name] = {'ownership': receipts, 'names': [(table, key, row[key], col, value) for table, key, row, col, value in changes]}

    def validate_readback(self, data):
        for name, expected in self.expected.items():
            group = self.groups[name]
            identity, roles = group['identity'], group['roles']
            people = _index(data[identity['table']], identity['key'])
            role_rows = _index(data[roles['table']], roles['key'])
            rows = _index(data[name], self.tables[name]['primary_key'][0])
            for key, owner, category, value in expected['ownership']:
                row = rows.get(key)
                role = role_rows.get(row.get(group['reference'])) if row else None
                if row is None or role is None or role.get(roles['identity']) != owner or row.get(category) != value:
                    raise ValueError('identity_profiles: final public ownership or naming category changed')
            indexes = {}
            for table, key_column, key, column, value in expected['names']:
                if table not in indexes:
                    indexes[table] = _index(data.get(table, []), key_column)
                if indexes[table].get(key, {}).get(column) != value:
                    raise ValueError('identity_profiles: final public profile output or alias changed')
