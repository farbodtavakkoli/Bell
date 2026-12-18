"""Optional prepublication reservations for required identity-role relationships.

The planner returns assignments and new role skeletons. It never changes source rows.
Calendar-day starts retain their public precision and do not establish subday coverage.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import date, datetime, time, timezone
import hashlib
import json
from math import isfinite


OPTIONS = {'table', 'reference', 'start', 'end', 'start_precision', 'identity', 'roles', 'key_namespace'}
IDENTITY = {'table', 'key', 'start', 'end'}
ROLES = {'table', 'key', 'identity', 'kind', 'required_value', 'start', 'end'}


def configs(binding):
    return (binding or {}).get('identity_relationships', [])


def _utc(value):
    if not isinstance(value, datetime):
        return None
    try:
        return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value
    except (ValueError, OverflowError):
        return None


def _graph(spec, binding):
    from .behaviors import edges as behavior_edges
    from .packs import binding_edges
    graph = {t['name']: {f['references_table'] for f in t.get('foreign_keys', [])
                        if f['references_table'] != t['name']} for t in spec['tables']}
    for child, parent in binding_edges(binding or {}) + behavior_edges(binding):
        if child in graph and parent in graph:
            graph[child].add(parent)
    return graph


def _public_clocks(table):
    start = next((c for role in ('created_at', 'start_time') for c in table['columns']
                  if c.get('role') == role and c['type'] in {'date', 'timestamp'}), None)
    end = next((c for c in table['columns'] if c.get('role') == 'end_time'), None)
    return start, end


def group_edges(spec, binding):
    """Every other declared role consumer waits for the reservation group's completion."""
    graph = _graph(spec, binding)
    result = []
    for cfg in configs(binding):
        if not isinstance(cfg, dict) or not isinstance(cfg.get('roles'), dict):
            continue
        target, role = cfg.get('table'), cfg['roles'].get('table')
        result.extend((consumer, target) for consumer, parents in graph.items()
                      if role in parents and consumer not in {target, role})
    return result


