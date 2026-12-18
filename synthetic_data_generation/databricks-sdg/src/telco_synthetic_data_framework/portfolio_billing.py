"""Monthly mapped portfolio charges through declared account ownership."""
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
import json
from math import isfinite

from .bill_cashflow import cents, instant


class PortfolioBilling:
    """Optional monthly bills and product lines sharing one immutable charge plan."""
    def __init__(self, spec, binding, world, rng, cashflow):
        self.cfg = (binding or {}).get('portfolio_billing')
        self.tables = {t['name']: t for t in spec['tables']}
        self.world, self.rng, self.cash = world, rng, cashflow
        self.edges, self.expected, self.plans = [], {}, {}
        if self.cfg is None:
            return
        cfg = self.cfg
        if not cashflow.cfg:
            self.fail('requires bill_cashflow ownership and payment mappings')
        if not isinstance(cfg, dict) or set(cfg) != {'product', 'price', 'line', 'bill_period', 'tax_rate'}:
            self.fail('requires product, price, line, bill_period and tax_rate')
        requirements = {
            'product': {'table', 'account'},
            'price': {'links', 'product', 'amount_path'},
            'line': {'table', 'bill', 'account', 'product', 'time', 'net', 'total', 'billed', 'period'}}
        for group, keys in requirements.items():
            optional = {'start', 'end'} if group == 'product' else set()
            if not isinstance(cfg[group], dict) or not keys <= set(cfg[group]) <= keys | optional or any(not isinstance(v, str) or not v for v in cfg[group].values()):
                self.fail('invalid ' + group + ' mapping')
        product, price, line = cfg['product'], cfg['price'], cfg['line']
        self.bill = cashflow.cfg['bill']
        self.owner = cashflow.cfg['ownership']
        self.bill_table, self.line_table = self.bill['table'], line['table']
        for name in (product['table'], price['links'], line['table']):
            if name not in self.tables:
                self.fail('unknown mapped table')
        for boundary in ('start', 'end'):
            if boundary in product and self.column(product['table'], product[boundary])['type'] not in {'date', 'timestamp'}:
                self.fail('product lifetime boundaries require DATE or TIMESTAMP')
        for name in (self.bill_table, product['table'], line['table']):
            if len(self.tables[name].get('primary_key', [])) != 1:
                self.fail('requires single-column entity keys')
        if len({self.bill_table, product['table'], price['links'], line['table']}) != 4:
            self.fail('bill, product, price association and line tables must differ')
        if type(cfg['tax_rate']) not in {int, float} or not isfinite(cfg['tax_rate']) or not 0 <= cfg['tax_rate'] <= 1:
            self.fail('tax_rate must be a finite fraction')
        owner_account = self.target(self.owner['account_links'], self.owner['account'])
        if self.target(product['table'], product['account']) != owner_account:
            self.fail('product account must retain the declared inventory-account identity')
        if self.target(price['links'], price['product']) != (product['table'], self.key(product['table'])):
            self.fail('price association must reference the mapped product key')
        for field, name, key in [
                ('bill', self.bill_table, self.key(self.bill_table)),
                ('product', product['table'], self.key(product['table'])),
                ('account', *self.target(self.bill_table, self.bill['account']))]:
            if self.target(line['table'], line[field]) != (name, key):
                self.fail('line ' + field + ' key mismatch')
        self.price_tables, terminal = self.path(price['links'], price['amount_path'])
        self.money_column(terminal)
        for field in ('net', 'total'):
            self.money_column(self.column(line['table'], line[field]))
        if self.column(line['table'], line['time'])['type'] != 'timestamp':
            self.fail('line time must be TIMESTAMP')
        if self.column(line['table'], line['billed'])['type'] != 'boolean':
            self.fail('line billed flag must be BOOLEAN')
        for table, column in [(self.bill_table, cfg['bill_period']), (line['table'], line['period'])]:
            if self.column(table, column)['type'] != 'string':
                self.fail('period outputs must be strings')
        if len(set(line.values()) - {line['table']}) != len(line) - 1:
            self.fail('line output columns must be distinct')
        self.outputs = {self.bill_table, self.line_table}
        for behavior in (binding or {}).get('behaviors', []):
            if behavior.get('table') in self.outputs:
                self.fail('cannot share an output producer')
        if any(c.get('table') in self.outputs for c in (binding or {}).get('concepts', {}).values()):
            self.fail('cannot share an output producer')
        assigned = {
            self.bill_table: {self.bill[k] for k in ['account', 'issued', 'net', 'total']} | {cfg['bill_period']},
            self.line_table: set(line.values()) - {line['table']}}
        for table, fields in assigned.items():
            if fields & set(self.tables[table]['primary_key']):
                self.fail('cannot assign primary keys')
            if any(c['column'] in fields for c in (binding or {}).get('row_calculations', {}).get(table, [])):
                self.fail('cannot share calculated output fields')
            for fk in self.tables[table].get('foreign_keys', []):
                if not set(fk['columns']) <= fields and any(not self.column(table, c).get('nullable', True) for c in fk['columns']):
                    self.fail('requires mappings for all required references')
        dependencies = {product['table'], price['links'], *self.price_tables,
                        self.owner['bill_links'], self.owner['account_links']}
        self.edges = [(self.bill_table, name) for name in dependencies]
        self.edges += [(self.line_table, self.bill_table)]

    @staticmethod
    def fail(message):
        raise ValueError('portfolio_billing: ' + message)

    def key(self, name):
        return self.tables[name]['primary_key'][0]

    def column(self, name, column):
        columns = [c for c in self.tables.get(name, {}).get('columns', []) if c['name'] == column]
        if len(columns) != 1:
            self.fail('unknown column ' + name + '.' + str(column))
        return columns[0]

    def target(self, name, column):
        fks = [f for f in self.tables.get(name, {}).get('foreign_keys', []) if f['columns'] == [column]]
        if len(fks) != 1 or fks[0]['references_columns'] != self.tables.get(fks[0]['references_table'], {}).get('primary_key') or len(fks[0]['references_columns']) != 1:
            self.fail('requires declared single-column primary-key references')
        return fks[0]['references_table'], fks[0]['references_columns'][0]

    def path(self, name, path):
        parts, names = path.split('.'), []
        for column in parts[:-1]:
            name, _ = self.target(name, column)
            names.append(name)
        return names, self.column(name, parts[-1])

    def money_column(self, column):
        if column['type'] != 'double' and not column['type'].startswith('decimal'):
            self.fail('charge values require DECIMAL or DOUBLE')

    def check_order(self, order):
        if self.cfg is None:
            return
        positions = {name: i for i, name in enumerate(order)}
        if any(positions[c] <= positions[p] for c, p in self.edges):
            self.fail('mapped dependencies must precede bill generation')

    def live(self, row, at):
        return row['__start'] <= at and (row.get('__end') is None or at < row['__end'])

    def product_live(self, row, at):
        product = self.cfg['product']
        if not self.live(row, at):
            return False
        if 'start' in product:
            start = row.get(product['start'])
            if start is None or instant(start) > at:
                return False
        return 'end' not in product or row.get(product['end']) is None or at < instant(row[product['end']])

    def period(self, start):
        end = datetime(start.year + (start.month == 12), start.month % 12 + 1, 1)
        return end, json.dumps({'startDateTime': start.isoformat() + 'Z',
                               'endDateTime': (end - timedelta(seconds=1)).isoformat() + 'Z'}, separators=(',', ':'))

    def value(self, name, row, path, indexes):
        for column in path.split('.')[:-1]:
            name, key = self.target(name, column)
            row = indexes[name].get(row.get(column), {})
        return row.get(path.split('.')[-1])

    def skeletons(self, name, data):
        if self.cfg is None or name not in self.outputs:
            return None
        if name == self.bill_table:
            return self.bill_skeletons(data)
        return self.line_skeletons(data)

    def bill_skeletons(self, data):
        from .generate import _cast
        cfg, own = self.cfg, self.owner
        product = cfg['product']; price = cfg['price']
        parties, accounts = defaultdict(set), defaultdict(set)
        for row in data[own['bill_links']]:
            parties[row[own['bill_account']]].add(row[own['bill_party']])
        for row in data[own['account_links']]:
            accounts[row[own['account_party']]].add(row[own['account']])
        products = defaultdict(list)
        for row in data[product['table']]:
            products[row[product['account']]].append(row)
        prices = defaultdict(list)
        for row in data[price['links']]:
            prices[row[price['product']]].append(row)
        indexes = {n: {r[self.key(n)]: r for r in data[n]} for n in self.price_tables}
        account_table, _ = self.target(self.bill_table, self.bill['account'])
        out = []
        for account in sorted(data[account_table], key=lambda r: str(r[self.key(account_table)])):
            identity = account[self.key(account_table)]
            if len(parties[identity]) != 1:
                self.fail('each generated billing account requires one explicit owner')
            inventory = {a for party in parties[identity] for a in accounts[party]}
            holdings = sorted([p for a in inventory for p in products[a]], key=lambda r: str(r[self.key(product['table'])]))
            month = datetime(self.world.start.year, self.world.start.month, 1)
            while month <= self.world.end_ts:
                following, coverage = self.period(month)
                cycle_day = self.rng.integer(1, 28, 'portfolio-billing', str(identity), 'cycle-day')
                at = max(month + timedelta(days=cycle_day - 1), self.world.start_ts, account['__start'])
                if at >= following or at > self.world.end_ts or not self.live(account, at):
                    month = following
                    continue
                charges = []
                for holding in holdings:
                    if not self.product_live(holding, at):
                        continue
                    product_id = holding[self.key(product['table'])]
                    values = [self.value(price['links'], r, price['amount_path'], indexes) for r in prices[product_id] if self.live(r, at)]
                    if not values or any(type(v) not in {int, float, Decimal} or not isfinite(v) or v < 0 for v in values):
                        self.fail('live product has no valid effective price')
                    net = sum(cents(v) for v in values)
                    total = int((Decimal(net) * (1 + Decimal(str(cfg['tax_rate'])))).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
                    if net:
                        charges.append({'product': product_id, 'net': net, 'total': total})
                if charges:
                    key = str(identity) + ':' + month.strftime('%Y-%m')
                    net, total = sum(c['net'] for c in charges), sum(c['total'] for c in charges)
                    preset = {f['columns'][0]: None for f in self.tables[self.bill_table].get('foreign_keys', []) if len(f['columns']) == 1 and self.column(self.bill_table, f['columns'][0]).get('nullable', True)}
                    for field, value in [('account', identity), ('issued', at), ('net', Decimal(net) / 100), ('total', Decimal(total) / 100)]:
                        preset[self.bill[field]] = _cast(self.column(self.bill_table, self.bill[field]), value)
                    preset[cfg['bill_period']] = coverage
                    receipt = {'key': key, 'account': identity, 'time': at, 'period': coverage, 'charges': charges}
                    self.plans[key] = receipt
                    out.append({'__parent': account, '__start': at, '__end': None, '__i': key,
                                '__preset': preset, '__meta': {'portfolio_billing': receipt}})
                month = following
        return out

    def line_skeletons(self, data):
        from .generate import _cast
        line = self.cfg['line']; out = []
        for bill in data[self.bill_table]:
            receipt = bill.get('__meta', {}).get('portfolio_billing')
            if receipt is None:
                self.fail('bill has no original charge plan')
            for charge in receipt['charges']:
                preset = {f['columns'][0]: None for f in self.tables[self.line_table].get('foreign_keys', []) if len(f['columns']) == 1 and self.column(self.line_table, f['columns'][0]).get('nullable', True)}
                preset.update({line['bill']: bill[self.key(self.bill_table)], line['account']: receipt['account'],
                               line['product']: charge['product'], line['time']: receipt['time'],
                               line['period']: receipt['period'], line['billed']: True})
                for field in ('net', 'total'):
                    preset[line[field]] = _cast(self.column(self.line_table, line[field]), Decimal(charge[field]) / 100)
                out.append({'__parent': bill, '__start': receipt['time'], '__end': None,
                            '__i': receipt['key'] + ':' + str(charge['product']), '__preset': preset,
                            '__meta': {'portfolio_charge': dict(preset)}})
        return out

    def capture(self, name, data):
        if self.cfg is None or name not in self.outputs:
            return
        fields = ({self.bill[k] for k in ['account', 'issued', 'net', 'total']} | {self.cfg['bill_period']}
                  if name == self.bill_table else set(self.cfg['line'].values()) - {name})
        expected = {}
        for row in data[name]:
            receipt = row.get('__meta', {}).get('portfolio_billing' if name == self.bill_table else 'portfolio_charge')
            if receipt is None:
                self.fail('generated output has no original plan')
            if name == self.line_table and any(row.get(k) != v for k, v in receipt.items()):
                self.fail('generated line differs from its original charge plan')
            if name == self.bill_table:
                if any(row.get(column) != value for column, value in {self.bill['account']: receipt['account'], self.bill['issued']: receipt['time'], self.cfg['bill_period']: receipt['period']}.items()):
                    self.fail('generated bill differs from its original charge plan')
                for field in ('net', 'total'):
                    if cents(row[self.bill[field]]) != sum(c[field] for c in receipt['charges']):
                        self.fail('generated bill differs from its original charge plan')
            expected[row[self.key(name)]] = {c: row.get(c) for c in fields}
        self.expected[name] = expected

    def validate(self, data):
        if self.cfg is None:
            return
        for name, expected in self.expected.items():
            actual = {r[self.key(name)]: r for r in data[name]}
            if set(actual) != set(expected) or any(actual[k].get(c) != v for k, values in expected.items() for c, v in values.items()):
                self.fail('final output differs from its charge plan')
        grouped = defaultdict(list)
        for row in data[self.line_table]:
            grouped[row[self.cfg['line']['bill']]].append(row)
        for bill in data[self.bill_table]:
            lines = grouped[bill[self.key(self.bill_table)]]
            for field in ('net', 'total'):
                if sum(cents(r[self.cfg['line'][field]]) for r in lines) != cents(bill[self.bill[field]]):
                    self.fail('public charge lines do not conserve the bill amount')

        own, product, price, line = (self.owner, self.cfg['product'], self.cfg['price'], self.cfg['line'])
        bill_owners, inventory_owners = defaultdict(set), defaultdict(set)
        for row in data[own['bill_links']]:
            bill_owners[row[own['bill_account']]].add(row[own['bill_party']])
        for row in data[own['account_links']]:
            inventory_owners[row[own['account']]].add(row[own['account_party']])
        products = {r[self.key(product['table'])]: r for r in data[product['table']]}
        prices = defaultdict(list)
        for row in data[price['links']]:
            prices[row[price['product']]].append(row)
        indexes = {n: {r[self.key(n)]: r for r in data[n]} for n in self.price_tables}
        bills = {r[self.key(self.bill_table)]: r for r in data[self.bill_table]}
        for row in data[self.line_table]:
            bill = bills[row[line['bill']]]
            holding = products[row[line['product']]]
            at = instant(bill[self.bill['issued']])
            if (len(bill_owners[bill[self.bill['account']]]) != 1
                    or row[line['account']] != bill[self.bill['account']]
                    or inventory_owners[holding[product['account']]] != bill_owners[bill[self.bill['account']]]
                    or not self.product_live(holding, at)):
                self.fail('public charge ownership or product lifetime changed')
            values = [self.value(price['links'], r, price['amount_path'], indexes)
                      for r in prices[row[line['product']]] if self.live(r, at)]
            if not values or any(v is None or not isfinite(v) or v < 0 for v in values):
                self.fail('public effective product price changed')
            if cents(row[line['net']]) != sum(cents(v) for v in values):
                self.fail('public charge no longer matches its product price')
