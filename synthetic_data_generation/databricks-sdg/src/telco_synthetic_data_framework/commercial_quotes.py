"""Opt-in, catalog-backed multi-unit proposals without purchase creation."""
from datetime import timedelta
from decimal import Decimal
import math

from .commercial_promotions import at, money


class ProposedDeals:
    FIELDS = {'offering', 'quantity', 'unit', 'unit_monthly', 'unit_one_time'}

    def __init__(self, funnel):
        self.funnel = funnel
        self.cfg = funnel.cfg.get('proposed_deals')
        self.enabled = self.cfg is not None
        self.expected, self.edges = {}, []
        if self.enabled:
            self.validate()

    def fail(self, message):
        self.funnel.fail('proposed_deals: ' + message)

    def column(self, table, name):
        result = next((c for c in self.funnel.tables.get(table, {}).get('columns', []) if c['name'] == name), None)
        if result is None:
            self.fail('unavailable column ' + str(table) + '.' + str(name))
        return result

    def path(self, table, path):
        f = self.funnel
        result = f.path(table, path, None)
        for part in path.split('.')[:-1]:
            fk = next(k for k in f.tables[table]['foreign_keys'] if k['columns'] == [part])
            table = fk['references_table']
            self.edges.append((f.cfg['quote']['table'], table))
        return result

    def validate(self):
        c, f = self.cfg, self.funnel
        b, q = f.base, f.cfg['quote']
        if not isinstance(c, dict) or set(c) != {'fields', 'offering_eligibility', 'segments', 'one_time_value'}:
            self.fail('requires fields, offering_eligibility, segments and one_time_value')
        fields = c['fields']
        if (not isinstance(fields, dict) or set(fields) != self.FIELDS or
                any(not isinstance(v, str) for v in fields.values()) or len(set(fields.values())) != len(fields)):
            self.fail('fields requires distinct offering, quantity, unit, unit_monthly and unit_one_time mappings')
        reserved = {b.key(q['table']), *(q[k] for k in q if k != 'table'), *f.cfg.get('quote_order_fields', {}).values()}
        for key, name in fields.items():
            col = self.column(q['table'], name)
            if name in reserved or not col.get('nullable', True):
                self.fail('proposal fields must be nullable and cannot replace existing quote fields')
            expected = 'string' if key in {'offering', 'unit'} else 'integer' if key == 'quantity' else 'numeric'
            kind = col['type']
            if (expected == 'string' and kind != 'string' or expected == 'integer' and kind not in {'int', 'bigint'} or
                    expected == 'numeric' and kind not in {'int', 'bigint', 'float', 'double'} and not kind.startswith('decimal(')):
                self.fail('incompatible proposal field type: ' + name)
        if not any(k['columns'] == [fields['offering']] and k['references_table'] == b.offering['table'] and
                   k['references_columns'] == f.tables[b.offering['table']]['primary_key']
                   for k in f.tables[q['table']].get('foreign_keys', [])):
            self.fail('offering field requires the catalog public primary-key foreign key')
        scope = c['offering_eligibility']
        if not isinstance(scope, dict) or set(scope) != {'start', 'end', 'where', 'customer_match'}:
            self.fail('offering_eligibility requires public start/end, where and customer_match mappings')
        for key, role in [('start', 'start_time'), ('end', 'end_time')]:
            col = self.column(b.offering['table'], scope[key])
            if col['type'] not in {'date', 'timestamp'} or col.get('role') != role:
                self.fail('offering eligibility requires mapped public lifecycle dates')
        if not isinstance(scope['where'], dict) or not isinstance(scope['customer_match'], dict):
            self.fail('offering eligibility filters and customer matches must be objects')
        for path, values in scope['where'].items():
            self.path(b.offering['table'], path)
            if (not isinstance(values, list) or not values or
                    any(v is not None and (type(v) not in {str, bool, int, float} or
                        type(v) in {int, float} and not math.isfinite(v)) for v in values)):
                self.fail('offering where filters require nonempty scalar value lists')
        for customer_path, offering_path in scope['customer_match'].items():
            ct, cc, _ = self.path(b.customer['table'], customer_path)
            ot, oc, _ = self.path(b.offering['table'], offering_path)
            if self.column(ct, cc)['type'] != self.column(ot, oc)['type']:
                self.fail('customer and offering match paths require the same type')
        self.path(b.offering['table'], b.cfg['family_path'])
        self.edges.append((q['table'], b.offering['table']))
        if not isinstance(c['one_time_value'], str) or not c['one_time_value']:
            self.fail('one_time_value requires a nonempty public price-kind label')
        if c['one_time_value'] == b.cfg['price'].get('recurring_value', 'recurring'):
            self.fail('one_time_value must differ from the recurring price-kind label')
        segments = c['segments']
        if not isinstance(segments, dict) or not segments or set(segments) - set(f.cfg['quote_segments']):
            self.fail('segments must map assisted quote segments')
        for segment, rules in segments.items():
            if not isinstance(rules, dict) or set(rules) != {'valid_days', 'deals'}:
                self.fail('segment rules require valid_days and deals')
            days = rules['valid_days']
            if (not isinstance(days, list) or len(days) != 2 or
                    any(type(v) is not int for v in days) or not 1 <= days[0] <= days[1] <= 365):
                self.fail('valid_days requires ordered integer bounds between 1 and 365')
            if not isinstance(rules['deals'], list) or not rules['deals']:
                self.fail('deals requires a nonempty list')
            for deal in rules['deals']:
                if not isinstance(deal, dict) or set(deal) != {'families', 'quantity', 'unit', 'weight'}:
                    self.fail('each deal requires families, quantity, unit and weight')
                if (not isinstance(deal['families'], list) or not deal['families'] or
                        any(not isinstance(v, str) or not v for v in deal['families'])):
                    self.fail('deal families require nonempty string labels')
                quantity = deal['quantity']
                if (not isinstance(quantity, list) or len(quantity) != 2 or
                        any(type(v) is not int for v in quantity) or not 1 <= quantity[0] <= quantity[1] <= 1000000):
                    self.fail('quantity requires ordered positive integer bounds up to 1000000')
                unit = self.column(q['table'], fields['unit'])
                if (not isinstance(deal['unit'], str) or not deal['unit'] or
                        unit.get('allowed_values') and deal['unit'] not in unit['allowed_values']):
                    self.fail('deal unit must be a supported public quantity-unit label')
                weight = deal['weight']
                if type(weight) not in {int, float} or not math.isfinite(weight) or weight <= 0:
                    self.fail('deal weight must be finite and positive')

    def empty_fields(self):
        return {name: None for name in self.cfg['fields'].values()} if self.enabled else {}

    def eligible(self, data, owner, offer, when):
        f, b, scope = self.funnel, self.funnel.base, self.cfg['offering_eligibility']
        if not b.alive_public(offer, scope['start'], scope['end'], when):
            return False
        if any(f.path(b.offering['table'], path, data, offer)[2] not in values for path, values in scope['where'].items()):
            return False
        for customer_path, offering_path in scope['customer_match'].items():
            target = f.path(b.offering['table'], offering_path, data, offer)[2]
            if target is not None and target != f.path(b.customer['table'], customer_path, data, owner)[2]:
                return False
        return True

    def prices(self, data, offering, when):
        f, b = self.funnel, self.funnel.base
        recurring = b.rate(data, offering, when)
        if recurring is None or recurring[2] not in f.cfg['price_period_months']:
            return None
        p = b.cfg['price']
        choices = [r for r in data[p['table']] if r.get(p['offering']) == offering and
                   r.get(p['kind']) == self.cfg['one_time_value'] and
                   at(r.get(p['start'])) is not None and at(r[p['start']]) <= when and
                   (r.get(p['end']) is None or when < at(r[p['end']]))]
        one_time = Decimal('0')
        if choices:
            latest = max(at(r[p['start']]) for r in choices)
            choices = [r for r in choices if at(r[p['start']]) == latest]
            if len(choices) != 1:
                return None
            price = choices[0]
            value = price.get(p['amount'])
            if (type(value) not in {int, float, Decimal} or not math.isfinite(float(value)) or value < 0 or
                    price.get(p['currency']) != recurring[1]):
                return None
            one_time = Decimal(str(value))
        return money(recurring[0] / Decimal(str(f.cfg['price_period_months'][recurring[2]]))), money(one_time)

    def propose(self, data, owner, when, identity, index):
        f, b = self.funnel, self.funnel.base
        rules = self.cfg['segments'].get(owner.get(b.segment))
        if rules is None:
            return None
        offers = sorted(data[b.offering['table']], key=lambda r: str(r[b.key(b.offering['table'])]))
        choices = []
        for di, deal in enumerate(rules['deals']):
            eligible = []
            for offer in offers:
                oid = offer[b.key(b.offering['table'])]
                if b.family(data, offer) not in deal['families'] or not self.eligible(data, owner, offer, when):
                    continue
                prices = self.prices(data, oid, when)
                if prices is not None:
                    eligible.append((oid, prices))
            if eligible:
                choices.append((di, deal, eligible))
        if not choices:
            return None
        di, deal, offers = f.rng.choice(choices, 'proposed-deal-kind', identity, index,
                                       weights=[choice[1]['weight'] for choice in choices])
        offering, (monthly, one_time) = f.rng.choice(offers, 'proposed-deal-offer', identity, index, di)
        quantity = f.rng.integer(*deal['quantity'], 'proposed-deal-quantity', identity, index, di)
        days = f.rng.integer(*rules['valid_days'], 'proposed-deal-validity', identity, index)
        fields = {self.cfg['fields'][key]: value for key, value in {
            'offering': offering, 'quantity': quantity, 'unit': deal['unit'],
            'unit_monthly': float(monthly), 'unit_one_time': float(one_time)}.items()}
        return {'fields': fields, 'monthly': monthly * quantity, 'one_time': one_time * quantity,
                'expires': when + timedelta(days=days)}

    def remember(self, quote_id, owner, when, identity, index, proposal):
        self.expected[quote_id] = {'owner': owner[self.funnel.base.key(self.funnel.base.customer['table'])],
                                   'time': when, 'identity': identity, 'index': index, 'proposal': proposal}

    def validate_readback(self, data):
        if not self.enabled:
            return
        f, b = self.funnel, self.funnel.base
        for quote_id, evidence in self.expected.items():
            owner = b.index(data, b.customer['table']).get(evidence['owner'])
            proposal = evidence['proposal']
            fields = self.cfg['fields']
            offer = b.index(data, b.offering['table']).get(proposal['fields'][fields['offering']])
            if (owner is None or offer is None or not f.party_available(data, owner, evidence['time']) or
                    not self.eligible(data, owner, offer, evidence['time']) or
                    self.propose(data, owner, evidence['time'], evidence['identity'], evidence['index']) != proposal):
                self.fail('final proposal lost its eligible customer, offering or public price evidence: ' + quote_id)
