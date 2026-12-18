"""Mapped cash receipts, applications and bill balances from one private plan."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from math import isfinite


def instant(value):
    return datetime.combine(value, time()) if isinstance(value, date) and not isinstance(value, datetime) else value


def cents(value):
    return int((Decimal(str(value)) * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


class BillCashflow:
    """Optional mapped generation for normalized bill/application/payment schemas.

    All generated references follow declared keys. Unmapped optional payment
    relationships remain unknown. No account identity is inferred from its name.
    """
    def __init__(self, spec, binding, world, rng):
        self.cfg = (binding or {}).get('bill_cashflow')
        self.tables = {t['name']: t for t in spec['tables']}
        self.world, self.rng = world, rng
        self.edges, self.outputs, self.expected, self.plans = [], set(), {}, []
        if self.cfg is None:
            return
        cfg = self.cfg
        required = {'bill': {'table', 'account', 'issued', 'due', 'net', 'total', 'remaining', 'state', 'method', 'paid', 'partial', 'unpaid'},
                    'payment': {'table', 'time', 'status', 'completed', 'amount', 'tax', 'total', 'method'},
                    'application': {'table', 'payment', 'amount'},
                    'allocation': {'table', 'bill', 'application'}, 'method': {'table'}}
        required_fields = set(required) | {'policy', 'ownership'}
        if (not isinstance(cfg, dict) or not required_fields <= set(cfg)
                or set(cfg) - set(required) - {'policy', 'ownership', 'payer_signal'}):
            raise ValueError('bill_cashflow requires bill, payment, application, allocation, method and policy mappings')
        owner = cfg['ownership']
        fields = {'bill_links', 'bill_account', 'bill_party', 'account_links', 'account', 'account_party', 'payment_account'}
        if not isinstance(owner, dict) or set(owner) != fields:
            raise ValueError('bill_cashflow requires explicit account ownership bridges')
        if any(not isinstance(v, str) or not v for v in owner.values()) or any(owner[k] not in self.tables for k in ('bill_links', 'account_links')):
            raise ValueError('bill_cashflow has invalid ownership tables')
        for group, keys in required.items():
            mapping = cfg[group]
            if not isinstance(mapping, dict) or set(mapping) != keys or any(not isinstance(v, str) or not v for v in mapping.values()):
                raise ValueError('bill_cashflow has invalid ' + group + ' mappings')
            if mapping['table'] not in self.tables or len(self.tables[mapping['table']].get('primary_key', [])) != 1 and group != 'allocation':
                raise ValueError('bill_cashflow requires declared tables and single-column entity keys')
        if len({cfg[g]['table'] for g in required}) != len(required):
            raise ValueError('bill_cashflow tables must be distinct')
        self.outputs = {cfg[g]['table'] for g in ('payment', 'application', 'allocation')}
        if any(c.get('table') in self.outputs for c in (binding or {}).get('concepts', {}).values()) or any(c.get('table') in self.outputs for c in (binding or {}).get('behaviors', [])):
            raise ValueError('bill_cashflow cannot share an output producer')
        for group in ('bill', 'payment', 'application', 'allocation'):
            columns = {c['name']: c for c in self.tables[cfg[group]['table']]['columns']}
            semantic_values = {'paid', 'partial', 'unpaid', 'completed'}
            for semantic, name in cfg[group].items():
                if semantic not in {'table'} | semantic_values and name not in columns:
                    raise ValueError('bill_cashflow maps an unknown column: ' + group + '.' + semantic)
            mapped = [v for k, v in cfg[group].items() if k not in {'table'} | semantic_values]
            if len(mapped) != len(set(mapped)):
                raise ValueError('bill_cashflow mapped columns must be distinct within each table')
        for group, fields in [('bill', ['issued', 'due']), ('payment', ['time'])]:
            for field in fields:
                if self.column(group, field)['type'] != 'timestamp':
                    raise ValueError('bill_cashflow dates require TIMESTAMP columns')
        for group, fields in [('bill', ['net', 'total', 'remaining']), ('payment', ['amount', 'tax', 'total']), ('application', ['amount'])]:
            for field in fields:
                typ = self.column(group, field)['type']
                if typ != 'double' and not typ.startswith('decimal'):
                    raise ValueError('bill_cashflow money requires decimal or double columns')
        for group, field, values in [('bill', 'state', ['paid', 'partial', 'unpaid']), ('payment', 'status', ['completed'])]:
            allowed = self.column(group, field).get('allowed_values', [])
            if any(cfg[group][key] not in allowed for key in values):
                raise ValueError('bill_cashflow states must select declared values')
        for group, field, target in [('bill', 'method', 'method'), ('payment', 'method', 'method'),
                                      ('application', 'payment', 'payment'), ('allocation', 'bill', 'bill'),
                                      ('allocation', 'application', 'application')]:
            self.require_fk(group, field, target)
        for group in ('payment', 'application', 'allocation'):
            mapped = set(cfg[group].values())
            if group == 'payment':
                mapped.add(cfg['ownership'].get('payment_account'))
            for fk in self.tables[cfg[group]['table']].get('foreign_keys', []):
                if not set(fk['columns']) <= mapped and any(not next(c for c in self.tables[cfg[group]['table']]['columns'] if c['name'] == col).get('nullable', True) for col in fk['columns']):
                    raise ValueError('bill_cashflow requires an explicit mapping for every required reference')
            calculated = {c['column'] for c in (binding or {}).get('row_calculations', {}).get(cfg[group]['table'], [])}
            if calculated & mapped:
                raise ValueError('bill_cashflow cannot share calculated output fields')
        def target(table, column):
            links = [f for f in self.tables[table].get('foreign_keys', []) if f['columns'] == [column]]
            if len(links) != 1:
                raise ValueError('bill_cashflow ownership requires single declared reference')
            return links[0]['references_table'], links[0]['references_columns']
        if target(owner['bill_links'], owner['bill_account']) != target(cfg['bill']['table'], cfg['bill']['account']):
            raise ValueError('bill_cashflow bill ownership key mismatch')
        if target(owner['account_links'], owner['account']) != target(cfg['payment']['table'], owner['payment_account']):
            raise ValueError('bill_cashflow payment ownership key mismatch')
        if target(owner['bill_links'], owner['bill_party']) != target(owner['account_links'], owner['account_party']):
            raise ValueError('bill_cashflow party ownership key mismatch')
        policy = cfg['policy']
        if not isinstance(policy, dict) or set(policy) != {'on_time_share', 'late_share', 'partial_share', 'partial_balance_share', 'on_time_days', 'late_days'}:
            raise ValueError('bill_cashflow has invalid policy fields')
        for key in ('on_time_share', 'late_share', 'partial_share', 'partial_balance_share'):
            value = policy[key]
            if type(value) not in {int, float} or not isfinite(value) or not 0 <= value <= 1:
                raise ValueError('bill_cashflow shares must be finite fractions')
        if policy['on_time_share'] + policy['late_share'] > 1 or not 0 < policy['partial_balance_share'] < 1:
            raise ValueError('bill_cashflow has invalid payer or partial-balance shares')
        for key in ('on_time_days', 'late_days'):
            bounds = policy[key]
            if not isinstance(bounds, list) or len(bounds) != 2 or any(type(v) is not int or v < 0 for v in bounds) or bounds[0] > bounds[1] or key == 'late_days' and bounds[0] < 1:
                raise ValueError('bill_cashflow delays require ordered whole days; late delays must be positive')
        bill, payment, app, alloc, method = (cfg[g]['table'] for g in ('bill', 'payment', 'application', 'allocation', 'method'))
        self.edges = [(bill, owner['bill_links']), (bill, owner['account_links']), (bill, method), (payment, bill), (payment, method), (app, payment), (alloc, app), (alloc, bill)]
        from .cashflow_signal import CashflowSignal
        self.signal = CashflowSignal(self.tables, cfg, binding)
        self.edges.extend(self.signal.edges)
        # Every ordinary bill consumer sees balances from the private cash plan.
        self.expected = defaultdict(dict)

    def column(self, group, field):
        return next(c for c in self.tables[self.cfg[group]['table']]['columns'] if c['name'] == self.cfg[group][field])

    def key(self, group):
        return self.tables[self.cfg[group]['table']]['primary_key'][0]

    def require_fk(self, group, field, target):
        if not any(fk['columns'] == [self.cfg[group][field]] and fk['references_table'] == self.cfg[target]['table'] and fk['references_columns'] == [self.key(target)] for fk in self.tables[self.cfg[group]['table']].get('foreign_keys', [])):
            raise ValueError('bill_cashflow requires the declared ' + group + '.' + field + ' reference')

    def check_order(self, order):
        positions = {name: i for i, name in enumerate(order)}
        if any(positions[child] <= positions[parent] for child, parent in self.edges):
            raise ValueError('bill_cashflow dependency order cannot be satisfied')

    def handles(self, name):
        return name in self.outputs

    def _money(self, group, field, amount):
        from .generate import _cast
        return _cast(self.column(group, field), Decimal(amount) / 100)

    def prepare(self, name, data):
        if self.cfg is None or name != self.cfg['bill']['table']:
            return
        cfg, rng = self.cfg, self.rng
        policies = self.signal.policies(data)
        methods = sorted(data[cfg['method']['table']], key=lambda r: str(r[self.key('method')]))
        owner = cfg['ownership']
        parties, accounts = defaultdict(set), defaultdict(set)
        for row in data[owner['bill_links']]:
            parties[row[owner['bill_account']]].add(row[owner['bill_party']])
        for row in data[owner['account_links']]:
            accounts[row[owner['account_party']]].add(row[owner['account']])
        for bill in data[name]:
            identity = bill[self.key('bill')]
            issued, due = instant(bill.get(cfg['bill']['issued'])), instant(bill.get(cfg['bill']['due']))
            if not isinstance(issued, datetime) or not isinstance(due, datetime) or due < issued:
                raise ValueError('bill_cashflow requires actual ordered issue and due dates')
            gross, net = cents(bill[cfg['bill']['total']]), cents(bill[cfg['bill']['net']])
            if gross < 0 or net < 0 or net > gross:
                raise ValueError('bill_cashflow requires nonnegative net and gross bill values')
            account = bill.get(cfg['bill']['account'])
            policy = {**cfg['policy'], **policies.get(account, {})}
            candidates_accounts = sorted({a for party in parties[account] for a in accounts[party]}, key=str)
            if not candidates_accounts:
                raise ValueError('bill_cashflow has no declared owner-matched payment account')
            payment_account = rng.choice(candidates_accounts, 'bill_cashflow', identity, 'owner')
            profile = rng.uniform('bill_cashflow', name, str(account if account is not None else identity), 'profile')
            paid_at = None
            if profile < policy['on_time_share']:
                days = rng.integer(*policy['on_time_days'], 'bill_cashflow', identity, 'lag')
                paid_at = min(due, issued + timedelta(days=days))
            elif profile < policy['on_time_share'] + policy['late_share']:
                paid_at = due + timedelta(days=rng.integer(*policy['late_days'], 'bill_cashflow', identity, 'lag'))
            if paid_at is not None and paid_at > self.world.end_ts:
                paid_at = None
            partial = paid_at is not None and rng.uniform('bill_cashflow', identity, 'partial') < policy['partial_share']
            balance = cents(Decimal(gross) / 100 * Decimal(str(policy['partial_balance_share']))) if partial else (0 if paid_at is not None else gross)
            receipt = gross - balance
            if receipt == 0:
                paid_at = None
            at = paid_at or issued
            candidates = [m for m in methods if m['__start'] <= issued and (m.get('__end') is None or at < m['__end'])]
            if not candidates:
                raise ValueError('bill_cashflow requires an effective payment method')
            method = candidates[rng.integer(0, len(candidates)-1, 'bill_cashflow', identity, 'method')][self.key('method')]
            state = cfg['bill']['partial' if 0 < balance < gross else 'paid' if balance == 0 else 'unpaid']
            bill[cfg['bill']['method']] = method
            bill[cfg['bill']['remaining']] = self._money('bill', 'remaining', balance)
            bill[cfg['bill']['state']] = state
            expected = {cfg['bill'][k]: bill[cfg['bill'][k]] for k in ('net', 'total', 'remaining', 'state', 'method', 'issued', 'due')}
            self.expected[name][identity] = expected
            if paid_at is not None:
                receipt_net = min(receipt, int((Decimal(receipt) * net / gross).quantize(Decimal('1'), rounding=ROUND_HALF_UP)))
                self.plans.append({'bill': identity, 'time': paid_at, 'gross': receipt, 'net': receipt_net,
                                   'tax': receipt-receipt_net, 'method': method, 'account': payment_account})

    def skeletons(self, name, data):
        if not self.handles(name):
            return None
        cfg, out = self.cfg, []
        group = next(g for g in ('payment', 'application', 'allocation') if cfg[g]['table'] == name)
        previous = {} if group == 'payment' else {r['__meta']['bill_cashflow']['bill']: r for r in data[cfg['payment' if group == 'application' else 'application']['table']]}
        bills = {r[self.key('bill')]: r for r in data[cfg['bill']['table']]}
        for plan in self.plans:
            at, identity = plan['time'], plan['bill']
            preset = {col: None for fk in self.tables[name].get('foreign_keys', []) for col in fk['columns']}
            if group == 'payment':
                preset.update({cfg['payment']['time']: at, cfg['payment']['status']: cfg['payment']['completed'],
                               cfg['payment']['method']: plan['method'], cfg['ownership']['payment_account']: plan['account']})
                for field, amount in [('amount', 'net'), ('tax', 'tax'), ('total', 'gross')]:
                    preset[cfg['payment'][field]] = self._money('payment', field, plan[amount])
                parent = None
            elif group == 'application':
                parent = previous[identity]
                preset.update({cfg['application']['payment']: parent[self.key('payment')],
                               cfg['application']['amount']: self._money('application', 'amount', plan['gross'])})
            else:
                parent = bills[identity]
                preset.update({cfg['allocation']['bill']: identity,
                               cfg['allocation']['application']: previous[identity][self.key('application')]})
            out.append({'__parent': None, '__start': at, '__end': None, '__i': 'cash.'+str(identity),
                        '__preset': preset, '__meta': {'bill_cashflow': dict(plan)}})
        return out

    def capture(self, name, data):
        if self.handles(name):
            table = self.tables[name]
            columns = [c['name'] for c in table['columns']]
            cfg = self.cfg
            plans = {plan['bill']:plan for plan in self.plans}
            group = next(g for g in ('payment', 'application', 'allocation') if cfg[g]['table'] == name)
            previous = {}
            if group != 'payment':
                parent_group = 'payment' if group == 'application' else 'application'
                previous = {r['__meta']['bill_cashflow']['bill']:r[self.key(parent_group)]
                            for r in data[cfg[parent_group]['table']]}
            for row in data[name]:
                plan = row.get('__meta', {}).get('bill_cashflow')
                if not isinstance(plan,dict) or plans.get(plan.get('bill')) != plan:
                    raise ValueError('bill_cashflow output has no original cash plan: ' + name)
                if group == 'payment':
                    intended = {cfg[group]['time']:plan['time'], cfg[group]['status']:cfg[group]['completed'],
                                cfg[group]['method']:plan['method'], cfg['ownership']['payment_account']:plan['account']}
                    intended.update({cfg[group][field]:self._money(group,field,plan[amount])
                                     for field,amount in [('amount','net'),('tax','tax'),('total','gross')]})
                elif group == 'application':
                    intended = {cfg[group]['payment']:previous[plan['bill']],
                                cfg[group]['amount']:self._money(group,'amount',plan['gross'])}
                else:
                    intended = {cfg[group]['bill']:plan['bill'], cfg[group]['application']:previous[plan['bill']]}
                if any(row.get(column) != value for column,value in intended.items()):
                    raise ValueError('bill_cashflow generated values differ from the cash plan: ' + name)
                key = tuple(row[c] for c in table['primary_key'])
                self.expected[name][key] = {c: row.get(c) for c in columns}

    def validate(self, data):
        if self.cfg is None:
            return
        for name, expected in self.expected.items():
            keys = self.tables[name]['primary_key']
            actual = {(r[keys[0]] if name == self.cfg['bill']['table'] else tuple(r[k] for k in keys)): r for r in data[name]}
            if set(actual) != set(expected) or len(actual) != len(data[name]):
                raise ValueError('bill_cashflow output membership changed: ' + name)
            for key, fields in expected.items():
                if any(actual[key].get(column) != value for column, value in fields.items()):
                    raise ValueError('bill_cashflow planned values changed: ' + name)
        cfg = self.cfg
        if any(len(data[cfg[g]['table']]) != len(self.plans) for g in ('payment', 'application', 'allocation')):
            raise ValueError('bill_cashflow receipt, application and allocation counts differ')
        self.signal.validate(data)
