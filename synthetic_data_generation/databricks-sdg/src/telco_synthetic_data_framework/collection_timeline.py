"""Optional native collection episodes derived from overdue invoices and posted cash."""
from collections import defaultdict
from copy import deepcopy
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import hashlib
import json


FIELDS = {'account', 'opened', 'closed', 'amount', 'stage', 'outcome'}
STATES = {'open', 'paid', 'resolved'}


def edges(binding):
    cfg = (binding.get('parameters') or {}).get('collection_timeline')
    if not isinstance(cfg, dict) or not cfg.get('table'):
        return []
    return [(cfg['table'], entry['table']) for concept, entry in binding.get('concepts', {}).items()
            if concept in {'billing_account', 'customer', 'invoice', 'invoice_line', 'payment', 'payment_allocation'}
            and entry.get('table') != cfg['table']]


def _cents(value):
    return int((Decimal(str(value or 0)) * 100).quantize(Decimal('1')))


def _due(value):
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, time(23, 59, 59))
    raise ValueError('collection_timeline: invoice due date is missing or invalid')


class CollectionTimeline:
    def __init__(self, packs):
        self.packs = packs
        self.cfg = packs.params.get('collection_timeline')
        self.table = None
        self.dependencies = set()
        self.diagnostics = {}
        if self.cfg is None:
            return
        self._validate_configuration()
        self.table = self.cfg['table']
        self.columns = self.cfg['columns']
        self.account = packs.table('billing_account')
        self.key = packs.tables[self.table]['primary_key'][0]
        self.dependencies = {packs.table(name) for name in
            ('billing_account', 'invoice', 'invoice_line', 'payment', 'payment_allocation')} - {None}

    def _validate_configuration(self):
        cfg, packs = self.cfg, self.packs
        fail = lambda message: ValueError('collection_timeline: ' + message)
        if not isinstance(cfg, dict) or set(cfg) != {'table', 'columns', 'states', 'reminder_after_days', 'stages'}:
            raise fail('requires table, columns, states, reminder_after_days and stages')
        if packs.params.get('financial_timeline') is None:
            raise fail('requires financial_timeline')
        if not isinstance(cfg['table'], str):
            raise fail('table must be a known table name')
        table = packs.tables.get(cfg['table'])
        if table is None or len(table.get('primary_key', [])) != 1:
            raise fail('requires a known table with one STRING primary key')
        columns = {column['name']: column for column in table['columns']}
        if columns[table['primary_key'][0]]['type'] != 'string':
            raise fail('requires a STRING primary key')
        mapped = cfg['columns']
        if not isinstance(mapped, dict) or set(mapped) != FIELDS or any(not isinstance(value, str) for value in mapped.values()) or len(set(mapped.values())) != len(FIELDS) or not set(mapped.values()) <= set(columns):
            raise fail('columns must map account, opened, closed, amount, stage and outcome to distinct columns')
        if mapped['opened'] not in {c['name'] for c in table['columns'] if c.get('role') in {'created_at', 'start_time'}} or columns[mapped['opened']]['type'] != 'timestamp':
            raise fail('opened requires a TIMESTAMP start_time or created_at column')
        if columns[mapped['closed']].get('role') != 'end_time' or columns[mapped['closed']]['type'] != 'timestamp' or not columns[mapped['closed']].get('nullable', True):
            raise fail('closed requires a nullable TIMESTAMP end_time column')
        if columns[mapped['amount']]['type'] not in {'double', 'float', 'decimal'} and not columns[mapped['amount']]['type'].startswith('decimal'):
            raise fail('amount requires a numeric money column')
        for concept, fields in {'billing_account': (), 'invoice': ('account', 'due', 'total'),
                                'payment': ('account', 'amount', 'paid_at', 'status')}.items():
            if not packs.table(concept) or not packs.key(concept) or any(not packs.col(concept, field) for field in fields):
                raise fail('requires explicit billing-account, invoice and dated payment concept mappings')
        payment_columns = {column['name']: column for column in packs.tables[packs.table('payment')]['columns']}
        if payment_columns.get(packs.col('payment', 'paid_at'), {}).get('type') != 'timestamp':
            raise fail('payment paid_at requires a public TIMESTAMP for exact cash-backed closure')
        account = packs.table('billing_account')
        expected_fk = {'columns': [mapped['account']], 'references_table': account,
                       'references_columns': [packs.key('billing_account')]}
        if not any(all(fk.get(key) == value for key, value in expected_fk.items()) for fk in table.get('foreign_keys', [])):
            raise fail('account must reference the mapped billing-account key')
        if any(other['name'] != cfg['table'] and any(fk['references_table'] == cfg['table'] for fk in other.get('foreign_keys', [])) for other in packs.tables.values()):
            raise fail('case table cannot have incoming foreign keys in this native episode version')
        if len(table.get('foreign_keys', [])) != 1:
            raise fail('case table requires only its account foreign key in this native episode version')
        if type(cfg['reminder_after_days']) is not int or not 1 <= cfg['reminder_after_days'] <= 365:
            raise fail('reminder_after_days must be an integer between 1 and 365')
        states = cfg['states']
        if not isinstance(states, dict) or set(states) != STATES or states['open'] == states['paid']:
            raise fail('states must map distinct open/paid outcomes and a resolved stage')
        if any(value not in columns[mapped['outcome']].get('allowed_values', []) for value in (states['open'], states['paid'])) or states['resolved'] not in columns[mapped['stage']].get('allowed_values', []):
            raise fail('states must use declared stage and outcome values')
        stages = cfg['stages']
        if not isinstance(stages, list) or not stages or any(not isinstance(stage, dict) or set(stage) != {'after_days', 'value'} or type(stage['after_days']) is not int or stage['after_days'] < 0 or stage['value'] not in columns[mapped['stage']].get('allowed_values', []) for stage in stages):
            raise fail('stages require declared values and nonnegative integer after_days')
        days = [stage['after_days'] for stage in stages]
        if days[0] != 0 or days != sorted(set(days)):
            raise fail('stages must start at zero and have strictly increasing after_days')
        if any(cfg['table'] == item.get('table') for item in packs.binding.get('behaviors', [])):
            raise fail('case table cannot also have a behavior builder')
        if any(cfg['table'] in {item.get('table'), item.get('to')} for item in packs.binding.get('effects', [])):
            raise fail('remove effects targeting the case table before enabling cash-derived episodes')
        if any(cfg['table'] == item.get('table') for item in packs.binding.get('snapshot_states', [])):
            raise fail('case table cannot have snapshot-state mutations')
        if table.get('durations') or table.get('expiry') or table.get('reporting_intervals'):
            raise fail('case table cannot have duration, expiry or reporting-interval transformations')
        protected = set(mapped.values()) | set(table['primary_key'])
        if any(any(option in columns[name] for option in ('offset', 'duration', 'term', 'null_when', 'ranges', 'expiry')) for name in protected):
            raise fail('mapped case fields cannot have deferred value transformations')

    def skeletons(self, data, world, rng):
        missing = self.dependencies - set(data)
        if missing:
            raise ValueError('collection_timeline: financial dependencies not ready: ' + ', '.join(sorted(missing)))
        self.packs._world = world
        # Calculate source financial facts on private copies. The ordinary final
        # post pass still owns published invoice/payment values.
        shadow = dict(data)
        shadow.update(deepcopy({name: data[name] for name in self.dependencies}))
        self.packs._post_body(shadow, rng)
        planned = self.plan(shadow, world)
        return [self.packs._skeleton(item['account'], item['opened'], item['closed'], item['id'],
            self._public(item), collection_episode={'invoice_ids': item['invoice_ids']}) | {'__fixed_start': True}
            for item in planned]

    def plan(self, data, world):
        packs = self.packs
        account_key, invoice_key = packs.key('billing_account'), packs.key('invoice')
        accounts = {row[account_key]: row for row in data.get(self.account, [])}
        if len(accounts) != len(data.get(self.account, [])) or None in accounts:
            raise ValueError('collection_timeline: billing-account identities must be unique and nonnull')
        ledger = packs._payment_ledger(data)
        events = defaultdict(lambda: defaultdict(list))
        invoices = data.get(packs.table('invoice'), [])
        owners = {row[invoice_key]: row.get(packs.col('invoice', 'account')) for row in invoices}
        if len(owners) != len(invoices) or None in owners:
            raise ValueError('collection_timeline: invoice identities must be unique and nonnull')
        # An allocated receipt belongs to the same billing account as its invoice.
        allocations = defaultdict(list)
        for row in data.get(packs.table('payment_allocation'), []):
            allocations[row.get(packs.col('payment_allocation', 'payment'))].append(row.get(packs.col('payment_allocation', 'invoice')))
        for row in data.get(packs.table('payment'), []):
            identities = allocations.get(row.get(packs.key('payment')))
            if not identities:
                identity = row.get(packs.col('payment', 'invoice'))
                if identity is None:
                    identity = row.get('__meta', {}).get('invoice', {}).get(invoice_key)
                identities = [identity]
            if any(identity in owners and owners[identity] != row.get(packs.col('payment', 'account')) for identity in identities):
                raise ValueError('collection_timeline: payment allocation crosses billing-account ownership')
        for invoice in invoices:
            identity, owner = invoice[invoice_key], invoice.get(packs.col('invoice', 'account'))
            if owner not in accounts:
                raise ValueError('collection_timeline: invoice account is unavailable')
            total = _cents(invoice.get(packs.col('invoice', 'total')))
            if total <= 0:
                continue
            start = _due(invoice.get(packs.col('invoice', 'due'))) + timedelta(days=self.cfg['reminder_after_days'])
            account = accounts[owner]
            if start < account['__start']:
                raise ValueError('collection_timeline: overdue threshold precedes account opening')
            if start > world.end_ts or account.get('__end') is not None and start >= account['__end']:
                continue
            receipts = sorted(ledger.get(identity, []))
            remaining = max(0, total - sum(cents for at, cents in receipts if at <= start))
            if remaining == 0:
                continue
            events[owner][start].append(('debt', identity, remaining))
            for at, cents in receipts:
                if start < at <= world.end_ts and (account.get('__end') is None or at <= account['__end']):
                    events[owner][at].append(('cash', identity, cents))
        result, suppressed = [], 0
        for owner in sorted(events, key=str):
            account, outstanding, current = accounts[owner], {}, None
            for at in sorted(events[owner]):
                batch = events[owner][at]
                for kind, identity, cents in batch:
                    if kind == 'cash' and identity in outstanding:
                        outstanding[identity] = max(0, outstanding[identity] - cents)
                additions = [(identity, cents) for kind, identity, cents in batch if kind == 'debt']
                for identity, cents in additions:
                    outstanding[identity] = cents
                balance = sum(outstanding.values())
                if current is None and balance > 0:
                    opening_ids = sorted(identity for identity, cents in outstanding.items() if cents > 0)
                    payload = json.dumps([owner, at.isoformat(), opening_ids], separators=(',', ':'), default=str)
                    current = {'id': 'COL-' + hashlib.sha256(payload.encode()).hexdigest()[:28],
                               'account': account, 'opened': at, 'closed': None, 'peak': balance,
                               'remaining': balance, 'invoice_ids': set(opening_ids)}
                if current is not None:
                    current['peak'] = max(current['peak'], balance)
                    current['remaining'] = balance
                    current['invoice_ids'].update(identity for identity, _ in additions)
                    if balance == 0:
                        current['closed'] = at
                        current['invoice_ids'] = sorted(current['invoice_ids'])
                        result.append(current)
                        current = None
            if current is not None:
                if account.get('__end') is not None and account['__end'] <= world.end_ts:
                    # Account closure is not evidence of payment or a writeoff.
                    suppressed += 1
                else:
                    current['invoice_ids'] = sorted(current['invoice_ids'])
                    result.append(current)
        self.diagnostics = {'episodes': len(result), 'paid': sum(item['closed'] is not None for item in result),
                            'open': sum(item['closed'] is None for item in result),
                            'unresolved_closed_accounts_suppressed': suppressed}
        return result

    def _public(self, item):
        cfg, columns, states = self.cfg, self.columns, self.cfg['states']
        closed = item['closed']
        stage = states['resolved'] if closed is not None else next(stage['value'] for stage in reversed(cfg['stages'])
            if self.packs._world.end_ts - item['opened'] >= timedelta(days=stage['after_days']))
        amount = (item['peak'] if closed is not None else item['remaining']) / 100.0
        spec = next(c for c in self.packs.tables[self.table]['columns'] if c['name'] == columns['amount'])
        if amount < spec.get('minimum', amount) or amount > spec.get('maximum', amount):
            raise ValueError('collection_timeline: cash-derived balance exceeds case amount bounds')
        return {self.key: item['id'], columns['account']: item['account'][self.packs.key('billing_account')],
                columns['opened']: item['opened'], columns['closed']: closed, columns['amount']: amount,
                columns['stage']: stage, columns['outcome']: states['paid'] if closed is not None else states['open']}

    def update_account_states(self, data, world):
        columns, states = self.columns, self.cfg['states']
        open_accounts = {row[columns['account']] for row in data[self.table] if row[columns['outcome']] == states['open']}
        for column in self.packs.tables[self.account]['columns']:
            if column.get('role') != 'status':
                continue
            collection = next((value for value in column.get('allowed_values', []) if 'collection' in str(value).lower()), None)
            calm = self.packs._pick(column.get('allowed_values', []), ('active', 'open', 'good'))
            if collection is None:
                continue
            for account in data[self.account]:
                if account['__start'] > world.end_ts or account.get('__end') is not None and account['__end'] <= world.end_ts:
                    continue
                if account[self.packs.key('billing_account')] in open_accounts:
                    account[column['name']] = collection
                elif account.get(column['name']) == collection and calm is not None:
                    account[column['name']] = calm

    def validate(self, data, world):
        if self.table is None:
            return
        expected = {item['id']: (self._public(item), item) for item in self.plan(data, world)}
        rows = data.get(self.table, [])
        if len(rows) != len(expected) or len({row.get(self.key) for row in rows}) != len(rows):
            raise ValueError('collection_timeline: finalized episode population differs from posted-cash evidence')
        for row in rows:
            pair = expected.get(row.get(self.key))
            if pair is None or any(row.get(column) != value for column, value in pair[0].items()) or row.get('__start') != pair[1]['opened'] or row.get('__end') != pair[1]['closed']:
                raise ValueError('collection_timeline: finalized episode changed its owner, balance, status or cash-backed dates')
