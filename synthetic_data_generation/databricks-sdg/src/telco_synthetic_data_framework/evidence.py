"""Exact point-in-time observation selection for optional mapped consumers."""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timezone
from decimal import Decimal
from math import isfinite


NUMERIC = {'int', 'long', 'double', 'decimal'}


def _finite(value):
    try:
        return type(value) in {int, float, Decimal} and isfinite(value)
    except (ValueError, OverflowError):
        return False


def _kind(column):
    return str((column or {}).get('type', '')).lower().split('(')[0]


def _path(tables, name, path):
    if not isinstance(path, str) or not path:
        return None
    parts = path.split('.')
    for i, part in enumerate(parts):
        col = next((c for c in tables.get(name, {}).get('columns', []) if c['name'] == part), None)
        if col is None or i == len(parts) - 1:
            return col
        fk = next((f for f in tables[name].get('foreign_keys', [])
                   if f['columns'] == [part] and len(f['references_columns']) == 1), None)
        if fk is None:
            return None
        name = fk['references_table']


def output_columns(cfg):
    if not isinstance(cfg, dict):
        return set()
    result = set(cfg.get('copy', {})) if isinstance(cfg.get('copy', {}), dict) else set()
    fresh = cfg.get('freshness')
    if isinstance(fresh, dict):
        result.update(fresh.get(k) for k in ('age_hours', 'weight', 'version_column') if isinstance(fresh.get(k), str))
    return result


def _lifecycle_clock(table):
    return next((c for role in ('created_at', 'start_time') for c in table['columns']
                 if c.get('role') == role and c.get('type') in {'date', 'timestamp'}), None)


def consumer_clocks(table, cfg, at):
    """Resolve required public clocks without replacing ordinary lifecycle generation."""
    errors, clocks = [], []
    first = _lifecycle_clock(table)
    if first is not None:
        clocks.append(first['name'])
    if 'consumer_time' in cfg:
        explicit = cfg['consumer_time']
        if not isinstance(explicit, str) or not explicit:
            errors.append(f'{at}: latest_available consumer_time must name a required public timestamp clock')
        elif explicit not in clocks:
            clocks.append(explicit)
    if not clocks:
        errors.append(f'{at}: latest_available requires a public consumer timestamp clock or explicit consumer_time')
    columns = {c['name']: c for c in table['columns']}
    keys = set(table.get('primary_key', [])) | {c for fk in table.get('foreign_keys', []) for c in fk['columns']}
    for name in clocks:
        column = columns.get(name)
        if _kind(column) != 'timestamp' or column.get('nullable', True):
            errors.append(f'{at}: latest_available public consumer clock {name!r} must be a required TIMESTAMP')
        if name in keys or name in output_columns(cfg):
            errors.append(f'{at}: latest_available public consumer clock cannot overlap keys, evidence or freshness outputs')
    return clocks, errors


def validate_outputs(consumer, cfg, at, tables):
    outputs = output_columns(cfg)
    if isinstance(cfg, dict):
        target = consumer.get('table', consumer.get('to'))
        if target in tables:
            clocks, _ = consumer_clocks(tables[target], cfg, at)
            outputs.update(clocks)
    assigned = set()
    for key in ('preset', 'source_paths', 'parent_paths', 'numeric_ranges', 'reference_choices', 'numeric_transforms', 'text_templates'):
        if isinstance(consumer.get(key), dict):
            assigned.update(consumer[key])
    for variant in consumer.get('variants', []) if isinstance(consumer.get('variants', []), list) else []:
        if isinstance(variant, dict):
            assigned.update(variant)
    for rule in consumer.get('rules', []) if isinstance(consumer.get('rules', []), list) else []:
        if isinstance(rule, dict) and isinstance(rule.get('preset'), dict):
            assigned.update(rule['preset'])
    if outputs & assigned:
        return [f'{at}: latest_available outputs and public consumer clocks cannot be assigned by another record option']
    return []


