"""Opt-in string encodings of a generated row's actual public dates."""
from datetime import date, datetime, time, timezone
import json


class EncodedTemporals:
    def __init__(self, spec, binding):
        from .row_calculations import record_outputs
        tables = {t['name']: t for t in spec['tables']}
        self.configs = (binding or {}).get('encoded_temporals', {})
        self.columns = {}
        if not isinstance(self.configs, dict):
            raise ValueError('encoded_temporals must map table names to encoding lists')
        derived = (binding or {}).get('derived', {})
        builders = (binding or {}).get('behaviors', [])
        for name, models in self.configs.items():
            if name not in tables or not isinstance(models, list) or name in derived:
                raise ValueError('encoded_temporals requires a generated table and an encoding list')
            table = tables[name]
            columns = {c['name']: c for c in table['columns']}
            self.columns[name] = columns
            protected = set(table.get('primary_key', []))
            protected.update(c for fk in table.get('foreign_keys', []) for c in fk['columns'])
            protected.update(c for key in table.get('unique_keys', []) for c in key)
            explicit = set()
            for cfg in builders:
                if cfg.get('table') == name:
                    explicit.update(record_outputs(cfg))
            for cfg in (binding or {}).get('concepts', {}).values():
                if cfg.get('table') == name:
                    explicit.update(cfg.get('fields', {}).values())
            outputs = set()
            for model in models:
                if not isinstance(model, dict) or set(model) - {'column', 'format', 'start', 'end'}:
                    raise ValueError('encoded_temporals has unknown encoding options')
                output = model.get('column')
                if (not isinstance(output, str) or columns.get(output, {}).get('type') != 'string'
                        or output in protected or output in outputs or output in explicit):
                    raise ValueError('encoded_temporals output must be a distinct non-key string without another producer')
                if any(k in columns[output] for k in ('allowed_values', 'null_when', 'offset', 'weights_by')):
                    raise ValueError('encoded_temporals output cannot combine value-generation settings')
                kind = model.get('format')
                if not isinstance(kind, str) or kind not in {'iso8601', 'time_period'} or kind == 'iso8601' and 'end' in model:
                    raise ValueError('encoded_temporals format must be iso8601 or time_period with compatible boundaries')
                for key in ('start', 'end'):
                    if key == 'end' and key not in model:
                        continue
                    source = model.get(key)
                    if not isinstance(source, str) or columns.get(source, {}).get('type') not in {'date', 'timestamp'}:
                        raise ValueError('encoded_temporals boundaries must name public DATE or TIMESTAMP columns')
                outputs.add(output)

    @staticmethod
    def instant(value):
        if isinstance(value, datetime):
            return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value
        if isinstance(value, date):
            return datetime.combine(value, time())
        raise ValueError('encoded_temporals boundary is not a native date or timestamp')

    def expected(self, row, model):
        start = row.get(model['start'])
        end = row.get(model['end']) if 'end' in model else None
        if start is None:
            if end is not None:
                raise ValueError('encoded_temporals cannot encode an end without a start')
            return None
        start = self.instant(start)
        end = self.instant(end) if end is not None else None
        if end is not None and end < start:
            raise ValueError('encoded_temporals period ends before it starts')
        stamp = lambda value: value.isoformat(timespec='microseconds') + 'Z' if value is not None else None
        if model['format'] == 'iso8601':
            return stamp(start)
        return json.dumps({'startDateTime': stamp(start), 'endDateTime': stamp(end)}, separators=(',', ':'))

    def apply(self, name, rows):
        for row in rows:
            for model in self.configs.get(name, []):
                value = self.expected(row, model)
                if value is None and not self.columns[name][model['column']].get('nullable', True):
                    raise ValueError('encoded_temporals null source for required output: ' + name)
                row[model['column']] = value

    def validate_readback(self, data):
        for name, models in self.configs.items():
            for row in data.get(name, []):
                for model in models:
                    if row.get(model['column']) != self.expected(row, model):
                        raise ValueError('encoded_temporals public source or encoded output changed: ' + name)