def validate(spec, binding):
    errors = []
    items = configs(binding)
    if not isinstance(items, list):
        return ['identity_relationships must be a list']
    tables = {t['name']: t for t in spec['tables']}
    columns = {name: {c['name']: c for c in table['columns']} for name, table in tables.items()}
    used_tables, used_roles = set(), set()
    mapped = {}
    for index, cfg in enumerate(items):
        at = f'identity_relationships[{index}]'
        if not isinstance(cfg, dict) or set(cfg) != OPTIONS:
            errors.append(f'{at}: requires exactly {sorted(OPTIONS)}')
            continue
        identity, roles, target = cfg['identity'], cfg['roles'], cfg['table']
        if (not isinstance(identity, dict) or set(identity) != IDENTITY or not isinstance(roles, dict)
                or set(roles) != ROLES):
            errors.append(f'{at}: invalid identity or roles mapping')
            continue
        names = [target, identity['table'], roles['table']]
        if any(not isinstance(name, str) or name not in tables for name in names) or len(set(names)) != 3:
            errors.append(f'{at}: target, identity and roles must name distinct existing tables')
            continue
        if target in used_tables or roles['table'] in used_roles:
            errors.append(f'{at}: one reservation group is allowed per target and role table')
        used_tables.add(target)
        used_roles.add(roles['table'])
        if any(len(tables[name].get('primary_key', [])) != 1 for name in names):
            errors.append(f'{at}: every group table requires a single-column primary key')
            continue

        def column(name, value, kinds=None, nullable=False):
            col = columns[name].get(value) if isinstance(value, str) else None
            if col is None or (kinds and col['type'] not in kinds) or (not nullable and col.get('nullable', True)):
                errors.append(f'{at}: invalid required mapped column {name}.{value}')
            if isinstance(value, str):
                mapped.setdefault(name, set()).add(value)
            return col or {}

        def fk(name, value, parent, parent_key):
            source = column(name, value)
            dest = column(parent, parent_key)
            if not any(f['columns'] == [value] and f['references_table'] == parent
                       and f['references_columns'] == [parent_key] for f in tables[name].get('foreign_keys', [])):
                errors.append(f'{at}: requires an exact declared foreign key {name}.{value}')
            if source.get('type') != dest.get('type'):
                errors.append(f'{at}: identity reference types must match exactly')

        for name, key in [(identity['table'], identity['key']), (roles['table'], roles['key'])]:
            if tables[name]['primary_key'] != [key]:
                errors.append(f'{at}: mapped key must be the exact declared primary key')
        column(target, tables[target]['primary_key'][0], {'string', 'int', 'long'})
        column(roles['table'], roles['key'], {'string'})
        column(identity['table'], identity['key'], {'string', 'int', 'long'})
        fk(target, cfg['reference'], roles['table'], roles['key'])
        fk(roles['table'], roles['identity'], identity['table'], identity['key'])
        if not isinstance(cfg['start_precision'], str) or cfg['start_precision'] not in {'calendar_day', 'instant'}:
            errors.append(f'{at}: start_precision must be calendar_day or instant')
        column(target, cfg['start'], {'date'} if cfg['start_precision'] == 'calendar_day' else {'timestamp'})
        column(target, cfg['end'], {'timestamp'}, nullable=True)
        column(identity['table'], identity['start'], {'timestamp'})
        if identity['end'] is not None:
            column(identity['table'], identity['end'], {'timestamp'}, nullable=True)
        for field in ('start', 'end'):
            column(roles['table'], roles[field], {'timestamp'}, nullable=field == 'end')
        kind = column(roles['table'], roles['kind'], {'string'})
        if not isinstance(roles['required_value'], str) or not roles['required_value'] or (
                kind.get('allowed_values') and roles['required_value'] not in kind['allowed_values']):
            errors.append(f'{at}: required_value must name a declared role kind')
        owned = [roles[k] for k in ('key', 'identity', 'kind', 'start', 'end')]
        if any(not isinstance(v, str) for v in owned) or len(set(owned)) != 5 or set(owned) != set(columns[roles['table']]):
            errors.append(f'{at}: role table must contain exactly the five distinct mapped role fields')
        namespace = cfg['key_namespace']
        if not isinstance(namespace, str) or not namespace.strip():
            errors.append(f'{at}: key_namespace must be a nonempty string')
        for name, start, end in [(target, cfg['start'], cfg['end']), (roles['table'], roles['start'], roles['end']),
                                  (identity['table'], identity['start'], identity['end'])]:
            start_column, end_column = _public_clocks(tables[name])
            public_start = start_column['name'] if start_column else None
            public_end = end_column['name'] if end_column else None
            if public_start != start or public_end != end:
                errors.append(f'{at}: mapped public clocks must match lifecycle priority for {name}')
        if tables[target].get('primary_key') == [cfg['reference']]:
            errors.append(f'{at}: target identity key must be independent of its reserved role reference')
        for parent in tables[target].get('foreign_keys', []):
            if parent['columns'] == [cfg['reference']]:
                continue
            if all(columns[target][c].get('nullable', True) for c in parent['columns']):
                continue
            parent_start, parent_end = _public_clocks(tables[parent['references_table']])
            if (len(parent['columns']) != 1 or parent_start is None or parent_start['type'] != 'timestamp'
                    or parent_start.get('nullable', True) or parent_end and parent_end['type'] != 'timestamp'):
                errors.append(f'{at}: other required parents need a single-column reference and public TIMESTAMP clocks')
    if errors or not items:
        return errors
    graph = _graph(spec, binding)
    for child, parent in group_edges(spec, binding):
        graph[child].add(parent)
    visiting, visited = set(), set()

    def visit(name):
        if name in visiting:
            errors.append(f'identity_relationships: cyclic reservation group ordering at {name}')
            return
        if name in visited:
            return
        visiting.add(name)
        for parent in sorted(graph.get(name, ())):
            visit(parent)
        visiting.remove(name)
        visited.add(name)

    for cfg in items:
        visit(cfg['table'])
        for consumer, completion in group_edges(spec, binding):
            if completion == cfg['table']:
                visit(consumer)
    derived = set((binding or {}).get('derived', {})) | set(spec.get('generation', {}).get('binding', {}).get('derived', {}))
    for cfg in items:
        if {cfg['table'], cfg['identity']['table'], cfg['roles']['table']} & derived:
            errors.append('identity_relationships: group tables cannot be derived/provisional')
    for effect in (binding or {}).get('effects', []):
        if effect.get('column') in mapped.get(effect.get('table'), ()):
            errors.append('identity_relationships: mapped columns cannot have deferred effects')
        if effect.get('to') in used_tables:
            errors.append('identity_relationships: target cannot have follow-up row builders')
    for snapshot in (binding or {}).get('snapshot_states', []):
        if snapshot.get('state') in mapped.get(snapshot.get('table'), ()):
            errors.append('identity_relationships: mapped columns cannot have snapshot mutations')
    return errors


