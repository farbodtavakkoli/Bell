"""Optional public numeric signals for normalized bill-payment policies."""
from collections import defaultdict
from decimal import Decimal
from math import isfinite


class CashflowSignal:
    def __init__(self, tables, cfg, binding):
        self.tables = tables
        self.cfg = cfg.get('payer_signal')
        self.edges = []
        self.expected = None
        if self.cfg is None:
            return
        signal = self.cfg
        if not isinstance(signal, dict) or set(signal) != {'context', 'source', 'bands'}:
            self.fail('requires context, source and bands')
        context, source = signal['context'], signal['source']
        if (not isinstance(context, dict) or set(context) != {'association', 'owner', 'identity'}
                or not isinstance(source, dict) or set(source) != {'association', 'identity', 'value'}):
            self.fail('requires explicit context and source association mappings')
        if any(not isinstance(v, str) or not v for side in (context, source) for v in side.values()):
            self.fail('mapping values must be nonempty strings')
        account = self.fk(cfg['bill']['table'], cfg['bill']['account'])
        if self.fk(context['association'], context['owner']) != account:
            self.fail('context must retain the bill account key')
        context_names, context_key = self.path(context['association'], context['identity'])
        source_names, source_key = self.path(source['association'], source['identity'])
        if context_key != source_key:
            self.fail('context and source must retain the same identity key')
        value_parts = source['value'].split('.')
        value_names = []
        value_table = source['association']
        if len(value_parts) > 1:
            value_names, (value_table, _) = self.path(value_table, '.'.join(value_parts[:-1]))
        column = next((c for c in tables.get(value_table, {}).get('columns', [])
                       if c['name'] == value_parts[-1]), {})
        if column.get('type', '').split('(')[0] not in {'int', 'long', 'bigint', 'double', 'decimal'}:
            self.fail('source value must be numeric')
        dependencies = {context['association'], source['association'], account[0],
                        *context_names, *source_names, *value_names}
        if cfg['bill']['table'] in dependencies or dependencies & set((binding or {}).get('derived', {})):
            self.fail('signal dependencies must be generated before bills, without derived outputs')
        if any(c.get('role') in {'created_at', 'start_time', 'end_time'}
               for name in dependencies for c in tables[name]['columns']):
            self.fail('requires an undated baseline signal and ownership context')
        bands = signal['bands']
        if not isinstance(bands, list) or not bands:
            self.fail('requires ordered bands')
        previous = float('-inf')
        for band in bands:
            if not isinstance(band, dict) or set(band) != {'maximum', 'on_time_share', 'late_share'}:
                self.fail('each band requires maximum, on_time_share and late_share')
            if any(type(v) not in {int, float} or not isfinite(v) for v in band.values()):
                self.fail('band values must be finite numbers')
            if band['maximum'] <= previous:
                self.fail('band maxima must strictly increase')
            previous = band['maximum']
            if (not 0 <= band['on_time_share'] <= 1 or not 0 <= band['late_share'] <= 1
                    or band['on_time_share'] + band['late_share'] > 1):
                self.fail('band shares must be valid probabilities')
        self.edges = [(cfg['bill']['table'], name) for name in sorted(dependencies)]

    @staticmethod
    def fail(message):
        raise ValueError('bill_cashflow payer_signal: ' + message)

    def fk(self, name, column):
        matches = [f for f in self.tables.get(name, {}).get('foreign_keys', [])
                   if f['columns'] == [column]]
        if len(matches) != 1:
            self.fail('paths require exact single-column primary-key references')
        fk = matches[0]
        target = self.tables.get(fk['references_table'], {})
        if len(fk['references_columns']) != 1 or fk['references_columns'] != target.get('primary_key'):
            self.fail('paths require exact single-column primary-key references')
        return fk['references_table'], fk['references_columns'][0]

    def path(self, name, path):
        names = []
        for column in path.split('.'):
            name, key = self.fk(name, column)
            names.append(name)
        return names, (name, key)

    def values(self, data):
        if self.cfg is None:
            return {}
        indexes = {name: {r[t['primary_key'][0]]: r for r in data[name]}
                   for name, t in self.tables.items() if len(t.get('primary_key', [])) == 1 and name in data}

        def resolve(name, row, path, scalar=False):
            parts = path.split('.')
            if scalar:
                steps, leaf = parts[:-1], parts[-1]
            else:
                steps, leaf = parts, None
            value = None
            for column in steps:
                value = row.get(column)
                name, _ = self.fk(name, column)
                row = indexes[name].get(value, {})
                if value is not None and not row:
                    self.fail('signal path references a missing entity')
            return row.get(leaf) if scalar else value

        source = self.cfg['source']
        signals = defaultdict(list)
        for row in data[source['association']]:
            identity = resolve(source['association'], row, source['identity'])
            value = resolve(source['association'], row, source['value'], scalar=True)
            if identity is None:
                continue
            if identity in signals:
                self.fail('source has multiple signals for one identity')
            if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float, Decimal))
                                      or not isfinite(value)):
                self.fail('source values must be finite numbers or null')
            signals[identity].append(value)
        context = self.cfg['context']
        owners = defaultdict(set)
        for row in data[context['association']]:
            identity = resolve(context['association'], row, context['identity'])
            if identity is not None:
                owners[row[context['owner']]].add(identity)
        result = {}
        for account, identities in owners.items():
            if len(identities) != 1:
                self.fail('an account has ambiguous context identities')
            identity = next(iter(identities))
            values = signals.get(identity, [])
            value = values[0] if values else None
            if value is None:
                result[account] = (identity, None, None)
                continue
            band = next((i for i, b in enumerate(self.cfg['bands']) if value <= b['maximum']), None)
            if band is None:
                self.fail('source value exceeds the final configured band')
            result[account] = (identity, value, band)
        return result

    def policies(self, data):
        self.expected = self.values(data)
        return {account: self.cfg['bands'][band]
                for account, (_, _, band) in self.expected.items() if band is not None}

    def validate(self, data):
        if self.cfg is not None and self.expected != self.values(data):
            self.fail('signal value or ownership changed after payment planning')
