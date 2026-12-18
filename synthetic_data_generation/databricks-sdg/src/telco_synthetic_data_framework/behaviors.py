"""Optional, mapped generation behaviors. Table and column names come only from settings.

Builders return skeletons and use the ordinary generator for keys, types and lifetimes.
Historical intervals are half-open. Source observations are separate from canonical records.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
from typing import Any


def ts(value):
    return value if isinstance(value, datetime) else datetime.combine(value, time())


def money(value):
    return float(Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def month_after(value, months):
    from calendar import monthrange
    year, month = divmod(value.year * 12 + value.month - 1 + months, 12)
    return value.replace(year=year, month=month + 1,
                         day=min(value.day, monthrange(year, month + 1)[1]))


def live(row, at):
    return row['__start'] <= at and (row['__end'] is None or at < row['__end'])


def configs(binding):
    return (binding or {}).get('behaviors', [])


def edges(binding):
    out = []
    for cfg in configs(binding):
        out.extend((cfg['table'], name) for name in cfg.get('needs', []))
        if cfg.get('kind') == 'network_load':
            from .network_load import dependencies
            out.extend((cfg['table'], name) for name in dependencies(cfg))
        if cfg.get('kind') == 'resource_observations':
            from .resource_observations import dependencies
            out.extend((cfg['table'], name) for name in dependencies(cfg))
    for cfg in (binding or {}).get('temporal_references', []):
        out.append((cfg['table'], cfg['history']))
    return out


# Semantic inputs are mapped explicitly so a misspelled column fails before generation.
_REQUIRED = {
    'records': (),
    'installments': ('account_path', 'product_path', 'principal_range', 'terms'),
    'versions': ('choices',), 'tariffs': ('rates',),
    'rated_usage': ('sources', 'service_table', 'product_table', 'service_product', 'product_offering',
                    'product_account', 'tariff_table', 'tariff_offering', 'tariff_kind', 'tariff_allowance', 'tariff_rate'),
    'charge_lines': ('ratings', 'rating_amount', 'rating_time', 'rating_available', 'rating_account',
                     'rating_product', 'bill_account', 'bill_start', 'bill_end'),
    'allocations': ('lines', 'rating_amount'),
    'reconciliation': ('allocations', 'allocation_rating', 'allocation_amount', 'rating_amount', 'deadline', 'reason'),
    'visits': ('order_state', 'order_outcome', 'order_end'),
    'observations': ('event_time',),
    'performance': ('product_path', 'product_table', 'history', 'history_entity', 'history_value',
                    'tariffs', 'tariff_offering', 'tariff_kind', 'tariff_speed'),
    'ports': (), 'links': ('node_table', 'port_node'),
    'executions': ('mode_path', 'action_path'), 'outcomes': ('state', 'success_values', 'target_path'),
    'resource_observations': (),
}
_INPUTS = {
    'rated_usage': {'service_table': ['service_product'], 'product_table': ['product_offering', 'product_account'],
                    'tariff_table': ['tariff_offering', 'tariff_kind', 'tariff_allowance', 'tariff_rate']},
    'charge_lines': {'ratings': ['rating_amount', 'rating_time', 'rating_available', 'rating_account', 'rating_product'],
                     'parent': ['bill_account', 'bill_start', 'bill_end']},
    'allocations': {'parent': ['rating_amount']},
    'reconciliation': {'allocations': ['allocation_rating', 'allocation_amount'], 'parent': ['rating_amount', 'deadline', 'reason']},
    'visits': {'parent': ['order_state', 'order_outcome', 'order_end']},
    'observations': {'parent': ['event_time']},
    'performance': {'history': ['history_entity', 'history_value'], 'tariffs': ['tariff_offering', 'tariff_kind', 'tariff_speed']},
    'links': {'parent': ['port_node']}, 'outcomes': {'parent': ['state']},
}


_FIELDS = {
 'records': '',
 'installments': 'account product principal installment term remaining state start end',
 'versions': 'value start end', 'tariffs': 'kind allowance rate start end',
 'rated_usage': 'service product account tariff time rated_at quantity included billable amount reason deadline period source_kind',
 'charge_lines': 'bill product amount', 'allocations': 'line amount time',
 'reconciliation': 'snapshot expected actual difference state', 'visits': 'start end arrival state',
 'observations': 'event arrival processed sequence duplicate source_key',
 'performance': 'day speed sold_speed', 'ports': 'number speed', 'links': 'other_port speed',
 'executions': 'action state time', 'outcomes': 'before after success time',
 'resource_observations': '',
}

def validate(spec, binding):
    tables = {t['name']: t for t in spec['tables']}
    errors, outputs = [], set()
    def column(table, col, at):
        if table not in tables or col not in {v['name'] for v in tables[table]['columns']}:
            errors.append(f'{at}: unknown mapped column {table}.{col}')
    def path(table, value, at):
        parts = value.split('.') if isinstance(value, str) else []
        for i, col in enumerate(parts):
            column(table, col, at)
            if table not in tables:
                return
            if i < len(parts)-1:
                fk = next((f for f in tables[table].get('foreign_keys', []) if f['columns'] == [col]), None)
                if fk is None:
                    errors.append(f'{at}: path {value!r} must follow foreign keys')
                    return
                table = fk['references_table']
        if not parts:
            errors.append(f'{at}: path must be a nonempty string')
    for i, cfg in enumerate(configs(binding)):
        at = f'behaviors[{i}]'
        kind = cfg.get('kind')
        if 'require_coverage' in cfg:
            if not isinstance(cfg['require_coverage'], bool):
                errors.append(f'{at}: require_coverage must be a boolean')
            if cfg.get('kind') != 'versions' or cfg.get('exclusive_choices') is not True or 'source_intervals' in cfg:
                errors.append(f'{at}: require_coverage requires ordinary exclusive versions without source_intervals')
        if kind == 'network_load':
            from .network_load import validate
            errors.extend(validate(spec, binding, cfg, at))
            table = cfg.get('table')
            if isinstance(table, str) and table in outputs:
                errors.append(f'{at}: duplicate output builder for {table}')
            if isinstance(table, str):
                outputs.add(table)
            continue
        if kind == 'resource_observations':
            from .resource_observations import validate
            errors.extend(validate(spec, binding, cfg, at))
            table = cfg.get('table')
            if isinstance(table, str) and table in outputs:
                errors.append(f'{at}: duplicate output builder for {table}')
            if isinstance(table, str):
                outputs.add(table)
            continue
        from .behavior_coverage import validate_coverage
        errors.extend(validate_coverage(spec, cfg, at)) if kind != 'records' else None
        if kind not in _REQUIRED:
            errors.append(f'{at}: unknown kind {kind!r}')
            continue
        if kind == 'records':
            from .behavior_records import validate_records
            errors.extend(validate_records(spec, binding, cfg, at))
        if kind == 'links' and 'port_capacity' in cfg:
            mapped = cfg['port_capacity']
            if not isinstance(mapped, str) or not mapped:
                errors.append(f'{at}: links port_capacity must map a numeric port column')
            else:
                column(cfg.get('parent'), mapped, at)
                capacities = {c['name']: c for c in tables.get(cfg.get('parent'), {}).get('columns', [])}
                output = {c['name']: c for c in tables.get(cfg.get('table'), {}).get('columns', [])}
                numeric = {'int', 'long', 'bigint', 'double', 'decimal', 'float'}
                source_type = capacities.get(mapped, {}).get('type', '').lower()
                output_type = output.get(cfg.get('fields', {}).get('speed'), {}).get('type', '').lower()
                if source_type.split('(')[0] not in numeric:
                    errors.append(f'{at}: links port_capacity must map a numeric port column')
                if output_type != source_type:
                    errors.append(f'{at}: links speed output must have the same type as port_capacity')
            if 'speed' in cfg and (isinstance(cfg['speed'], bool) or not isinstance(cfg['speed'], (int, float))
                    or not __import__('math').isfinite(cfg['speed']) or cfg['speed'] <= 0):
                errors.append(f'{at}: links capacity ceiling must be finite and positive')
        if kind == 'performance':
            if 'quality_exposure' in cfg:
                from .network_realism import validate_exposure
                errors.extend(validate_exposure(cfg['quality_exposure'], tables.get(cfg.get('impacts'), {}), at))
                if cfg.get('quality_impairment_source') != 'impacts':
                    errors.append(f'{at}: quality_exposure requires quality_impairment_source impacts')
                if len(tables.get(cfg.get('impacts'), {}).get('primary_key', [])) != 1:
                    errors.append(f'{at}: quality_exposure impacts require a single-column primary key')
            quality_source = cfg.get('quality_impairment_source', 'throughput')
            if quality_source not in ('throughput', 'impacts'):
                errors.append(f'{at}: quality_impairment_source must be throughput or impacts')
            if quality_source == 'impacts' and (not cfg.get('impacts') or not cfg.get('impact_service')):
                errors.append(f'{at}: impact-based quality requires impacts and impact_service')
            if quality_source == 'impacts' and cfg.get('impacts'):
                if cfg['impacts'] not in cfg.get('needs', []):
                    errors.append(f'{at}: quality impacts table must be declared in needs')
                parent_key = tables.get(cfg.get('parent'), {}).get('primary_key', [])
                if len(parent_key) != 1 or not any(fk['columns'] == [cfg.get('impact_service')]
                        and fk['references_table'] == cfg.get('parent')
                        and fk.get('references_columns') == parent_key
                        for fk in tables.get(cfg['impacts'], {}).get('foreign_keys', [])):
                    errors.append(f'{at}: quality impact_service must reference the performance parent single-column primary key')
            latency = cfg.get('healthy_latency_ms', 12.)
            if (isinstance(latency, bool) or not isinstance(latency, (int, float))
                    or not __import__('math').isfinite(latency) or latency < 0):
                errors.append(f'{at}: healthy_latency_ms must be a finite nonnegative number')
        for field in _FIELDS[kind].split():
            if field not in cfg.get('fields', {}):
                errors.append(f'{at}: {kind} requires field mapping {field}')
        for key in _REQUIRED[kind]:
            if key not in cfg:
                errors.append(f'{at}: {kind} requires {key}')
        if cfg.get('table') not in tables or cfg.get('parent') not in tables:
            errors.append(f'{at}: table and parent must be in the spec')
            continue
        table, parent = cfg['table'], cfg['parent']
        if table in outputs:
            errors.append(f'{at}: duplicate output builder for {table}')
        outputs.add(table)
        if len(tables[parent].get('primary_key', [])) != 1:
            errors.append(f'{at}: parent must have a single-column primary key')
        fks = [f for f in tables[table].get('foreign_keys', []) if f['references_table'] == parent and len(f['columns']) == 1]
        if not fks or cfg.get('parent_column') and not any(f['columns'] == [cfg['parent_column']] for f in fks):
            errors.append(f'{at}: target must reference its parent through parent_column')
        if len(fks) > 1 and not cfg.get('parent_column'):
            errors.append(f'{at}: multiple parent references require parent_column')
        for name in list(cfg.get('fields', {}).values()) + list(cfg.get('preset', {})):
            column(table, name, at)
        for key, cols in _INPUTS.get(kind, {}).items():
            for mapped in cols:
                if key in cfg and mapped in cfg:
                    column(cfg[key], cfg[mapped], at)
        for name in cfg.get('needs', []) + cfg.get('historical_references', []) + [cfg[k] for k in ('choices', 'node_table', 'product_table', 'history', 'tariffs', 'ratings', 'lines', 'allocations', 'service_table', 'tariff_table') if k in cfg]:
            if name not in tables:
                errors.append(f'{at}: unknown dependency {name!r}')
        for key in ('mode_path', 'action_path', 'target_path') + (('account_path', 'product_path') if kind == 'installments' else ()):
            if key in cfg:
                path(parent, cfg[key], at)
        if kind == 'executions' and 'authorization' in cfg:
            auth = cfg['authorization']
            if not isinstance(auth, dict) or not isinstance(auth.get('table'), str) or auth.get('table') not in tables:
                errors.append(f'{at}: authorization must name an existing decision table')
            else:
                authority = auth['table']
                auth = {**auth, **{field: auth.get(field) if isinstance(auth.get(field), str) else None
                                  for field in ('reference', 'decision', 'time')}}
                if authority not in cfg.get('needs', []):
                    errors.append(f'{at}: authorization table must be declared in needs')
                for field in ('reference', 'decision', 'time'):
                    column(authority, auth.get(field), at)
                if not any(f['columns'] == [auth.get('reference')] and f['references_table'] == parent
                           for f in tables[authority].get('foreign_keys', [])):
                    errors.append(f'{at}: authorization reference must point at the execution parent')
                if not isinstance(auth.get('permit_value'), str) or not auth.get('permit_value'):
                    errors.append(f'{at}: authorization requires a nonempty permit_value')
                cols = {col['name']: col for col in tables[authority]['columns']}
                if cols.get(auth.get('decision'), {}).get('type') != 'string':
                    errors.append(f'{at}: authorization decision must be a string column')
                if cols.get(auth.get('time'), {}).get('type') != 'timestamp':
                    errors.append(f'{at}: authorization time must be a timestamp column')
        if kind == 'installments':
            terms, bounds = cfg.get('terms', []), cfg.get('principal_range', [])
            if not isinstance(terms, list) or not terms or any(type(v) is not int or v < 1 for v in terms):
                errors.append(f'{at}: terms must contain positive month counts')
            if (not isinstance(bounds, list) or len(bounds) != 2 or
                any(not isinstance(v, (int, float)) or not __import__('math').isfinite(v) or v <= 0 for v in bounds) or bounds[1] < bounds[0]):
                errors.append(f'{at}: principal_range requires positive ordered amounts')
            price = cfg.get('principal_price')
            if price:
                if price.get('table') not in cfg.get('needs', []):
                    errors.append(f'{at}: principal price table must be declared in needs')
                for key in ('parent', 'amount'):
                    column(price.get('table'), price.get(key), at)
                path(parent, price.get('asset_path'), at)
                for key in price.get('where', {}):
                    path(parent, key, at)
        for schedule in cfg.get('schedules', []):
            if schedule.get('table') not in cfg.get('needs', []):
                errors.append(f'{at}: schedule table must be declared in needs')
            if len(tables.get(schedule.get('table'), {}).get('primary_key', [])) != 1:
                errors.append(f'{at}: schedule table must have a single-column primary key')
            for key in ('account', 'product', 'principal', 'installment', 'term', 'start'):
                column(schedule.get('table'), schedule.get(key), at)
            column(table, schedule.get('reference'), at)
            if not any(f['columns'] == [schedule.get('reference')] and f['references_table'] == schedule.get('table')
                       for f in tables[table].get('foreign_keys', [])):
                errors.append(f'{at}: schedule reference must point to its source table')
            for name in schedule.get('preset', {}):
                column(table, name, at)
        for key in cfg.get('where', {}):
            path(parent, key, at)
        if cfg.get('current_column'):
            column(parent, cfg['current_column'], at)
        preferences = cfg.get('choice_preferences', [])
        if not isinstance(preferences, list):
            errors.append(f'{at}: choice_preferences must be a list')
            preferences = []
        for preference in preferences:
            if not isinstance(preference, dict):
                errors.append(f'{at}: choice_preferences entries must map choice and parent paths')
                continue
            path(cfg.get('choices'), preference.get('choice'), at)
            path(parent, preference.get('parent'), at)
        choice_rules = cfg.get('choice_rules', [])
        if not isinstance(choice_rules, list):
            errors.append(f'{at}: choice_rules must be a list')
            choice_rules = []
        for rule in choice_rules:
            if not isinstance(rule, dict) or not isinstance(rule.get('where'), dict) or not isinstance(rule.get('choice_where'), dict):
                errors.append(f'{at}: choice_rules require where and choice_where mappings')
                continue
            for key, values in rule['where'].items():
                path(parent, key, at)
                if not isinstance(values, list):
                    errors.append(f'{at}: choice_rules values must be lists')
            for key, values in rule['choice_where'].items():
                path(cfg.get('choices'), key, at)
                if not isinstance(values, list):
                    errors.append(f'{at}: choice_rules values must be lists')
        for key, value in cfg.items():
            if key.endswith('_share') or key in ('interval_hours', 'max_delay_hours', 'per_parent', 'deadline_days', 'speed'):
                try:
                    number = float(value)
                    if not __import__('math').isfinite(number) or number < 0 or key.endswith('_share') and number > 1:
                        raise ValueError()
                except (TypeError, ValueError):
                    errors.append(f'{at}: invalid numeric option {key}')
        for key in ('lead_hours', 'repeat_after_hours', 'slot_hours', 'arrival_minutes'):
            if key in cfg:
                values = cfg[key]
                if (not isinstance(values, list) or len(values) != 2 or
                    any(not isinstance(v, (int, float)) or not __import__('math').isfinite(v) for v in values) or
                    values[0] < 0 or values[1] < values[0] or key == 'slot_hours' and values[0] <= 0):
                    errors.append(f'{at}: {key} requires a nonnegative ordered pair (positive for slot_hours)')
        timing_rules = cfg.get('timing_rules', [])
        if not isinstance(timing_rules, list):
            errors.append(f'{at}: timing_rules must be a list')
            timing_rules = []
        for rule in timing_rules:
            if not isinstance(rule, dict) or not isinstance(rule.get('where', {}), dict):
                errors.append(f'{at}: timing_rules entries require an object with a where mapping')
                continue
            for key in rule.get('where', {}):
                path(parent, key, at)
            for key, values in rule.items():
                if key == 'where':
                    continue
                if key == 'execution' and cfg.get('execution') is not None:
                    from .visit_execution import policy_errors
                    errors.extend(f'{at}: {message}' for message in policy_errors(values))
                    continue
                if (key not in ('lead_hours', 'repeat_after_hours', 'slot_hours', 'arrival_minutes') or
                    not isinstance(values, list) or len(values) != 2 or
                    any(not isinstance(v, (int, float)) or not __import__('math').isfinite(v) for v in values) or
                    values[0] < 0 or values[1] < values[0] or key == 'slot_hours' and values[0] <= 0):
                    errors.append(f'{at}: invalid timing_rules option {key}')
        if cfg.get('execution') is not None:
            from .visit_execution import configuration_errors
            errors.extend(f'{at}: {message}' for message in configuration_errors(tables, cfg))
        if cfg.get('ticket_completion') is not None:
            from .field_completion import validate as validate_ticket_completion
            errors.extend(f'{at}: {message}' for message in validate_ticket_completion(tables, cfg))
        if 'include_history' in cfg and not isinstance(cfg['include_history'], bool):
            errors.append(f'{at}: include_history must be a boolean')
        if 'exclusive_choices' in cfg and not isinstance(cfg['exclusive_choices'], bool):
            errors.append(f'{at}: exclusive_choices must be a boolean')
        if cfg.get('tiering'):
            tier = cfg['tiering']
            if not isinstance(tier, dict):
                errors.append(f'{at}: tiering must be an object')
                continue
            if tier.get('prices') not in cfg.get('needs', []):
                errors.append(f'{at}: tiering prices must be declared in needs')
            for key in ('price_parent', 'price_amount'):
                column(tier.get('prices'), tier.get(key), at)
            if not any(f['columns'] == [tier.get('price_parent')] and f['references_table'] == parent
                       for f in tables.get(tier.get('prices'), {}).get('foreign_keys', [])):
                errors.append(f'{at}: tiering price_parent must reference the tariff parent')
            if tier.get('group_by'):
                path(parent, tier['group_by'], at)
            for name in tier.get('price_where', {}):
                column(tier.get('prices'), name, at)
            if tier.get('group_terms') and not tier.get('group_by'):
                errors.append(f'{at}: tiering group_terms requires group_by')
            group_terms = tier.get('group_terms', {})
            if not isinstance(group_terms, dict):
                errors.append(f'{at}: tiering group_terms must map group values to terms')
                group_terms = {}
            term_sets = [tier.get('terms', {}), *group_terms.values()]
            for terms in term_sets:
                if not isinstance(terms, dict):
                    errors.append(f'{at}: tiering terms must map categories to fields')
                    continue
                for category, fields in terms.items():
                    if category not in cfg.get('rates', {}):
                        errors.append(f'{at}: tiering category {category!r} has no base rate')
                    if not isinstance(fields, dict):
                        errors.append(f'{at}: tiering category terms must map fields to values')
                        continue
                    for field, values in fields.items():
                        if (field not in {'allowance', 'rate', 'speed'} or not isinstance(values, list) or not values or
                            any(not isinstance(v, (int, float)) or not __import__('math').isfinite(v) or v < 0 for v in values)):
                            errors.append(f'{at}: tiering terms require numeric allowance, rate or speed lists')
        for rule in cfg.get('context_histories', []):
            for key in ('entity', 'value'):
                column(rule.get('table'), rule.get(key), at)
        if cfg.get('impacts'):
            column(cfg['impacts'], cfg.get('impact_service'), at)
        for source in cfg.get('sources', []):
            for key in ('service', 'time'):
                column(source.get('table'), source.get(key), at)
            for col in list(source.get('quantities', {}).values()) + list(source.get('references', {}).values()):
                column(source.get('table'), col, at)
            for key in ('kind_column', 'status'):
                if key in source:
                    column(source['table'], source[key], at)
            if not source.get('kind') and not source.get('kinds'):
                errors.append(f'{at}: source requires kind or kinds')
            for key in list(source.get('multipliers', {})) + list(source.get('constants', {})):
                value = source.get('multipliers', {}).get(key, source.get('constants', {}).get(key))
                if not isinstance(value, (int, float)) or value < 0:
                    errors.append(f'{at}: source quantity factors must be nonnegative numbers')
            for key in ('arrival_hours',):
                if float(source.get(key, 0)) < 0:
                    errors.append(f'{at}: {key} cannot be negative')
            delivery = source.get('delivery')
            if delivery:
                column(source.get('table'), delivery.get('source_key'), at)
                for key in ('source', 'available'):
                    column(delivery.get('table'), delivery.get(key), at)
                if delivery.get('table') not in cfg.get('needs', []):
                    errors.append(f'{at}: delivery table must be included in needs')
        history = cfg.get('offering_history')
        if history:
            for key in ('entity', 'value'):
                column(history.get('table'), history.get(key), at)
    for i, cfg in enumerate((binding or {}).get('temporal_references', [])):
        at = f'temporal_references[{i}]'
        if cfg.get('table') not in tables or cfg.get('history') not in tables:
            errors.append(f'{at}: unknown table or history')
            continue
        column(cfg['table'], cfg.get('column'), at)
        for key in ('entity', 'value'):
            column(cfg['history'], cfg.get(key), at)
        path(cfg['table'], cfg.get('source_column'), at)
        if cfg.get('time_column'):
            column(cfg['table'], cfg['time_column'], at)
    return errors


class Behaviors:
    def __init__(self, spec, binding, packs):
        self.tables = {t['name']: t for t in spec['tables']}
        self.binding, self.packs = binding or {}, packs
        self.by_table = {c['table']: c for c in configs(binding)}
        self.cache = {}

    def key(self, table):
        return self.tables[table]['primary_key'][0]

    def fk(self, table, parent):
        return next(f['columns'][0] for f in self.tables[table].get('foreign_keys', [])
                    if f['references_table'] == parent)

    def lookup(self, data, table, column, value):
        key = (table, column)
        if key not in self.cache:
            index = defaultdict(list)
            for row in data.get(table, []):
                index[row.get(column)].append(row)
            self.cache[key] = index
        return self.cache[key].get(value, [])

    def related(self, data, table, row, path):
        for column in path:
            fk = next(f for f in self.tables[table].get('foreign_keys', []) if f['columns'] == [column])
            table = fk['references_table']
            found = self.lookup(data, table, fk['references_columns'][0], row.get(column))
            if not found:
                return None
            row = found[0]
        return row

    def path_value(self, data, table, row, path):
        first, _, rest = path.partition('.')
        if not rest or row is None:
            return row.get(first) if row else None
        related = self.related(data, table, row, [first])
        fk = next(f for f in self.tables[table].get('foreign_keys', []) if f['columns'] == [first])
        return self.path_value(data, fk['references_table'], related, rest)

    def parents(self, c, data):
        return [p for p in data[c['parent']] if all(
            self.path_value(data, c['parent'], p, path) in values
            for path, values in c.get('where', {}).items())]

    def skeleton(self, cfg, parent, at, values, index, end=None, meta=None):
        fields = cfg.get('fields', {})
        preset = dict(cfg.get('preset', {}))
        preset.update({fields[k]: v for k, v in values.items() if k in fields})
        preset[cfg.get('parent_column') or self.fk(cfg['table'], cfg['parent'])] = parent[self.key(cfg['parent'])]
        return {'__parent': parent, '__start': at, '__end': end, '__preset': preset,
                '__i': f'behavior.{index}', '__fixed_start': True, '__meta': meta or {}}

    def build(self, name, data, world, rng):
        cfg = self.by_table.get(name)
        if cfg is None:
            return None
        if 'require_coverage' in cfg and (not isinstance(cfg['require_coverage'], bool)
                or cfg.get('kind') != 'versions' or cfg.get('exclusive_choices') is not True
                or 'source_intervals' in cfg):
            raise ValueError(f"behavior {name}: require_coverage requires ordinary exclusive versions and a boolean value")
        missing = [n for n in cfg.get('needs', []) if n not in data]
        if missing:
            raise ValueError(f'behavior {name}: dependencies not ready: {missing}; check for cycles')
        return getattr(self, '_' + cfg['kind'])(cfg, data, world, rng)

    def _records(self, cfg, data, world, rng):
        from .behavior_records import build_records
        return build_records(self, cfg, data, world, rng)

    def _network_load(self, cfg, data, world, rng):
        from .network_load import build
        return build(self, cfg, data, world, rng)

    def _resource_observations(self, cfg, data, world, rng):
        from .resource_observations import build
        return build(self, cfg, data, world, rng)

    def _installments(self, c, data, w, rng):
        out = []
        for i, parent in enumerate(self.parents(c, data)):
            identity = parent[self.key(c['parent'])]
            if rng.uniform(c['table'], identity, 'financed') >= c.get('take_share', 1):
                continue
            start = parent['__start']
            term = rng.choice(c['terms'], c['table'], identity, 'term')
            low, high = c['principal_range']
            principal = money(low + (high - low) * rng.uniform(c['table'], identity, 'principal'))
            price = c.get('principal_price')
            if price and all(self.path_value(data, c['parent'], parent, path) in values
                             for path, values in price.get('where', {}).items()):
                value = self.path_value(data, c['parent'], parent, price['asset_path'])
                prices = self.lookup(data, price['table'], price['parent'], value)
                eligible = [p for p in prices if live(p, start)]
                if not eligible:
                    continue  # no price in effect for this purchase; do not invent financed principal
                principal = money(max(eligible, key=lambda p: p['__start'])[price['amount']])
            installment = float((Decimal(str(principal)) / term).quantize(Decimal('0.01'), rounding=ROUND_DOWN))
            start_column = next(col for col in self.tables[c['table']]['columns'] if col['name'] == c['fields']['start'])
            schedule_start = ts(start.date()) if start_column.get('type') == 'date' else start
            maturity = month_after(schedule_start, term)
            values = {'account': self.path_value(data, c['parent'], parent, c['account_path']),
                      'product': self.path_value(data, c['parent'], parent, c['product_path'])}
            ends = [parent['__end']] if parent['__end'] else []
            for semantic, value in values.items():
                fk = next((f for f in self.tables[c['table']].get('foreign_keys', [])
                           if f['columns'] == [c['fields'][semantic]]), None)
                if fk:
                    for owner in self.lookup(data, fk['references_table'], fk['references_columns'][0], value):
                        if owner['__end']:
                            ends.append(owner['__end'])
            end = min([maturity, *ends])
            ended = end if end <= w.end_ts else None
            state = 'active' if ended is None else 'paid_off' if end == maturity else 'accelerated'
            vals = {**values,
                    'principal': principal, 'installment': installment, 'term': term,
                    'remaining': term - sum(month_after(schedule_start, n) <= min(w.end_ts, end) for n in range(1, term + 1)),
                    'state': c.get('states', {}).get(state, state),
                    'start': start, 'end': ended}
            out.append(self.skeleton(c, parent, start, vals, i, end=ended,
                                    meta={'end_columns': [c['fields']['end']]}))
        return out

    def _versions(self, c, data, w, rng):
        from .behavior_coverage import matches_paths, validate_coverage
        if 'require_coverage' in c and (not isinstance(c['require_coverage'], bool)
                or c.get('exclusive_choices') is not True or 'source_intervals' in c):
            raise ValueError(f"behavior {c['table']}: require_coverage requires ordinary exclusive versions and a boolean value")
        if {'choice_matches', 'source_intervals', 'choice_validity', 'require_current'} & c.keys():
            errors = validate_coverage({'tables': list(self.tables.values())}, c, c['table'])
            if errors:
                raise ValueError('; '.join(errors))
        if 'source_intervals' in c:
            return self._interval_versions(c, data, w, rng)
        if c.get('exclusive_choices', False):
            from .exclusive_versions import build_exclusive_versions
            return build_exclusive_versions(self, c, data, w, rng)
        out = []
        reservations = defaultdict(list)
        exclusive = c.get('exclusive_choices', False)

        def available(value, start, end):
            return not any(start < reserved_end and reserved_start < (end or datetime.max)
                           for reserved_start, reserved_end in reservations[value])

        preferences = c.get('choice_preferences', [])
        grouped = []
        for preference in preferences:
            index = defaultdict(list)
            for choice in data[c['choices']]:
                value = self.path_value(data, c['choices'], choice, preference['choice'])
                if value is not None:
                    index[value].append(choice)
            grouped.append(index)
        for i, parent in enumerate(self.parents(c, data)):
            low = parent['__start'] if c.get('metadata') or c.get('include_history') else max(
                parent['__start'], w.start_ts - timedelta(days=w.lookback_days(c['table'])))
            high = min(parent['__end'] or w.end_ts, w.end_ts)
            if high < low or high == low and parent['__end'] is not None and parent['__end'] <= low:
                continue
            current = parent.get(c.get('current_column', ''))
            preferred = [index.get(self.path_value(data, c['parent'], parent, preference['parent']), [])
                         for preference, index in zip(preferences, grouped)]
            choice_filters = [c.get('choice_where', {})] + [rule['choice_where'] for rule in c.get('choice_rules', [])
                if all(self.path_value(data, c['parent'], parent, path) in values
                       for path, values in rule['where'].items())]
            history = parent.get('__meta', {}).get(c.get('metadata', ''), None)
            if history:
                points = [(max(ts(at), low), value) for at, value in history if ts(at) < high]
                before = [(at, val) for at, val in history if ts(at) <= low]
                points = [(low, before[-1][1] if before else current)] + [(at, val) for at, val in points if at > low]
            else:
                step = float(c.get('interval_hours', 0))
                changes = (int((high-low).total_seconds() / (step*3600)) if step else
                           int(high > low and rng.uniform(c['table'], i, 'change') < c.get('change_share', 0)))
                points = [(low + (high-low) * (j / (changes+1)), None) for j in range(changes+1)]
            for j, (at, value) in enumerate(points):
                end = points[j+1][0] if j+1 < len(points) else (parent['__end'] if parent['__end'] and parent['__end'] <= w.end_ts else None)
                required_current = c.get('require_current', False) and j == len(points) - 1
                if required_current:
                    if current is None or value is not None and value != current:
                        raise ValueError(f"behavior {c['table']}: final version does not match current stock for {parent[self.key(c['parent'])]!r}")
                    value = current
                explicit_checked = value is not None and ('choice_validity' in c or c.get('require_current'))
                if explicit_checked:
                    compatible = [r for r in data[c['choices']] if r[self.key(c['choices'])] == value
                        and live(r, at) and (c.get('choice_validity') == 'at_start' or end is None
                            or r['__end'] is None or r['__end'] >= end)
                        and matches_paths(self, data, c['choices'], r, c['parent'], parent, c.get('choice_matches', {}))
                        and all(self.path_value(data, c['choices'], r, k) in vs
                                for rule in choice_filters for k, vs in rule.items())]
                    if len(compatible) != 1:
                        raise ValueError(f"behavior {c['table']}: explicit version choice {value!r} is unavailable or incompatible at {at}")
                if value is None:
                    pools = [data[c['choices']]]
                    if preferred and rng.uniform(c['table'], parent[self.key(c['parent'])], j, 'unrestricted') >= c.get('unrestricted_share', 0):
                        pools = [*preferred, *pools]
                    pool = []
                    for candidates in pools:
                        pool = [r for r in candidates if live(r, at) and (c.get('choice_validity') == 'at_start' or end is None or r['__end'] is None or r['__end'] >= end)
                                and matches_paths(self, data, c['choices'], r, c['parent'], parent, c.get('choice_matches', {}))
                                and all(self.path_value(data, c['choices'], r, k) in vs
                                        for rule in choice_filters for k, vs in rule.items())
                                and (not exclusive or available(r[self.key(c['choices'])], at, end))]
                        if pool:
                            break
                    if not pool:
                        continue
                    previous = points[j-1][1] if j else None
                    different = [r for r in pool if r[self.key(c['choices'])] != previous]
                    picked = rng.choice(different or pool, c['table'], parent[self.key(c['parent'])], j)
                    eligible_current = any(r[self.key(c['choices'])] == current for r in pool)
                    value = current if j == len(points)-1 and eligible_current else picked[self.key(c['choices'])]
                    points[j] = (at, value)
                if exclusive:
                    if not available(value, at, end):
                        raise ValueError(f"behavior {c['table']}: exclusive choice {value!r} has overlapping explicit assignments")
                    reservations[value].append((at, end or datetime.max))
                vals = {'value': value, 'start': at, 'end': end, 'sequence': j+1}
                out.append(self.skeleton(c, parent, at, vals, f'{i}.{j}', end))
        return out

    def _interval_versions(self, cfg, data, world, rng):
        """Realizations follow public effective intervals and require complete evidence."""
        from .behavior_coverage import matches_paths
        history = cfg['source_intervals']
        grouped = defaultdict(list)
        for row in data[history['table']]:
            if row.get(history['start']) is None:
                raise ValueError(f"versions {cfg['table']}: source interval start is missing")
            grouped[row[history['entity']]].append(row)
        result = []
        for parent in self.parents(cfg, data):
            if parent.get('__end') is not None and parent['__end'] < parent['__start']:
                raise ValueError(f"versions {cfg['table']}: parent lifetime ends before it starts")
            if parent['__start'] > world.end_ts or parent.get('__end') == parent['__start']:
                continue
            identifier = parent[self.key(cfg['parent'])]
            constrained = all(self.path_value(data, cfg['parent'], parent, k) in v
                              for k, v in history.get('where', {}).items())
            extra = history.get('additional_choice')
            add_choice = bool(constrained and extra and all(
                self.path_value(data, cfg['parent'], parent, path) in values
                for path, values in extra.get('where', {}).items()) and
                rng.uniform(cfg['table'], identifier, 'additional-choice-enabled') < extra['share'])
            intervals = sorted(grouped[identifier], key=lambda r: ts(r[history['start']])) if constrained else [None]
            cursor = parent['__start']
            filters = [cfg.get('choice_where', {})] + [rule['choice_where'] for rule in cfg.get('choice_rules', [])
                if all(self.path_value(data, cfg['parent'], parent, path) in values
                       for path, values in rule['where'].items())]
            for n, interval in enumerate(intervals):
                start = max(parent['__start'], ts(interval[history['start']])) if interval else parent['__start']
                endings = [v for v in [parent.get('__end'), ts(interval[history['end']])
                           if interval and interval.get(history['end']) is not None else None] if v is not None]
                end = min(endings) if endings else None
                if start > world.end_ts or end is not None and end <= start:
                    continue
                if constrained and start != cursor:
                    raise ValueError(f"versions {cfg['table']}: uncovered or overlapping source interval for {identifier}")
                candidates = [row for row in data[cfg['choices']] if row['__start'] <= start and
                    (row.get('__end') is None or end is not None and end <= row['__end']) and
                    matches_paths(self, data, cfg['choices'], row, cfg['parent'], parent, cfg.get('choice_matches', {})) and
                    all(self.path_value(data, cfg['choices'], row, path) in values
                        for rule in filters for path, values in rule.items()) and
                    (not constrained or matches_paths(self, data, cfg['choices'], row, history['table'], interval,
                                                      {history['choice']: history['value']}))]
                if not candidates:
                    raise ValueError(f"versions {cfg['table']}: no compatible realization for {identifier} at {start}")
                picked = rng.choice(sorted(candidates, key=lambda row: str(row[self.key(cfg['choices'])])),
                                    cfg['table'], identifier, str(start))
                result.append(self.skeleton(cfg, parent, start, {'value': picked[self.key(cfg['choices'])],
                    'start': start, 'end': end, 'sequence': n + 1}, f'{identifier}.{n}', end))
                if add_choice:
                    group = self.path_value(data, cfg['choices'], picked, extra['distinct_by'])
                    alternate = [row for row in candidates if row[self.key(cfg['choices'])] != picked[self.key(cfg['choices'])]
                        and self.path_value(data, cfg['choices'], row, extra['distinct_by']) is not None
                        and self.path_value(data, cfg['choices'], row, extra['distinct_by']) != group]
                    if group is None or not alternate:
                        raise ValueError(f"versions {cfg['table']}: no distinct additional realization for {identifier} at {start}")
                    second = rng.choice(sorted(alternate, key=lambda row: str(row[self.key(cfg['choices'])])),
                                        cfg['table'], identifier, str(start), 'additional-choice')
                    result.append(self.skeleton(cfg, parent, start, {'value': second[self.key(cfg['choices'])],
                        'start': start, 'end': end, 'sequence': n + 1}, f'{identifier}.{n}.additional', end))
                cursor = end
            if constrained and (not intervals or cursor is not None and cursor <= world.end_ts and
                    (parent.get('__end') is None or cursor < parent['__end'])):
                raise ValueError(f"versions {cfg['table']}: incomplete source history for {identifier}")
        return result

    def _tariffs(self, c, data, w, rng):
        out = []
        parents = self.parents(c, data)
        if self.packs:
            parents = self.packs.single_line_reference_rows(c['parent'], parents, data)
        tiering, positions, parent_groups = c.get('tiering'), {}, {}
        if tiering:
            latest = {}
            for row in data[tiering['prices']]:
                if not all(row.get(k) in values for k, values in tiering.get('price_where', {}).items()):
                    continue
                key = row[tiering['price_parent']]
                if key not in latest or row['__start'] >= latest[key]['__start']:
                    latest[key] = row
            prices = {k: float(row[tiering['price_amount']]) for k, row in latest.items()}
            middle = sorted(prices.values())[len(prices)//2] if prices else 0.
            groups = defaultdict(list)
            for parent in parents:
                group = self.path_value(data, c['parent'], parent, tiering['group_by']) if tiering.get('group_by') else None
                groups[group].append(parent[self.key(c['parent'])])
                parent_groups[parent[self.key(c['parent'])]] = group
            for keys in groups.values():
                keys.sort(key=lambda key: (prices.get(key, middle), str(key)))
                positions.update({key: rank / max(1, len(keys)) for rank, key in enumerate(keys)})
        for i, parent in enumerate(parents):
            at = max(parent['__start'], w.start_ts - timedelta(days=3660))
            for kind, values in c['rates'].items():
                vals = {'kind': kind, 'start': at, 'end': None, **values}
                if kind == 'broadband' and c.get('speed_tiers'):
                    vals['speed'] = rng.choice(c['speed_tiers'], c['table'], i, 'tier')
                if tiering:
                    group_terms = tiering.get('group_terms', {}).get(str(parent_groups[parent[self.key(c['parent'])]]), {})
                    terms = {**tiering.get('terms', {}).get(kind, {}), **group_terms.get(kind, {})}
                    for field, values in terms.items():
                        vals[field] = values[min(len(values)-1, int(positions[parent[self.key(c['parent'])]] * len(values)))]
                out.append(self.skeleton(c, parent, at, vals, f'{i}.{kind}'))
        return out

    def _rated_usage(self, c, data, w, rng):
        out, events, consumed = [], [], defaultdict(float)
        service_table, product_table = c['service_table'], c['product_table']
        history = c.get('offering_history')
        for source in c['sources']:
            for row in data[source['table']]:
                at = ts(row[source['time']])
                available = None
                if source.get('delivery'):
                    delivery = source['delivery']
                    arrivals = self.lookup(data, delivery['table'], delivery['source'], row[delivery['source_key']])
                    if not arrivals:
                        continue  # the canonical source has not been delivered by this snapshot
                    available = min(ts(r[delivery['available']]) for r in arrivals)
                service = self.lookup(data, service_table, self.key(service_table), row.get(source['service']))
                if not service:
                    continue
                service = service[0]
                product = self.lookup(data, product_table, self.key(product_table), service.get(c['service_product']))
                if not product:
                    continue
                product = product[0]
                kind = source.get('kind') or source['kinds'].get(str(row.get(source['kind_column'])))
                if not kind:
                    continue
                quantity = (float(source['constants'][kind]) if kind in source.get('constants', {}) else
                            max(0., float(row.get(source['quantities'][kind]) or 0)) * float(source.get('multipliers', {}).get(kind, 1)))
                quantity = round(quantity, 4)
                events.append((at, source['table'], tuple(str(row.get(k)) for k in self.tables[source['table']]['primary_key']), source, row, service, product, kind, quantity, available))
        for i, (at, _, _, source, row, service, product, kind, quantity, available) in enumerate(sorted(events, key=lambda e: e[:3])):
            product_id = product[self.key(product_table)]
            offering = product[c['product_offering']]
            if history:
                versions = self.lookup(data, history['table'], history['entity'], product_id)
                active = [v for v in versions if live(v, at)]
                if not active:
                    continue
                offering = active[-1][history['value']]
            tariffs = self.lookup(data, c['tariff_table'], c['tariff_offering'], offering)
            tariffs = [r for r in tariffs if r[c['tariff_kind']] == kind and live(r, at)]
            if not tariffs:
                continue
            tariff = tariffs[-1]
            month = date(at.year, at.month, 1)
            bucket = (product_id, kind, month)
            remaining = round(max(0., float(tariff[c['tariff_allowance']]) - consumed[bucket]), 4)
            included = min(remaining, quantity)
            rejected = str(row.get(source.get('status', ''), '')) in source.get('rejected_values', [])
            consumed[bucket] += 0 if rejected else quantity
            billable = max(0., quantity-included)
            amount = 0. if rejected else money(billable * float(tariff[c['tariff_rate']]))
            reason = ('rejected' if rejected else 'zero_usage' if quantity == 0 else
                      'included' if billable == 0 else 'zero_price' if float(tariff[c['tariff_rate']]) == 0 else 'chargeable')
            next_month = datetime(at.year+int(at.month == 12), at.month % 12+1, 1)
            deadline = next_month + timedelta(days=int(c.get('deadline_days', 35)))
            delay = rng.uniform(c['table'], i, 'delay') * float(source.get('arrival_hours', 0))
            rated_at = max(at + timedelta(hours=delay), available or at)
            if rated_at > w.end_ts:
                continue
            vals = {'service': service[self.key(service_table)], 'product': product_id,
                    'account': product[c['product_account']], 'tariff': tariff[self.key(c['tariff_table'])],
                    'time': at, 'rated_at': rated_at, 'quantity': quantity, 'included': 0. if rejected else included,
                    'billable': 0. if rejected else billable, 'amount': amount, 'reason': reason,
                    'deadline': deadline, 'period': month, 'source_kind': source['label']}
            for s in c['sources']:
                for output, col in s.get('references', {}).items():
                    vals[output] = row.get(col) if s is source else None
            out.append(self.skeleton(c, service, at, vals, i, meta={'available_at': rated_at}))
        return out

    def _charge_lines(self, c, data, w, rng):
        groups = defaultdict(list)
        for rating in data[c['ratings']]:
            if float(rating[c['rating_amount']]) <= 0:
                continue
            event = ts(rating[c['rating_time']])
            available = ts(rating[c['rating_available']])
            bills = self.lookup(data, c['parent'], c['bill_account'], rating[c['rating_account']])
            eligible = [b for b in bills if ts(b[c['bill_start']]).date() <= event.date()
                        and event.date() <= ts(b[c['bill_end']]).date() and b['__start'] >= available]
            # Late mediation can reach the next bill instead of reopening a closed bill.
            if not eligible:
                eligible = [b for b in bills if b['__start'] >= available and ts(b[c['bill_end']]).date() >= event.date()]
            if not eligible:
                continue
            bill = min(eligible, key=lambda b: b['__start'])
            key = (bill[self.key(c['parent'])], rating[c['rating_product']])
            groups[key].append((bill, rating))
        out = []
        for i, (key, entries) in enumerate(sorted(groups.items(), key=lambda x: str(x[0]))):
            if rng.uniform(c['table'], key, 'missing-charge') < c.get('missing_share', 0):
                continue
            bill = entries[0][0]
            ratings = [r for _, r in entries]
            vals = {'account': bill[c['bill_account']], 'bill': key[0], 'product': key[1],
                    'amount': money(sum(float(r[c['rating_amount']]) for r in ratings)),
                    'date': bill['__start'], 'period_start': bill[c['bill_start']], 'period_end': bill[c['bill_end']]}
            out.append(self.skeleton(c, bill, bill['__start'], vals, i,
                                    meta={'rating_ids': [r[self.key(c['ratings'])] for r in ratings]}))
        for schedule in c.get('schedules', []):
            for plan in data[schedule['table']]:
                start, term = ts(plan[schedule['start']]), int(plan[schedule['term']])
                principal, installment = float(plan[schedule['principal']]), float(plan[schedule['installment']])
                bills = self.lookup(data, c['parent'], c['bill_account'], plan[schedule['account']])
                grouped = defaultdict(list)
                dues = []
                for n in range(1, term + 1):
                    due = month_after(start, n)
                    if due > w.end_ts or plan['__end'] is not None and due > plan['__end']:
                        continue
                    amount = money(principal - installment * (term - 1)) if n == term else installment
                    dues.append((due, amount))
                if plan['__end'] is not None and plan['__end'] < month_after(start, term):
                    dues.append((plan['__end'], money(principal - sum(a for _, a in dues))))
                for due, amount in dues:
                    eligible = [b for b in bills if ts(b[c['bill_start']]).date() <= due.date() <= ts(b[c['bill_end']]).date()]
                    if not eligible:
                        continue
                    bill = min(eligible, key=lambda b: b['__start'])
                    grouped[bill[self.key(c['parent'])]].append((bill, amount))
                for bill_id, entries in grouped.items():
                    bill = entries[0][0]
                    vals = {'account': plan[schedule['account']], 'bill': bill_id,
                            'product': plan[schedule['product']], 'amount': money(sum(a for _, a in entries)),
                            'date': bill['__start'], 'period_start': bill[c['bill_start']], 'period_end': bill[c['bill_end']]}
                    row = self.skeleton(c, bill, bill['__start'], vals,
                                        f'schedule.{plan[self.key(schedule["table"])]}.{bill_id}')
                    row['__preset'].update(schedule.get('preset', {}))
                    row['__preset'][schedule['reference']] = plan[self.key(schedule['table'])]
                    out.append(row)
        return out

    def _allocations(self, c, data, w, rng):
        out = []
        for line in data[c['lines']]:
            for rating_id in line.get('__meta', {}).get('rating_ids', []):
                rows = self.lookup(data, c['parent'], self.key(c['parent']), rating_id)
                if rows:
                    r = rows[0]
                    vals = {'line': line[self.key(c['lines'])], 'amount': r[c['rating_amount']], 'time': line['__start']}
                    out.append(self.skeleton(c, r, line['__start'], vals, len(out)))
        return out

    def _reconciliation(self, c, data, w, rng):
        out = []
        for i, rating in enumerate(self.parents(c, data)):
            allocations = self.lookup(data, c['allocations'], c['allocation_rating'], rating[self.key(c['parent'])])
            expected = float(rating[c['rating_amount']])
            actual = money(sum(float(a[c['allocation_amount']]) for a in allocations))
            deadline = ts(rating[c['deadline']])
            reason = rating[c['reason']]
            state = ('included' if reason == 'included' else 'zero_charge' if expected == 0 else
                     'billed' if actual >= expected-0.005 else 'pending' if deadline > w.end_ts else 'missing_charge')
            vals = {'snapshot': w.end_ts, 'expected': expected, 'actual': actual,
                    'difference': money(max(0., expected-actual)), 'state': state}
            out.append(self.skeleton(c, rating, w.end_ts, vals, i))
        return out

    def _visits(self, c, data, w, rng):
        if c.get('execution') is not None:
            from .visit_execution import build
            return build(self, c, data, w, rng)
        out = []
        for i, parent in enumerate(self.parents(c, data)):
            timing = dict(c)
            for rule in c.get('timing_rules', []):
                if all(self.path_value(data, c['parent'], parent, path) in values
                       for path, values in rule.get('where', {}).items()):
                    timing.update({k: v for k, v in rule.items() if k != 'where'})
            def draw(option, default, *key):
                low, high = timing.get(option, default)
                return low + (high-low) * rng.uniform(c['table'], i, option, *key)

            limit = w.end_ts
            reference_end = None
            # Completion must fit the work's referenced service and ticket lifetimes.
            for fk in self.tables[c['parent']].get('foreign_keys', []):
                if len(fk['columns']) != 1:
                    continue
                for linked in self.lookup(data, fk['references_table'], fk['references_columns'][0],
                                          parent.get(fk['columns'][0])):
                    if linked['__end'] is not None:
                        reference_end = min(reference_end, linked['__end']) if reference_end is not None else linked['__end']
                        limit = min(limit, linked['__end'])
            at = parent['__start'] + timedelta(hours=draw('lead_hours', [4, 72]))
            duration = timedelta(hours=draw('slot_hours', [1.5, 3]))
            if at + duration > limit:
                # No attendance occurred. Generic parent values are not evidence
                # of completed work, an access failure, or consumed parts.
                expired = reference_end is not None and reference_end <= w.end_ts
                if expired and reference_end < parent['__start']:
                    raise ValueError(f"visits {c['table']}: work starts after a referenced lifetime ends")
                columns = {column['name']: column for column in self.tables[c['parent']]['columns']}
                allowed = columns.get(c['order_state'], {}).get('allowed_values', [])
                candidates = (('cancelled', 'canceled', 'rejected') if expired else
                              ('pending', 'held', 'acknowledged', 'scheduled', 'queued', 'requested', 'open'))
                state = next((value for value in candidates if not allowed or value in allowed), None)
                if state is None:
                    raise ValueError(f"visits {c['table']}: mapped work state has no {'cancelled' if expired else 'pending'} value")
                if any(not columns.get(c[field], {}).get('nullable', True) for field in ('order_outcome', 'order_end')):
                    raise ValueError(f"visits {c['table']}: unattempted work requires nullable outcome and completion columns")
                parent[c['order_state']] = state
                parent[c['order_outcome']] = None
                parent[c['order_end']] = None
                parent['__end'] = reference_end if expired else None
                continue
            repeat = rng.uniform(c['table'], i, 'repeat') < c.get('repeat_share', .15)
            cancelled = rng.uniform(c['table'], i, 'cancel') < c.get('cancel_share', .05)
            repeat_delay = timedelta(hours=draw('repeat_after_hours', [24, 120]))
            count = 2 if repeat and not cancelled and at+duration+repeat_delay+duration <= limit else 1
            final_end = at + (duration+repeat_delay if count == 2 else timedelta()) + duration
            parent[c['order_state']] = 'cancelled' if cancelled else 'completed'
            parent[c['order_outcome']] = ('customer_not_home' if cancelled else
                'repeat_visit_needed' if count == 2 else 'completed_first_visit')
            parent[c['order_end']] = None if cancelled else final_end
            parent['__end'] = None if cancelled else final_end
            for j in range(count):
                start = at + (duration+repeat_delay if j else timedelta())
                state = 'cancelled' if cancelled and j == 0 else 'failed' if count == 2 and j == 0 else 'completed'
                arrival_delay = min(timedelta(minutes=draw('arrival_minutes', [0, 60], j)), duration)
                arrival = None if state == 'cancelled' else start + arrival_delay
                vals = {'start': start, 'end': start+duration, 'arrival': arrival,
                        'state': state, 'sequence': j+1}
                out.append(self.skeleton(c, parent, start, vals, f'{i}.{j}', parent['__end']))
        return out

    def _observations(self, c, data, w, rng):
        out = []
        for i, parent in enumerate(self.parents(c, data)):
            event = ts(parent[c['event_time']])
            duplicate = rng.uniform(c['table'], i, 'duplicate') < c.get('duplicate_share', 0)
            for j in range(1+int(duplicate)):
                delay = rng.uniform(c['table'], i, j, 'arrival') * c.get('max_delay_hours', 0)
                arrival = event + timedelta(hours=delay+j*.01)
                if arrival > w.end_ts:
                    continue
                processed = arrival + timedelta(seconds=rng.integer(1, 120, c['table'], i, j, 'process'))
                if processed > w.end_ts:
                    continue
                vals = {'event': event, 'arrival': arrival, 'processed': processed, 'sequence': j+1,
                        'duplicate': j > 0, 'source_key': str(parent[self.key(c['parent'])])}
                out.append(self.skeleton(c, parent, event, vals, f'{i}.{j}'))
        return out

    def _performance(self, c, data, w, rng):
        out = []
        for i, parent in enumerate(self.parents(c, data)):
            product = self.related(data, c['parent'], parent, c['product_path'])
            if product is None:
                continue
            for d in range((w.end-w.start).days+1):
                at = w.start_ts+timedelta(days=d, hours=12)
                if not live(parent, at):
                    continue
                histories = self.lookup(data, c['history'], c['history_entity'], product[self.key(c['product_table'])])
                active = [h for h in histories if live(h, at)]
                if not active:
                    continue
                offering = active[-1][c['history_value']]
                rates = self.lookup(data, c['tariffs'], c['tariff_offering'], offering)
                rate = next((r for r in rates if r[c['tariff_kind']] == 'broadband' and live(r, at)), None)
                if rate is None:
                    continue
                speed = float(rate[c['tariff_speed']])
                # Background throughput variation can be independent of recorded network incidents.
                impaired = rng.uniform(c['table'], i, d, 'impaired') < c.get('impaired_share', .08)
                incident_impaired = False
                impacts = []
                if c.get('impacts'):
                    impacts = self.lookup(data, c['impacts'], c['impact_service'], parent[self.key(c['parent'])])
                    incident_impaired = any(r['__start'] < at+timedelta(hours=12) and
                        (r['__end'] is None or r['__end'] > at-timedelta(hours=12)) for r in impacts)
                    impaired = impaired or incident_impaired
                if c.get('quality_impairment_source', 'throughput') == 'impacts':
                    # Empty or reversed intervals supply no observed quality loss. Keep the
                    # legacy throughput path unchanged, including its existing overlap rule.
                    quality_impaired = any(r['__start'] < at+timedelta(hours=12) and
                        (r['__end'] is None or r['__end'] > max(r['__start'], at-timedelta(hours=12)))
                        for r in impacts)
                else:
                    quality_impaired = impaired
                fraction = .25+.35*rng.uniform(c['table'], i, d, 'speed') if impaired else .75+.23*rng.uniform(c['table'], i, d, 'speed')
                vals = {'day': at.date(), 'speed': speed*fraction, 'sold_speed': speed,
                        'latency': 60. if quality_impaired else float(c.get('healthy_latency_ms', 12.)),
                        'availability': 98. if quality_impaired else 99.99,
                        'drop_rate': .02 if quality_impaired else .001}
                if 'quality_exposure' in c:
                    from .network_realism import baseline, exposure_metrics
                    identity = parent[self.key(c['parent'])]
                    model = c['quality_exposure']
                    healthy = baseline(model, rng, c['table'], identity, 'quality-baseline')
                    start = max(at-timedelta(hours=12), parent['__start'])
                    end = min(at+timedelta(hours=12), parent['__end'] or at+timedelta(hours=12))
                    quality = exposure_metrics(model, healthy, impacts, self.key(c['impacts']), start, end,
                                               rng, c['table'], identity, 'quality-impact')
                    # The daily background speed draw remains independent of incident exposure.
                    background = rng.uniform(c['table'], i, d, 'impaired') < c.get('impaired_share', .08)
                    u = rng.uniform(c['table'], i, d, 'speed')
                    vals['speed'] = speed * ((.25+.35*u) if background else (.75+.23*u)) * quality.pop('speed_factor')
                    vals.update(quality)
                for rule in c.get('context_histories', []):
                    context = [h for h in self.lookup(data, rule['table'], rule['entity'], parent[self.key(c['parent'])]) if live(h, at)]
                    if context:
                        vals[rule['field']] = context[0][rule['value']]
                out.append(self.skeleton(c, parent, at, vals, f'{i}.{d}'))
        return out

    def _ports(self, c, data, w, rng):
        return [self.skeleton(c, p, p['__start'], {'number': j+1, 'speed': c.get('speed', 10000)}, f'{i}.{j}', p['__end'])
                for i, p in enumerate(self.parents(c, data)) for j in range(int(c.get('per_parent', 2)))]

    def _links(self, c, data, w, rng):
        parents = data[c['node_table']]
        out = []
        for i, node in enumerate(parents):
            other = parents[(i+1) % len(parents)]
            if other is node:
                continue
            a = self.lookup(data, c['parent'], c['port_node'], node[self.key(c['node_table'])])
            b = self.lookup(data, c['parent'], c['port_node'], other[self.key(c['node_table'])])
            if not a or not b:
                continue
            at = max(a[0]['__start'], b[-1]['__start'])
            speed = c.get('speed', 10000)
            if 'port_capacity' in c:
                from math import isfinite
                values = [port.get(c['port_capacity']) for port in (a[0], b[-1])]
                if any(isinstance(value, bool) or not isinstance(value, (int, float, Decimal))
                       or not isfinite(value) or value <= 0 for value in values):
                    raise ValueError(f"links {c['table']}: endpoint capacity must be finite and positive")
                speed = min(*values, c['speed']) if 'speed' in c else min(values)
            out.append(self.skeleton(c, a[0], at, {'other_port': b[-1][self.key(c['parent'])], 'speed': speed}, i))
        return out

    def _executions(self, c, data, w, rng):
        out = []
        authority = c.get('authorization')
        authorized = {}
        if authority:
            for decision in data[authority['table']]:
                authorized.setdefault(decision.get(authority['reference']), []).append(decision)
        for i, parent in enumerate(self.parents(c, data)):
            if self.path_value(data, c['parent'], parent, c['mode_path']) != 'execute':
                continue
            at = parent['__start'] + timedelta(minutes=6)
            if authority:
                decisions = authorized.get(parent[self.key(c['parent'])], [])
                if len(decisions) != 1 or decisions[0].get(authority['decision']) != authority['permit_value']:
                    continue
                evaluated = decisions[0].get(authority['time'])
                if not isinstance(evaluated, datetime) or evaluated < parent['__start']:
                    continue
                at = max(at, evaluated)
            if at > w.end_ts:
                continue
            vals = {'action': self.path_value(data, c['parent'], parent, c['action_path']),
                    'state': 'failed' if rng.uniform(c['table'], i, 'failure') < c.get('failure_share', .15) else 'succeeded',
                    'time': at}
            out.append(self.skeleton(c, parent, at, vals, i))
        return out

    def _outcomes(self, c, data, w, rng):
        out = []
        for i, parent in enumerate(self.parents(c, data)):
            at = parent['__start']+timedelta(minutes=30)
            if at > w.end_ts:
                continue
            success = str(parent.get(c['state'])) in c['success_values']
            low, high = c.get('before_range', [80, 99])
            before = low + (high-low)*rng.uniform(c['table'], i, 'before')
            after = before*(.45+.2*rng.uniform(c['table'], i)) if success else before
            out.append(self.skeleton(c, parent, at, {'before': before, 'after': after,
                                                    'success': success and after <= float(self.path_value(data, c['parent'], parent, c['target_path'])), 'time': at}, i))
        return out

    def temporal(self, name, skeletons, anchor, data):
        rules = [r for r in self.binding.get('temporal_references', []) if r['table'] == name]
        if not rules:
            return skeletons
        out = []
        for skeleton in skeletons:
            preset = skeleton.setdefault('__preset', {})
            parent = skeleton.get('__parent')
            keep = True
            for rule in rules:
                entity = preset.get(rule['source_column'])
                if entity is None and parent is not None and anchor:
                    if rule['source_column'] in anchor['columns']:
                        entity = parent[anchor['references_columns'][anchor['columns'].index(rule['source_column'])]]
                    else:
                        entity = self.path_value(data, anchor['references_table'], parent, rule['source_column'])
                at = ts(preset.get(rule.get('time_column'), skeleton['__start']))
                found = self.lookup(data, rule['history'], rule['entity'], entity)
                found = [r for r in found if live(r, at)]
                if len(found) > 1:
                    raise ValueError(f'temporal reference {name}: overlapping history for {entity!r}')
                if not found:
                    keep = False
                    break
                preset[rule['column']] = found[0][rule['value']]
                skeleton['__fixed_start'] = True
            if keep:
                out.append(skeleton)
        return out