def _rows_by_key(rows, key, label):
    result = {}
    for row in rows:
        value = row.get(key)
        if type(value) not in {str, int} or isinstance(value, bool) or value in result:
            raise ValueError(f'identity_relationships {label}: missing or duplicate immutable identity key')
        result[value] = row
    return result


def _clock(row, name, label, nullable=False):
    value = row.get(name)
    if nullable and value is None:
        return None
    at = _utc(value)
    if at is None:
        raise ValueError(f'identity_relationships {label}: invalid public timestamp {name}')
    return at


def _covers(start, end, relationship_start, relationship_end, precision):
    starts = start.date() <= relationship_start if precision == 'calendar_day' else start <= relationship_start
    return (starts and (end is None or relationship_end is not None and end >= relationship_end)
            and (relationship_end is None or relationship_end >= start))


def reserve(cfg, tables, plans, data):
    """Return immutable plan assignments and new skeletons without changing any input row."""
    target, roles, identity = cfg['table'], cfg['roles'], cfg['identity']
    key = tables[target]['primary_key'][0]
    consumers = _rows_by_key(plans, key, target)
    sources = _rows_by_key(data[roles['table']], roles['key'], roles['table'])
    parties = _rows_by_key(data[identity['table']], identity['key'], identity['table'])
    prepared = {}
    for source_key, row in sources.items():
        if not isinstance(source_key, str) or not source_key:
            raise ValueError('identity_relationships: role key must be a nonempty public STRING')
        owner = row.get(roles['identity'])
        if type(owner) not in {str, int} or owner not in parties:
            raise ValueError('identity_relationships: role has no exact identity owner')
        start = _clock(row, roles['start'], roles['table'])
        end = _clock(row, roles['end'], roles['table'], True)
        if end is not None and end < start:
            raise ValueError('identity_relationships: invalid role public interval')
        role_kind = row.get(roles['kind'])
        kind_column = next(c for c in tables[roles['table']]['columns'] if c['name'] == roles['kind'])
        if not isinstance(role_kind, str) or not role_kind or (kind_column.get('allowed_values') and role_kind not in kind_column['allowed_values']):
            raise ValueError('identity_relationships: invalid public role kind')
        party = parties[owner]
        parent_start = _clock(party, identity['start'], identity['table'])
        parent_end = _clock(party, identity['end'], identity['table'], True) if identity['end'] else None
        if parent_end is not None and parent_end < parent_start:
            raise ValueError('identity_relationships: invalid identity public interval')
        if not _covers(parent_start, parent_end, start, end, 'instant'):
            raise ValueError('identity_relationships: source role exceeds its exact identity lifetime')
        prepared[source_key] = (owner, start, end)
    assignments, skeletons, reserved = {}, [], set()
    counts = Counter()
    receipts = []
    for customer_key in sorted(consumers, key=lambda v: (type(v).__name__, repr(v))):
        row = consumers[customer_key]
        original = row.get(cfg['reference'])
        if type(original) not in {str, int} or original not in sources:
            raise ValueError('identity_relationships: required source identity reference is unavailable')
        owner = prepared[original][0]
        party = parties[owner]
        party_start = _clock(party, identity['start'], identity['table'])
        party_end = _clock(party, identity['end'], identity['table'], True) if identity['end'] else None
        if party_end is not None and party_end < party_start:
            raise ValueError('identity_relationships: invalid identity public interval')
        if cfg['start_precision'] == 'calendar_day':
            start = row.get(cfg['start'])
            if type(start) is not date:
                raise ValueError('identity_relationships: calendar_day relationship start must be a public DATE')
            earliest = datetime.combine(start, time())
        else:
            start = _clock(row, cfg['start'], target)
            earliest = start
        end = _clock(row, cfg['end'], target, True)
        if end is not None and end < earliest:
            raise ValueError('identity_relationships: invalid relationship public interval')
        if not _covers(party_start, party_end, start, end, cfg['start_precision']):
            raise ValueError('identity_relationships: identity lifetime cannot cover the complete relationship')
        candidates = [source_key for source_key, (party_key, opened, closed) in prepared.items()
                      if party_key == owner and source_key not in reserved
                      and sources[source_key].get(roles['kind']) == roles['required_value']
                      and _covers(opened, closed, start, end, cfg['start_precision'])]
        if len(candidates) > 1:
            raise ValueError('identity_relationships: ambiguous fully covering compatible roles')
        if candidates:
            selected = candidates[0]
            opened = prepared[selected][1]
            counts['reused'] += 1
        else:
            payload = json.dumps([cfg['key_namespace'], target, type(customer_key).__name__, customer_key], separators=(',', ':'))
            selected = 'reserved-' + hashlib.sha256(payload.encode()).hexdigest()[:28]
            if selected in sources or selected in reserved:
                raise ValueError('identity_relationships: reserved role key collision')
            opened = max(earliest, party_start)
            if end is not None and opened > end:
                raise ValueError('identity_relationships: no exact role interval can cover the relationship end')
            values = {roles['key']: selected, roles['identity']: owner, roles['kind']: roles['required_value'],
                      roles['start']: opened, roles['end']: end}
            skeletons.append({'__parent': party, '__start': opened, '__end': end, '__preset': values,
                              '__i': 'identity.' + selected, '__fixed_start': True})
            counts['created'] += 1
        reserved.add(selected)
        assignments[customer_key] = selected
        uncertain = cfg['start_precision'] == 'calendar_day' and (opened > earliest or party_start > earliest)
        if uncertain:
            counts['same_day_creation_uncertain'] += 1
        receipts.append({'key': customer_key, 'identity_key': owner, 'original_role_key': original,
                         'reserved_role_key': selected, 'public_start': start, 'public_end': end,
                         'start_precision': cfg['start_precision'], 'same_day_creation_uncertain': uncertain,
                         'exact_subday_coverage_claimed': cfg['start_precision'] == 'instant'})
    return assignments, skeletons, {'counts': dict(sorted(counts.items())), 'relationships': receipts}


