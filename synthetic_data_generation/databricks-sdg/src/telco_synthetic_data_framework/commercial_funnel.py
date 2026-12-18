"""Optional public-event sales funnel and paid supplementary holdings.

Purchase events come from inventory/history and recurring prices. Marketing
attribution records those events without claiming to estimate campaign lift.
"""
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
import math
from .commercial_promotions import at, token, money, CommercialPromotions


class CommercialFunnel:
    MAPS = {
        'quote': {'party', 'created', 'expires', 'status', 'monthly', 'one_time'},
        'campaign': {'kind', 'start', 'end', 'segment_path'},
        'response': {'campaign', 'party', 'customer', 'order', 'kind', 'time'},
    }

    def __init__(self, spec, binding, world, rng, promotions):
        self.cfg = (binding or {}).get('parameters', {}).get('commercial_funnel')
        self.enabled = self.cfg is not None
        self.base, self.world, self.rng = promotions, world, rng
        self.tables = {t['name']: t for t in spec['tables']}
        self.edges, self.expected, self.attachment_expected = [], defaultdict(dict), {}
        self.events, self.quotes, self.provenance, self._planned = {}, {}, {}, False
        if not self.enabled:
            return
        self.validate()
        from .commercial_requests import PendingRequests
        self.requests = PendingRequests(self)
        from .commercial_quotes import ProposedDeals
        self.deals = ProposedDeals(self)
        self.c = self.base.cfg
        source, history, price = [self.c[k]['table'] for k in ['source', 'history', 'price']]
        quote, response = [self.cfg[k]['table'] for k in ['quote', 'response']]
        order = self.c['order']['table']
        self.edges = [(source, price), (quote, history), (quote, price), (order, quote),
                      (response, self.cfg['campaign']['table']), (response, self.c['item']['table'])]
        # These walks must be generated before source planning and contacts.
        for table, path in [(self.base.customer['table'], self.cfg['party_path']),
                            (self.cfg['campaign']['table'], self.cfg['campaign']['segment_path'])]:
            for part in path.split('.')[:-1]:
                fk = next(f for f in self.tables[table].get('foreign_keys', []) if f['columns'] == [part])
                table = fk['references_table']
                self.edges.append((quote if path == self.cfg['party_path'] else response, table))

        self.edges.extend(self.requests.edges)
        self.edges.extend(self.deals.edges)

    def fail(self, message):
        raise ValueError('commercial_funnel: ' + message)

    def validate(self):
        c = self.cfg
        supported = {*self.MAPS, 'party_path', 'order_quote', 'quote_order_fields', 'quote_segments',
                     'quotes_per_customer_year', 'quote_valid_days', 'contacts_per_customer_year',
                     'engagement_probability', 'attribution_probability', 'attachments', 'new_customer_days', 'price_period_months',
                     'retention_purchase_kinds', 'pending_requests', 'proposed_deals'}
        if not isinstance(c, dict) or set(c) - supported:
            self.fail('unknown configuration or non-object configuration')
        if not self.base.enabled:
            self.fail('commercial_promotions mapping is required')
        for name, required in self.MAPS.items():
            mapping = c.get(name)
            if not isinstance(mapping, dict) or not isinstance(mapping.get('table'), str) or mapping['table'] not in self.tables or set(mapping) != required | {'table'}:
                self.fail(name + ' requires an exact supported table/column mapping')
            table = self.tables[mapping['table']]
            if len(table.get('primary_key', [])) != 1:
                self.fail(name + ' requires one public primary key')
            if name in {'quote', 'response'} and next(col for col in table['columns'] if col['name'] == table['primary_key'][0])['type'] != 'string':
                self.fail(name + ' requires a string public primary key')
            columns = {col['name'] for col in table['columns']}
            if any(not isinstance(mapping[k], str) or mapping[k] not in columns for k in required - {'segment_path'}):
                self.fail(name + ' maps an unavailable column')
        self.path(self.base.customer['table'], c.get('party_path'), None)
        self.path(c['campaign']['table'], c['campaign']['segment_path'], None)
        order_columns = {col['name']: col for col in self.tables[self.base.cfg['order']['table']]['columns']}
        if c.get('order_quote') not in order_columns or not order_columns[c['order_quote']].get('nullable', True):
            self.fail('order_quote requires a nullable order column')
        carried = c.get('quote_order_fields', {})
        quote_columns = {col['name']: col for col in self.tables[c['quote']['table']]['columns']}
        if not isinstance(carried, dict) or any(not isinstance(target, str) or not isinstance(source, str)
                or target not in order_columns or source not in quote_columns for target, source in carried.items()):
            self.fail('quote_order_fields must map order columns to quote columns')
        reserved = {self.base.key(self.base.cfg['order']['table']), c['order_quote'],
                    *(self.base.cfg['order'][key] for key in ['customer', 'created', 'completed', 'status'])}
        if any(target in reserved or order_columns[target]['type'] != quote_columns[source]['type']
                or (quote_columns[source].get('nullable', True) and not order_columns[target].get('nullable', True))
                for target, source in carried.items()):
            self.fail('quote_order_fields requires compatible non-owned order columns')
        party_table, party_column, _ = self.path(self.base.customer['table'], c['party_path'], None)
        party_links = [f for f in self.tables[party_table].get('foreign_keys', []) if f['columns'] == [party_column]]
        parties = party_links[0]['references_table'] if len(party_links) == 1 else party_table
        if not party_links and self.tables[parties]['primary_key'] != [party_column]:
            self.fail('party_path must end at a public primary key or a primary-key foreign key')
        self.party_table = parties
        relationships = [(c['quote']['table'], c['quote']['party'], parties),
            (c['response']['table'], c['response']['party'], parties),
            (c['response']['table'], c['response']['customer'], self.base.customer['table']),
            (c['response']['table'], c['response']['order'], self.base.cfg['order']['table']),
            (c['response']['table'], c['response']['campaign'], c['campaign']['table']),
            (self.base.cfg['order']['table'], c['order_quote'], c['quote']['table'])]
        for table, column, target in relationships:
            if not any(f['columns'] == [column] and f['references_table'] == target and
                       f['references_columns'] == self.tables[target]['primary_key'] for f in self.tables[table].get('foreign_keys', [])):
                self.fail(table + '.' + column + ' requires a direct primary-key foreign key')
        for field in ['quote_segments']:
            if not isinstance(c.get(field), list) or not c[field] or any(not isinstance(v, str) or not v for v in c[field]):
                self.fail(field + ' must be a nonempty string list')
        for field in ['quotes_per_customer_year', 'contacts_per_customer_year']:
            value = c.get(field)
            if type(value) not in {int, float} or not math.isfinite(value) or not 0 <= value <= 365:
                self.fail(field + ' must be a finite annual rate between 0 and 365')
        if type(c.get('quote_valid_days')) is not int or not 1 <= c['quote_valid_days'] <= 365:
            self.fail('quote_valid_days must be between 1 and 365')
        for field in ['engagement_probability', 'attribution_probability']:
            value = c.get(field)
            if type(value) not in {int, float} or not math.isfinite(value) or not 0 <= value <= 1:
                self.fail(field + ' must be a probability')
        retention = c.get('retention_purchase_kinds', [])
        if (not isinstance(retention, list) or any(not isinstance(v, str) for v in retention)
                or len(retention) != len(set(retention)) or set(retention) - {'upgrade', 'attachment'}):
            self.fail('retention_purchase_kinds must be a unique list of upgrade and attachment event kinds')
        for name, field, values in [('quote', 'status', ['accepted', 'pending', 'rejected', 'expired']),
                ('response', 'kind', ['sent', 'opened', 'clicked', 'offer_accepted', 'offer_declined', 'converted'])]:
            col = next(col for col in self.tables[c[name]['table']]['columns'] if col['name'] == c[name][field])
            if col.get('allowed_values') and not set(values) <= set(col['allowed_values']):
                self.fail(name + '.' + field + ' lacks supported funnel states')
        if type(c.get('new_customer_days')) is not int or not 0 <= c['new_customer_days'] <= 365:
            self.fail('new_customer_days must be between 0 and 365')
        periods = c.get('price_period_months')
        if not isinstance(periods, dict) or not periods or any(not isinstance(k, str) or not k
                or type(v) not in {int, float} or not math.isfinite(v) or v <= 0 for k, v in periods.items()):
            self.fail('price_period_months must map explicit period labels to positive month counts')
        for effect in self.base.binding.get('effects', []):
            if effect.get('type') == 'follow_up' and effect.get('share', 1) != 0 and (effect.get('to') == c['response']['table']
                    or effect.get('from') == c['quote']['table'] and effect.get('to') == self.base.cfg['order']['table']):
                self.fail('disable independent quote/order/contact follow-up effects before enabling the funnel')
        attachment = c.get('attachments')
        if attachment is not None:
            required = {'core_families', 'paid_families', 'annual_hazard'}
            if not isinstance(attachment, dict) or not required <= set(attachment) or set(attachment) - (required | {'exposure_start'}):
                self.fail('attachments requires core_families, paid_families and annual_hazard; exposure_start is optional')
            if not isinstance(attachment.get('exposure_start', 'window'), str) or attachment.get('exposure_start', 'window') not in {'window', 'core_activation'}:
                self.fail('attachments.exposure_start must be window or core_activation')
            for field in ['core_families', 'paid_families']:
                if not isinstance(attachment[field], list) or not attachment[field] or any(not isinstance(v, str) or not v for v in attachment[field]):
                    self.fail('attachments.' + field + ' must be a nonempty string list')
            hazard = attachment['annual_hazard']
            if type(hazard) not in {int, float} or not math.isfinite(hazard) or not 0 <= hazard <= 10:
                self.fail('attachments.annual_hazard must be a finite rate between 0 and 10')
            if set(attachment['core_families']) & set(attachment['paid_families']):
                self.fail('core and supplementary families must be disjoint')

    def path(self, table, path, data, row=None):
        if not isinstance(path, str) or not path:
            self.fail('an explicit relationship path is required')
        for index, part in enumerate(path.split('.')):
            if part not in {col['name'] for col in self.tables[table]['columns']}:
                self.fail('unavailable relationship path ' + path)
            if index == len(path.split('.')) - 1:
                return table, part, row.get(part) if row is not None else None
            fks = [f for f in self.tables[table].get('foreign_keys', []) if f['columns'] == [part]]
            if len(fks) != 1:
                self.fail('relationship paths require unambiguous single-column foreign keys')
            fk = fks[0]
            if fk['references_columns'] != self.tables[fk['references_table']]['primary_key'] or len(fk['references_columns']) != 1:
                self.fail('relationship paths must reference single public primary keys')
            if data is not None:
                row = self.base.index(data, fk['references_table']).get(row.get(part)) if row else None
            table = fk['references_table']

    def party(self, data, owner):
        return self.path(self.base.customer['table'], self.cfg['party_path'], data, owner)[2]

    def party_interval(self, data, owner):
        party = self.base.index(data, self.party_table).get(self.party(data, owner))
        if party is None:
            self.fail('customer has no referenced public party record')
        columns = self.base.customer['columns']
        low = max(at(owner[columns['start']]), at(party.get('__start')) or datetime.min)
        high = min(at(owner.get(columns['end'])) or datetime.max,
                   at(party.get('__end')) or datetime.max)
        return low, high

    def party_available(self, data, owner, when):
        low, high = self.party_interval(data, owner)
        return low <= when < high

    def preserves(self, name, column, row):
        return self.enabled and column in row.get('__meta', {}).get('commercial_funnel_fields', [])

    protects = preserves

    def check_order(self, order):
        if self.enabled:
            positions = {name: index for index, name in enumerate(order)}
            if any(parent not in positions or child not in positions or positions[parent] >= positions[child] for child, parent in self.edges):
                self.fail('a required causal dependency was dropped from generation order')

    def emit(self, name, parent, when, identity, fields, end=None):
        self.expected[name][identity] = dict(fields)
        return {'__parent': parent, '__start': when, '__end': end, '__i': identity,
                '__preset': fields, '__records_addition': True, '__fixed_start': True,
                '__meta': {'commercial_funnel': identity, 'commercial_funnel_fields': list(fields)}}

    def attachment_intervals(self, data, offerings, low, high, families):
        """Publicly priced sale exposure, excluding gaps and ambiguous rates."""
        b, p = self.base, self.c['price']
        points = {low, high}
        candidates = [offer for offer in offerings.values() if b.family(data, offer) in families]
        for offer in candidates:
            start, end = b.offering['columns'].get('start'), b.offering['columns'].get('end')
            for value in [at(offer.get(start)) if start else offer.get('__start'),
                          at(offer.get(end)) if end else offer.get('__end')]:
                if value is not None and low < value < high:
                    points.add(value)
        identities = {offer[b.key(b.offering['table'])] for offer in candidates}
        for price in data[p['table']]:
            if price.get(p['offering']) in identities:
                for column in [p['start'], p['end']]:
                    value = at(price.get(column))
                    if value is not None and low < value < high:
                        points.add(value)
        boundaries = sorted(points);intervals = []
        for begin, end in zip(boundaries, boundaries[1:]):
            if any(b.alive_public(offer, b.offering['columns'].get('start'), b.offering['columns'].get('end'), begin)
                   and b.rate(data, offer[b.key(b.offering['table'])], begin) is not None for offer in candidates):
                if intervals and intervals[-1][1] == begin:
                    intervals[-1] = intervals[-1][0], end
                else:
                    intervals.append((begin, end))
        return intervals

    def attach(self, skeletons, data, anchor, source_admission=None):
        cfg = self.cfg.get('attachments')
        if not cfg:
            return skeletons
        b, c = self.base, self.base.cfg
        if anchor is None or anchor['references_table'] != b.customer['table']:
            self.fail('attachments require direct customer-anchored inventory')
        offerings = b.index(data, b.offering['table'])
        by_owner = defaultdict(list)
        for row in skeletons:
            owner = row.get('__parent')
            if owner is not None:
                by_owner[owner[b.key(b.customer['table'])]].append(row)
        result = list(skeletons)
        for owner_id in sorted(by_owner, key=str):
            rows = by_owner[owner_id];owner = rows[0]['__parent']
            # Existing supplementary holdings already satisfy this purchase opportunity.
            if any(b.family(data, offerings.get(row.get('__preset', {}).get(c['source']['offering']))) in cfg['paid_families'] for row in rows):
                continue
            core = [row for row in rows if b.family(data, offerings.get(row.get('__preset', {}).get(c['source']['offering']))) in cfg['core_families']]
            if not core:
                continue
            core.sort(key=lambda row: (row['__start'], str(row.get('__i'))))
            source = core[0]
            context = source_admission(source) if source_admission is not None else {
                'start': source['__start'], 'end': source.get('__end'), 'references': {}}
            if context is None:
                continue
            historical = cfg.get('exposure_start', 'window') == 'core_activation'
            low = context['start'] if historical else max(context['start'], self.world.start_ts)
            high = min(context['end'] or self.world.end_ts, self.world.end_ts)
            if high <= low or cfg['annual_hazard'] == 0:
                continue
            # Waiting time in exposure years, with a stable customer propensity.
            propensity = self.rng.lognormal(1, .6, 'funnel-attach-propensity', owner_id)
            u = max(1e-15, self.rng.uniform('funnel-attach-time', owner_id))
            waiting = timedelta(days=-math.log(u) * 365 / (cfg['annual_hazard'] * propensity))
            intervals = self.attachment_intervals(data, offerings, low, high, cfg['paid_families']) if historical else [(low, high)]
            when = None
            for begin, end in intervals:
                if waiting < end - begin:
                    when = begin + waiting
                    break
                waiting -= end - begin
            if when is None:
                continue
            eligible = [offer for offer in offerings.values() if b.family(data, offer) in cfg['paid_families']
                        and b.alive_public(offer, b.offering['columns'].get('start'), b.offering['columns'].get('end'), when)
                        and b.rate(data, offer[b.key(b.offering['table'])], when) is not None]
            if not eligible:
                continue
            chosen = self.rng.choice(sorted(eligible, key=lambda o: str(o[b.key(b.offering['table'])])), 'funnel-attach-offer', owner_id)
            identity = 'CF-P-' + token(owner_id, source['__i'], when.isoformat())
            preset = {**context['references'], b.key(c['source']['table']): identity,
                      c['source']['customer']: owner_id,
                      c['source']['offering']: chosen[b.key(b.offering['table'])], c['source']['start']: when,
                      c['source']['end']: context['end']}
            row = self.emit(c['source']['table'], owner, when, identity, preset, context['end'])
            row['__meta'].update(heavy=1, plan_history=None, commercial_attachment=True)
            self.attachment_expected[identity] = dict(preset)
            result.append(row)
        return result

    def plan(self, data):
        if self._planned:
            return
        b, c, cfg = self.base, self.base.cfg, self.cfg
        # Reuse the established activation/upgrade order identities and benefit eligibility.
        self.events = {key: dict(value) for key, value in b.plan_events(data).items()}
        h, s = c['history'], c['source']
        histories = defaultdict(list)
        for row in data[h['table']]:
            histories[row[h['source']]].append(row)
        offerings = b.index(data, b.offering['table'])
        paid_families = set(cfg.get('attachments', {}).get('paid_families', []))
        for source in sorted(data[s['table']], key=lambda r: str(r[b.key(s['table'])])):
            offer = offerings.get(source.get(s['offering']))
            if b.scoped(data, source) or b.family(data, offer) not in paid_families:
                continue
            owner = b.customer_of(data, source);when = at(source[s['start']])
            if owner is None or when > self.world.end_ts or not b.alive_public(owner, b.customer['columns']['start'], b.customer['columns']['end'], when):
                continue
            first = [row for row in histories[source[b.key(s['table'])]] if at(row[h['start']]) == when]
            if len(first) != 1 or b.rate(data, first[0][h['offering']], when) is None:
                continue
            identity = token('paid-attachment', source[b.key(s['table'])], when.isoformat())
            self.events[identity] = {'id': identity, 'source': source, 'owner': owner, 'history': first[0],
                'time': when, 'completed': when, 'created': when, 'old': None, 'new': first[0][h['offering']],
                'kind': 'attachment', 'end': at(source.get(s['end'])) or datetime.max,
                'order_id': 'CF-O-' + identity, 'item_id': 'CF-I-' + identity}
        for event in self.events.values():
            self.provenance[event['id']] = self.event_provenance(data, event)
            owner = event['owner']
            rate = b.rate(data, event['new'], event['time'])
            if (owner.get(b.segment) in cfg['quote_segments'] and rate is not None
                    and rate[2] in cfg['price_period_months']
                    and self.party_available(data, owner, event['created'])):
                self.quotes[event['order_id']] = 'CF-Q-' + event['id']
        self._planned = True

    def event_provenance(self, data, event):
        b, c = self.base, self.c
        return {'source': {col: event['source'].get(c['source'][col]) for col in ['customer', 'offering', 'start', 'end']},
                'history': {col: event['history'].get(c['history'][col]) for col in ['source', 'offering', 'start', 'end']},
                'owner': {col: event['owner'].get(b.customer['columns'][col]) for col in ['start', 'end', 'segment']},
                'rate': b.rate(data, event['new'], event['time']),
                'old_rate': b.rate(data, event['old'], event['time']) if event['old'] else None}

    def skips_start_order(self, effect, source, data):
        if not self.enabled or effect['from'] != self.base.cfg['source']['table']:
            return False
        self.plan(data)
        return any(e['kind'] == 'attachment' and e['source'] is source for e in self.events.values())

    def count(self, mean, *identity):
        # Inverse Poisson CDF with a bounded rate, no mutable RNG or recipient quotas.
        if mean <= 0:
            return 0
        chunks = max(1, math.ceil(mean / 20));rate = mean / chunks;count = 0
        for chunk in range(chunks):
            term = math.exp(-rate);total = term;u = self.rng.uniform('funnel-count', *identity, chunk);n = 0
            while u > total and n < 500:
                n += 1;term *= rate / n;total += term
            count += n
        return count

    def prepare(self, name, skeletons, data, anchor, source_admission=None):
        if not self.enabled:
            return skeletons
        c, cfg, b = self.c, self.cfg, self.base
        if name == c['source']['table']:
            return self.attach(skeletons, data, anchor, source_admission)
        if self.requests.enabled and name in {self.requests.service_order['table'], self.requests.service_item['table']}:
            return self.requests.prepare(name, skeletons, data)
        if name not in {cfg['quote']['table'], cfg['response']['table'], c['order']['table'], c['item']['table']}:
            return skeletons
        self.plan(data)
        if name == cfg['quote']['table']:
            return self.quote_rows(data)
        if name == cfg['response']['table']:
            return self.response_rows(data)
        if name == c['order']['table']:
            # Completed purchase rows must originate in actual source events.
            result = [row for row in skeletons if row.get('__meta', {}).get('commercial_event')
                      or row.get('__meta', {}).get('start_order_of')];o = c['order']
            for row in result:
                identity = row.get('__preset', {}).get(b.key(name))
                if identity in self.quotes:
                    row.setdefault('__preset', {})[cfg['order_quote']] = self.quotes[identity]
                    row['__preset'].update(self.quote_order_fields(data, self.quotes[identity]))
                    row.setdefault('__meta', {}).setdefault('commercial_funnel_fields', []).append(cfg['order_quote'])
                    self.expected[name][identity] = {cfg['order_quote']: self.quotes[identity]}
            for event in self.events.values():
                if event['kind'] != 'attachment':
                    continue
                fields = {**o.get('preset', {}), b.key(name): event['order_id'], o['customer']: event['owner'][b.key(b.customer['table'])],
                          o['created']: event['created'], o['completed']: event['completed'], o['status']: o.get('completed_value', 'completed'),
                          cfg['order_quote']: self.quotes.get(event['order_id'])}
                fields.update(self.quote_order_fields(data, self.quotes.get(event['order_id'])))
                result.append(self.emit(name, event['owner'], event['created'], event['order_id'], fields, event['completed']))
            return self.requests.prepare(name, result, data)
        i = c['item']
        result = [row for row in skeletons if i['source'] in row.get('__preset', {})
                  and i['order'] in row.get('__preset', {})]
        orders = b.index(data, c['order']['table'])
        for event in self.events.values():
            if event['kind'] != 'attachment':
                continue
            order = orders.get(event['order_id'])
            if order is None:
                self.fail('paid attachment lost its generated order')
            fields = {**i.get('preset', {}), b.key(name): event['item_id'], i['order']: event['order_id'],
                      i['source']: event['source'][b.key(c['source']['table'])], i['offering']: event['new'],
                      i['action']: i.get('add_value', 'add'), i['status']: i.get('completed_value', 'completed')}
            result.append(self.emit(name, order, event['time'], event['item_id'], fields, event['completed']))
        return self.requests.prepare(name, result, data)

    def quote_order_fields(self, data, quote_id):
        mapping = self.cfg.get('quote_order_fields', {})
        if not mapping or quote_id is None:
            return {}
        quote = self.base.index(data, self.cfg['quote']['table'])[quote_id]
        return {target: quote[source] for target, source in mapping.items()}

    def quote_rows(self, data):
        b, q, result = self.base, self.cfg['quote'], []
        name = q['table']
        def quote(owner, when, identity, amount, status, expires, one_time=0, proposed=None):
            party = self.party(data, owner)
            if party is None:
                self.fail('quote customer has no public party identity')
            fields = {**self.deals.empty_fields(), **(proposed or {}), b.key(name): identity, q['party']: party, q['created']: when,
                      q['expires']: expires.date(), q['status']: status,
                      q['monthly']: float(money(amount)), q['one_time']: float(money(one_time))}
            result.append(self.emit(name, None, when, identity, fields))
        for event in self.events.values():
            if event['order_id'] not in self.quotes:
                continue
            rate = b.rate(data, event['new'], event['time'])
            quote(event['owner'], event['created'], self.quotes[event['order_id']], rate[0] / Decimal(str(self.cfg['price_period_months'][rate[2]])), 'accepted',
                  event['completed'] + timedelta(days=self.cfg['quote_valid_days']))
        owners = b.index(data, b.customer['table'])
        for identity in sorted(owners, key=str):
            owner = owners[identity]
            if owner.get(b.segment) not in self.cfg['quote_segments']:
                continue
            low, high = self.party_interval(data, owner)
            low, high = max(low, self.world.start_ts), min(high, self.world.end_ts)
            if high <= low:
                continue
            n = self.count(self.cfg['quotes_per_customer_year'] * (high - low).total_seconds() / (365 * 86400), 'quote', identity)
            for index in range(n):
                when = low + (high-low) * self.rng.uniform('funnel-quote-time', identity, index)
                if self.deals.enabled and owner.get(b.segment) in self.deals.cfg['segments']:
                    proposal = self.deals.propose(data, owner, when, identity, index)
                    if proposal is None:
                        continue
                    expires = proposal['expires']
                    status = ('rejected' if self.rng.uniform('funnel-quote-decision', identity, index) < .5 else
                              'expired' if expires.date() < self.world.end_ts.date() else 'pending')
                    quote_id = 'CF-NQ-' + token(identity, index)
                    quote(owner, when, quote_id, proposal['monthly'], status, expires,
                          proposal['one_time'], proposal['fields'])
                    self.deals.remember(quote_id, owner, when, identity, index, proposal)
                    continue
                choices = [b.rate(data, offer[b.key(b.offering['table'])], when) for offer in sorted(data[b.offering['table']], key=lambda row: str(row[b.key(b.offering['table'])]))
                           if b.alive_public(offer, b.offering['columns'].get('start'), b.offering['columns'].get('end'), when)]
                choices = [rate for rate in choices if rate is not None and rate[2] in self.cfg['price_period_months']]
                if not choices:
                    continue
                rate = self.rng.choice(choices, 'funnel-quote-price', identity, index)
                expires = when + timedelta(days=self.cfg['quote_valid_days'])
                status = ('rejected' if self.rng.uniform('funnel-quote-decision', identity, index) < .5 else
                          'expired' if expires.date() < self.world.end_ts.date() else 'pending')
                quote(owner, when, 'CF-NQ-' + token(identity, index), rate[0] / Decimal(str(self.cfg['price_period_months'][rate[2]])), status, expires)
        return result

    def eligible_campaigns(self, data, owner, when, kinds):
        c = self.cfg['campaign'];b = self.base
        return [row for row in data[c['table']] if row.get(c['kind']) in kinds
                and at(row[c['start']]) <= when and (row.get(c['end']) is None or when < CommercialPromotions.end_at(row[c['end']]))
                and (row.get('__start') is None or at(row['__start']) <= when)
                and (row.get('__end') is None or when < at(row['__end']))
                and self.path(c['table'], c['segment_path'], data, row)[2] in {None, owner.get(b.segment)}]

    def response_rows(self, data):
        b, r, cfg = self.base, self.cfg['response'], self.cfg
        result = [];orders = b.index(data, self.c['order']['table']);items = b.index(data, self.c['item']['table'])
        def contact(owner, campaign, when, identity, states, order=None):
            party = self.party(data, owner)
            if party is None:
                self.fail('contact customer has no public party identity')
            for index, state in enumerate(states):
                key = 'CF-R-' + token(identity, state)
                fields = {b.key(r['table']): key, r['party']: party, r['customer']: owner[b.key(b.customer['table'])],
                          r['campaign']: campaign[b.key(cfg['campaign']['table'])], r['kind']: state,
                          r['order']: order if state == 'converted' else None, r['time']: when}
                result.append(self.emit(r['table'], None, when, key, fields))
        for event in self.events.values():
            o, i = self.c['order'], self.c['item'];order, item = orders.get(event['order_id']), items.get(event['item_id'])
            if (order is None or item is None or order.get(o['status']) != o.get('completed_value', 'completed')
                    or item.get(i['status']) != i.get('completed_value', 'completed')
                    or at(order[o['completed']]) != event['completed']
                    or b.rate(data, event['new'], event['time']) is None):
                continue
            if (event['completed'] < self.world.start_ts
                    or not self.party_available(data, event['owner'], event['created'])
                    or not self.party_available(data, event['owner'], event['completed'])
                    or self.rng.uniform('funnel-attribution', event['id']) >= cfg['attribution_probability']):
                continue
            first = min(at(source[self.c['source']['start']]) for source in data[self.c['source']['table']]
                        if source.get(self.c['source']['customer']) == event['source'][self.c['source']['customer']])
            kinds = ['acquisition'] if event['kind'] == 'activation' and event['time'] == first else ['upsell']
            if (event['kind'] in cfg.get('retention_purchase_kinds', [])
                    and event['created'] >= at(event['owner'][b.customer['columns']['start']]) + timedelta(days=cfg['new_customer_days'])):
                kinds.append('retention')
            choices = [campaign for campaign in self.eligible_campaigns(data, event['owner'], event['created'], kinds)
                       if campaign in self.eligible_campaigns(data, event['owner'], event['completed'], kinds)]
            if not choices:
                continue
            campaign = self.rng.choice(sorted(choices, key=lambda row: str(row[b.key(cfg['campaign']['table'])])), 'funnel-campaign', event['id'])
            # Accepted responses and a conversion exist only for a real completed priced purchase.
            contact(event['owner'], campaign, event['created'], event['id'], ['sent', 'opened', 'clicked', 'offer_accepted'])
            contact(event['owner'], campaign, event['completed'], event['id'], ['converted'], event['order_id'])
        for owner in sorted(data[b.customer['table']], key=lambda row: str(row[b.key(b.customer['table'])])):
            owner_id = owner[b.key(b.customer['table'])]
            low, high = self.party_interval(data, owner)
            low, high = max(low, self.world.start_ts), min(high, self.world.end_ts)
            if high <= low:
                continue
            # Stable propensities retain light/heavy recipients without a population quota.
            propensity = self.rng.lognormal(1, .7, 'funnel-contact-propensity', owner_id)
            n = self.count(cfg['contacts_per_customer_year'] * propensity * (high-low).total_seconds() / (365*86400), 'contact', owner_id)
            for index in range(n):
                when = low + (high-low) * self.rng.uniform('funnel-contact-time', owner_id, index)
                kinds = ['awareness', 'retention', 'upsell']
                if when <= at(owner[b.customer['columns']['start']]) + timedelta(days=cfg['new_customer_days']):
                    kinds.append('acquisition')
                choices = self.eligible_campaigns(data, owner, when, kinds)
                if not choices:
                    continue
                campaign = self.rng.choice(sorted(choices, key=lambda row: str(row[b.key(cfg['campaign']['table'])])), 'funnel-contact-campaign', owner_id, index)
                states = ['sent']
                if self.rng.uniform('funnel-engagement', owner_id, index) < cfg['engagement_probability']:
                    states.append('opened')
                    if self.rng.uniform('funnel-click', owner_id, index) < .5:
                        states.append('clicked')
                        if self.rng.uniform('funnel-decline', owner_id, index) < .5:
                            states.append('offer_declined')
                contact(owner, campaign, when, ('background', owner_id, index), states)
        return result

    def validate_readback(self, data):
        if not self.enabled:
            return
        b = self.base
        for name, expected in self.expected.items():
            rows = b.index(data, name)
            for identity, fields in expected.items():
                row = rows.get(identity)
                if row is None or any(row.get(column) != value for column, value in fields.items()):
                    different = [column for column, value in fields.items() if row is None or row.get(column) != value]
                    self.fail('final public ' + name + ' differs from its event-backed source at ' + str(identity) + ': ' + ', '.join(different))
        r, q, o, i = self.cfg['response'], self.cfg['quote'], self.c['order'], self.c['item']
        orders, items, quotes = [b.index(data, m['table']) for m in [o, i, q]]
        for event in self.events.values():
            if self.event_provenance(data, event) != self.provenance[event['id']]:
                self.fail('final purchase source, public history or price provenance changed')
            order, item = orders.get(event['order_id']), items.get(event['item_id'])
            if (order is None or item is None or order.get(o['customer']) != event['owner'][b.key(b.customer['table'])]
                    or item.get(i['order']) != event['order_id'] or item.get(i['source']) != event['source'][b.key(self.c['source']['table'])]
                    or item.get(i['offering']) != event['new'] or at(order.get(o['completed'])) != event['completed']
                    or order.get(o['status']) != o.get('completed_value', 'completed')
                    or item.get(i['status']) != i.get('completed_value', 'completed')
                    or item.get(i['action']) != (i.get('modify_value', 'modify') if event['kind'] == 'upgrade' else i.get('add_value', 'add'))):
                self.fail('final purchase lost its public event or ownership')
            quote_id = order.get(self.cfg['order_quote'])
            if quote_id is not None and (quote_id not in quotes or quotes[quote_id].get(q['status']) != 'accepted'
                    or quotes[quote_id].get(q['party']) != self.party(data, event['owner'])):
                self.fail('completed purchase lost its accepted party-matched quote')
        for row in data[r['table']]:
            if row.get(r['kind']) == 'converted':
                order = orders.get(row.get(r['order']))
                if order is None or order.get(o['status']) != o.get('completed_value', 'completed') or row.get(r['customer']) != order.get(o['customer']):
                    self.fail('conversion requires its completed customer-matched purchase')
        self.requests.validate_readback(data)
        self.deals.validate_readback(data)
