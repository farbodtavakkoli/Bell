"""Optional subscriber-owned resource reservations and public provenance.

The coordinator plans ordinary row skeletons before publication. Readback follows
public keys and intervals and rejects inconsistent rows without repairing them.
"""
from collections import defaultdict
from datetime import date, datetime, time, timedelta
import hashlib
import math


def clock(value):
    if value is None or isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, time())
    raise ValueError('subscriber_resources: public clocks must be dates or timestamps')


def identity(*parts):
    return 'SR-' + hashlib.sha256('|'.join(map(str, parts)).encode()).hexdigest()[:26]


class SubscriberResources:
    MAPS = {
        'owner': {'start', 'end', 'customer'},
        'component': {'owner', 'start', 'end', 'kind'},
        'resource': {'owner', 'start', 'kind', 'status', 'specification', 'device'},
        'resource_specification': {'kind'},
        'realization': {'component', 'specification', 'start', 'end', 'status', 'access'},
        'specification': {'kind', 'role'},
        'bridge': {'component', 'realization', 'start', 'end'},
        'assignment': {'realization', 'resource', 'equipment', 'access', 'start', 'end'},
        'swap': {'component', 'old', 'new', 'time'},
        'usage': {'component', 'resource', 'time'},
        'equipment_history': {'component', 'value', 'start', 'end'},
        'equipment': {'kind'},
        'location_history': {'component', 'start', 'end', 'area'},
        'access': {'technology', 'area', 'start'},
        'access_history': {'realization', 'value', 'start', 'end'},
    }

    def __init__(self, spec, binding, world, rng):
        self.cfg = (binding or {}).get('parameters', {}).get('subscriber_resources')
        self.enabled = self.cfg is not None
        self.tables = {t['name']: t for t in spec['tables']}
        self.world, self.rng = world, rng
        self.edges, self.expected, self.reservations = [], {}, {}
        self.planned = False
        self.usage_table = None
        if not self.enabled:
            return
        self.validate()
        c = self.cfg
        self.usage_table = c['usage']['table']
        self.by_kind = {rule['kind']: rule for rule in c['rules']}
        self.managed = {c[n]['table'] for n in ['resource', 'realization', 'bridge', 'assignment', 'swap']}
        self.managed.add(c['access_history']['table'])
        self.replaced = self.managed - {c['realization']['table'], c['access_history']['table']}
        # The inventory group consumes completed public owners/components and
        # history before any of its members or consumers are emitted.
        dependencies = ['owner', 'component', 'resource_specification', 'specification',
                        'equipment_history', 'equipment', 'location_history', 'access']
        if c.get('availability'):
            dependencies.append('availability')
        self.edges = [(c['resource']['table'], c[n]['table']) for n in dependencies]
        self.edges += [(c['realization']['table'], c['resource']['table']),
                       (c['bridge']['table'], c['realization']['table']),
                       (c['assignment']['table'], c['bridge']['table']),
                       (c['swap']['table'], c['resource']['table']),
                       (c['usage']['table'], c['assignment']['table']),
                       (c['usage']['table'], c['swap']['table']),
                       (c['access_history']['table'], c['realization']['table'])]

    def fail(self, message):
        raise ValueError('subscriber_resources: ' + message)

    def key(self, table):
        return self.tables[table]['primary_key'][0]

    def validate(self):
        c = self.cfg
        allowed = {*self.MAPS, 'rules', 'resource_kinds', 'stock', 'capacity', 'swap_share',
                   'swap_max', 'availability', 'resource_status', 'realization_status'}
        if not isinstance(c, dict) or set(c) - allowed:
            self.fail('configuration must contain only supported maps and options')
        for name, fields in self.MAPS.items():
            m = c.get(name)
            if not isinstance(m, dict) or set(m) != fields | {'table'} or m.get('table') not in self.tables:
                self.fail(name + ' requires an exact table and column mapping')
            table = self.tables[m['table']]
            if len(table.get('primary_key', [])) != 1 or next(x for x in table['columns']
                    if x['name'] == self.key(m['table']))['type'] != 'string':
                self.fail(name + ' requires a single string public primary key')
            for field in fields:
                self.validate_path(m['table'], m[field])
        if len({c[name]['table'] for name in self.MAPS}) != len(self.MAPS):
            self.fail('reservation maps must identify distinct public tables')
        for name, start, end in [('owner', 'start', 'end'), ('component', 'start', 'end'),
                                 ('realization', 'start', 'end'), ('bridge', 'start', 'end'),
                                 ('assignment', 'start', 'end'), ('equipment_history', 'start', 'end'),
                                 ('location_history', 'start', 'end'), ('access_history', 'start', 'end')]:
            for field in [start, end]:
                col = self.validate_path(c[name]['table'], c[name][field])
                if col['type'] != 'timestamp':
                    self.fail(name + ' requires timestamp interval boundaries')
        for name,field in [('resource','start'),('swap','time'),('usage','time')]:
            if self.validate_path(c[name]['table'],c[name][field])['type']!='timestamp':
                self.fail(name + ' requires a timestamp event clock')
        if self.validate_path(c['access']['table'],c['access']['start'])['type'] not in {'date','timestamp'}:
            self.fail('access commissioning requires a date or timestamp')
        for child, field, parent in [('component', 'owner', 'owner'), ('resource', 'owner', 'owner'),
                ('resource', 'specification', 'resource_specification'), ('realization', 'component', 'component'),
                ('realization', 'specification', 'specification'), ('realization', 'access', 'access'),
                ('bridge', 'component', 'component'), ('bridge', 'realization', 'realization'),
                ('assignment', 'realization', 'realization'), ('assignment', 'resource', 'resource'),
                ('assignment', 'equipment', 'equipment'), ('assignment', 'access', 'access'),
                ('swap', 'component', 'component'), ('swap', 'old', 'resource'), ('swap', 'new', 'resource'),
                ('usage', 'component', 'component'), ('usage', 'resource', 'resource'),
                ('equipment_history', 'component', 'component'), ('equipment_history', 'value', 'equipment'),
                ('location_history', 'component', 'component'), ('access_history', 'realization', 'realization'),
                ('access_history', 'value', 'access')]:
            m, target = c[child], c[parent]['table']
            exact = [f for f in self.tables[m['table']].get('foreign_keys', [])
                     if f['columns'] == [m[field]] and f['references_table'] == target
                     and f['references_columns'] == [self.key(target)]]
            if len(exact) != 1:
                self.fail(child + '.' + field + ' requires a direct unambiguous primary-key foreign key')
        for option in ['stock', 'swap_max']:
            value = c.get(option, 0 if option == 'stock' else 1)
            if type(value) is not int or value < 0 or value > 100:
                self.fail(option + ' must be an integer between zero and 100')
        share = c.get('swap_share', 0)
        if type(share) not in {int, float} or not math.isfinite(share) or not 0 <= share <= 1:
            self.fail('swap_share must be a finite probability')
        if c.get('capacity') is not None and (type(c['capacity']) is not int or c['capacity'] < 0):
            self.fail('capacity must be a nonnegative explicit inventory limit')
        for option, fields in [('resource_status', {'active','suspended','swapped','retired','stock'}),
                               ('realization_status', {'active','inactive','ended'})]:
            if option in c and (not isinstance(c[option],dict) or set(c[option])-fields
                    or any(not isinstance(value,str) or not value for value in c[option].values())):
                self.fail(option + ' requires explicit supported state names')
        kinds = c.get('resource_kinds')
        if not isinstance(kinds, dict) or not kinds:
            self.fail('explicit resource kinds and specification categories are required')
        for name, values in kinds.items():
            if not isinstance(name, str) or not isinstance(values, list) or not values or not all(isinstance(v, str) for v in values):
                self.fail('resource kinds require nonempty specification-category lists')
        rules = c.get('rules')
        if not isinstance(rules, list) or not rules:
            self.fail('explicit technology rules are required')
        seen = set()
        for rule in rules:
            if (not isinstance(rule, dict) or set(rule) != {'kind', 'mobile', 'access', 'equipment'}
                    or not isinstance(rule['kind'], str) or rule['kind'] in seen
                    or type(rule['mobile']) is not bool or not isinstance(rule['access'], list)
                    or not isinstance(rule['equipment'], list)
                    or not all(isinstance(v, str) for v in rule['access'] + rule['equipment'])):
                self.fail('technology rules require unique kind, mobile flag, access technologies and equipment types')
            seen.add(rule['kind'])
            if rule['mobile'] and (rule['access'] or rule['equipment']):
                self.fail('mobile subscriber rules cannot borrow wired access or premises equipment')
        availability = c.get('availability')
        if availability is not None:
            if not isinstance(availability, dict) or set(availability) != {'table', 'owner', 'start', 'end', 'status', 'active_values'}:
                self.fail('availability requires public owner intervals, status and explicit active values')
            if availability['table'] not in self.tables or not isinstance(availability['active_values'], list):
                self.fail('invalid public availability mapping')
            for key in ['owner', 'start', 'end', 'status']:
                self.validate_path(availability['table'], availability[key])
            for key in ['start','end']:
                if self.validate_path(availability['table'], availability[key])['type'] != 'timestamp':
                    self.fail('availability requires timestamp interval boundaries')
            links=[f for f in self.tables[availability['table']].get('foreign_keys',[])
                   if f['columns']==[availability['owner']] and f['references_table']==c['owner']['table']
                   and f['references_columns']==[self.key(c['owner']['table'])]]
            if len(links)!=1 or not availability['active_values'] or not all(isinstance(v,str) for v in availability['active_values']):
                self.fail('availability requires an owner foreign key and nonempty active state values')

    def validate_path(self, table, path):
        if not isinstance(path, str) or not path:
            self.fail('column paths must be nonempty strings')
        for i, part in enumerate(path.split('.')):
            cols = {c['name']: c for c in self.tables[table]['columns']}
            if part not in cols:
                self.fail('unavailable mapped path ' + table + '.' + path)
            if i == len(path.split('.')) - 1:
                return cols[part]
            links = [f for f in self.tables[table].get('foreign_keys', []) if f['columns'] == [part]]
            if len(links) != 1:
                self.fail('mapped paths require unambiguous single-column foreign keys')
            table = links[0]['references_table']

    def index(self, data, name):
        result = {}
        for row in data.get(name, []):
            value = row.get(self.key(name))
            if value is None or value in result:
                self.fail('missing or duplicate public identity in ' + name)
            result[value] = row
        return result

    def path(self, data, table, row, path):
        for i, part in enumerate(path.split('.')):
            value = row.get(part) if row else None
            if i == len(path.split('.')) - 1:
                return value
            fk = next(f for f in self.tables[table]['foreign_keys'] if f['columns'] == [part])
            table = fk['references_table']; row = self.index(data, table).get(value)

    def check_order(self, order):
        if self.enabled:
            p = {name: index for index, name in enumerate(order)}
            if any(child not in p or parent not in p or p[parent] >= p[child] for child, parent in self.edges):
                self.fail('required reservation dependency was dropped from generation order')

    def interval(self, row, mapping):
        begin, end = clock(row.get(mapping['start'])), clock(row.get(mapping['end']))
        if begin is None or end is not None and end <= begin:
            self.fail('missing or nonpositive public interval')
        return begin, end or datetime.max

    def active(self, data, owner, when):
        m = self.cfg.get('availability')
        if m is None:
            return True
        rows = [r for r in data[m['table']] if r[m['owner']] == owner and self.interval(r, m)[0] <= when < self.interval(r, m)[1]]
        if len(rows) != 1:
            self.fail('public availability has a gap or overlap')
        return rows[0][m['status']] in m['active_values']

    def skeleton(self, table, parent, begin, end, values):
        key = values[self.key(table)]
        self.expected.setdefault(table, {})[key] = dict(values)
        return {'__parent': parent, '__start': begin, '__end': None if end == datetime.max else end,
                '__i': key, '__preset': values, '__fixed_start': True, '__records_addition': True,
                '__meta': {'subscriber_resource': True}}

    def plan(self, data):
        if self.planned:
            return
        c = self.cfg; self.owner_rows = self.index(data, c['owner']['table'])
        self.component_rows = self.index(data, c['component']['table'])
        self.resource_rows, self.realization_rows, self.bridge_rows, self.assignment_rows, self.swap_rows = [], [], [], [], []
        self.access_rows = []
        by_owner = defaultdict(list)
        for key, row in sorted(self.component_rows.items(), key=lambda pair: str(pair[0])):
            kind = self.path(data, c['component']['table'], row, c['component']['kind'])
            if kind not in self.by_kind:
                self.fail('component has no explicit technology rule: ' + str(kind))
            owner = self.owner_rows.get(row[c['component']['owner']])
            if owner is None:
                self.fail('component owner is unavailable')
            begin, end = self.interval(row, c['component']); low, high = self.interval(owner, c['owner'])
            if not low <= begin < end <= high:
                self.fail('component interval exceeds its line owner')
            if self.by_kind[kind]['mobile']:
                by_owner[row[c['component']['owner']]].append(row)
        resource_kinds = sorted(c['resource_kinds'])
        specifications = self.index(data, c['resource_specification']['table'])
        count = 0
        for owner_id, components in sorted(by_owner.items(), key=lambda pair: str(pair[0])):
            owner = self.owner_rows[owner_id]; low, high = self.interval(owner, c['owner'])
            availability = c.get('availability')
            if availability:
                intervals=sorted(self.interval(row,availability) for row in data[availability['table']] if row[availability['owner']]==owner_id)
                if (not intervals or intervals[0][0]!=low or intervals[-1][1]!=high
                        or any(first[1]!=second[0] for first,second in zip(intervals,intervals[1:]))):
                    self.fail('public availability does not cover the full owner lifecycle exactly')
            # Requests are keyed per actual component, then consolidated into one
            # chronological line plan. A line never borrows another line's SIM.
            requests = []
            for component in sorted(components, key=lambda row: str(row[self.key(c['component']['table'])])):
                component_id = component[self.key(c['component']['table'])]
                begin, end = self.interval(component, c['component'])
                left, right = max(begin, self.world.start_ts), min(end, self.world.end_ts)
                if right <= left:
                    continue
                for i in range(c.get('swap_max', 1)):
                    if self.rng.uniform('subscriber-swap-request', component_id, i) >= c.get('swap_share', 0):
                        continue
                    at = left + (right - left) * (.01 + .98 * self.rng.uniform('subscriber-swap-time', component_id, i))
                    if self.active(data, owner_id, at):
                        requests.append((at, component_id, i))
            requests.sort()
            if len({row[0] for row in requests}) != len(requests):
                self.fail('simultaneous replacement requests are ambiguous')
            boundaries = [low, *[row[0] for row in requests], high]
            reservations = []
            for i, (begin, end) in enumerate(zip(boundaries, boundaries[1:])):
                kind = self.rng.choice(resource_kinds, 'subscriber-resource-kind', owner_id, i)
                eligible = [r for r in specifications.values()
                            if r.get(c['resource_specification']['kind']) in c['resource_kinds'][kind]
                            and (r.get('__start') is None or r['__start'] <= begin)
                            and (r.get('__end') is None or begin < r['__end'])]
                if not eligible:
                    self.fail('no compatible resource specification at line activation')
                chosen = self.rng.choice(sorted(eligible, key=lambda row: str(row[self.key(c['resource_specification']['table'])])),
                                         'subscriber-resource-spec', owner_id, i)
                rid = identity('resource', owner_id, i)
                status = c.get('resource_status', {}).get('swapped', 'swapped') if i < len(requests) else (
                    c.get('resource_status', {}).get('retired', 'retired') if high <= self.world.end_ts else
                    c.get('resource_status', {}).get('active', 'active') if self.active(data, owner_id, self.world.end_ts) else
                    c.get('resource_status', {}).get('suspended', 'suspended'))
                r = c['resource'];values = {self.key(r['table']): rid, r['owner']: owner_id, r['start']: begin,
                    r['kind']: kind, r['status']: status, r['specification']: chosen[self.key(c['resource_specification']['table'])], r['device']: None}
                self.resource_rows.append(self.skeleton(r['table'], None, begin, high, values))
                reservations.append((begin, end, rid)); count += 1
            self.reservations[owner_id] = reservations
            for i, (at, component_id, request) in enumerate(requests):
                s = c['swap']; values = {self.key(s['table']): identity('swap', owner_id, at.isoformat(), component_id, request),
                    s['component']: component_id, s['old']: reservations[i][2], s['new']: reservations[i+1][2], s['time']: at}
                self.swap_rows.append(self.skeleton(s['table'], None, at, datetime.max, values))
        for i in range(c.get('stock', 0)):
            r = c['resource'];kind = resource_kinds[i % len(resource_kinds)]
            eligible = sorted([row for row in specifications.values() if row.get(c['resource_specification']['kind']) in c['resource_kinds'][kind]
                               and (row.get('__start') is None or row['__start'] <= self.world.start_ts)
                               and (row.get('__end') is None or self.world.start_ts < row['__end'])],
                              key=lambda row: str(row[self.key(c['resource_specification']['table'])]))
            if not eligible:
                self.fail('no specification for requested spare stock')
            begin = max(self.world.start_ts, eligible[0].get('__start') or self.world.start_ts)
            values = {self.key(r['table']): identity('stock', i), r['owner']: None, r['start']: begin,
                r['kind']: kind, r['status']: c.get('resource_status', {}).get('stock', 'in_stock'),
                r['specification']: eligible[0][self.key(c['resource_specification']['table'])], r['device']: None}
            self.resource_rows.append(self.skeleton(r['table'], None, begin, datetime.max, values));count += 1
        if c.get('capacity') is not None and count > c['capacity']:
            self.fail('subscriber demand exceeds the explicit inventory capacity')
        for component_id, row in sorted(self.component_rows.items(), key=lambda pair: str(pair[0])):
            self.plan_component(data, component_id, row)
        self.planned = True

    def history(self, data, name, component_id, begin, end):
        m = self.cfg[name]
        rows = [r for r in data[m['table']] if r[m['component']] == component_id
                and max(begin, self.interval(r, m)[0]) < min(end, self.interval(r, m)[1])]
        return sorted(rows, key=lambda row: self.interval(row, m)[0])

    def plan_component(self, data, component_id, row):
        c = self.cfg; kind = self.path(data, c['component']['table'], row, c['component']['kind'])
        rule = self.by_kind[kind];begin, end = self.interval(row, c['component'])
        specs = [r for r in data[c['specification']['table']]
                 if r[c['specification']['kind']] == kind and r[c['specification']['role']] == 'resource_facing'
                 and (r.get('__start') is None or r['__start'] <= begin)
                 and (r.get('__end') is None or begin < r['__end'])]
        if not specs:
            self.fail('no compatible resource-facing service specification')
        spec = sorted(specs, key=lambda r: str(r[self.key(c['specification']['table'])]))[0]
        equipment = self.history(data, 'equipment_history', component_id, begin, end) if rule['equipment'] else []
        locations = self.history(data, 'location_history', component_id, begin, end) if rule['access'] else []
        cuts = {begin, end}
        for name, rows in [('equipment_history', equipment), ('location_history', locations)]:
            for history in rows:
                lo, hi = self.interval(history, c[name]);cuts.update([max(begin, lo), min(end, hi)])
        if rule['mobile']:
            for lo, hi, _ in self.reservations[row[c['component']['owner']]]:
                cuts.update([max(begin, lo), min(end, hi)])
        cuts = sorted(value for value in cuts if begin <= value <= end)
        r = c['realization']
        for i, (lo, hi) in enumerate(zip(cuts, cuts[1:])):
            if hi <= lo:
                continue
            rid = identity('realization', component_id, lo.isoformat())
            sim, eq, access = None, None, None
            if rule['mobile']:
                reservations = [v for v in self.reservations[row[c['component']['owner']]] if v[0] <= lo and hi <= v[1]]
                if len(reservations) != 1:
                    self.fail('mobile component has missing or duplicate resource coverage')
                sim = reservations[0][2]
            if rule['equipment']:
                matches = [e for e in equipment if self.interval(e, c['equipment_history'])[0] <= lo and hi <= self.interval(e, c['equipment_history'])[1]]
                if len(matches) != 1:
                    self.fail('premises equipment history has missing or duplicate effective coverage')
                eq = matches[0][c['equipment_history']['value']]
                public = self.index(data, c['equipment']['table']).get(eq)
                if public is None or public[c['equipment']['kind']] not in rule['equipment']:
                    self.fail('premises equipment technology is incompatible with the component')
            if rule['access']:
                matches = [e for e in locations if self.interval(e, c['location_history'])[0] <= lo and hi <= self.interval(e, c['location_history'])[1]]
                if len(matches) != 1:
                    self.fail('location history has missing or duplicate effective coverage')
                area = self.path(data, c['location_history']['table'], matches[0], c['location_history']['area'])
                available = [a for a in data[c['access']['table']] if a[c['access']['area']] == area
                    and a[c['access']['technology']] in rule['access'] and clock(a[c['access']['start']]) <= lo]
                if not available:
                    self.fail('no compatible access resource covers the actual service location')
                access = self.rng.choice(sorted(available, key=lambda a: str(a[self.key(c['access']['table'])])),
                                         'subscriber-access', component_id, lo.isoformat())[self.key(c['access']['table'])]
                ah = c['access_history']; values = {self.key(ah['table']): identity('access-history', component_id, lo.isoformat()),
                    ah['realization']: rid, ah['value']: access, ah['start']: lo, ah['end']: None if hi == datetime.max else hi}
                self.access_rows.append(self.skeleton(ah['table'], None, lo, hi, values))
            a = c['assignment'];values = {self.key(a['table']): identity('assignment', component_id, lo.isoformat()),
                a['realization']: rid, a['resource']: sim, a['equipment']: eq, a['access']: access,
                a['start']: lo, a['end']: None if hi == datetime.max else hi}
            self.assignment_rows.append(self.skeleton(a['table'], None, lo, hi, values))
            values = {self.key(r['table']): rid, r['component']: component_id,
                r['specification']: spec[self.key(c['specification']['table'])], r['start']: lo,
                r['end']: None if hi == datetime.max else hi,
                r['status']: c.get('realization_status', {}).get('ended', 'terminated') if hi <= self.world.end_ts else
                            c.get('realization_status', {}).get('inactive','inactive') if rule['mobile'] and
                            not self.active(data,row[c['component']['owner']],self.world.end_ts) else
                            c.get('realization_status', {}).get('active', 'active'), r['access']: access}
            self.realization_rows.append(self.skeleton(r['table'], None, lo, hi, values))
            b = c['bridge'];values = {self.key(b['table']): identity('bridge', component_id, lo.isoformat()),
                b['component']: component_id, b['realization']: rid, b['start']: lo,
                b['end']: None if hi == datetime.max else hi}
            self.bridge_rows.append(self.skeleton(b['table'], None, lo, hi, values))

    def prepare(self, name, skeletons, data):
        if not self.enabled:
            return skeletons
        c = self.cfg
        if name in self.managed:
            self.plan(data)
            mapping = {c['resource']['table']: self.resource_rows, c['realization']['table']: self.realization_rows,
                       c['bridge']['table']: self.bridge_rows, c['assignment']['table']: self.assignment_rows,
                       c['swap']['table']: self.swap_rows, c['access_history']['table']: self.access_rows}
            if name == c['realization']['table']:
                # Shared network realizations remain independently reusable.
                for row in skeletons:
                    row.setdefault('__preset', {})[c['realization']['component']] = None
                return [*skeletons, *mapping[name]]
            if name == c['access_history']['table']:
                owned = set(self.expected.get(c['realization']['table'], {}))
                skeletons = [row for row in skeletons if (row.get('__parent') or {}).get(self.key(c['realization']['table'])) not in owned]
                return [*skeletons, *mapping[name]]
            return mapping[name]
        if name == c['usage']['table']:
            self.plan(data)
            for skeleton in skeletons:
                component = skeleton.get('__parent')
                if component is None:
                    self.fail('mobile usage requires its actual component anchor')
                owner = component[c['component']['owner']];when = skeleton['__start']
                eligible = [r for r in self.reservations.get(owner, []) if r[0] <= when < r[1]]
                if len(eligible) != 1 or not self.active(data, owner, when):
                    self.fail('mobile usage has no unique active subscriber reservation')
                skeleton.setdefault('__preset', {})[c['usage']['resource']] = eligible[0][2]
                skeleton.setdefault('__meta', {})['subscriber_resource'] = True
                skeleton['__fixed_start'] = True
        return skeletons

    def behavior_data(self, name, data):
        """Keep ordinary shared access-history behavior away from owned realizations."""
        if not self.enabled or name != self.cfg['access_history']['table']:
            return data
        realization=self.cfg['realization']
        return {**data,realization['table']:[row for row in data[realization['table']]
                                           if row.get(realization['component']) is None]}

    def protects(self, name, column, row):
        if not self.enabled or not row.get('__meta', {}).get('subscriber_resource'):
            return False
        if name == self.cfg['usage']['table']:
            return column == self.cfg['usage']['resource']
        return column in self.expected.get(name, {}).get(row.get(self.key(name)), {})

    def validate_readback(self, data):
        if not self.enabled:
            return
        # Exact planned fields catch disappearance, extra generated membership,
        # postprocessing edits and changes in effective dates before public audit.
        for table, expected in self.expected.items():
            actual = self.index(data, table)
            planned = {key: row for key, row in actual.items() if key in expected}
            if set(planned) != set(expected):
                self.fail('a planned public resource record disappeared')
            if table in self.replaced and set(actual) != set(expected):
                self.fail('unplanned subscriber resource records appeared')
            for key, values in expected.items():
                if any(planned[key].get(column) != value for column, value in values.items()):
                    self.fail('final public subscriber resource differs from its reservation')
        self.audit_public(data)

    def audit_public(self, data):
        """Reconstruct owner/resource intervals using public rows only."""
        c = self.cfg; components = self.index(data, c['component']['table'])
        resources = self.index(data, c['resource']['table']); realizations = self.index(data, c['realization']['table'])
        owners = self.index(data,c['owner']['table']);resource_specs=self.index(data,c['resource_specification']['table'])
        for sim in resources.values():
            owner=owners.get(sim[c['resource']['owner']]);kind=sim[c['resource']['kind']]
            specification=resource_specs.get(sim[c['resource']['specification']])
            if (kind not in c['resource_kinds'] or specification is None
                    or specification[c['resource_specification']['kind']] not in c['resource_kinds'][kind]):
                self.fail('SIM profile kind and resource specification are incompatible')
            if sim[c['resource']['owner']] is None:
                if sim[c['resource']['status']]!=c.get('resource_status',{}).get('stock','in_stock'):
                    self.fail('unallocated profile is not spare inventory')
            elif owner is None or not self.interval(owner,c['owner'])[0] <= clock(sim[c['resource']['start']]) < self.interval(owner,c['owner'])[1]:
                self.fail('SIM allocation is outside its public line owner lifecycle')
            if sim.get(c['resource']['device']) is not None:
                self.fail('unverified optional device link is unsupported for reserved subscriber profiles')
        r, b, a = c['realization'], c['bridge'], c['assignment']
        ownership = defaultdict(list)
        bridge_coverage=defaultdict(list)
        seen_assignments=set()
        for row in data[b['table']]:
            component = components.get(row[b['component']]);real = realizations.get(row[b['realization']])
            if component is None or real is None or real[r['component']] != component[self.key(c['component']['table'])]:
                self.fail('bridge has missing or inconsistent subscriber provenance')
            kind = self.path(data, c['component']['table'], component, c['component']['kind'])
            if kind not in self.by_kind:
                self.fail('public component has no explicit technology rule')
            rule = self.by_kind[kind]
            spec = self.index(data, c['specification']['table']).get(real[r['specification']])
            if spec is None or spec[c['specification']['kind']] != kind or spec[c['specification']['role']] != 'resource_facing':
                self.fail('subscriber realization specification has the wrong technology or role')
            low, high = self.interval(row, b);cbegin, cend = self.interval(component, c['component'])
            owner_id=component[c['component']['owner']];owner=owners.get(owner_id)
            if owner is None or not self.interval(owner,c['owner'])[0] <= cbegin < cend <= self.interval(owner,c['owner'])[1]:
                self.fail('public component exceeds its line owner lifecycle')
            if not cbegin <= low < high <= cend:
                self.fail('realization bridge is outside its component lifetime')
            if self.interval(real,r)!=(low,high):
                self.fail('subscriber realization and bridge effective boundaries differ')
            status='ended' if high <= self.world.end_ts else 'inactive' if rule['mobile'] and not self.active(data,owner_id,self.world.end_ts) else 'active'
            default='terminated' if status=='ended' else status
            if real[r['status']]!=c.get('realization_status',{}).get(status,default):
                self.fail('public realization state contradicts its interval or line availability')
            bridge_coverage[component[self.key(c['component']['table'])]].append((low,high))
            segments = []
            for assigned in data[a['table']]:
                if assigned[a['realization']] != row[b['realization']]:
                    continue
                seen_assignments.add(assigned[self.key(a['table'])])
                begin, end = self.interval(assigned, a)
                if not low <= begin < end <= high:
                    self.fail('resource assignment is outside its subscriber realization')
                sim = resources.get(assigned.get(a['resource']))
                owner = component[c['component']['owner']]
                if rule['mobile']:
                    if sim is None or sim[c['resource']['owner']] != owner:
                        self.fail('mobile SIM is absent or belongs to another line')
                    ownership[sim[self.key(c['resource']['table'])]].append((begin, end, owner))
                elif assigned.get(a['resource']) is not None:
                    self.fail('nonmobile wired realization carries a mobile SIM')
                equipment = self.index(data, c['equipment']['table']).get(assigned.get(a['equipment']))
                if rule['equipment'] and (equipment is None or equipment[c['equipment']['kind']] not in rule['equipment']):
                    self.fail('public premises equipment has incompatible technology')
                if rule['equipment']:
                    eh=c['equipment_history'];matches=[h for h in data[eh['table']] if h[eh['component']]==component[self.key(c['component']['table'])]
                        and self.interval(h,eh)[0]<=begin and end<=self.interval(h,eh)[1]]
                    if len(matches)!=1 or matches[0][eh['value']]!=assigned[a['equipment']]:
                        self.fail('assignment does not follow actual public equipment history')
                access = self.index(data, c['access']['table']).get(assigned.get(a['access']))
                if rule['access'] and (access is None or access[c['access']['technology']] not in rule['access']):
                    self.fail('public access resource has incompatible technology')
                if rule['access']:
                    lh=c['location_history'];matches=[h for h in data[lh['table']] if h[lh['component']]==component[self.key(c['component']['table'])]
                        and self.interval(h,lh)[0]<=begin and end<=self.interval(h,lh)[1]]
                    if (len(matches)!=1 or self.path(data,lh['table'],matches[0],lh['area'])!=access[c['access']['area']]
                            or clock(access[c['access']['start']])>begin):
                        self.fail('access does not cover actual public location or commissioning time')
                    ah=c['access_history'];matches=[h for h in data[ah['table']] if h[ah['realization']]==row[b['realization']]
                        and self.interval(h,ah)==(begin,end) and h[ah['value']]==assigned[a['access']]]
                    if len(matches)!=1 or real[r['access']]!=assigned[a['access']]:
                        self.fail('realization access and public access history disagree')
                if rule['mobile'] and (assigned.get(a['equipment']) is not None or assigned.get(a['access']) is not None):
                    self.fail('mobile subscriber realization carries wired equipment or access')
                segments.append((begin, end))
            segments.sort()
            if not segments or segments[0][0] != low or segments[-1][1] != high or any(x[1] != y[0] for x,y in zip(segments,segments[1:])):
                self.fail('public assignment coverage has gaps or overlaps')
        for component_id,component in components.items():
            intervals=sorted(bridge_coverage[component_id]);begin,end=self.interval(component,c['component'])
            if (not intervals or intervals[0][0]!=begin or intervals[-1][1]!=end
                    or any(first[1]!=second[0] for first,second in zip(intervals,intervals[1:]))):
                self.fail('subscriber realization coverage has gaps or overlaps')
        owned={row[self.key(r['table'])] for row in realizations.values() if row.get(r['component']) is not None}
        linked=[row[b['realization']] for row in data[b['table']]]
        if owned != set(linked) or len(linked)!=len(set(linked)):
            self.fail('subscriber realizations require exactly one public component bridge')
        if seen_assignments != set(self.index(data,a['table'])):
            self.fail('resource assignments lack subscriber realization provenance')
        for intervals in ownership.values():
            for i, first in enumerate(intervals):
                for second in intervals[i+1:]:
                    if first[2] != second[2] and max(first[0],second[0]) < min(first[1],second[1]):
                        self.fail('physical subscriber resource is shared by independent lines')
        swaps = defaultdict(list)
        s = c['swap']
        for event in data[s['table']]:
            component = components.get(event[s['component']]);old = resources.get(event[s['old']]);new = resources.get(event[s['new']])
            when = clock(event[s['time']]);owner = component[c['component']['owner']] if component else None
            if (component is None or old is None or new is None or old is new or
                    old[c['resource']['owner']] != owner or new[c['resource']['owner']] != owner or
                    clock(new[c['resource']['start']]) != when or not self.active(data, owner, when)):
                self.fail('swap public identities, ownership or activation time are inconsistent')
            swaps[owner].append((when,event[s['old']],event[s['new']]))
        for owner, events in swaps.items():
            events.sort()
            if any(first[2] != second[1] or first[0] >= second[0] for first,second in zip(events,events[1:])):
                self.fail('public SIM replacement chain is not chronological')
            for when,old,new in events:
                old_intervals=ownership.get(old,[]);new_intervals=ownership.get(new,[])
                if (not old_intervals or not new_intervals or max(row[1] for row in old_intervals)!=when
                        or min(row[0] for row in new_intervals)!=when
                        or resources[old][c['resource']['status']]!=c.get('resource_status',{}).get('swapped','swapped')):
                    self.fail('public assignment release and replacement boundaries disagree with the swap')
        profiles=defaultdict(list)
        for sim in resources.values():
            if sim[c['resource']['owner']] is not None:
                profiles[sim[c['resource']['owner']]].append(sim)
        for owner_id,rows in profiles.items():
            rows.sort(key=lambda row:(clock(row[c['resource']['start']]),str(row[self.key(c['resource']['table'])])))
            if clock(rows[0][c['resource']['start']])!=self.interval(owners[owner_id],c['owner'])[0]:
                self.fail('initial SIM allocation does not follow line activation')
            expected_chain=[(clock(new[c['resource']['start']]),old[self.key(c['resource']['table'])],new[self.key(c['resource']['table'])])
                            for old,new in zip(rows,rows[1:])]
            if sorted(swaps.get(owner_id,[]))!=expected_chain:
                self.fail('public SIM allocation chain has missing or extra replacements')
            ended=self.interval(owners[owner_id],c['owner'])[1] <= self.world.end_ts
            state='retired' if ended else 'active' if self.active(data,owner_id,self.world.end_ts) else 'suspended'
            if rows[-1][c['resource']['status']]!=c.get('resource_status',{}).get(state,state):
                self.fail('current SIM state contradicts line lifecycle or public availability')
        u = c['usage']
        for event in data[u['table']]:
            component = components.get(event[u['component']]);sim = resources.get(event[u['resource']]);when=clock(event[u['time']])
            if component is None or sim is None:
                self.fail('usage has an unavailable component or SIM')
            owner = component[c['component']['owner']]
            if sim[c['resource']['owner']] != owner or not self.interval(component,c['component'])[0] <= when < self.interval(component,c['component'])[1] or not self.active(data,owner,when):
                self.fail('usage violates subscriber ownership, availability or lifecycle')
            matches = [(begin,end) for begin,end,line in ownership.get(event[u['resource']],[]) if line==owner and begin<=when<end]
            if not matches:
                self.fail('usage SIM is not assigned at its actual event time')
