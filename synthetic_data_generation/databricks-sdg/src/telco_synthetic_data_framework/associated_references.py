"""Resolve references through a common identity in normalized ownership tables."""
from collections import defaultdict
from copy import deepcopy


class AssociatedReferences:
    def __init__(self, spec, binding, rng):
        self.tables = {t['name']: t for t in spec['tables']}
        self.configs = (binding or {}).get('associated_references', [])
        self.rng, self.edges, self.expected = rng, [], {}
        if not isinstance(self.configs, list):
            self.fail('requires a list')
        seen = set()
        for cfg in self.configs:
            if not isinstance(cfg, dict) or set(cfg) != {'table', 'column', 'context', 'reference', 'coverage'}:
                self.fail('requires table, column, context, reference and coverage')
            name = cfg['table']
            if name not in self.tables or len(self.tables[name].get('primary_key', [])) != 1:
                self.fail('output requires a single-column primary key')
            if cfg['coverage'] not in ('instant', 'record', 'undated'):
                self.fail('coverage must be instant, record or undated')
            marker = (name, cfg['column'])
            if marker in seen:
                self.fail('only one producer per output reference')
            seen.add(marker)
            context, reference = cfg['context'], cfg['reference']
            if not isinstance(context, dict) or set(context) != {'path', 'association', 'owner', 'identity'}:
                self.fail('context requires path, association, owner and identity')
            if not isinstance(reference, dict) or set(reference) != {'association', 'owner', 'identity'}:
                self.fail('reference requires association, owner and identity')
            context_path, endpoint = self.path(name, context['path'])
            output = self.fk(name, cfg['column'])
            if self.fk(context['association'], context['owner']) != endpoint or self.fk(reference['association'], reference['owner']) != output:
                self.fail('ownership mappings must retain their exact declared entity keys')
            if self.fk(context['association'], context['identity']) != self.fk(reference['association'], reference['identity']):
                self.fail('both ownership mappings must reference the same identity')
            if cfg['coverage'] == 'undated':
                names = {name, endpoint[0], output[0], context['association'], reference['association']}
                if any(c.get('role') in {'created_at', 'start_time', 'end_time'}
                       for table in names for c in self.tables[table]['columns']):
                    self.fail('undated ownership requires entities and associations without lifecycle clocks')
            if cfg['column'] == context['path'].split('.')[0]:
                self.fail('context must not depend on the output reference')
            for behavior in (binding or {}).get('behaviors', []):
                if behavior.get('table') == name and 'lifetime_ownership' in behavior and cfg['coverage'] != 'undated':
                    self.fail('owned records require undated reference preselection before lifetime planning')
                if behavior.get('table') == name and (cfg['column'] in behavior.get('reference_choices', {}) or cfg['column'] in behavior.get('source_paths', {}) or behavior.get('preset', {}).get(cfg['column']) is not None):
                    self.fail('output cannot share another explicit reference producer')
            self.edges.extend((name, parent) for parent in {
                *context_path, context['association'], reference['association'], output[0]})

    @staticmethod
    def fail(message):
        raise ValueError('associated_references: ' + message)

    def key(self, name):
        return self.tables[name]['primary_key'][0]

    def fk(self, name, column):
        found = [f for f in self.tables.get(name, {}).get('foreign_keys', []) if f['columns'] == [column]]
        if len(found) != 1 or len(found[0]['references_columns']) != 1 or found[0]['references_columns'] != self.tables[found[0]['references_table']].get('primary_key'):
            self.fail('paths require exact single-column primary-key foreign keys')
        return found[0]['references_table'], found[0]['references_columns'][0]

    def path(self, name, path):
        if not isinstance(path, str) or not path:
            self.fail('context path must be nonempty')
        names = []
        for column in path.split('.'):
            name, key = self.fk(name, column)
            names.append(name)
        return names, (name, key)

    def resolve(self, name, row, path, data):
        for column in path.split('.'):
            identity = row.get(column)
            name, key = self.fk(name, column)
            row = next((r for r in data[name] if r[key] == identity), {})
            if not row:
                self.fail('context path requires an existing preset reference')
        return row[self.key(name)]

    @staticmethod
    def covers(row, at, end, coverage):
        if coverage == 'undated':
            return True
        stop = row.get('__end')
        return row['__start'] <= at and (stop is None or at < stop) and (
            coverage != 'record' or stop is None or end is not None and end <= stop)

    def owners(self, side, data, at, end, coverage):
        result = defaultdict(set)
        entity, key = self.fk(side['association'], side['owner'])
        entities = {r[key]: r for r in data[entity]}
        for row in data[side['association']]:
            owner = entities.get(row.get(side['owner']))
            if owner and row.get(side['identity']) is not None and all(
                    self.covers(r, at, end, coverage) for r in [owner, row]):
                result[row[side['owner']]].add(row[side['identity']])
        return result

    def check_order(self, order):
        positions = {name: i for i, name in enumerate(order)}
        if any(positions[c] <= positions[p] for c, p in self.edges):
            self.fail('ownership dependencies must precede reference selection')

    def extend(self, name, skeletons, data, *, anchor=None):
        for index, cfg in enumerate(self.configs):
            if cfg['table'] != name:
                continue
            for row in skeletons:
                preset = row.setdefault('__preset', {})
                existing = [r for r in row.get('__meta', {}).get('associated_references', [])
                            if r['config'] == index]
                if existing:
                    if len(existing) != 1 or preset.get(cfg['column']) != existing[0]['reference']:
                        self.fail('preselected ownership reference changed')
                    continue
                if preset.get(cfg['column']) is not None:
                    self.fail('output reference is already assigned')
                at, end = row['__start'], row.get('__end')
                first = cfg['context']['path'].split('.')[0]
                parent = row.get('__parent')
                if anchor and anchor['columns'] == [first] and parent is not None:
                    parent_key = anchor['references_columns'][0]
                    identity = parent.get(parent_key)
                    actual = [item for item in data[anchor['references_table']]
                              if item.get(parent_key) == identity]
                    if identity is None or len(actual) != 1 or actual[0] != parent:
                        self.fail('context anchor requires one actual planned parent')
                    if preset.get(first) is not None and preset[first] != identity:
                        self.fail('context reference differs from its planned parent')
                    preset[first] = identity
                owner = self.resolve(name, preset, cfg['context']['path'], data)
                contexts = self.owners(cfg['context'], data, at, end, cfg['coverage'])
                references = self.owners(cfg['reference'], data, at, end, cfg['coverage'])
                identity = contexts.get(owner, set())
                if len(identity) != 1:
                    self.fail('context requires one effective unambiguous owner')
                candidates = sorted((key for key, value in references.items() if value == identity), key=str)
                if not candidates:
                    self.fail('no effective reference belongs to the context owner')
                chosen = self.rng.choice(candidates, 'associated-reference-owner', index, row['__i'])
                preset[cfg['column']] = chosen
                row.setdefault('__meta', {}).setdefault('associated_references', []).append({
                    'config': index, 'context': owner, 'identity': next(iter(identity)),
                    'reference': chosen, 'start': at, 'end': end})
        return skeletons

    def capture(self, name, data):
        if not any(c['table'] == name for c in self.configs):
            return
        for row in data[name]:
            for receipt in row.get('__meta', {}).get('associated_references', []):
                self.expected[name, row[self.key(name)], receipt['config']] = deepcopy(receipt)

    def validate(self, data):
        for (name, key, index), receipt in self.expected.items():
            cfg = self.configs[index]
            rows = [r for r in data[name] if r[self.key(name)] == key]
            if len(rows) != 1:
                self.fail('selected row disappeared or lost uniqueness')
            row = rows[0]
            context = self.resolve(name, row, cfg['context']['path'], data)
            contexts = self.owners(cfg['context'], data, receipt['start'], receipt['end'], cfg['coverage'])
            references = self.owners(cfg['reference'], data, receipt['start'], receipt['end'], cfg['coverage'])
            if context != receipt['context'] or row.get(cfg['column']) != receipt['reference'] or contexts.get(context) != {receipt['identity']} or references.get(receipt['reference']) != {receipt['identity']}:
                self.fail('selected reference, context or effective owner changed')