def validate_lookup(spec, binding, target, context, cfg, at):
    """Validate a single optional lookup, including public key provenance."""
    tables = {t['name']: t for t in spec['tables']}
    if not isinstance(cfg, dict) or not isinstance(cfg.get('table'), str) or cfg['table'] not in tables:
        return [f'{at}: latest_available must name an existing observation table']
    name = cfg['table']
    source = {c['name']: c for c in tables[name]['columns']}
    dest = {c['name']: c for c in tables[target]['columns']}
    errors = []
    if set(cfg) - {'table', 'match', 'where', 'window_start', 'window_end', 'available_at',
                   'value', 'revision', 'max_age_hours', 'copy', 'freshness', 'consumer_time'}:
        errors.append(f'{at}: unknown latest_available option')
    _, clock_errors = consumer_clocks(tables[target], cfg, at)
    errors.extend(clock_errors)
    derived = set((binding or {}).get('derived', {})) | set(spec.get('generation', {}).get('binding', {}).get('derived', {}))
    if name in derived:
        errors.append(f'{at}: latest_available cannot consume a derived/provisional observation table')
    read_columns = set(cfg.get('match', {})) if isinstance(cfg.get('match', {}), dict) else set()
    read_columns.update(cfg.get('where', {}) if isinstance(cfg.get('where', {}), dict) else {})
    if isinstance(cfg.get('copy'), dict):
        read_columns.update(v for v in cfg['copy'].values() if isinstance(v, str))
    if any(effect.get('table') == name and effect.get('type') in {'scale', 'match'}
           and effect.get('column') in read_columns for effect in (binding or {}).get('effects', [])) or any(
            snapshot.get('table') == name and snapshot.get('state') in read_columns
            for snapshot in (binding or {}).get('snapshot_states', []) if isinstance(snapshot, dict)):
        errors.append(f'{at}: latest_available cannot consume observation columns with deferred mutations')
    match = cfg.get('match')
    if not isinstance(match, dict) or not match:
        errors.append(f'{at}: latest_available requires nonempty exact match keys')
        match = {}
    for left, right in match.items():
        col = _path(tables, context, right)
        if left not in source or col is None or _kind(source[left]) != _kind(col):
            errors.append(f'{at}: incompatible latest_available match column or context path')
    where = cfg.get('where', {})
    if not isinstance(where, dict):
        errors.append(f'{at}: latest_available where must be an object')
        where = {}
    for column, values in where.items():
        if column not in source or not isinstance(values, list) or not values or any(v is None for v in values):
            errors.append(f'{at}: latest_available filters require known columns and non-null value lists')
    for field in ('window_start', 'window_end', 'available_at'):
        if not isinstance(cfg.get(field), str) or _kind(source.get(cfg[field])) != 'timestamp':
            errors.append(f'{at}: latest_available {field} must map a timestamp column')
    if not isinstance(cfg.get('value'), str) or _kind(source.get(cfg['value'])) not in NUMERIC:
        errors.append(f'{at}: latest_available value must map a numeric column')
    if 'revision' in cfg and (not isinstance(cfg['revision'], str) or _kind(source.get(cfg['revision'])) not in {'int', 'long', 'bigint'}):
        errors.append(f'{at}: latest_available revision must map an integral column')
    age = cfg.get('max_age_hours')
    if type(age) not in {int, float} or not _finite(age) or age < 0:
        errors.append(f'{at}: latest_available max_age_hours must be finite and nonnegative')
        age = 0
    copies = cfg.get('copy')
    if not isinstance(copies, dict) or not copies:
        errors.append(f'{at}: latest_available requires public copy mappings')
        copies = {}
    for out, col in copies.items():
        if out not in dest or not isinstance(col, str) or col not in source or _kind(dest[out]) != _kind(source[col]):
            errors.append(f'{at}: incompatible latest_available copy column')
        elif dest[out].get('nullable', True):
            errors.append(f'{at}: latest_available public evidence columns must be required')
        elif _kind(source[col]) in NUMERIC and (dest[out].get('minimum', float('-inf')) > source[col].get('minimum', float('-inf'))
                or dest[out].get('maximum', float('inf')) < source[col].get('maximum', float('inf'))):
            errors.append(f'{at}: latest_available copy bounds cannot narrow source bounds')
    pk = tables[name].get('primary_key', [])
    required = set(pk) | {cfg.get(k) for k in ('value', 'window_start', 'window_end', 'available_at') if isinstance(cfg.get(k), str)}
    if isinstance(cfg.get('revision'), str):
        required.add(cfg['revision'])
    if not pk or not required <= {v for v in copies.values() if isinstance(v, str)}:
        errors.append(f'{at}: latest_available must copy the complete observation key, value and timestamps')
    if 'revision' in cfg and cfg['revision'] not in pk:
        errors.append(f'{at}: latest_available revision must be part of the immutable observation primary key')
    if not any(f['references_table'] == name and f['references_columns'] == pk
               and all(copies.get(out) == col for out, col in zip(f['columns'], pk))
               for f in tables[target].get('foreign_keys', [])):
        errors.append(f'{at}: latest_available copied key must use the exact declared observation foreign key')
    forbidden = set(tables[target].get('primary_key', []))
    if output_columns(cfg) & forbidden:
        errors.append(f'{at}: latest_available cannot assign output primary keys')
    fk_outputs = {col for fk in tables[target].get('foreign_keys', []) for col in fk['columns']}
    fresh = cfg.get('freshness')
    if 'freshness' in cfg:
        if not isinstance(fresh, dict):
            errors.append(f'{at}: latest_available freshness must be an object')
        else:
            if set(fresh) != {'age_hours', 'weight', 'version_column', 'version', 'horizon_hours'}:
                errors.append(f'{at}: latest_available freshness requires age_hours, weight, version_column, version and horizon_hours')
            outputs = [fresh.get(k) if isinstance(fresh.get(k), str) else None for k in ('age_hours', 'weight', 'version_column')]
            if len(set(outputs)) != 3 or set(outputs) & set(copies):
                errors.append(f'{at}: latest_available freshness outputs must be distinct from copied columns')
            if set(outputs) & fk_outputs:
                errors.append(f'{at}: latest_available freshness cannot assign foreign keys')
            for field in ('age_hours', 'weight'):
                col = dest.get(fresh.get(field)) if isinstance(fresh.get(field), str) else None
                if _kind(col) != 'double' or col.get('nullable', True):
                    errors.append(f'{at}: latest_available freshness {field} requires a non-null floating column')
                elif col.get('minimum', float('-inf')) > 0 or col.get('maximum', float('inf')) < (1 if field == 'weight' else age):
                    errors.append(f'{at}: latest_available freshness output bounds cannot narrow its range')
            version = dest.get(fresh.get('version_column')) if isinstance(fresh.get('version_column'), str) else None
            if _kind(version) != 'string' or version.get('nullable', True) or not isinstance(fresh.get('version'), str) or not fresh['version'].strip():
                errors.append(f'{at}: latest_available freshness requires a public nonempty scoring version')
            elif version.get('allowed_values') and fresh['version'] not in version['allowed_values']:
                errors.append(f'{at}: latest_available freshness scoring version is outside allowed values')
            horizon = fresh.get('horizon_hours')
            if type(horizon) not in {int, float} or not _finite(horizon) or horizon <= 0:
                errors.append(f'{at}: latest_available freshness horizon_hours must be finite and positive')
    return errors


