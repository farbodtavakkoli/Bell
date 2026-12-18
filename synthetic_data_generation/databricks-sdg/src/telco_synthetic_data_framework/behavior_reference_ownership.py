"""Match record references through declared normalized ownership associations."""
from collections import defaultdict


def validate_ownership_match(tables, cfg, choice, at):
    policy = choice.get('ownership_match')
    if policy is None:
        return []
    errors = []

    def fail(message):
        errors.append(f'{at}: ownership_match {message}')

    if any(cfg.get(option) for option in ('augment', 'expand_choice', 'additional_inputs', 'lifetime_ownership')):
        fail('requires a single ordinary records input without lifetime_ownership')

    def target(name, column):
        matches = [fk for fk in tables.get(name, {}).get('foreign_keys', [])
                   if fk['columns'] == [column]]
        if len(matches) != 1 or len(matches[0]['references_columns']) != 1:
            fail('requires exact single-column foreign keys')
            return None
        fk = matches[0]
        endpoint = fk['references_table']
        if fk['references_columns'] != tables[endpoint].get('primary_key'):
            fail('requires references to declared primary keys')
            return None
        return endpoint, fk['references_columns'][0]

    if not isinstance(policy, dict) or set(policy) != {'parent', 'candidate', 'coverage'}:
        return [f'{at}: ownership_match requires parent, candidate and coverage']
    if policy['coverage'] not in ('instant', 'record'):
        fail('coverage must be instant or record')
    identities = []
    for side, root in [('parent', cfg['parent']), ('candidate', choice['table'])]:
        mapping = policy[side]
        if not isinstance(mapping, dict) or set(mapping) != {'path', 'association', 'owner', 'identity'}:
            fail('each side requires path, association, owner and identity')
            continue
        if any(not isinstance(v, str) or not v for v in mapping.values()):
            fail('paths, tables and columns must be nonempty strings')
            continue
        name, endpoint = root, None
        path = mapping['path']
        if not isinstance(path, str) or not path:
            fail('path must be nonempty')
            continue
        dependencies = {mapping['association']}
        for column in path.split('.'):
            endpoint = target(name, column)
            if endpoint is None:
                break
            name = endpoint[0]
            dependencies.add(name)
        owner = target(mapping['association'], mapping['owner'])
        if endpoint is not None and owner != endpoint:
            fail('association owner must retain the path endpoint key')
        identities.append(target(mapping['association'], mapping['identity']))
        if not dependencies <= set(cfg.get('needs', [])):
            fail('association and path tables must be declared in needs')
    if len(identities) == 2 and None not in identities and identities[0] != identities[1]:
        fail('both sides must reference the same identity key')
    return errors


def filter_owned_candidates(builder, cfg, choice, parent, candidates, data, at, end):
    policy = choice.get('ownership_match')
    if policy is None:
        return candidates
    from .associated_references import AssociatedReferences

    def owners(mapping):
        table = mapping['association']
        fk = next(f for f in builder.tables[table]['foreign_keys']
                  if f['columns'] == [mapping['owner']])
        entity = fk['references_table']
        entities = {r[fk['references_columns'][0]]: r for r in data[entity]}
        result = defaultdict(set)
        for row in data[table]:
            owner = entities.get(row.get(mapping['owner']))
            identity = row.get(mapping['identity'])
            if owner is not None and identity is not None and all(
                    AssociatedReferences.covers(r, at, end, policy['coverage']) for r in [owner, row]):
                result[row[mapping['owner']]].add(identity)
        return result

    context = owners(policy['parent'])
    reference = owners(policy['candidate'])
    owner = builder.path_value(data, cfg['parent'], parent, policy['parent']['path'])
    identity = context.get(owner, set())
    if len(identity) != 1:
        return []
    return [row for row in candidates if reference.get(builder.path_value(
        data, choice['table'], row, policy['candidate']['path'])) == identity]


def validate_ownership_readback(builder, binding, data):
    errors = []
    for cfg in (binding or {}).get('behaviors', []):
        choices = {column: choice for column, choice in cfg.get('reference_choices', {}).items()
                   if 'ownership_match' in choice}
        if not choices:
            continue
        parent_column = cfg.get('parent_column') or builder.fk(cfg['table'], cfg['parent'])
        parents = {r[builder.key(cfg['parent'])]: r for r in data[cfg['parent']]}
        indexes = {column: {r[builder.key(choice['table'])]: r for r in data[choice['table']]}
                   for column, choice in choices.items()}
        for row in data[cfg['table']]:
            parent = parents.get(row.get(parent_column))
            admission = row.get('__meta', {}).get('records_ownership_admission', {})
            dated = any(c.get('role') in {'created_at', 'start_time'}
                        for c in builder.tables[cfg['table']]['columns'])
            start = row['__start'] if dated else admission.get('start', row['__start'])
            end = row.get('__end') if dated else admission.get('end', row.get('__end'))
            for column, choice in choices.items():
                if row.get(column) is None and not choice.get('required'):
                    continue
                target = indexes[column].get(row.get(column))
                if parent is None or target is None or not filter_owned_candidates(
                        builder, cfg, choice, parent, [target], data, start,
                        end if cfg.get('lifetime') == 'inherit' else None):
                    errors.append(f"{cfg['table']}: ownership_match reference {column} no longer belongs to its parent owner")
    return errors
