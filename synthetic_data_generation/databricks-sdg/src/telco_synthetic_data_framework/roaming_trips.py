"""Opt-in customer-keyed trips for a mapped generic roaming event table."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_FLOOR
import math
from numbers import Real

from .spec import period_column, table_index


class RoamingTrips:
    """One shared trip per selected customer and reporting window, without extra tables."""

    def __init__(self, spec, binding, world, rng):
        self.config = (binding or {}).get('parameters', {}).get('roaming_trips')
        self.table = None
        self.edges = []
        self._indexes = {}
        self._trips = {}
        if self.config is None:
            return
        self.tables, self.world, self.rng = table_index(spec), world, rng
        cfg = self.config
        def fail(message):
            raise ValueError('roaming_trips: ' + message)
        if not isinstance(cfg, dict):
            fail('requires an object or null')
        allowed = {'table', 'parent', 'customer_path', 'time', 'traveller_share',
                   'duration_days', 'segment_column', 'segment_factors', 'duration_columns'}
        if set(cfg) - allowed:
            fail('unknown settings: ' + ', '.join(sorted(set(cfg) - allowed)))
        concepts = (binding or {}).get('concepts', {})
        self.customer_table = concepts.get('customer', {}).get('table')
        self.table, self.parent, self.time = cfg.get('table'), cfg.get('parent'), cfg.get('time')
        if any(not isinstance(n, str) or n not in self.tables
               for n in (self.table, self.parent, self.customer_table)):
            fail('table, parent and bound customer must name known tables')
        customer = self.tables[self.customer_table]
        if len(customer.get('primary_key', [])) != 1:
            fail('bound customer requires a single-column primary key')
        self.customer_key = customer['primary_key'][0]
        target = self.tables[self.table]
        columns = {c['name']: c for c in target['columns']}
        if (not isinstance(self.time, str) or self.time not in columns or columns[self.time].get('type') != 'timestamp'
                or columns[self.time].get('role') != 'start_time' or period_column(target)):
            fail('time must map a timestamp start_time on a nonperiodic event table')
        if any(c.get('role') == 'end_time' and c['type'] != 'timestamp' for c in target['columns']):
            fail('event end_time columns must use timestamp precision')
        volume = world.volumes.get(self.table, {})
        anchors = [f for f in target.get('foreign_keys', [])
                   if f['references_table'] == self.parent and len(f['columns']) == 1
                   and len(f['references_columns']) == 1]
        via = volume.get('via')
        if via is not None:
            anchors = [f for f in anchors if f['columns'] == via]
        if (len(anchors) != 1 or volume.get('per') != self.parent
                or any(k in volume for k in ('rows', 'exact', 'total', 'catalog_entries'))):
            fail('requires an unambiguous generic per-parent mean volume; exact/rows/total/catalog entries are unsupported')
        self.anchor = anchors[0]
        if any(v.get('table') == self.table for v in concepts.values()):
            fail('target cannot also be a bound pack table')
        if any(v.get('table') == self.table for v in (binding or {}).get('behaviors', [])):
            fail('target cannot also have a behavior builder')
        if any(v.get('to') == self.table for v in (binding or {}).get('effects', [])):
            fail('target cannot also receive effect-generated rows')
        path = cfg.get('customer_path')
        if not isinstance(path, str) or not path or any(not part for part in path.split('.')):
            fail('customer_path must contain foreign-key column names from parent to bound customer')
        self.path = []
        current = self.parent
        self.edges.append((self.table, current))
        for column in path.split('.'):
            matches = [f for f in self.tables[current].get('foreign_keys', [])
                       if f['columns'] == [column] and len(f['references_columns']) == 1
                       and f['references_table'] in self.tables
                       and f['references_columns'] == self.tables[f['references_table']].get('primary_key')]
            if len(matches) != 1:
                fail(f'customer_path hop {current}.{column} must identify one single-column foreign key')
            fk = matches[0]
            self.path.append((current, fk))
            current = fk['references_table']
            self.edges.append((self.table, current))
        if current != self.customer_table or self.path[-1][1]['references_columns'] != [self.customer_key]:
            fail('customer_path must terminate at the bound customer primary key')
        if self.table in {n for n, _ in self.path} or self.customer_table == self.table:
            fail('customer_path cannot traverse the target event table')
        share = cfg.get('traveller_share')
        if not self._finite(share) or not 0 <= share <= 1:
            fail('traveller_share must be finite and between zero and one')
        duration = cfg.get('duration_days')
        if (not isinstance(duration, list) or len(duration) != 2 or
                any(not isinstance(v, int) or isinstance(v, bool) or v < 1 for v in duration)
                or duration[1] < duration[0]):
            fail('duration_days requires a positive ordered integer pair')
        self.segment = cfg.get('segment_column')
        factors = cfg.get('segment_factors', {})
        if (not isinstance(factors, dict) or (factors and self.segment is None)
                or (self.segment is not None and (not isinstance(self.segment, str)
                    or self.segment not in {c['name'] for c in customer['columns']}))
                or any(not isinstance(k, str) or not self._finite(v) or v < 0 or share * v > 1
                       for k, v in factors.items())):
            fail('segment_factors require a mapped customer segment column and finite nonnegative factors with probability at most one')
        self.duration_columns = cfg.get('duration_columns', {})
        expected = {c['name'] for c in target['columns'] if c.get('role') == 'duration'}
        units = {'seconds': 1, 'minutes': 60, 'hours': 3600, 'days': 86400}
        if (not isinstance(self.duration_columns, dict) or set(self.duration_columns) != expected
                or any(not isinstance(unit, str) or unit not in units
                       for unit in self.duration_columns.values())):
            fail('duration_columns must map every duration-role column to seconds, minutes, hours or days')
        self.duration_units = {column: units[unit] for column, unit in self.duration_columns.items()}
        self.minimum_seconds = 0.0
        for column, seconds in self.duration_units.items():
            definition = columns[column]
            minimum = definition.get('minimum', 0) or 0
            if (definition['type'] not in {'int', 'long', 'double', 'decimal'}
                    or not self._finite(minimum) or minimum < 0 or definition.get('allowed_values')):
                fail('duration columns require numeric types, finite nonnegative minima and no allowed_values')
            self.minimum_seconds = max(self.minimum_seconds, float(minimum) * seconds)
        ticket = concepts.get('ticket', {}).get('table')
        if ticket:
            self.edges.append((ticket, self.table))

    @staticmethod
    def _finite(value):
        return isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value)

    def check_order(self, order):
        if self.table is not None:
            position = {name: i for i, name in enumerate(order)}
            for after, before in self.edges:
                if position[before] >= position[after]:
                    raise ValueError(f'roaming_trips: dependency {after} requires {before} first; mapping creates a cycle')

    def _row(self, data, table, column, key):
        rows = data.get(table, [])
        cache_key = (table, column)
        cached = self._indexes.get(cache_key)
        if cached is None or cached[0] != len(rows):
            cached = (len(rows), {row.get(column): row for row in rows})
            self._indexes[cache_key] = cached
        return cached[1].get(key)

    def chain(self, data, parent):
        rows = [parent]
        for _, fk in self.path:
            row = self._row(data, fk['references_table'], fk['references_columns'][0],
                            rows[-1].get(fk['columns'][0]))
            if row is None:
                return []
            rows.append(row)
        return rows

    def trip(self, customer):
        key = customer[self.customer_key]
        if key in self._trips:
            return self._trips[key]
        cfg, world = self.config, self.world
        factor = cfg.get('segment_factors', {}).get(str(customer.get(self.segment)), 1.0)
        parts = ('roaming_trips', self.table, self.customer_table, key, world.start, world.end)
        result = None
        if self.rng.uniform(*parts, 'traveller') < cfg['traveller_share'] * factor:
            low = max(world.start_ts, customer['__start'])
            high = min(world.end_ts, customer.get('__end') or world.end_ts)
            available = max(0, int((high - low).total_seconds() // 86400))
            minimum, maximum = cfg['duration_days']
            if available >= minimum:
                days = self.rng.integer(minimum, min(maximum, available), *parts, 'duration')
                duration = timedelta(days=days)
                start = low + (high - low - duration) * self.rng.uniform(*parts, 'start')
                result = (start, start + duration)
        self._trips[key] = result
        return result

    def window(self, data, parent):
        rows = self.chain(data, parent)
        if not rows:
            return None
        trip = self.trip(rows[-1])
        if trip is None:
            return None
        low = max(trip[0], *(r['__start'] for r in rows))
        # Event windows are half-open, including finite service and customer ends.
        high = min(trip[1], *(r.get('__end') or self.world.end_ts for r in rows))
        return (low, high) if high > low else None

    def interval(self, data, parent):
        window = self.window(data, parent)
        if window is None:
            return None
        low, end = window
        high = end - timedelta(seconds=self.minimum_seconds, microseconds=1)
        return (low, high) if high >= low else None

    def finalize_event(self, row, limit):
        """Bound explicit numeric durations before later tables consume the event."""
        timestamp = row[self.time]
        for column, seconds in self.duration_units.items():
            value = row.get(column)
            if value is None:
                continue
            remaining = max(0, (limit - timestamp).total_seconds()) / seconds
            if isinstance(value, int):
                ceiling = math.floor(remaining)
            elif isinstance(value, Decimal):
                ceiling = Decimal(str(remaining)).quantize(Decimal(1).scaleb(value.as_tuple().exponent), rounding=ROUND_FLOOR)
            else:
                ceiling = remaining
            row[column] = min(value, ceiling)

    def validate_readback(self, data):
        """Reject incompatible later reconciliation rather than repairing published rows."""
        if self.table is None:
            return
        columns = self.tables[self.table]['columns']
        for event in data.get(self.table, []):
            parent = self._row(data, self.parent, self.anchor['references_columns'][0],
                               event.get(self.anchor['columns'][0]))
            window = self.window(data, parent) if parent is not None else None
            timestamp = event.get(self.time)
            if window is None or not isinstance(timestamp, datetime) or not window[0] <= timestamp < window[1]:
                raise ValueError('roaming_trips: final event start or ownership is outside its trip lifetime')
            limit = window[1]
            if (not window[0] <= event['__start'] < limit
                    or (event.get('__end') is not None and not timestamp <= event['__end'] <= limit)):
                raise ValueError('roaming_trips: final event internal lifetime is outside its trip lifetime')
            for column in columns:
                value = event.get(column['name'])
                if column.get('role') == 'end_time' and value is not None:
                    if not isinstance(value, datetime) or not timestamp <= value <= limit:
                        raise ValueError('roaming_trips: final event end is outside its trip lifetime')
            for column, seconds in self.duration_units.items():
                value = event.get(column)
                if value is not None and (not math.isfinite(float(value)) or value < 0
                        or timestamp + timedelta(seconds=float(value) * seconds) > limit):
                    raise ValueError('roaming_trips: final event duration is outside its trip lifetime')

    def exposure(self, data):
        """Care sees only actual generated roaming events, never an independently sampled trip."""
        result = defaultdict(set)
        if self.table is None:
            return result
        for event in data.get(self.table, []):
            parent = self._row(data, self.parent, self.anchor['references_columns'][0],
                               event.get(self.anchor['columns'][0]))
            if parent is None:
                continue
            rows = self.chain(data, parent)
            timestamp = event.get(self.time)
            if rows and isinstance(timestamp, datetime):
                result[rows[-1][self.customer_key]].add(timestamp.date())
        return result