def lookup_edges(binding):
    result = []
    for cfg in (binding or {}).get('behaviors', []):
        lookup = cfg.get('latest_available')
        if isinstance(lookup, dict) and isinstance(lookup.get('table'), str):
            result.append((cfg['table'], lookup['table']))
    for effect in (binding or {}).get('effects', []):
        lookup = effect.get('latest_available')
        if effect.get('type') == 'follow_up' and isinstance(lookup, dict) and isinstance(lookup.get('table'), str):
            result.append((effect['to'], lookup['table']))
    return result


def validate_dependencies(spec, binding):
    """Reject evidence cycles rather than relying on optional-edge omission."""
    evidence = lookup_edges(binding)
    if not evidence:
        return []
    from .packs import binding_edges
    from .behaviors import edges
    tables = {t['name']: t for t in spec['tables']}
    graph = {name: set() for name in tables}
    for name, table in tables.items():
        graph[name].update(f['references_table'] for f in table.get('foreign_keys', [])
                           if f['references_table'] in tables and f['references_table'] != name)
    for child, parent in binding_edges(binding) + edges(binding) + evidence:
        if child in graph and parent in graph:
            graph[child].add(parent)
    errors = []
    derived = set((binding or {}).get('derived', {})) | set(spec.get('generation', {}).get('binding', {}).get('derived', {}))
    for child, parent in evidence:
        seen, todo = set(), [parent]
        while todo:
            current = todo.pop()
            if current == child:
                errors.append(f'latest_available: cyclic evidence dependency {child} -> {parent}')
                break
            if current not in seen:
                seen.add(current)
                todo.extend(graph.get(current, ()))
        if seen & derived:
            errors.append(f'latest_available: observation producer {parent} reads derived/provisional tables {sorted(seen & derived)}')
    return errors


