"""Event-owned reference wrappers resolved from actual normalized identities."""
from collections import defaultdict
from copy import deepcopy


class ContainedReferences:
    def __init__(self, spec, binding, rng):
        from .associated_references import AssociatedReferences
        self.resolver = AssociatedReferences(spec, {}, rng)
        self.tables = self.resolver.tables
        self.configs = deepcopy((binding or {}).get('contained_references', []))
        self.rng, self.expected = rng, {}
        if not isinstance(self.configs, list):
            self.fail('requires a list')
        outputs = set()
        for cfg in self.configs:
            required = {'parent', 'table', 'links', 'parent_column', 'reference_column',
                        'identity_column', 'context', 'preset'}
            if not isinstance(cfg, dict) or set(cfg) != required:
                self.fail('requires explicit parent, wrapper, association, identity, context and presets')
            parent, name, links = cfg['parent'], cfg['table'], cfg['links']
            if len({parent, name, links}) != 3 or any(n not in self.tables for n in (parent, name, links)):
                self.fail('parent, wrapper and association must be distinct declared tables')
            for n in (parent, name):
                key = self.tables[n].get('primary_key', [])
                if len(key) != 1:
                    self.fail('parent and wrapper require single-column keys')
            columns = {c['name']: c for c in self.tables[name]['columns']}
            key = self.resolver.key(name)
            if columns[key]['type'] != 'string' or any(c['type'] != 'string' for c in columns.values()):
                self.fail('wrapper fields must be strings')
            if columns[key].get('allowed_values'):
                self.fail('wrapper keys cannot have a fixed vocabulary')
            if any(c.get('role') in {'created_at', 'start_time', 'end_time'} for c in columns.values()):
                self.fail('wrapper must be an undated reference, not an independent lifecycle')
            if self.tables[name].get('unique_keys'):
                self.fail('wrapper cannot have additional unique keys')
            if links in outputs:
                self.fail('only one producer per association')
            outputs.add(links)
            if {c['name'] for c in self.tables[links]['columns']} != {cfg['parent_column'], cfg['reference_column']}:
                self.fail('association must contain exactly the parent and wrapper references')
            if self.resolver.fk(links, cfg['parent_column']) != (parent, self.resolver.key(parent)):
                self.fail('association parent must retain its exact key')
            if self.resolver.fk(links, cfg['reference_column']) != (name, key):
                self.fail('association reference must retain its exact wrapper key')
            identity = self.resolver.fk(name, cfg['identity_column'])
            context = cfg['context']
            if not isinstance(context, dict) or set(context) != {'path', 'association', 'owner', 'identity'}:
                self.fail('context requires path, association, owner and identity')
            path, endpoint = self.resolver.path(parent, context['path'])
            if self.resolver.fk(context['association'], context['owner']) != endpoint:
                self.fail('context ownership must retain its exact entity key')
            identities, identity_endpoint = self.resolver.path(context['association'], context['identity'])
            if identity_endpoint != identity:
                self.fail('context and wrapper must reference the same identity key')
            if links in {*path, *identities, context['association']}:
                self.fail('context cannot depend on its output association')
            presets = cfg['preset']
            if not isinstance(presets, dict) or set(presets) != set(columns) - {key, cfg['identity_column']}:
                self.fail('every other wrapper field requires an explicit preset')
            for column, value in presets.items():
                field = columns[column]
                if value is None:
                    if not field.get('nullable', True):
                        self.fail('required wrapper presets cannot be null')
                elif not isinstance(value, str) or field.get('allowed_values') and value not in field['allowed_values']:
                    self.fail('wrapper presets must respect string types and allowed values')
                if any(f['columns'] == [column] for f in self.tables[name].get('foreign_keys', [])) and value is not None:
                    self.fail('additional wrapper references must remain null')
            competing = {c.get('table') for c in (binding or {}).get('behaviors', [])}
            competing.update((binding or {}).get('derived', {}))
            if links in competing:
                self.fail('association cannot have another producer')

    @staticmethod
    def fail(message):
        raise ValueError('contained_references: ' + message)

    def planned(self, cfg, data):
        from .generate import _opaque_id
        parent, name, links = cfg['parent'], cfg['table'], cfg['links']
        context = cfg['context']
        result = []
        for row in data[parent]:
            at = row['__start']
            owner = self.resolver.resolve(parent, row, context['path'], data)
            _, (owner_table, owner_key) = self.resolver.path(parent, context['path'])
            owner_row = next((r for r in data[owner_table] if r[owner_key] == owner), None)
            if owner_row is None or not self.resolver.covers(owner_row, at, None, 'instant'):
                self.fail('owner must exist at the parent event')
            candidates = [r for r in data[context['association']]
                          if r[context['owner']] == owner and self.resolver.covers(r, at, None, 'instant')]
            identities = {self.resolver.resolve(context['association'], r, context['identity'], data)
                          for r in candidates}
            if len(identities) != 1:
                self.fail('each parent needs one effective, unambiguous identity')
            identity = identities.pop()
            identity_table, identity_key = self.resolver.fk(name, cfg['identity_column'])
            target = next((r for r in data[identity_table] if r[identity_key] == identity), None)
            if target is None or not self.resolver.covers(target, at, None, 'instant'):
                self.fail('identity must exist at the parent event')
            parent_id = row[self.resolver.key(parent)]
            wrapper_id = _opaque_id('REF-', self.rng, 'contained-reference', links, parent, parent_id)
            common = {'__start': at, '__end': row.get('__end')}
            wrapper = {**common, **cfg['preset'], self.resolver.key(name): wrapper_id,
                       cfg['identity_column']: identity}
            association = {**common, cfg['parent_column']: parent_id, cfg['reference_column']: wrapper_id}
            result.append((wrapper, association))
        return result

    def append(self, data):
        for cfg in self.configs:
            if data[cfg['links']]:
                self.fail('association volume must be zero before owned references are generated')
            planned = self.planned(cfg, data)
            key = self.resolver.key(cfg['table'])
            existing = {r[key] for r in data[cfg['table']]}
            incoming = [wrapper[key] for wrapper, _ in planned]
            if len(set(incoming)) != len(incoming) or existing.intersection(incoming):
                self.fail('wrapper identity collision')
            for wrapper, association in planned:
                data[cfg['table']].append(wrapper)
                data[cfg['links']].append(association)
            self.expected[cfg['links']] = planned

    def validate(self, data):
        for cfg in self.configs:
            planned = self.planned(cfg, data)
            if planned != self.expected.get(cfg['links']):
                self.fail('parent ownership or recording time changed')
            key = self.resolver.key(cfg['table'])
            wrappers = defaultdict(list)
            for row in data[cfg['table']]:
                wrappers[row[key]].append(row)
            wanted_links = [association for _, association in planned]
            if data[cfg['links']] != wanted_links:
                self.fail('owned association changed')
            if any(wrappers[wrapper[key]] != [wrapper] for wrapper, _ in planned):
                self.fail('owned reference wrapper changed')