def public_signature(rows):
    return deepcopy([{k: v for k, v in row.items() if not k.startswith('__')} for row in rows])


def _path(tables, data, table, row, path):
    first, _, rest = path.partition('.')
    if not rest:
        return row.get(first)
    fk = next((f for f in tables[table].get('foreign_keys', [])
               if f['columns'] == [first] and len(f['references_columns']) == 1), None)
    if fk is None:
        raise ValueError('identity_relationships: conditional value path must follow exact foreign keys')
    matches = [parent for parent in data.get(fk['references_table'], [])
               if parent.get(fk['references_columns'][0]) == row.get(first)]
    if len(matches) != 1:
        raise ValueError('identity_relationships: conditional value requires a unique public context')
    return _path(tables, data, fk['references_table'], matches[0], rest)


def validate_conditional_value(tables, data, name, row, column, setting):
    """Preserve an explicit weights_by value instead of replacing it with a pack draw."""
    if not isinstance(setting, dict) or set(setting) != {'by', 'values'} or not isinstance(setting['values'], dict):
        raise ValueError('identity_relationships: invalid conditional segment weights')
    by = setting['by']
    if isinstance(by, str) and by:
        category = _path(tables, data, name, row, by)
        weights = setting['values'].get(str(category)) if category is not None else None
    elif isinstance(by, list) and by and all(isinstance(p, str) and p for p in by):
        categories = [_path(tables, data, name, row, path) for path in by]
        weights = None if any(v is None for v in categories) else (
            setting['values'].get('|'.join(str(v) for v in categories)) or setting['values'].get(str(categories[0])))
    else:
        raise ValueError('identity_relationships: conditional segment requires a public category path')
    if (not isinstance(weights, dict) or not weights or any(type(v) not in {int, float}
            or not isfinite(v) or v < 0 for v in weights.values()) or not isfinite(sum(weights.values()))
            or sum(weights.values()) <= 0):
        raise ValueError('identity_relationships: unknown context or invalid conditional segment weights')
    from .generate import _cast
    definition = next(c for c in tables[name]['columns'] if c['name'] == column)
    eligible = [_cast(definition, value) for value, weight in weights.items() if weight > 0]
    if row.get(column) not in eligible:
        raise ValueError('identity_relationships: segment is incompatible with its public identity context')