def _utc(value):
    if not isinstance(value, datetime):
        return None
    try:
        return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value
    except (ValueError, OverflowError):
        return None


def _valid_scalar(column, value):
    kind = _kind(column)
    if kind in NUMERIC:
        return (_finite(value)
                and (kind not in {'int', 'long', 'bigint'} or type(value) is int)
                and column.get('minimum', float('-inf')) <= value <= column.get('maximum', float('inf')))
    return ((kind == 'string' and isinstance(value, str) and (not column.get('allowed_values') or value in column['allowed_values']))
            or (kind == 'timestamp' and isinstance(value, datetime))
            or (kind == 'date' and type(value) is date) or (kind == 'boolean' and type(value) is bool))


def select_evidence(cfg, rows, at, context_value, source_columns=None, primary_key=None):
    """Return copied public values and a reason. No fallback to unrelated evidence."""
    at = _utc(at)
    wanted = {column: context_value(path) for column, path in cfg['match'].items()}
    if at is None or any(value is None for value in wanted.values()):
        return None, 'missing_context'
    matching = [row for row in rows if all(row.get(k) == v for k, v in wanted.items())
                and all(row.get(k) in values for k, values in cfg.get('where', {}).items())]
    if not matching:
        return None, 'missing'
    if primary_key:
        keys = [tuple(row.get(col) for col in primary_key) for row in matching]
        try:
            if len(set(keys)) != len(keys):
                return None, 'ambiguous'
        except TypeError:
            return None, 'invalid_evidence'
    eligible = []
    for row in matching:
        start, end, available = (_utc(row.get(cfg[k])) for k in ('window_start', 'window_end', 'available_at'))
        if start is None or end is None or available is None or start >= end or available < end:
            return None, 'invalid_window'
        if end > at or available > at:
            continue
        revision = row.get(cfg['revision']) if 'revision' in cfg else 0
        if type(revision) is not int or revision < 0:
            return None, 'invalid_revision'
        eligible.append(((end, available, revision), row))
    if not eligible:
        return None, 'unavailable'
    rank = max(item[0] for item in eligible)
    latest = [row for key, row in eligible if key == rank]
    if len(latest) != 1:
        return None, 'ambiguous'
    selected = latest[0]
    age = (at - rank[0]).total_seconds() / 3600
    if age > cfg['max_age_hours']:
        return None, 'stale'
    value = selected.get(cfg['value'])
    if not _finite(value):
        return None, 'invalid_value'
    values = {out: selected.get(col) for out, col in cfg['copy'].items()}
    if any(value is None or type(value) in {int, float, Decimal} and not _finite(value)
           for value in values.values()):
        return None, 'invalid_evidence'
    if source_columns is not None and any(not _valid_scalar(source_columns[col], selected.get(col))
                                          for col in cfg['copy'].values()):
        return None, 'invalid_evidence'
    if 'freshness' in cfg:
        fresh = cfg['freshness']
        values.update({fresh['age_hours']: round(age, 4),
                       fresh['weight']: round(max(0., 1. - age / fresh['horizon_hours']), 4),
                       fresh['version_column']: fresh['version']})
    return values, 'selected'


