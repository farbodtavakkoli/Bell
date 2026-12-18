"""Causal events with ownership resolved through normalized associations."""
from collections import defaultdict
from copy import deepcopy
from datetime import timedelta
from math import isfinite


class AssociatedFollowups:
    def __init__(self, spec, binding, world, rng):
        self.tables = {t['name']: t for t in spec['tables']}
        self.configs = (binding or {}).get('associated_followups', [])
        self.world, self.rng = world, rng
        self.edges, self.expected, self.plans, self.expected_sources = [], {}, {}, {}
        self.skipped_accounts = defaultdict(int)
        if not isinstance(self.configs, list):
            self.fail('requires a list')
        bridges, targets, outcome_sources = set(), set(), set()
        for cfg in self.configs:
            required = {'source', 'target', 'bridge', 'share', 'after_hours'}
            if not isinstance(cfg, dict) or not required <= set(cfg) <= required | {'identity_aliases', 'source_outcome', 'where', 'on_missing_account'}:
                self.fail('requires source, target, bridge, share and after_hours')
            aliases = cfg.get('identity_aliases', {})
            if not isinstance(aliases, dict):
                self.fail('identity_aliases requires a table mapping')
            for parent, alias in aliases.items():
                if parent not in self.tables or not isinstance(alias, str) or alias not in self.tables or len(self.tables[alias].get('primary_key', [])) != 1 or len(self.tables[parent].get('primary_key', [])) != 1 or self.fk(alias, self.key(alias)) != (parent, self.key(parent)):
                    self.fail('identity aliases require an exact primary-key foreign key to their parent')
            if type(cfg['share']) not in {int, float} or not isfinite(cfg['share']) or not 0 <= cfg['share'] <= 1:
                self.fail('share requires a finite fraction')
            hours = cfg['after_hours']
            if not isinstance(hours, list) or len(hours) != 2 or any(type(x) not in {int, float} or not isfinite(x) or x < 0 for x in hours) or hours[1] < hours[0]:
                self.fail('after_hours requires ordered nonnegative hours')
            source, target, bridge = cfg['source'], cfg['target'], cfg['bridge']
            for value, keys in [(source, {'table', 'time', 'association', 'event', 'identity'}),
                                (target, {'table', 'time', 'column', 'association', 'owner', 'identity'}),
                                (bridge, {'table', 'source', 'target'})]:
                if not isinstance(value, dict) or set(value) != keys or any(not isinstance(v, str) or not v for v in value.values()):
                    self.fail('invalid event, ownership or bridge mapping')
            for side in [source, target]:
                table = self.tables.get(side['table'], {})
                if len(table.get('primary_key', [])) != 1:
                    self.fail('events require single-column primary keys')
                clock = next((c for c in table['columns'] if c['name'] == side['time']), {})
                if clock.get('type') != 'timestamp' or clock.get('role') not in {'created_at', 'start_time'}:
                    self.fail('event clocks require lifecycle TIMESTAMP columns')
            where = cfg.get('where', {})
            columns = {c['name']: c for c in self.tables[source['table']]['columns']}
            if not isinstance(where, dict) or any(k not in columns or not isinstance(v, list) or not v or any(x is not None and type(x) not in {str,int,float,bool} or isinstance(x,float) and not isfinite(x) for x in v) for k,v in where.items()):
                self.fail('where requires source columns and nonempty finite literal lists')
            if cfg.get('on_missing_account', 'error') not in ('error', 'skip'):
                self.fail('on_missing_account must be error or skip')
            if isinstance(cfg.get('source_outcome'), dict) and (cfg.get('on_missing_account') == 'skip' or set(where) & set(cfg['source_outcome'].get(k) for k in ['status','time'])):
                self.fail('source outcomes cannot skip missing accounts or filter outcome fields')
            if 'source_outcome' in cfg:
                outcome = cfg['source_outcome']
                if not isinstance(outcome, dict) or set(outcome) != {'status', 'converted', 'time'} or any(not isinstance(v,str) or not v for v in outcome.values()):
                    self.fail('source_outcome requires status, converted and time')
                columns = {c['name']: c for c in self.tables[source['table']]['columns']}
                status, clock = columns.get(outcome['status'], {}), columns.get(outcome['time'], {})
                if status.get('role') != 'status' or outcome['converted'] not in status.get('allowed_values', []) or clock.get('type') != 'timestamp' or clock.get('role') != 'end_time':
                    self.fail('source_outcome requires a declared status and actual end timestamp')
                if source['table'] in outcome_sources:
                    self.fail('only one outcome producer per source')
                outcome_sources.add(source['table'])
            if self.fk(source['association'], source['event']) != (source['table'], self.key(source['table'])):
                self.fail('source association must retain its event key')
            owner = self.fk(target['table'], target['column'])
            if self.fk(target['association'], target['owner']) != owner:
                self.fail('target ownership keys differ')
            source_path, source_identity = self.path(source['association'], source['identity'], aliases)
            target_path, target_identity = self.path(target['association'], target['identity'], aliases)
            if source_identity != target_identity:
                self.fail('source and target must resolve to the same identity')
            bt = self.tables.get(bridge['table'], {})
            if ({c['name'] for c in bt.get('columns', [])} != {bridge['source'], bridge['target']}
                    or set(bt.get('primary_key', [])) != {bridge['source'], bridge['target']}
                    or self.fk(bridge['table'], bridge['source']) != (source['table'], self.key(source['table']))
                    or self.fk(bridge['table'], bridge['target']) != (target['table'], self.key(target['table']))):
                self.fail('bridge requires its two exact event references as a composite key')
            if len({source['table'], source['association'], target['table'], target['association'], bridge['table']}) != 5:
                self.fail('event, ownership and bridge tables must differ')
            if bridge['table'] in bridges or target['table'] in bridges or bridge['table'] in targets:
                self.fail('only one causal producer per bridge')
            bridges.add(bridge['table'])
            targets.add(target['table'])
            for name in [target['table'], bridge['table']]:
                if name in (binding or {}).get('derived', {}) or any(b.get('table') == name for b in (binding or {}).get('behaviors', [])) or any(b.get('table') == name for b in (binding or {}).get('concepts', {}).values()):
                    self.fail('cannot share an output producer')
                if (binding or {}).get('row_calculations', {}).get(name):
                    self.fail('cannot share calculated outputs')
            if any(not c.get('nullable', True) and c['name'] not in {self.key(target['table']), target['time'], target['column']}
                   for c in self.tables[target['table']]['columns'] if c.get('role') == 'foreign_key'):
                self.fail('map every required target reference')
            self.edges += [(target['table'], name) for name in
                           {source['table'], source['association'], target['association'], owner[0], *source_path, *target_path}]
            self.edges += [(bridge['table'], source['table']), (bridge['table'], target['table'])]

    @staticmethod
    def fail(message):
        raise ValueError('associated_followups: ' + message)

    @staticmethod
    def matches(row, cfg):
        return all(row.get(column) in values for column, values in cfg.get('where', {}).items())

    def key(self, name):
        return self.tables[name]['primary_key'][0]

    def fk(self, name, column):
        found = [f for f in self.tables.get(name, {}).get('foreign_keys', []) if f['columns'] == [column]]
        if len(found) != 1 or found[0]['references_columns'] != self.tables.get(found[0]['references_table'], {}).get('primary_key') or len(found[0]['references_columns']) != 1:
            self.fail('paths require declared single-column primary-key references')
        return found[0]['references_table'], found[0]['references_columns'][0]

    def path(self, name, path, aliases):
        names = []
        for column in path.split('.'):
            name, key = self.fk(name, column)
            names.append(name)
            if name in aliases:
                name = aliases[name]
                key = self.key(name)
                names.append(name)
        return names, (name, key)

    def contexts(self, side, data, aliases):
        needed, _ = self.path(side['association'], side['identity'], aliases)
        indexes = {n: {r[self.key(n)]: r for r in data[n]} for n in needed}
        result = defaultdict(list)
        group = side.get('event', side.get('owner'))
        for source in data[side['association']]:
            row, name, identity = source, side['association'], None
            evidence = [row]
            for column in side['identity'].split('.'):
                name, _ = self.fk(name, column)
                name = aliases.get(name, name)
                identity = row.get(column)
                row = indexes[name].get(identity, {})
                if not row:
                    self.fail('missing public ownership identity')
                evidence.append(row)
            ends = [r['__end'] for r in evidence if r.get('__end') is not None]
            result[source[group]].append({'party': identity, 'start': max(r['__start'] for r in evidence),
                                          'end': min(ends) if ends else None})
        if any(len({c['party'] for c in v}) != 1 for v in result.values()):
            self.fail('ownership must identify exactly one party')
        return result

    @staticmethod
    def active(contexts, identity, at):
        return any(c['start'] <= at and (c['end'] is None or at < c['end'])
                   for c in contexts.get(identity, []))

    def check_order(self, order):
        positions = {n: i for i, n in enumerate(order)}
        if any(positions[c] <= positions[p] for c, p in self.edges):
            self.fail('ownership dependencies must precede causal event generation')

    def extend(self, name, skeletons, data):
        for index, cfg in enumerate(self.configs):
            source, target, bridge = cfg['source'], cfg['target'], cfg['bridge']
            if name == target['table']:
                aliases = cfg.get('identity_aliases', {})
                source_context = self.contexts(source, data, aliases)
                target_context = self.contexts(target, data, aliases)
                source_owners = {k: v[0]['party'] for k,v in source_context.items()}
                target_owners = {k: v[0]['party'] for k,v in target_context.items()}
                owner_table, owner_key = self.fk(name, target['column'])
                choices = defaultdict(list)
                for row in data[owner_table]:
                    if row[owner_key] in target_owners:
                        choices[target_owners[row[owner_key]]].append(row)
                for row in data[source['table']]:
                    if not self.matches(row, cfg):
                        continue
                    identity = row[self.key(source['table'])]
                    key = ('associated-followup', index, str(identity))
                    if self.rng.uniform(*key, 'share') >= cfg['share']:
                        continue
                    if identity not in source_owners or row.get(source['time']) is None:
                        self.fail('causal source requires an actual clock and unambiguous owner')
                    if not self.active(source_context, identity, row[source['time']]):
                        self.fail('source ownership is not effective at its actual clock')
                    party = source_owners[identity]
                    low, high = cfg['after_hours']
                    at = row[source['time']] + timedelta(hours=low + (high-low)*self.rng.uniform(*key, 'delay'))
                    if at > self.world.end_ts:
                        continue
                    eligible = sorted([r for r in choices[party] if r['__start'] <= at
                                       and (r.get('__end') is None or at < r['__end'])
                                       and self.active(target_context,r[owner_key],at)], key=lambda r: str(r[owner_key]))
                    if not eligible:
                        if cfg.get('on_missing_account') == 'skip':
                            self.skipped_accounts[index] += 1
                            continue
                        self.fail('causal party has no effective target account')
                    chosen = self.rng.choice(eligible, *key, 'account')[owner_key]
                    receipt = {'config': index, 'source': identity, 'source_time': row[source['time']],
                               'party': party, 'owner': chosen, 'time': at}
                    self.plans[index, identity] = deepcopy(receipt)
                    skeletons.append({'__parent': None, '__start': at, '__end': None,
                                      '__i': f'associated.{index}.{identity}',
                                      '__preset': {target['column']: chosen, target['time']: at},
                                      '__meta': {'associated_followup': receipt}})
            if name == bridge['table']:
                if skeletons:
                    self.fail('bridge volume must be zero outside causal generation')
                for row in data[target['table']]:
                    receipt = row.get('__meta', {}).get('associated_followup')
                    if receipt and receipt['config'] == index:
                        skeletons.append({'__parent': None, '__start': receipt['time'], '__end': None,
                                          '__i': f'associated.{index}.{receipt["source"]}',
                                          '__preset': {bridge['source']: receipt['source'],
                                                       bridge['target']: row[self.key(target['table'])]}})
        return skeletons

    def capture(self, name, data):
        for index, cfg in enumerate(self.configs):
            if cfg['source']['table'] != name or 'source_outcome' not in cfg:
                continue
            source, outcome = cfg['source'], cfg['source_outcome']
            for row in data[name]:
                if not self.matches(row, cfg):
                    continue
                identity = row[self.key(name)]
                key = ('associated-followup', index, str(identity))
                if self.rng.uniform(*key, 'share') >= cfg['share'] or row.get(source['time']) is None:
                    continue
                low, high = cfg['after_hours']
                at = row[source['time']] + timedelta(hours=low+(high-low)*self.rng.uniform(*key,'delay'))
                if at > self.world.end_ts:
                    continue
                row[outcome['status']], row[outcome['time']], row['__end'] = outcome['converted'], at, at
                self.expected_sources[index,identity] = {outcome['status']: outcome['converted'], outcome['time']: at}
        if not any(cfg['target']['table'] == name for cfg in self.configs):
            return
        for row in data[name]:
            receipt = row.get('__meta', {}).get('associated_followup')
            if receipt and self.configs[receipt['config']]['target']['table'] == name:
                self.expected[name, row[self.key(name)]] = deepcopy(receipt)

    def validate(self, data):
        for index, cfg in enumerate(self.configs):
            source, target, bridge = cfg['source'], cfg['target'], cfg['bridge']
            sources = {r[self.key(source['table'])]: r for r in data[source['table']]}
            targets = {r[self.key(target['table'])]: r for r in data[target['table']]}
            aliases = cfg.get('identity_aliases', {})
            source_context, target_context = self.contexts(source, data, aliases), self.contexts(target, data, aliases)
            source_owners = {k: v[0]['party'] for k,v in source_context.items()}
            target_owners = {k: v[0]['party'] for k,v in target_context.items()}
            wanted = []
            for (source_index, identity), expected in self.expected_sources.items():
                if source_index == index and any(sources.get(identity,{}).get(k) != v for k,v in expected.items()):
                    self.fail('original source conversion outcome changed')
            for (name, identity), receipt in self.expected.items():
                if receipt['config'] != index:
                    continue
                row = targets.get(identity, {})
                if (receipt != self.plans.get((index, receipt['source']))
                        or sources.get(receipt['source'], {}).get(source['time']) != receipt['source_time']
                        or not self.matches(sources.get(receipt['source'], {}), cfg)
                        or source_owners.get(receipt['source']) != receipt['party']
                        or target_owners.get(receipt['owner']) != receipt['party']
                        or not self.active(source_context,receipt['source'],receipt['source_time'])
                        or not self.active(target_context,receipt['owner'],receipt['time'])
                        or row.get(target['column']) != receipt['owner'] or row.get(target['time']) != receipt['time']):
                    self.fail('original causal time or ownership changed')
                wanted.append((receipt['source'], identity))
            actual = [(r[bridge['source']], r[bridge['target']]) for r in data[bridge['table']]]
            if len(actual) != len(wanted) or set(actual) != set(wanted):
                self.fail('bridge must retain exactly the original causal event links')
