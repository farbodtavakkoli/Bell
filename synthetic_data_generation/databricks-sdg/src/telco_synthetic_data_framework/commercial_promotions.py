"""Optional event-backed commercial orders, promotions and bill benefits.

All public records pass through ordinary row generation. The planner makes no
recipient quotas and never edits an already generated public row.
"""
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
import calendar
import hashlib
import math


def at(value):
    if value is None or isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, time())
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise ValueError('commercial_promotions: expected an ISO date or timestamp') from error


def money(value):
    return Decimal(str(value)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)


def month_after(value, count):
    index = value.year * 12 + value.month - 1 + count
    year, month = divmod(index, 12)
    month += 1
    return value.replace(year=year, month=month,
                         day=min(value.day, calendar.monthrange(year, month)[1]))


def token(*parts):
    return hashlib.sha256('|'.join(str(part) for part in parts).encode()).hexdigest()[:24]


class CommercialPromotions:
    """Mapped causal source planning with strict opt-in and final readback."""
    MAPS = {
        'source': {'customer', 'offering', 'start', 'end'},
        'history': {'source', 'offering', 'start', 'end'},
        'order': {'customer', 'created', 'completed', 'status'},
        'item': {'order', 'source', 'offering', 'action', 'status'},
        'promotion': {'offering', 'start', 'end', 'amount', 'percentage', 'months'},
        'alteration': {'source', 'promotion', 'start', 'end', 'amount', 'percentage', 'type'},
        'price': {'offering', 'amount', 'start', 'end', 'kind', 'currency', 'period'},
    }

    def __init__(self, spec, binding, world, rng):
        self.cfg = (binding or {}).get('parameters', {}).get('commercial_promotions')
        self.enabled = self.cfg is not None
        self.tables = {table['name']: table for table in spec['tables']}
        self.binding, self.world, self.rng = binding or {}, world, rng
        self.edges, self.events, self.expected, self.catalog_expected = [], {}, {}, {}
        self.bill_expected = {}
        self.event_signature = None
        self._event_data = None
        if not self.enabled:
            return
        self.validate()
        self.customer = self.binding['concepts']['customer']
        self.offering = self.binding['concepts']['offering']
        self.segment = self.customer['columns']['segment']
        c = self.cfg
        h, p, o, i, a, promo = [c[name]['table'] for name in
                               ['history', 'price', 'order', 'item', 'alteration', 'promotion']]
        line = self.binding['concepts']['invoice_line']['table']
        self.edges = [(o, h), (o, p), (i, h), (i, p), (a, i), (a, h), (a, promo), (line, a)]
        self.scope_segments = {segment for rule in c['rules'] for segment in rule['segments']}
        self.managed_columns = {c[name]['table']: {value for value in c[name].values() if isinstance(value, str)} &
                                {column['name'] for column in self.tables[c[name]['table']]['columns']}
                                | set(c[name].get('preset', {}))
                                for name in ['order', 'item', 'alteration', 'promotion']}

    def fail(self, message):
        raise ValueError('commercial_promotions: ' + message)

    def key(self, name):
        return self.tables[name]['primary_key'][0]

    def validate(self):
        c = self.cfg
        if not isinstance(c, dict) or set(c) - {*self.MAPS, 'family_path', 'rules', 'catalog_offers',
                                               'before_hours', 'completion_hours', 'order_share'}:
            self.fail('unknown configuration or non-object configuration')
        concepts = self.binding.get('concepts', {})
        if any(name not in concepts for name in ['customer', 'offering', 'subscription', 'invoice', 'invoice_line']):
            self.fail('customer, offering, subscription, invoice and invoice_line concepts are required')
        for name in ['customer', 'offering', 'subscription', 'invoice', 'invoice_line']:
            concept = concepts[name]
            if (not isinstance(concept, dict) or not isinstance(concept.get('table'), str)
                    or concept['table'] not in self.tables or not isinstance(concept.get('columns'), dict)):
                self.fail(name + ' concept requires an existing table and columns object')
            columns = {column['name'] for column in self.tables[concept['table']]['columns']}
            if len(self.tables[concept['table']].get('primary_key', [])) != 1:
                self.fail(name + ' concept requires one public primary-key column')
            if any(value is not None and (not isinstance(value, str) or value not in columns)
                   for value in concept['columns'].values()):
                self.fail(name + ' concept maps an unavailable column')
        for name, required in self.MAPS.items():
            mapping = c.get(name)
            if not isinstance(mapping, dict) or not isinstance(mapping.get('table'), str) or mapping['table'] not in self.tables:
                self.fail(name + ' requires an existing mapped table')
            table = self.tables[mapping['table']]
            columns = {column['name']: column for column in table['columns']}
            if len(table.get('primary_key', [])) != 1 or columns[table['primary_key'][0]]['type'] != 'string':
                self.fail(name + ' requires one string primary key')
            if not required <= mapping.keys() or any(not isinstance(mapping[key], str) or mapping[key] not in columns for key in required):
                self.fail(name + ' has missing or unavailable mapped columns')
            extra = set(mapping) - (required | {'table', 'preset', 'completed_value', 'add_value',
                                               'modify_value', 'discount_value', 'recurring_value'}
                                   | ({'order'} if name == 'alteration' else set()))
            if extra or not isinstance(mapping.get('preset', {}), dict) or set(mapping.get('preset', {})) - columns.keys():
                self.fail(name + ' has unknown mapping or preset columns')
            for field in {'completed_value', 'add_value', 'modify_value', 'discount_value', 'recurring_value'} & mapping.keys():
                if not isinstance(mapping[field], str) or not mapping[field]:
                    self.fail(name + '.' + field + ' must be a nonempty string')
            values = {'order': [('status', 'completed_value', 'completed')],
                'item': [('status', 'completed_value', 'completed'), ('action', 'add_value', 'add'), ('action', 'modify_value', 'modify')],
                'alteration': [('type', 'discount_value', 'discount')], 'price': [('kind', 'recurring_value', 'recurring')]}
            for column, field, default in values.get(name, []):
                allowed = columns[mapping[column]].get('allowed_values')
                if allowed and mapping.get(field, default) not in allowed:
                    self.fail(name + '.' + field + ' is outside the mapped enumeration')
            if name in {'order', 'item', 'alteration', 'promotion'}:
                behavior = [row for row in self.binding.get('behaviors', []) if row.get('table') == mapping['table']]
                if behavior:
                    self.fail(name + ' cannot also be owned by a behavior builder')
        alteration = c['alteration']
        if 'order' in alteration:
            output = alteration['order']
            table = self.tables[alteration['table']]
            column = next((field for field in table['columns'] if field['name'] == output), None)
            if (not isinstance(output, str) or column is None or column['type'] != 'string'
                    or not column.get('nullable', True)
                    or output in set(alteration[field] for field in self.MAPS['alteration'])
                    or output in table['primary_key'] or output in alteration.get('preset', {})):
                self.fail('alteration.order requires a separate nullable string reference')
            if not any(fk['columns'] == [output] and fk['references_table'] == c['order']['table']
                       and fk['references_columns'] == self.tables[c['order']['table']]['primary_key']
                       for fk in table.get('foreign_keys', [])):
                self.fail('alteration.order requires the exact mapped order primary-key foreign key')
            if c['order']['table'] not in table.get('completion_independent_of', []):
                self.fail('alteration.order requires completion_independent_of its completed order')
            if any(effect.get('table') == alteration['table'] and effect.get('column') == output
                   for effect in self.binding.get('effects', [])):
                self.fail('alteration.order cannot have a competing effect')
        if c['source']['table'] != concepts['subscription']['table']:
            self.fail('source must be the mapped subscription table')
        if not concepts['customer'].get('columns', {}).get('segment'):
            self.fail('customer segment must be mapped explicitly')
        if any(not concepts['customer']['columns'].get(field) for field in ['start', 'end']):
            self.fail('public customer start and end columns must be mapped explicitly')
        for child, field, parent in [('source', 'customer', concepts['customer']['table']),
                ('source', 'offering', concepts['offering']['table']),
                ('history', 'source', c['source']['table']), ('history', 'offering', concepts['offering']['table']),
                ('order', 'customer', concepts['customer']['table']), ('item', 'order', c['order']['table']),
                ('item', 'source', c['source']['table']), ('item', 'offering', concepts['offering']['table']),
                ('promotion', 'offering', concepts['offering']['table']), ('alteration', 'source', c['source']['table']),
                ('alteration', 'promotion', c['promotion']['table']), ('price', 'offering', concepts['offering']['table'])]:
            table = self.tables[c[child]['table']]
            matches = [fk for fk in table.get('foreign_keys', []) if fk['columns'] == [c[child][field]]
                       and fk['references_table'] == parent and fk['references_columns'] == [self.key(parent)]]
            if len(matches) != 1:
                self.fail(child + '.' + field + ' requires one direct primary-key foreign key')
        if not isinstance(c.get('family_path'), str) or not c['family_path']:
            self.fail('family_path is required for comparable offering families')
        current = concepts['offering']['table']
        for index, column in enumerate(c['family_path'].split('.')):
            table = self.tables[current]
            if column not in {field['name'] for field in table['columns']}:
                self.fail('family_path names an unavailable column')
            if index < len(c['family_path'].split('.')) - 1:
                fks = [fk for fk in table.get('foreign_keys', []) if fk['columns'] == [column]]
                if len(fks) != 1:
                    self.fail('family_path requires unambiguous single-column relationships')
                current = fks[0]['references_table']
        for field, default in [('before_hours', [0, 5]), ('completion_hours', [0, 24])]:
            pair = c.get(field, default)
            if (not isinstance(pair, list) or len(pair) != 2 or any(type(v) not in {int, float}
                    or not math.isfinite(v) for v in pair) or not 0 <= pair[0] <= pair[1]):
                self.fail(field + ' must be a finite nonnegative ordered interval')
        self.probability(c.get('order_share', 1), 'order_share')
        rules = c.get('rules')
        if not isinstance(rules, list) or not rules:
            self.fail('at least one explicit rule is required')
        ids = []
        for rule in rules:
            if (not isinstance(rule, dict) or set(rule) - {'id', 'segments', 'families', 'events', 'acceptance',
                    'promotion_ids', 'concession'} or not isinstance(rule.get('id'), str) or not rule['id']):
                self.fail('rules require a stable nonempty id and supported fields')
            ids.append(rule['id'])
            if (not isinstance(rule.get('segments'), list) or not rule['segments']
                    or not all(isinstance(value, str) and value for value in rule['segments'])
                    or not isinstance(rule.get('families'), list) or not rule['families']
                    or not all(isinstance(value, str) and value for value in rule['families'])
                    or not isinstance(rule.get('events'), list) or not rule['events']
                    or not all(isinstance(value, str) for value in rule['events'])
                    or not set(rule['events']) <= {'activation', 'upgrade'}):
                self.fail('rules require explicit customer segments, product families and activation/upgrade events')
            self.probability(rule.get('acceptance'), 'acceptance')
            if ('promotion_ids' in rule) == ('concession' in rule):
                self.fail('a rule must select promotion_ids or a separate concession')
            if 'promotion_ids' in rule and (not isinstance(rule['promotion_ids'], list) or not rule['promotion_ids']
                    or not all(isinstance(value, str) and value for value in rule['promotion_ids'])):
                self.fail('promotion_ids must be explicit stable catalog identifiers')
            if 'concession' in rule:
                concession = rule['concession']
                if not isinstance(concession, dict):
                    self.fail('concession must declare benefit terms')
                identifier = concession.get('catalog_id')
                if 'catalog_id' in concession and (not isinstance(identifier, str) or not identifier):
                    self.fail('concession.catalog_id must be a nonempty stable catalog identifier')
                self.benefit_values({key: value for key, value in concession.items() if key != 'catalog_id'})
        if len(ids) != len(set(ids)):
            self.fail('rule ids must be unique')
        offers = c.get('catalog_offers', [])
        if not isinstance(offers, list):
            self.fail('catalog_offers must be literal row objects')
        table = self.tables[c['promotion']['table']]
        columns = {column['name']: column for column in table['columns']}
        seen = set()
        for row in offers:
            if not isinstance(row, dict) or set(row) - columns.keys():
                self.fail('catalog_offers contains unknown columns')
            identifier = row.get(self.key(table['name']))
            if not isinstance(identifier, str) or not identifier or identifier in seen:
                self.fail('catalog offer identities must be nonempty and unique')
            seen.add(identifier)
            literal_required = set(c['promotion'].get(field) for field in self.MAPS['promotion'])
            literal_required.update(column for fk in table.get('foreign_keys', []) for column in fk['columns'])
            if not literal_required <= row.keys():
                self.fail('catalog offers must explicitly supply benefit, availability and foreign-key fields, including nulls')
            for column in table['columns']:
                value = row.get(column['name'])
                if value is None and not column.get('nullable', True):
                    self.fail('catalog offer is missing required ' + column['name'])
                if column.get('allowed_values') and value is not None and value not in column['allowed_values']:
                    self.fail('catalog offer value is outside its declared enumeration')
            self.offer_values(row)
            opened = at(row.get(c['promotion']['start']))
            closed = self.end_at(row.get(c['promotion']['end']))
            if opened is None or closed is not None and closed <= opened:
                self.fail('catalog offer has an invalid availability interval')
        consumer_ids = {identifier for rule in rules for identifier in rule.get('promotion_ids', [])}
        declared_offers = {row[self.key(table['name'])]: row for row in offers}
        for rule in rules:
            concession = rule.get('concession', {})
            identifier = concession.get('catalog_id')
            if identifier is None:
                continue
            if identifier in consumer_ids:
                self.fail('negotiated concession and consumer promotion catalog identities must be distinct')
            offer = declared_offers.get(identifier)
            terms = self.benefit_values({key: value for key, value in concession.items() if key != 'catalog_id'})
            if offer is None or self.offer_values(offer) != terms:
                self.fail('concession.catalog_id requires an explicit catalog row with matching benefit terms')
        line = concepts['invoice_line']
        if any(not line.get('columns', {}).get(field) for field in ['amount', 'type', 'subscription', 'invoice']):
            self.fail('invoice line amount, type, subscription and invoice columns must be mapped')
        line_columns = {column['name']: column for column in self.tables[line['table']]['columns']}
        amount = line_columns[line['columns']['amount']]
        kinds = line_columns[line['columns']['type']].get('allowed_values', [])
        if amount.get('minimum', -1) >= 0 or not any(word in str(kind).lower() for kind in kinds for word in ['discount', 'loyalty', 'promo', 'credit']):
            self.fail('invoice lines must support negative discount amounts and a discount category')
        invoice = concepts['invoice']
        columns = {column['name'] for column in self.tables[invoice['table']]['columns']}
        if any(invoice.get('columns', {}).get(field) not in columns for field in ['issued', 'period_start', 'period_end']):
            self.fail('public invoice issue and reporting-period boundaries must be mapped')

    def probability(self, value, field):
        if type(value) not in {int, float} or not math.isfinite(value) or not 0 <= value <= 1:
            self.fail(field + ' must be a finite probability in [0, 1]')

    def benefit_values(self, benefit):
        if not isinstance(benefit, dict) or set(benefit) - {'amount', 'percentage', 'months'}:
            self.fail('benefit requires amount or percentage and whole months')
        amount, percentage, months = [benefit.get(name) for name in ['amount', 'percentage', 'months']]
        if ((amount is None) == (percentage is None) or type(months) is not int or not 1 <= months <= 60):
            self.fail('exactly one benefit unit and a duration of 1 to 60 months are required')
        value = amount if amount is not None else percentage
        if type(value) not in {int, float, Decimal} or not math.isfinite(float(value)) or value <= 0 or percentage is not None and value > 100:
            self.fail('benefit value must be positive, finite and at most 100 percent')
        return {'amount': amount, 'percentage': percentage, 'months': months}

    def offer_values(self, row):
        p = self.cfg['promotion']
        return self.benefit_values({name: row.get(p[name]) for name in ['amount', 'percentage', 'months']})

    @staticmethod
    def end_at(value):
        # Public date-only campaign ends include the entire date.
        result = at(value)
        if result is not None and (isinstance(value, date) and not isinstance(value, datetime)
                or isinstance(value, str) and len(value) == 10):
            result += timedelta(days=1)
        return result

    def check_order(self, order):
        if self.enabled:
            positions = {name: index for index, name in enumerate(order)}
            if any(parent not in positions or child not in positions or positions[parent] >= positions[child]
                   for child, parent in self.edges):
                self.fail('a required causal dependency was dropped from generation order')

    def index(self, data, name):
        key = self.key(name); result = {}
        for row in data[name]:
            identity = row.get(key)
            if identity is None or identity in result:
                self.fail('public ' + name + ' identity is missing or ambiguous')
            result[identity] = row
        return result

    def customer_of(self, data, source):
        return self.index(data, self.customer['table']).get(source.get(self.cfg['source']['customer']))

    def scoped(self, data, source):
        if not self.enabled:
            return False
        owner = self.customer_of(data, source)
        if owner is None or owner.get(self.segment) not in self.scope_segments:
            return False
        offering = self.index(data, self.offering['table']).get(source.get(self.cfg['source']['offering']))
        family = self.family(data, offering)
        return any(owner.get(self.segment) in rule['segments'] and family in rule['families'] for rule in self.cfg['rules'])

    def skips_start_order(self, effect, source, data):
        return self.enabled and effect['from'] == self.cfg['source']['table'] and self.scoped(data, source)

    def protects(self, name, column, row):
        return bool(self.enabled and row.get('__meta', {}).get('commercial_event')
                    and column in self.managed_columns.get(name, set()))

    def family(self, data, offering):
        name, row = self.offering['table'], offering
        pieces = self.cfg['family_path'].split('.')
        for index, column in enumerate(pieces):
            value = row.get(column) if row else None
            if index == len(pieces) - 1:
                return value
            fk = next(fk for fk in self.tables[name]['foreign_keys'] if fk['columns'] == [column])
            name = fk['references_table']
            row = self.index(data, name).get(value)

    def rate(self, data, offering, when):
        p = self.cfg['price']
        choices = [row for row in data[p['table']] if row.get(p['offering']) == offering
                   and row.get(p['kind']) == p.get('recurring_value', 'recurring')
                   and at(row.get(p['start'])) is not None and at(row[p['start']]) <= when
                   and (row.get(p['end']) is None or when < at(row[p['end']]))]
        if not choices:
            return None
        latest = max(at(row[p['start']]) for row in choices)
        choices = [row for row in choices if at(row[p['start']]) == latest]
        if len(choices) != 1:
            return None
        row = choices[0]
        amount = row.get(p['amount'])
        if (type(amount) not in {int, float, Decimal} or not math.isfinite(float(amount)) or amount <= 0
                or not isinstance(row.get(p['currency']), str) or not row[p['currency']]
                or not isinstance(row.get(p['period']), str) or not row[p['period']]):
            return None
        return Decimal(str(amount)), row[p['currency']], row[p['period']]

    def plan_events(self, data):
        if self._event_data is data:
            return self.events
        c, events = self.cfg, {}
        s, h = c['source'], c['history']
        histories = defaultdict(list)
        for row in data[h['table']]:
            histories[row[h['source']]].append(row)
        offers = self.index(data, self.offering['table'])
        for source in sorted(data[s['table']], key=lambda row: str(row[self.key(s['table'])])):
            if not self.scoped(data, source):
                continue
            owner = self.customer_of(data, source)
            product = source[self.key(s['table'])]
            ordered = sorted(histories[product], key=lambda row: (at(row[h['start']]), str(row[self.key(h['table'])])))
            for index, history in enumerate(ordered):
                when, new = at(history[h['start']]), history[h['offering']]
                old = ordered[index - 1][h['offering']] if index else None
                if when < at(source[s['start']]) or source.get(s['end']) is not None and when >= at(source[s['end']]):
                    self.fail('offering history is outside its source lifecycle')
                if not index:
                    if when != at(source[s['start']]):
                        continue
                    kind = 'activation'
                else:
                    previous_end = at(ordered[index - 1].get(h['end']))
                    before, after = self.rate(data, old, when), self.rate(data, new, when)
                    if (previous_end != when or old == new or old not in offers or new not in offers
                            or self.family(data, offers[old]) is None or self.family(data, offers[old]) != self.family(data, offers[new])
                            or before is None or after is None or before[1:] != after[1:] or after[0] <= before[0]):
                        continue
                    kind = 'upgrade'
                if new not in offers or self.family(data, offers[new]) is None:
                    continue
                if not self.alive_public(offers[new], self.offering['columns'].get('start'), self.offering['columns'].get('end'), when):
                    continue
                event_id = token(s['table'], product, kind, when.isoformat(), old, new)
                if self.rng.uniform('commercial-order', event_id) >= c.get('order_share', 1):
                    continue
                lag = c.get('completion_hours', [0, 24])
                completed = when + timedelta(hours=lag[0] + (lag[1] - lag[0]) * self.rng.uniform('commercial-completion', event_id))
                end = min([at(value) for value in [source.get(s['end']), history.get(h['end']),
                          owner.get(self.customer['columns'].get('end', ''))] if value is not None], default=datetime.max)
                if completed > self.world.end_ts or completed >= end:
                    continue
                current_rate = self.rate(data, new, completed)
                old_rate = self.rate(data, old, when) if kind == 'upgrade' else None
                if (not self.alive_public(offers[new], self.offering['columns'].get('start'), self.offering['columns'].get('end'), completed)
                        or not self.alive_public(owner, self.customer['columns']['start'], self.customer['columns'].get('end'), completed)
                        or current_rate is None or kind == 'upgrade' and
                        (old_rate is None or old_rate[1:] != current_rate[1:] or current_rate[0] <= old_rate[0])):
                    continue
                before = c.get('before_hours', [0, 5])
                created = when - timedelta(hours=before[0] + (before[1] - before[0]) * self.rng.uniform('commercial-created', event_id))
                created = max(created, at(owner[self.customer['columns']['start']]))
                if created > when:
                    continue
                events[event_id] = {'id': event_id, 'source': source, 'owner': owner, 'history': history,
                    'time': when, 'completed': completed, 'created': created, 'old': old, 'new': new,
                    'kind': kind, 'end': end, 'order_id': 'CE-O-' + event_id, 'item_id': 'CE-I-' + event_id}
        self.events, self._event_data = events, data
        signature = {key: (event['time'], event['completed'], event['created'], event['old'], event['new'],
                          event['kind'], event['end'], event['source'][self.key(s['table'])],
                          event['owner'][self.key(self.customer['table'])]) for key, event in events.items()}
        if self.event_signature is None:
            self.event_signature = signature
        elif signature != self.event_signature:
            self.fail('final public lifecycle event provenance changed')
        return events

    @staticmethod
    def alive_public(row, start, end, when):
        # Explicit mapped public boundaries are authoritative. Private lifetime is
        # used only when a concept has no corresponding public column mapping.
        opened = at(row.get(start)) if start else row.get('__start')
        closed = at(row.get(end)) if end else row.get('__end')
        return opened is not None and opened <= when and (closed is None or when < closed)

    def skeleton(self, parent, start, end, identity, preset, event_id, **meta):
        return {'__parent': parent, '__start': start, '__end': end, '__i': identity,
                '__preset': preset, '__records_addition': True, '__fixed_start': True,
                '__meta': {'commercial_event': event_id, **meta}}

    def prepare_skeletons(self, name, skeletons, data, anchor):
        if not self.enabled:
            return skeletons
        c = self.cfg
        if name == c['promotion']['table']:
            extra = []
            for offer in sorted(c.get('catalog_offers', []), key=lambda row: row[self.key(name)]):
                p = c['promotion'];preset = dict(offer)
                for column in self.tables[name]['columns']:
                    if column['type'] in {'date', 'timestamp'} and preset.get(column['name']) is not None:
                        value = at(preset[column['name']]);preset[column['name']] = value.date() if column['type'] == 'date' else value
                identity = offer[self.key(name)]
                self.catalog_expected[identity] = preset
                extra.append(self.skeleton(None, at(offer[p['start']]), self.end_at(offer.get(p['end'])),
                    identity, preset, 'catalog:' + identity))
            return [*skeletons, *extra]
        if name not in {c[side]['table'] for side in ['order', 'item', 'alteration']}:
            return skeletons
        self.plan_events(data)
        if name == c['order']['table']:
            if anchor is None or anchor['references_table'] != self.customer['table']:
                self.fail('order volume must anchor to the mapped customer')
            o = c['order']
            return [*skeletons, *[self.skeleton(event['owner'], event['created'], event['completed'], event['order_id'],
                {**o.get('preset', {}), self.key(name): event['order_id'], o['customer']: event['source'][c['source']['customer']],
                 o['created']: event['created'], o['completed']: event['completed'], o['status']: o.get('completed_value', 'completed')},
                event['id']) for event in self.events.values()]]
        orders = self.index(data, c['order']['table'])
        if name == c['item']['table']:
            if anchor is None or anchor['references_table'] != c['order']['table']:
                self.fail('item volume must anchor to the mapped order')
            i = c['item'];result = [row for row in skeletons if not (row.get('__parent') or {}).get('__meta', {}).get('commercial_event')]
            for event in self.events.values():
                order = orders.get(event['order_id'])
                if order is None:
                    continue
                preset = {**i.get('preset', {}), self.key(name): event['item_id'], i['order']: event['order_id'],
                    i['source']: event['source'][self.key(c['source']['table'])], i['offering']: event['new'],
                    i['action']: i.get('add_value', 'add') if event['kind'] == 'activation' else i.get('modify_value', 'modify'),
                    i['status']: i.get('completed_value', 'completed')}
                result.append(self.skeleton(order, event['time'], event['completed'], event['item_id'], preset, event['id']))
            return result
        if anchor is None or anchor['references_table'] != c['source']['table']:
            self.fail('alteration volume must anchor to the mapped source')
        result = [row for row in skeletons if not row.get('__parent') or not self.scoped(data, row['__parent'])]
        self.expected = self.select_benefits(data)
        a = c['alteration']
        if 'order' in a:
            # Unproven applications must not acquire an ordinary sampled order.
            for row in result:
                row.setdefault('__preset', {})[a['order']] = None
        for identifier, benefit in self.expected.items():
            event = self.events[benefit['event']]
            preset = {**a.get('preset', {}), self.key(name): identifier,
                a['source']: event['source'][self.key(c['source']['table'])], a['promotion']: benefit['promotion'],
                a['start']: benefit['start'], a['end']: benefit['end'], a['amount']: benefit['amount'],
                a['percentage']: benefit['percentage'], a['type']: a.get('discount_value', 'discount')}
            if 'order' in a:
                preset[a['order']] = event['order_id']
            result.append(self.skeleton(event['source'], benefit['start'], benefit['end'], identifier,
                preset, event['id'], commercial_rule=benefit['rule']))
        return result

    def owned_catalog_ids(self):
        if not self.enabled:
            return set()
        return ({row[self.key(self.cfg['promotion']['table'])] for row in self.cfg.get('catalog_offers', [])}
                | {value for rule in self.cfg['rules'] for value in rule.get('promotion_ids', [])}
                | {rule['concession']['catalog_id'] for rule in self.cfg['rules']
                   if rule.get('concession', {}).get('catalog_id') is not None})

    def prepare_generated_row(self, name, row, data, packs):
        # Choose a generic enrollment before publication using unowned catalog entries.
        if not self.enabled or name != self.cfg['alteration']['table'] or row.get('__meta', {}).get('commercial_event'):
            return True
        owned = self.owned_catalog_ids()
        if not owned:
            return True
        from .effects import _history_match_candidates
        c, a, p, h = self.cfg, self.cfg['alteration'], self.cfg['promotion'], self.cfg['history']
        effects = [effect for effect in self.binding.get('effects', []) if effect.get('type') == 'match'
                   and effect.get('table') == name and effect.get('column') == a['promotion']
                   and 'history_match' in effect]
        if not effects:
            effects = [{'table': name, 'column': a['promotion'], 'attribute': p['offering'],
                'by': h['table'] + '.' + h['offering'], 'same_value': True,
                'history_match': {'source': a['source'], 'entity': h['source'], 'start': h['start'],
                    'end': h['end'], 'time_column': a['start'],
                    'target_interval': {'start': p['start'], 'end': p['end']},
                    'allow_null_attribute': True, 'unmatched': 'null'}}]
        view = {**data, name: [row]}
        choices, key = None, self.key(p['table'])
        for effect in effects:
            candidates = list(_history_match_candidates(packs, view, effect))
            if len(candidates) != 1:
                self.fail('generic enrollment requires exactly one public historical context')
            pool = {candidate[key]: candidate for candidate in candidates[0][3] if candidate[key] not in owned}
            choices = pool if choices is None else {identifier: value for identifier, value in choices.items() if identifier in pool}
        if not choices:
            return False
        if row.get(a['promotion']) not in choices:
            identity = tuple(row.get(column) for column in self.tables[name]['primary_key'])
            row[a['promotion']] = self.rng.choice(sorted(choices, key=str), 'commercial-generic-program', name, identity)
        return True

    def select_benefits(self, data):
        c = self.cfg;orders = self.index(data, c['order']['table']);items = self.index(data, c['item']['table'])
        promotions = self.index(data, c['promotion']['table']);result = {}
        for event in self.events.values():
            order, item = orders.get(event['order_id']), items.get(event['item_id'])
            o, i, p = [c[name] for name in ['order', 'item', 'promotion']]
            if (order is None or item is None or order.get(o['status']) != o.get('completed_value', 'completed')
                    or item.get(i['status']) != i.get('completed_value', 'completed')
                    or at(order.get(o['completed'])) is None or at(order[o['completed']]) > self.world.end_ts
                    or at(order[o['completed']]) != event['completed'] or at(order.get(o['created'])) != event['created']
                    or order.get(o['customer']) != event['owner'][self.key(self.customer['table'])]
                    or item.get(i['action']) != (i.get('add_value', 'add') if event['kind'] == 'activation' else i.get('modify_value', 'modify'))
                    or item.get(i['source']) != event['source'][self.key(c['source']['table'])]
                    or item.get(i['order']) != event['order_id'] or item.get(i['offering']) != event['new']):
                continue
            completed = at(order[o['completed']])
            offering = self.index(data, self.offering['table']).get(event['new'])
            effective_rate = self.rate(data, event['new'], completed)
            old_rate = self.rate(data, event['old'], event['time']) if event['kind'] == 'upgrade' else None
            if (completed >= event['end'] or offering is None
                    or not self.alive_public(offering, self.offering['columns'].get('start'), self.offering['columns'].get('end'), completed)
                    or not self.alive_public(event['owner'], self.customer['columns']['start'], self.customer['columns'].get('end'), completed)
                    or effective_rate is None or event['kind'] == 'upgrade' and
                    (old_rate is None or old_rate[1:] != effective_rate[1:] or effective_rate[0] <= old_rate[0])):
                continue
            options = []
            for rule in sorted(c['rules'], key=lambda row: row['id']):
                if (event['owner'].get(self.segment) not in rule['segments'] or event['kind'] not in rule['events']
                        or self.family(data, offering) not in rule['families']):
                    continue
                if self.rng.uniform('commercial-acceptance', event['id'], rule['id']) >= rule['acceptance']:
                    continue
                if 'concession' in rule:
                    concession = rule['concession']
                    identifier = concession.get('catalog_id')
                    values = self.benefit_values({key: value for key, value in concession.items() if key != 'catalog_id'})
                    if identifier is None:
                        options.append((rule, None, values, None))
                        continue
                    offer = promotions.get(identifier)
                    if offer is None or offer.get(p['offering']) not in {None, event['new']}:
                        continue
                    opened, closed = at(offer.get(p['start'])), self.end_at(offer.get(p['end']))
                    if opened is None or opened > completed or closed is not None and completed >= closed:
                        continue
                    if self.offer_values(offer) != values:
                        self.fail('public negotiated concession terms differ from their declared catalog program')
                    options.append((rule, identifier, values, closed))
                else:
                    for identifier in sorted(set(rule['promotion_ids'])):
                        offer = promotions.get(identifier)
                        if offer is None or offer.get(p['offering']) not in {None, event['new']}:
                            continue
                        opened, closed = at(offer.get(p['start'])), self.end_at(offer.get(p['end']))
                        if opened is None or not opened <= completed or closed is not None and completed >= closed:
                            continue
                        options.append((rule, identifier, self.offer_values(offer), closed))
            if not options:
                continue
            selected = min(options, key=lambda option: self.rng.uniform('commercial-choice', event['id'], option[0]['id'], option[1]))
            rule, promotion, values, sale_end = selected
            end = min(event['end'], month_after(completed, values['months']), sale_end or datetime.max)
            if end <= completed:
                continue
            identifier = 'CE-A-' + token(event['id'], rule['id'], promotion)
            result[identifier] = {'event': event['id'], 'rule': rule['id'], 'promotion': promotion,
                'start': completed, 'end': end, 'offering': event['new'], **values}
        return result

    def discount(self, data, source, offering, invoice, period, price):
        if not self.enabled or not self.scoped(data, source):
            return None
        if not period:
            self.fail('opted invoice lines require the actual reporting period')
        begin, end = [at(value) for value in period]
        end += timedelta(days=1)
        seconds = Decimal(str((end - begin).total_seconds()))
        if seconds <= 0:
            self.fail('bill reporting period must be positive')
        issued = invoice['__start'];a = self.cfg['alteration'];total = Decimal(0)
        for row in data[a['table']]:
            identifier = row[self.key(a['table'])]
            expected = self.expected.get(identifier)
            if expected is None or row[a['source']] != source[self.key(self.cfg['source']['table'])] or expected['offering'] != offering:
                continue
            start, finish = at(row[a['start']]), at(row[a['end']])
            if start > issued:
                continue
            low, high = max(begin, start), min(end, finish, issued)
            if high <= low:
                continue
            fraction = Decimal(str((high - low).total_seconds())) / seconds
            amount = Decimal(str(row[a['amount']])) if row.get(a['amount']) is not None else Decimal(str(price)) * Decimal(str(row[a['percentage']])) / 100
            total += min(Decimal(str(price)), amount) * fraction
        return float(min(money(price), money(total)))

    def register_bill(self, data, source, offering, invoice, charge, discount_kind):
        """Remember emitted bill identities, then audit their final public rows."""
        if not self.enabled or not self.scoped(data, source):
            return
        inv = self.binding['concepts']['invoice']; line = self.binding['concepts']['invoice_line']
        identity = (invoice[self.key(inv['table'])], source[self.key(self.cfg['source']['table'])])
        if identity in self.bill_expected:
            self.fail('duplicate recurring bill for an opted product')
        cols = inv['columns']
        self.bill_expected[identity] = {'offering': offering,
            'issued': invoice[cols['issued']], 'period': (invoice[cols['period_start']], invoice[cols['period_end']]),
            'price': charge['__preset'][line['columns']['amount']],
            'recurring': charge['__preset'][line['columns']['type']], 'discount': discount_kind}

    def validate_readback(self, data):
        if not self.enabled:
            return
        c = self.cfg
        self._event_data = None
        self.plan_events(data)
        catalog = self.index(data, c['promotion']['table'])
        for identifier, preset in self.catalog_expected.items():
            row = catalog.get(identifier)
            if row is None or any(row.get(column) != value for column, value in preset.items()):
                self.fail('final public promotion catalog differs from its declared offer')
        owned = self.owned_catalog_ids()
        for row in data[c['alteration']['table']]:
            if row.get(c['alteration']['promotion']) in owned and row[self.key(c['alteration']['table'])] not in self.expected:
                self.fail('a managed catalog program requires its own completed rule event')
        actual = {row[self.key(c['alteration']['table'])]: row for row in data[c['alteration']['table']]
                  if row.get('__meta', {}).get('commercial_event')}
        if set(actual) != set(self.expected) or self.select_benefits(data) != self.expected:
            self.fail('final event, completed order, eligibility or alteration identities changed')
        a = c['alteration']
        if 'order' in a:
            # Resolve final public rows, including replaced objects and forged
            # legacy applications, rather than trusting retained row objects.
            final = self.index(data, a['table'])
            if any(row.get(a['order']) is not None and identity not in self.expected
                   for identity, row in final.items()):
                self.fail('unproven benefit cannot name an originating order')
        for identifier, expected in self.expected.items():
            row = actual[identifier];event = self.events[expected['event']]
            fields = {a['source']: event['source'][self.key(c['source']['table'])], a['promotion']: expected['promotion'],
                      a['start']: expected['start'], a['end']: expected['end'], a['amount']: expected['amount'],
                      a['percentage']: expected['percentage'], a['type']: a.get('discount_value', 'discount')}
            if 'order' in a:
                fields[a['order']] = event['order_id']
            if any(row.get(column) != value for column, value in fields.items()):
                self.fail('final public benefit differs from its completed source event')
        inv = self.binding['concepts']['invoice']; invoice_line = self.binding['concepts']['invoice_line']
        columns = invoice_line['columns']; invoices = self.index(data, inv['table'])
        sources = self.index(data, c['source']['table']); grouped = defaultdict(list)
        for row in data[invoice_line['table']]:
            grouped[row.get(columns['invoice']), row.get(columns['subscription'])].append(row)
        for (invoice_id, source_id), planned in self.bill_expected.items():
            invoice, source = invoices.get(invoice_id), sources.get(source_id)
            if invoice is None or source is None:
                self.fail('final recurring bill lost its public invoice or product')
            ic = inv['columns']; period = (invoice[ic['period_start']], invoice[ic['period_end']])
            if invoice[ic['issued']] != planned['issued'] or period != planned['period']:
                self.fail('final bill issue or reporting period changed')
            rows = grouped[invoice_id, source_id]
            charges = [row for row in rows if row.get(columns['type']) == planned['recurring']]
            discounts = [row for row in rows if row.get(columns['type']) == planned['discount']]
            if len(charges) != 1 or money(charges[0][columns['amount']]) != money(planned['price']):
                self.fail('final recurring charge differs from its public bill')
            public_invoice = {'__start': at(invoice[ic['issued']])}
            amount = self.discount(data, source, planned['offering'], public_invoice, period, charges[0][columns['amount']])
            if len(discounts) != int(amount > 0) or discounts and money(discounts[0][columns['amount']]) != -money(amount):
                self.fail('final bill benefit differs from the selected public schedule')
