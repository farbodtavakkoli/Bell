"""Optional outstanding ADD requests, separate from completed purchase events."""
from datetime import timedelta
import math

from .commercial_promotions import token
from .spec import is_final


class PendingRequests:
    def __init__(self, funnel):
        self.funnel = funnel
        self.cfg = funnel.cfg.get('pending_requests')
        self.enabled = self.cfg is not None
        self.events, self.expected = {}, {}
        self.planned = False
        self.edges = []
        if not self.enabled:
            return
        self.validate()
        c, b = self.cfg, funnel.base
        self.order, self.item = b.cfg['order'], b.cfg['item']
        self.service_order, self.service_item = c['service_order'], c['service_item']
        self.edges = [(self.service_order['table'], self.order['table']),
                      (self.service_item['table'], self.service_order['table']),
                      (self.service_item['table'], self.item['table'])]

    def fail(self, message):
        self.funnel.fail('pending_requests: ' + message)

    def validate(self):
        c, f = self.cfg, self.funnel
        b, tables = f.base, f.tables
        keys = {'annual_rate', 'lead_hours', 'in_progress_after_hours', 'families', 'states',
                'order_requested', 'service_order', 'service_item', 'offering_eligibility'}
        if not isinstance(c, dict) or set(c) != keys:
            self.fail('requires exact rate, lead, phase, family, state and fulfillment mappings')
        for name in ['annual_rate', 'in_progress_after_hours']:
            value = c[name]
            if type(value) not in {int, float} or not math.isfinite(value) or value < 0:
                self.fail(name + ' must be finite and nonnegative')
        if c['annual_rate'] > 365:
            self.fail('annual_rate must not exceed 365')
        hours = c['lead_hours']
        if (not isinstance(hours, list) or len(hours) != 2 or
                any(type(v) not in {int, float} or not math.isfinite(v) for v in hours)
                or not 0 < hours[0] <= hours[1] <= 8760):
            self.fail('lead_hours requires positive ordered hours up to one year')
        if not isinstance(c['families'], list) or not c['families'] or any(not isinstance(v, str) or not v for v in c['families']):
            self.fail('families must be nonempty string labels')
        states = c['states']
        if (not isinstance(states, dict) or set(states) != {'pending', 'in_progress'} or
                any(not isinstance(v, str) or not v or is_final(v) for v in states.values()) or
                len(set(states.values())) != 2):
            self.fail('states must map distinct nonterminal pending and in_progress labels')

        def column(table, name, *, nullable=False, role=None, kind=None):
            result = next((v for v in tables.get(table, {}).get('columns', []) if v['name'] == name), None)
            if result is None or nullable and not result.get('nullable', True) or role and result.get('role') != role or kind and result['type'] != kind:
                self.fail('incompatible mapped column ' + str(table) + '.' + str(name))
            return result

        def reference(table, name, parent, *, nullable=False):
            column(table, name, nullable=nullable)
            if not any(k['columns'] == [name] and k['references_table'] == parent and
                       k['references_columns'] == tables[parent]['primary_key'] for k in tables[table].get('foreign_keys', [])):
                self.fail('requires exact mapped primary-key foreign key ' + table + '.' + name)

        o, i = b.cfg['order'], b.cfg['item']
        reference(o['table'], f.cfg['order_quote'], f.cfg['quote']['table'], nullable=True)
        reference(i['table'], i['source'], b.cfg['source']['table'], nullable=True)
        column(o['table'], o['completed'], nullable=True, role='end_time', kind='timestamp')
        column(o['table'], c['order_requested'], role='planned_end', kind='timestamp')
        if c['order_requested'] in {b.key(o['table']), o['customer'], o['created'], o['completed'], o['status'], f.cfg['order_quote']}:
            self.fail('requested date must not replace an owned order field')
        required = {'service_order': {'table', 'order', 'start', 'end', 'status'},
                    'service_item': {'table', 'order', 'product_item', 'service', 'action', 'status', 'end', 'add_value'}}
        for name, fields in required.items():
            mapping = c[name]
            if (not isinstance(mapping, dict) or set(mapping) != fields or
                    not isinstance(mapping.get('table'), str) or mapping['table'] not in tables):
                self.fail(name + ' requires an exact table and column mapping')
            table = mapping['table']
            if len(tables[table].get('primary_key', [])) != 1:
                self.fail(name + ' requires one primary key')
            column(table, b.key(table), kind='string')
            mapped = [mapping[k] for k in fields - {'table', 'add_value'}]
            if any(not isinstance(value, str) for value in mapped) or len(mapped) != len(set(mapped)):
                self.fail(name + ' mappings must use distinct columns')
            for value in mapped:
                column(table, value)
            column(table, mapping['end'], nullable=True, role='end_time', kind='timestamp')
        so, si = c['service_order'], c['service_item']
        if len({o['table'], i['table'], so['table'], si['table']}) != 4:
            self.fail('order and item tables must be distinct')
        reference(so['table'], so['order'], o['table'])
        column(so['table'], so['start'], role='created_at', kind='timestamp')
        reference(si['table'], si['order'], so['table'])
        reference(si['table'], si['product_item'], i['table'])
        service_fk = next((k for k in tables[si['table']].get('foreign_keys', []) if k['columns'] == [si['service']]), None)
        if service_fk is None:
            self.fail('service item needs an explicit inventory foreign key')
        column(si['table'], si['service'], nullable=True)
        for mapping in [o, i, so, si]:
            for field in tables[mapping['table']]['columns']:
                if field.get('role') == 'end_time' and not field.get('nullable', True):
                    self.fail('outstanding requests require nullable actual lifecycle ends: ' + mapping['table'] + '.' + field['name'])
            status = column(mapping['table'], mapping['status'], role='status', kind='string')
            if status.get('allowed_values') and not set(states.values()) <= set(status['allowed_values']):
                self.fail('mapped status lacks pending and in_progress states')
        action = column(si['table'], si['action'], kind='string')
        if not isinstance(si['add_value'], str) or action.get('allowed_values') and si['add_value'] not in action['allowed_values']:
            self.fail('service add_value must be an allowed action')
        eligibility = c['offering_eligibility']
        if not isinstance(eligibility, dict) or set(eligibility) != {'start', 'end', 'where', 'customer_match'}:
            self.fail('offering_eligibility requires public start/end, where and customer_match mappings')
        for name, role in [('start', 'start_time'), ('end', 'end_time')]:
            field = column(b.offering['table'], eligibility[name], role=role)
            if field['type'] not in {'date', 'timestamp'}:
                self.fail('offering_eligibility dates must use public date or timestamp columns')
        where, matches = eligibility['where'], eligibility['customer_match']
        if not isinstance(where, dict) or not isinstance(matches, dict):
            self.fail('offering_eligibility filters and customer matches must be objects')
        for path, values in where.items():
            f.path(b.offering['table'], path, None)
            if (not isinstance(values, list) or not values or
                    any(v is not None and (type(v) not in {str, bool, int, float} or
                        type(v) in {int, float} and not math.isfinite(v)) for v in values)):
                self.fail('offering_eligibility where requires nonempty scalar value lists')
        for customer_path, offering_path in matches.items():
            customer_table, customer_column, _ = f.path(b.customer['table'], customer_path, None)
            offering_table, offering_column, _ = f.path(b.offering['table'], offering_path, None)
            if column(customer_table, customer_column)['type'] != column(offering_table, offering_column)['type']:
                self.fail('customer and offering match paths must have the same type')

    def eligible(self, data, owner, offer, when):
        f, b, c = self.funnel, self.funnel.base, self.cfg
        scope = c['offering_eligibility']
        if not b.alive_public(offer, scope['start'], scope['end'], when):
            return False
        if any(f.path(b.offering['table'], path, data, offer)[2] not in values
               for path, values in scope['where'].items()):
            return False
        for customer_path, offering_path in scope['customer_match'].items():
            target = f.path(b.offering['table'], offering_path, data, offer)[2]
            if target is not None and target != f.path(b.customer['table'], customer_path, data, owner)[2]:
                return False
        return (b.family(data, offer) in c['families'] and
                b.rate(data, offer[b.key(b.offering['table'])], when) is not None)

    def plan(self, data):
        if self.planned or not self.enabled:
            return
        f, c, b = self.funnel, self.cfg, self.funnel.base
        source, world = b.customer, f.world
        offers = sorted(data.get(b.offering['table'], []), key=lambda r: str(r[b.key(b.offering['table'])]))
        for owner in sorted(data[source['table']], key=lambda r: str(r[b.key(source['table'])])):
            identity = owner[b.key(source['table'])]
            begin, finish = f.party_interval(data, owner)
            # An open request cannot belong to a customer already closed at snapshot.
            if finish <= world.end_ts:
                continue
            low = max(begin, world.start_ts)
            if low >= world.end_ts:
                continue
            count = f.count(c['annual_rate'] * (world.end_ts-low).total_seconds() / (365*86400), 'pending-request', identity)
            for index in range(count):
                when = low + (world.end_ts-low) * f.rng.uniform('pending-request-arrival', identity, index)
                delay = c['lead_hours'][0] + (c['lead_hours'][1]-c['lead_hours'][0]) * f.rng.uniform('pending-request-lead', identity, index)
                requested = when + timedelta(hours=delay)
                if requested <= world.end_ts:
                    continue  # Completed inventory-backed purchases are handled by the existing planner.
                choices = [offer for offer in offers if self.eligible(data, owner, offer, when)]
                if not choices:
                    continue
                offer = f.rng.choice(choices, 'pending-request-offer', identity, index)
                phase = 'in_progress' if (world.end_ts-when).total_seconds() >= c['in_progress_after_hours']*3600 else 'pending'
                key = token('pending-request', identity, index, when.isoformat())
                self.events[key] = {'owner': owner, 'offering': offer[b.key(b.offering['table'])],
                                    'time': when, 'requested': requested, 'status': c['states'][phase]}
        self.planned = True

    def clear(self, table):
        return {col['name']: None for col in self.funnel.tables[table]['columns'] if col.get('nullable', True)}

    def generic_references(self, table, rows):
        """Only the explicit request producer may link outstanding request records."""
        if not self.enabled or table not in {self.order['table'], self.item['table'],
                                            self.service_order['table'], self.service_item['table']}:
            return rows
        return [row for row in rows if not row.get('__meta', {}).get('commercial_request')]

    def emit(self, mapping, parent, when, identity, fields):
        f = self.funnel
        unfinished = {col['name']: None for col in f.tables[mapping['table']]['columns']
                      if col.get('role') == 'end_time'}
        preset = {**self.clear(mapping['table']), **fields, **unfinished}
        row = f.emit(mapping['table'], parent, when, identity, preset)
        row['__meta']['commercial_request'] = identity
        self.expected.setdefault(mapping['table'], {})[identity] = dict(preset)
        return row

    def prepare(self, name, skeletons, data):
        if not self.enabled or name not in {self.order['table'], self.item['table'], self.service_order['table'], self.service_item['table']}:
            return skeletons
        self.plan(data)
        f, b, o, i, so, si = self.funnel, self.funnel.base, self.order, self.item, self.service_order, self.service_item
        # Generic descendants must not fabricate fulfilled inventory or completion.
        result = [s for s in skeletons if not (s.get('__parent') or {}).get('__meta', {}).get('commercial_request')]
        mappings = {o['table']: o, i['table']: i, so['table']: so, si['table']: si}
        for key, event in self.events.items():
            oid, iid, sid, siid = ['PR-'+part+'-'+key for part in ['O', 'I', 'S', 'SI']]
            when, state = event['time'], event['status']
            if name == o['table']:
                fields = {**o.get('preset', {}), b.key(name): oid, o['customer']: event['owner'][b.key(b.customer['table'])],
                          o['created']: when, o['completed']: None, o['status']: state, self.cfg['order_requested']: event['requested'], f.cfg['order_quote']: None}
                parent = event['owner']; identity = oid
            elif name == i['table']:
                parent = b.index(data, o['table']).get(oid)
                fields = {**i.get('preset', {}), b.key(name): iid, i['order']: oid, i['source']: None,
                          i['offering']: event['offering'], i['action']: i.get('add_value', 'add'), i['status']: state}; identity = iid
            elif name == so['table']:
                parent = b.index(data, o['table']).get(oid)
                fields = {b.key(name): sid, so['order']: oid, so['start']: when, so['end']: None, so['status']: state}; identity = sid
            else:
                parent = b.index(data, so['table']).get(sid)
                if iid not in b.index(data, i['table']):
                    self.fail('request lost its product item')
                fields = {b.key(name): siid, si['order']: sid, si['product_item']: iid, si['service']: None,
                          si['action']: si['add_value'], si['status']: state, si['end']: None}; identity = siid
            if parent is None:
                self.fail('request lost its parent before fulfillment generation')
            result.append(self.emit(mappings[name], parent, when, identity, fields))
        return result

    def validate_readback(self, data):
        if not self.enabled:
            return
        b = self.funnel.base
        for event in self.events.values():
            owner = b.index(data, b.customer['table']).get(event['owner'][b.key(b.customer['table'])])
            offer = b.index(data, b.offering['table']).get(event['offering'])
            if owner is None or offer is None:
                self.fail('outstanding request lost its customer or offering')
            low, high = self.funnel.party_interval(data, owner)
            if (not low <= event['time'] < high or high <= self.funnel.world.end_ts or
                    not self.eligible(data, owner, offer, event['time'])):
                self.fail('outstanding request no longer has eligible customer and catalogue evidence')
        for name, expected in self.expected.items():
            actual = b.index(data, name)
            for identity, fields in expected.items():
                row = actual.get(identity)
                if row is None or any(row.get(k) != value for k, value in fields.items()) or row.get('__end') is not None:
                    self.fail('final outstanding request differs from its mapped request evidence')
        o, i, so, si = self.order, self.item, self.service_order, self.service_item
        for child, links in [(i, [(i['order'], o)]), (so, [(so['order'], o)]),
                             (si, [(si['order'], so), (si['product_item'], i)])]:
            expected = self.expected.get(child['table'], {})
            for row in data.get(child['table'], []):
                if row[b.key(child['table'])] in expected:
                    continue
                for column, parent in links:
                    if row.get(column) in self.expected.get(parent['table'], {}):
                        self.fail('an unexpected descendant borrowed an outstanding request reference: ' +
                                  child['table'] + ' key=' + str(row[b.key(child['table'])]) +
                                  ' column=' + column + ' parent=' + str(row[column]))