class IdentityPlanner:
    """Bounded publication group: existing roles, private target plans, reserved role additions."""

    def __init__(self, spec, binding):
        self.spec, self.binding = spec, binding or {}
        self.tables = {t['name']: t for t in spec['tables']}
        self.by_table = {cfg['table']: cfg for cfg in configs(binding)}
        self.reports, self.expected = {}, {}

    def active(self, name):
        return name in self.by_table

    def publish_plan(self, name, plans, data, world, rng, finalize):
        cfg = self.by_table[name]
        roles, identity = cfg['roles'], cfg['identity']
        if name in data or name in self.expected:
            raise ValueError('identity_relationships: target row plans must be unpublished')
        consumers = [consumer for consumer, completion in group_edges(self.spec, self.binding) if completion == name]
        if any(consumer in data for consumer in consumers):
            raise ValueError('identity_relationships: a role consumer ran before group completion')
        if any(parent not in data for parent in (roles['table'], identity['table'])):
            raise ValueError('identity_relationships: source identity group is not ready')
        original_roles = public_signature(data[roles['table']])
        original_identities = public_signature(data[identity['table']])
        assignments, skeletons, report = reserve(cfg, self.tables, plans, data)
        additions = []
        role_table = self.tables[roles['table']]
        for skeleton in skeletons:
            expected = skeleton['__preset']
            row = dict(expected)
            parent = skeleton['__parent']
            resolve = lambda path: _path(self.tables, data, roles['table'], row, path)
            finalize(role_table, row, start=skeleton['__start'], ended=skeleton['__end'],
                     limit=world.end_ts, key=(roles['table'], skeleton['__i']),
                     index=len(data[roles['table']]) + len(additions), rng=rng, snapshot=world.end_ts,
                     parents={roles['identity']: parent}, resolve=resolve, preset=expected)
            if ({k: row.get(k) for k in expected} != expected or row.get('__start') != skeleton['__start']
                    or row.get('__end') != skeleton['__end']):
                raise ValueError('identity_relationships: ordinary finalization changed a reserved role plan')
            for column in role_table['columns']:
                value = row[column['name']]
                if column.get('allowed_values') and value not in column['allowed_values']:
                    raise ValueError('identity_relationships: reserved role plan violates declared allowed values')
            additions.append(row)
        key = self.tables[name]['primary_key'][0]
        staged = [{**row, cfg['reference']: assignments[row[key]]} for row in plans]
        self.expected[name] = {
            'original_roles': original_roles, 'identities': original_identities,
            'planned_rows': deepcopy([{key: row[key], cfg['reference']: row[cfg['reference']],
                                      cfg['start']: row[cfg['start']], cfg['end']: row[cfg['end']]} for row in staged]),
            'new_roles': public_signature(additions), 'receipts': report['relationships']}
        try:
            self._validate_group(cfg, staged, {**data, roles['table']: data[roles['table']] + additions})
        except ValueError:
            self.expected.pop(name)
            raise
        # Commit only after the complete private group passes its public relationship checks.
        for row in plans:
            row[cfg['reference']] = assignments[row[key]]
        data[roles['table']].extend(additions)
        self.reports[name] = report

    def _validate_group(self, cfg, rows, data):
        roles, identity, name = cfg['roles'], cfg['identity'], cfg['table']
        role_rows = _rows_by_key(data[roles['table']], roles['key'], roles['table'])
        parties = _rows_by_key(data[identity['table']], identity['key'], identity['table'])
        key = self.tables[name]['primary_key'][0]
        planned = self.expected[name]
        lookup = _rows_by_key(rows, key, name)
        references = [row.get(cfg['reference']) for row in rows]
        if len(set(references)) != len(references):
            raise ValueError('identity_relationships: distinct target identities share a reserved role')
        for receipt in planned['receipts']:
            row = lookup.get(receipt['key'])
            role = role_rows.get(receipt['reserved_role_key'])
            if (row is None or role is None or row.get(cfg['reference']) != receipt['reserved_role_key']
                    or role.get(roles['identity']) != receipt['identity_key']
                    or role.get(roles['kind']) != roles['required_value']):
                raise ValueError('identity_relationships: reserved role ownership or target identity changed')
            start = row.get(cfg['start']) if cfg['start_precision'] == 'calendar_day' else _clock(row, cfg['start'], name)
            end = _clock(row, cfg['end'], name, True)
            opened = _clock(role, roles['start'], roles['table'])
            closed = _clock(role, roles['end'], roles['table'], True)
            if not _covers(opened, closed, start, end, cfg['start_precision']):
                raise ValueError('identity_relationships: required role does not cover the full public relationship')
            party = parties.get(receipt['identity_key'])
            if party is None or not _covers(_clock(party, identity['start'], identity['table']),
                    _clock(party, identity['end'], identity['table'], True) if identity['end'] else None,
                    start, end, cfg['start_precision']):
                raise ValueError('identity_relationships: required identity does not cover the full public relationship')
            # Other required parents remain exact lifetime bounds. Optional context does not bound identity.
            for fk in self.tables[name].get('foreign_keys', []):
                if fk['columns'] == [cfg['reference']] or len(fk['columns']) != 1:
                    continue
                col = next(c for c in self.tables[name]['columns'] if c['name'] == fk['columns'][0])
                if col.get('nullable', True):
                    continue
                parents = [p for p in data.get(fk['references_table'], [])
                           if p.get(fk['references_columns'][0]) == row.get(fk['columns'][0])]
                parent_start, parent_end = _public_clocks(self.tables[fk['references_table']])
                if len(parents) != 1 or not _covers(
                        _clock(parents[0], parent_start['name'], fk['references_table']),
                        _clock(parents[0], parent_end['name'], fk['references_table'], True) if parent_end else None,
                        start, end, cfg['start_precision']):
                    raise ValueError('identity_relationships: required parent lifetime cannot cover the planned relationship')
            for column in self.tables[name]['columns']:
                if 'weights_by' in column:
                    validate_conditional_value(self.tables, data, name, row, column['name'], column['weights_by'])

    def validate_readback(self, data):
        for name, expected in self.expected.items():
            cfg = self.by_table[name]
            role = cfg['roles']
            current = _rows_by_key(data[role['table']], role['key'], role['table'])
            if len(current) != len(expected['original_roles']) + len(expected['new_roles']):
                raise ValueError('identity_relationships: published role population changed after reservation')
            for row in expected['original_roles'] + expected['new_roles']:
                actual = current.get(row[role['key']])
                if actual is None or public_signature([actual])[0] != row:
                    raise ValueError('identity_relationships: a published original or reserved role changed')
            if public_signature(data[cfg['identity']['table']]) != expected['identities']:
                raise ValueError('identity_relationships: published source identities changed')
            columns = [self.tables[name]['primary_key'][0], cfg['reference'], cfg['start'], cfg['end']]
            actual = [{k: row.get(k) for k in columns} for row in data[name]]
            if actual != expected['planned_rows']:
                raise ValueError('identity_relationships: published target keys, business dates or role references changed')
            self._validate_group(cfg, data[name], data)
