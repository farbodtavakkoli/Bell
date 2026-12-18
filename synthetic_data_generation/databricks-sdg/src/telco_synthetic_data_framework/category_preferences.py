"""Optional entity preferences for recurring event categories before row finalization."""
from __future__ import annotations

import math


class CategoryPreferences:
    """Keep an entity's preferred value, with explicit independent event choices."""

    def __init__(self, tables, binding):
        self.tables = tables
        items = (binding or {}).get('parameters', {}).get('event_category_preferences')
        self.by_table, self.paths, self.expected = {}, {}, []
        if items is None:
            return
        if not isinstance(items, list):
            self.fail('requires a list of mappings')
        occupied = set()
        producers = set((binding or {}).get('derived', {}))
        producers.update(cfg.get('table') for cfg in (binding or {}).get('behaviors', []))
        producers.update(cfg.get('table') for cfg in (binding or {}).get('concepts', {}).values())
        for cfg in items:
            if not isinstance(cfg, dict) or set(cfg) != {'table', 'column', 'entity', 'independent_share'}:
                self.fail('each mapping requires table, column, entity and independent_share')
            if any(not isinstance(cfg[k], str) or not cfg[k] for k in ['table', 'column', 'entity']):
                self.fail('table, column and entity must be nonempty strings')
            table = tables.get(cfg['table'])
            if table is None or cfg['table'] in producers or len(table.get('primary_key', [])) != 1:
                self.fail('table requires ordinary rows with one primary key')
            column = next((c for c in table['columns'] if c['name'] == cfg['column']), {})
            keys = set(table.get('primary_key', []))
            keys.update(c for fk in table.get('foreign_keys', []) for c in fk['columns'])
            keys.update(c for group in table.get('unique_keys', []) for c in group)
            if (column.get('type') != 'string' or column.get('role') != 'category'
                    or not column.get('allowed_values') or column.get('nullable', True)
                    or cfg['column'] in keys or set(column) & {'weights_by', 'null_when', 'default'}):
                self.fail('column requires a required non-key string category with static declared values')
            share = cfg['independent_share']
            if type(share) not in (int, float) or not math.isfinite(share) or not 0 <= share <= 1:
                self.fail('independent_share must be a probability from zero to one')
            marker = cfg['table'], cfg['column']
            if marker in occupied:
                self.fail('each output column may have only one preference')
            occupied.add(marker)
            if any(e.get('table') == cfg['table'] and e.get('column') == cfg['column']
                   for e in (binding or {}).get('effects', [])):
                self.fail('category output cannot have a competing effect')
            if any(e.get('type') == 'follow_up' and e.get('from') == cfg['table']
                   and e.get('to') == cfg['table'] for e in (binding or {}).get('effects', [])):
                self.fail('self-copy follow-ups require their own preference finalization')
            owner = table
            hops = []
            parts = cfg['entity'].split('.')
            for field in parts[:-1]:
                fk = next((f for f in owner.get('foreign_keys', []) if f['columns'] == [field]), None)
                definition = next((c for c in owner['columns'] if c['name'] == field), {})
                if (fk is None or definition.get('nullable', True)
                        or fk['references_columns'] != tables[fk['references_table']].get('primary_key')):
                    self.fail('entity path requires required single-column primary-key references')
                hops.append((owner['name'], field, fk['references_table'], fk['references_columns'][0]))
                owner = tables[fk['references_table']]
            leaf = next((c for c in owner['columns'] if c['name'] == parts[-1]), {})
            owner_keys = set(owner.get('primary_key', [])) | {f['columns'][0] for f in owner.get('foreign_keys', []) if len(f['columns']) == 1}
            if (parts[-1] not in owner_keys or leaf.get('nullable', True)
                    or leaf.get('type') not in {'string', 'int', 'long'}):
                self.fail('entity path must end at a required identifier or reference')
            self.paths[marker] = hops
            self.by_table.setdefault(cfg['table'], []).append(dict(cfg))

    @staticmethod
    def fail(message):
        raise ValueError('event_category_preferences: ' + message)

    def check_order(self, order):
        positions = {name: index for index, name in enumerate(order)}
        for (source, _), hops in self.paths.items():
            if any(positions[target] >= positions[source] for _, _, target, _ in hops):
                self.fail('entity references must be settled before event generation')

    def apply(self, name, row, rng, resolve, protected):
        from .generate import _ranked_weights, _stem
        for cfg in self.by_table.get(name, []):
            column = cfg['column']
            if column in protected:
                continue
            entity = resolve(cfg['entity'])
            if entity is None:
                self.fail('entity reference is unavailable')
            definition = next(c for c in self.tables[name]['columns'] if c['name'] == column)
            values = list(definition['allowed_values'])
            weights = _ranked_weights(values, rng, _stem(column), definition)
            preferred = rng.choice(values, 'event-category-preference', name, column, cfg['entity'], entity, weights=weights)
            identity = row[self.tables[name]['primary_key'][0]]
            # Independent choices retain the ordinary event draw, including its
            # declared weights. They may choose the preferred value again.
            if rng.uniform('event-category-independent', name, column, identity) >= cfg['independent_share']:
                row[column] = preferred
            self.expected.append((name, identity, cfg, entity, row[column]))

    def validate_readback(self, data):
        indexes = {}
        for name, identity, cfg, entity, selected in self.expected:
            event_key = self.tables[name]['primary_key'][0]
            if (name, event_key) not in indexes:
                events = {}
                for event in data.get(name, []):
                    value = event.get(event_key)
                    if value is None or value in events:
                        self.fail('final event identities must be present and unique')
                    events[value] = event
                indexes[name, event_key] = events
            row = indexes[name, event_key].get(identity)
            if row is None:
                self.fail('selected event is missing from final data')
            current = row
            for _, field, target, key in self.paths[name, cfg['column']]:
                if (target, key) not in indexes:
                    values = {}
                    for item in data.get(target, []):
                        identity = item.get(key)
                        if identity in values:
                            self.fail('entity references must identify one row')
                        values[identity] = item
                    indexes[target, key] = values
                current = indexes[target, key].get(current.get(field))
                if current is None:
                    self.fail('entity reference changed after preference selection')
            actual = current.get(cfg['entity'].split('.')[-1])
            if actual != entity or row.get(cfg['column']) != selected:
                self.fail('entity or selected category changed after preference selection')
