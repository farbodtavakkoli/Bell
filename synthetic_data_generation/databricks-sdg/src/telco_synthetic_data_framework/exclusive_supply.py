"""Opt-in typed stock commissioned from public demand before row generation."""
from datetime import date, datetime, time
import hashlib


def timestamp(value):
    if value is None or isinstance(value, datetime):
        return value
    return datetime.combine(value, time()) if isinstance(value, date) else datetime.fromisoformat(value)


class ExclusiveSupply:
    def __init__(self, spec, binding, world):
        self.cfg = (binding or {}).get('parameters', {}).get('exclusive_supply')
        self.enabled = self.cfg is not None
        self.tables = {t['name']: t for t in spec['tables']}
        self.world, self.expected, self.edges = world, {}, []
        if not self.enabled:
            return
        self.validate()
        c = self.cfg
        self.edges = [(c['table'], c['demand']['table']), (c['table'], c['catalog']['table'])]
        table = c['demand']['table']
        for part in c['demand']['kind_path'].split('.')[:-1]:
            fk = next(f for f in self.tables[table].get('foreign_keys', []) if f['columns'] == [part])
            table = fk['references_table'];self.edges.append((c['table'], table))

    def fail(self, message):
        raise ValueError('exclusive_supply: ' + message)

    def key(self, table):
        return self.tables[table]['primary_key'][0]

    def validate(self):
        c = self.cfg
        required = {'table', 'kind', 'start', 'demand', 'catalog', 'rules', 'preset'}
        if not isinstance(c, dict) or not required <= set(c) or set(c) - required - {'end'}:
            self.fail('requires table, kind, start, demand, catalog, rules and preset')
        demand, catalog = c['demand'], c['catalog']
        if not isinstance(demand, dict) or set(demand) != {'table', 'kind_path', 'start', 'end'}:
            self.fail('demand requires table, kind_path, start and end')
        if not isinstance(catalog, dict) or set(catalog) != {'table', 'kind', 'reference'}:
            self.fail('catalog requires table, kind and reference')
        names = [c['table'], demand['table'], catalog['table']]
        if any(not isinstance(n, str) or n not in self.tables for n in names) or len(set(names)) != 3:
            self.fail('stock, demand and catalog require distinct existing tables')
        for name in names:
            pk = self.tables[name].get('primary_key', [])
            if len(pk) != 1:
                self.fail('mapped tables require one public primary key')
        if next(col for col in self.tables[c['table']]['columns'] if col['name'] == self.key(c['table']))['type'] != 'string':
            self.fail('stock requires a string public primary key')
        def column(table, name, kinds=None):
            col = next((col for col in self.tables[table]['columns'] if col['name'] == name), None)
            if col is None or kinds is not None and col['type'] not in kinds:
                self.fail('unavailable or incompatible column ' + table + '.' + str(name))
            return col
        kind = column(c['table'], c['kind'], {'string'})
        column(c['table'], c['start'], {'timestamp'})
        if 'end' in c:
            if c['end'] in {c['start'],c['kind'],self.key(c['table']),catalog['reference']}:
                self.fail('end must be distinct from identity, kind, start and catalog reference')
            end_column = column(c['table'], c['end'], {'timestamp'})
            if end_column.get('role') != 'end_time' or not end_column.get('nullable', True):
                self.fail('end requires a nullable timestamp lifecycle end_time')
        column(demand['table'], demand['start'], {'timestamp'})
        column(demand['table'], demand['end'], {'timestamp'})
        catalog_kind = column(catalog['table'], catalog['kind'], {'string'})
        column(c['table'], catalog['reference'])
        if not any(f['columns'] == [catalog['reference']] and f['references_table'] == catalog['table']
                   and f['references_columns'] == [self.key(catalog['table'])] for f in self.tables[c['table']].get('foreign_keys', [])):
            self.fail('stock catalog reference requires a direct primary-key foreign key')
        table = demand['table'];path = demand['kind_path']
        if not isinstance(path, str) or not path:
            self.fail('demand kind_path must be explicit')
        for index, part in enumerate(path.split('.')):
            source_kind = column(table, part, {'string'} if index == len(path.split('.'))-1 else None)
            if index < len(path.split('.'))-1:
                fks = [f for f in self.tables[table].get('foreign_keys', []) if f['columns'] == [part]]
                if len(fks) != 1 or fks[0]['references_columns'] != [self.key(fks[0]['references_table'])]:
                    self.fail('demand kind_path requires unambiguous primary-key relationships')
                table = fks[0]['references_table']
        rules = c['rules']
        if not isinstance(rules, dict) or not rules or any(not isinstance(k, str) or not isinstance(v, str) or not k or not v for k, v in rules.items()):
            self.fail('rules must map explicit demand kinds to stock kinds')
        if source_kind.get('allowed_values') and not set(rules) <= set(source_kind['allowed_values']):
            self.fail('rules contain an unavailable demand kind')
        if (kind.get('allowed_values') and not set(rules.values()) <= set(kind['allowed_values'])
                or catalog_kind.get('allowed_values') and not set(rules.values()) <= set(catalog_kind['allowed_values'])):
            self.fail('rules contain an unavailable stock/catalog kind')
        if not isinstance(c['preset'], dict) or set(c['preset']) & {self.key(c['table']), c['kind'], c['start'], catalog['reference'], c.get('end')}:
            self.fail('preset cannot override owned identity, type, commission time or catalog')
        for name, value in c['preset'].items():
            col = column(c['table'], name)
            if value is None and not col.get('nullable', True) or col.get('allowed_values') and value is not None and value not in col['allowed_values']:
                self.fail('preset value conflicts with declared column ' + name)

    def check_order(self, order):
        if self.enabled:
            positions = {name: i for i, name in enumerate(order)}
            if any(parent not in positions or child not in positions or positions[parent] >= positions[child] for child, parent in self.edges):
                self.fail('required demand/catalog dependency was dropped')

    def kind_of(self, data, row):
        table = self.cfg['demand']['table']
        for index, part in enumerate(self.cfg['demand']['kind_path'].split('.')):
            value = row.get(part) if row else None
            if index == len(self.cfg['demand']['kind_path'].split('.'))-1:
                return value
            fk = next(f for f in self.tables[table].get('foreign_keys', []) if f['columns'] == [part])
            table = fk['references_table']
            row = next((r for r in data[table] if r[self.key(table)] == value), None)

    def prepare(self, name, skeletons, data, anchor):
        if not self.enabled or name != self.cfg['table']:
            return skeletons
        c, result = self.cfg, list(skeletons)
        demand, catalog = c['demand'], c['catalog']
        if anchor is None or anchor['references_table'] != catalog['table'] or anchor['columns'] != [catalog['reference']]:
            self.fail('ordinary stock generation must anchor to the mapped catalog reference')
        for row in sorted(data[demand['table']], key=lambda row: str(row[self.key(demand['table'])])):
            kind = c['rules'].get(self.kind_of(data, row))
            when = timestamp(row.get(demand['start']));end = timestamp(row.get(demand['end']))
            if kind is None or when is None or when > self.world.end_ts or end is not None and end <= when:
                continue
            eligible = [item for item in data[catalog['table']] if item.get(catalog['kind']) == kind
                        and item['__start'] <= when and (item.get('__end') is None or item['__end'] >= (end or self.world.end_ts))]
            if not eligible:
                self.fail('no compatible catalog specification covers demand ' + str(row[self.key(demand['table'])]))
            selected = min(eligible, key=lambda item: str(item[self.key(catalog['table'])]))
            identity = 'ES-' + hashlib.sha256((name+'|'+str(row[self.key(demand['table'])])+'|'+kind).encode()).hexdigest()[:24]
            fields = {**c['preset'], self.key(name): identity, c['kind']: kind, c['start']: when,
                      catalog['reference']: selected[self.key(catalog['table'])]}
            if 'end' in c:
                fields[c['end']] = end
            self.expected[identity] = {'fields': fields, 'demand_id': row[self.key(demand['table'])], 'kind': kind, 'start': when, 'end': end}
            result.append({'__parent': selected, '__start': when, '__end': end if 'end' in c else None, '__i': identity, '__preset': fields,
                '__records_addition': True, '__fixed_start': True, '__meta': {'exclusive_supply': identity}})
        return result

    def validate_readback(self, data):
        if not self.enabled:
            return
        c = self.cfg;stock = {row[self.key(c['table'])]: row for row in data[c['table']]}
        demand = {row[self.key(c['demand']['table'])]: row for row in data[c['demand']['table']]}
        for identity, expected in self.expected.items():
            row, owner = stock.get(identity), demand.get(expected['demand_id'])
            if (row is None or owner is None or any(row.get(k) != v for k, v in expected['fields'].items())
                    or timestamp(owner.get(c['demand']['start'])) != expected['start']
                    or timestamp(owner.get(c['demand']['end'])) != expected['end']
                    or self.kind_of(data, owner) not in c['rules'] or c['rules'][self.kind_of(data, owner)] != expected['kind']):
                self.fail('final stock or public demand provenance changed for ' + identity)