def apply_lookup(cfg, data, at, context_value, preset, diagnostics, label, tables, indexes, consumer_table):
    name = cfg['table']
    if name not in data:
        raise ValueError(f'latest_available {label}: observation producer {name!r} is unavailable')
    columns = {c['name']: c for c in tables[name]['columns']}
    context = {path: context_value(path) for path in cfg['match'].values()}
    wanted = tuple(context[path] for path in cfg['match'].values())
    signature = (id(cfg), id(data[name]))
    if signature not in indexes:
        index = {}
        for row in data[name]:
            key = tuple(row.get(col) for col in cfg['match'])
            try:
                index.setdefault(key, []).append(row)
            except TypeError:
                continue
        indexes[signature] = index
    try:
        rows = indexes[signature].get(wanted, [])
    except TypeError:
        rows = []
    values, reason = select_evidence(cfg, rows, at, context.get, columns, tables[name]['primary_key'])
    if values is not None and 'consumer_time' in cfg:
        values[cfg['consumer_time']] = _utc(at)
    if values is not None and any(out in preset and preset[out] != value for out, value in values.items()):
        values, reason = None, 'conflicting_context'
    diagnostics.setdefault(label, Counter())[reason] += 1
    if values is None:
        return None
    preset.update(values)
    clocks, _ = consumer_clocks(tables[consumer_table], cfg, consumer_table)
    return {'at': _utc(at), 'clocks': clocks, 'table': name, 'copy': dict(cfg['copy']), 'values': dict(values),
            'match': dict(zip(cfg['match'], wanted)),
            'where': {col: tuple(allowed) for col, allowed in cfg.get('where', {}).items()},
            'key': tuple(next(values[out] for out, col in cfg['copy'].items() if col == pk)
                         for pk in tables[name]['primary_key'])}


def validate_readback(data, tables):
    """Reject later changes to selected source facts or their published copies."""
    indexes = {}
    def rows_at(name, columns, key):
        signature = (name, tuple(columns))
        if signature not in indexes:
            index = {}
            for source in data[name]:
                index.setdefault(tuple(source.get(col) for col in columns), []).append(source)
            indexes[signature] = index
        return indexes[signature].get(tuple(key), [])

    def path_value(name, row, path):
        first, _, rest = path.partition('.')
        if not rest:
            return row.get(first)
        fk = next(f for f in tables[name].get('foreign_keys', []) if f['columns'] == [first])
        found = rows_at(fk['references_table'], fk['references_columns'], [row.get(first)])
        return path_value(fk['references_table'], found[0], rest) if len(found) == 1 else None

    for name, rows in data.items():
        for row in rows:
            receipt = row.get('__meta', {}).get('evidence_receipt')
            if receipt is None:
                continue
            source_name = receipt['table']
            found = rows_at(source_name, tables[source_name]['primary_key'], receipt['key'])
            if len(found) != 1:
                raise ValueError(f'latest_available {name}: observation key is no longer unique or present')
            clocks = set(receipt['clocks'])
            lifecycle = _lifecycle_clock(tables[name])
            if lifecycle is not None:
                clocks.add(lifecycle['name'])
            if not clocks or any(_utc(row.get(clock)) != receipt['at'] for clock in clocks):
                raise ValueError(f'latest_available {name}: public consumer clock changed after selection')
            if _utc(row['__start']) != receipt['at'] or any(row.get(out) != value for out, value in receipt['values'].items()):
                raise ValueError(f'latest_available {name}: consumer time or public evidence changed after selection')
            if any(found[0].get(col) != receipt['values'][out] for out, col in receipt['copy'].items()):
                raise ValueError(f'latest_available {name}: source observation changed after selection')
            if (any(found[0].get(col) != value for col, value in receipt['match'].items())
                    or any(found[0].get(col) not in allowed for col, allowed in receipt['where'].items())):
                raise ValueError(f'latest_available {name}: source resource or metric changed after selection')
            context = receipt['context']
            parents = rows_at(context['table'], tables[context['table']]['primary_key'], context['key'])
            if (len(parents) != 1 or any(row.get(out) != parents[0].get(col) for out, col in context['reference'].items())
                    or any(path_value(context['table'], parents[0], path) != receipt['match'][col]
                           for col, path in context['paths'].items())):
                raise ValueError(f'latest_available {name}: public resource context changed after selection')


def bind_context(receipt, cfg, name, parent, reference, tables):
    if receipt is not None:
        receipt['context'] = {'table': name, 'key': tuple(parent.get(col) for col in tables[name]['primary_key']),
                              'reference': dict(reference), 'paths': dict(cfg['match'])}
