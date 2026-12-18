"""Optional resource/day facts from published raw inputs, with an immutable ledger clock.

All names are mapped. Formulas are explicit synthetic model decisions, not calibration.
Only public source columns participate in calculations and publication decisions.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime, timedelta
from math import fsum, isfinite

from .evidence import NUMERIC, _finite, _kind, _utc, _valid_scalar


FIELDS = {
    'day': 'date', 'window_start': 'timestamp', 'window_end': 'timestamp',
    'available_at': 'timestamp', 'producer_version': 'string', 'capacity_source': None,
    'capacity_mbps': 'double', 'usage_count': 'long', 'usage_mbit': 'double',
    'sample_load_pct': 'double', 'background_pct': 'double', 'residual_pct': 'double',
    'peak_utilization_pct': 'double', 'incident_lost_seconds': 'double', 'availability_pct': 'double',
}
OPTIONS = {'kind', 'table', 'parent', 'parent_column', 'needs', 'historical_references',
           'fields', 'resource', 'capacity', 'usage', 'incidents', 'producer_version',
           'publication_lag_hours', 'background_pct', 'residual_pct', 'peak_factor', 'output_decimal_places'}
SOURCE = {
    'capacity': {'table', 'resource', 'start', 'end', 'available_at', 'value'},
    'usage': {'table', 'resource', 'completed_at', 'available_at', 'quantity', 'quantity_to_mbit'},
    'incidents': {'table', 'resource', 'incident', 'start', 'end', 'available_at', 'impact'},
}


def _config_number(value):
    return type(value) in {int, float} and _finite(value)


def dependencies(cfg):
    result = [cfg.get('parent')]
    capacity = cfg.get('capacity')
    if isinstance(capacity, dict):
        result.append(capacity.get('table'))
    for kind in ('usage', 'incidents'):
        for source in cfg.get(kind, []) if isinstance(cfg.get(kind, []), list) else []:
            if isinstance(source, dict):
                result.append(source.get('table'))
    return {name for name in result if isinstance(name, str)}


def _graph(spec, binding):
    from .behaviors import edges
    from .evidence import lookup_edges
    from .packs import binding_edges
    tables = {t['name']: t for t in spec['tables']}
    graph = {name: {fk['references_table'] for fk in table.get('foreign_keys', [])
                    if fk['references_table'] in tables and fk['references_table'] != name}
             for name, table in tables.items()}
    for child, parent in binding_edges(binding) + edges(binding) + lookup_edges(binding):
        if child in graph and parent in graph:
            graph[child].add(parent)
    return graph


def _dependency_errors(spec, binding, cfg, at, reads):
    graph = _graph(spec, binding)
    visiting, visited, ancestors = set(), set(), set()
    errors = []

    def visit(name):
        if name in visiting:
            errors.append(f'{at}: resource_observations cyclic input dependency at {name}')
            return
        if name in visited:
            return
        visiting.add(name)
        for parent in sorted(graph.get(name, ())):
            ancestors.add(parent)
            visit(parent)
        visiting.remove(name)
        visited.add(name)

    visit(cfg['table'])
    derived = set(binding.get('derived', {})) | set(spec.get('generation', {}).get('binding', {}).get('derived', {}))
    if (ancestors | {cfg['table']}) & derived:
        errors.append(f'{at}: resource_observations cannot read derived/provisional input ancestry')
    for other in binding.get('behaviors', []):
        if other.get('table') in ancestors and (other.get('kind') in {'executions', 'outcomes', 'resource_observations'}
                                               or 'latest_available' in other):
            errors.append(f'{at}: resource_observations cannot read feedback or evidence-consumer ancestry')
    for effect in binding.get('effects', []):
        if effect.get('type') == 'follow_up' and effect.get('to') in ancestors and 'latest_available' in effect:
            errors.append(f'{at}: resource_observations cannot read evidence-consumer ancestry')
        if (effect.get('type') in {'scale', 'match'} and
                effect.get('column') in reads.get(effect.get('table'), set())):
            errors.append(f'{at}: resource_observations cannot read columns with deferred mutations')
    for snapshot in binding.get('snapshot_states', []):
        if snapshot.get('state') in reads.get(snapshot.get('table'), set()):
            errors.append(f'{at}: resource_observations cannot read columns with deferred mutations')
    return errors


def validate(spec, binding, cfg, at):
    """Require complete public ownership, raw fact inputs and a strict dependency graph."""
    errors = []
    tables = {t['name']: t for t in spec['tables']}
    columns = {name: {c['name']: c for c in table['columns']} for name, table in tables.items()}
    if set(cfg) != OPTIONS:
        errors.append(f'{at}: resource_observations requires exactly {sorted(OPTIONS)}')
    output, parent = cfg.get('table'), cfg.get('parent')
    if not isinstance(output, str) or not isinstance(parent, str) or output not in tables or parent not in tables or output == parent:
        return errors + [f'{at}: resource_observations requires distinct existing table and parent']
    pk = tables[parent].get('primary_key', [])
    if len(pk) != 1:
        return errors + [f'{at}: resource_observations parent must have a single-column primary key']
    reads = defaultdict(set)
    reads[parent].add(pk[0])

    def mapped(table, name, kinds=None, nullable=False):
        col = columns.get(table, {}).get(name) if isinstance(name, str) else None
        if col is None or (kinds and _kind(col) not in kinds) or (not nullable and col.get('nullable', True)):
            errors.append(f'{at}: resource_observations invalid required mapped column {table}.{name}')
        if isinstance(name, str):
            reads[table].add(name)
        return col or {}

    def reference(table, name, target, target_key):
        if not any(fk['columns'] == [name] and fk['references_table'] == target
                   and fk['references_columns'] == [target_key] for fk in tables[table].get('foreign_keys', [])):
            errors.append(f'{at}: resource_observations requires exact foreign key {table}.{name} -> {target}.{target_key}')
        mapped(table, name, {_kind(columns[target][target_key])})

    pc = cfg.get('parent_column')
    if not isinstance(pc, str):
        return errors + [f'{at}: resource_observations parent_column must name a column']
    reference(output, pc, parent, pk[0])
    fields = cfg.get('fields')
    if not isinstance(fields, dict) or set(fields) != set(FIELDS) or any(not isinstance(v, str) for v in fields.values()):
        return errors + [f'{at}: resource_observations requires every semantic field mapping exactly once']
    if len(set(fields.values())) != len(fields) or pc in fields.values():
        errors.append(f'{at}: resource_observations output mappings must be distinct')
    if {pc, *fields.values()} != set(columns[output]):
        errors.append(f'{at}: resource_observations must own every output column')
    if set(tables[output].get('primary_key', [])) != {pc, fields['day']} or len(tables[output].get('primary_key', [])) != 2:
        errors.append(f'{at}: resource_observations primary key must be resource plus day')
    for semantic, kind in FIELDS.items():
        kinds = {'int', 'long', 'bigint'} if semantic == 'usage_count' else {kind} if kind else None
        col = mapped(output, fields[semantic], kinds)
        role = col.get('role')
        if role in {'created_at', 'start_time', 'end_time', 'planned_end', 'status'} and not (
                semantic == 'available_at' and role == 'created_at'):
            errors.append(f'{at}: resource_observations window and metrics must be metadata, with only available_at as created_at')
    if any(c.get('role') in {'created_at', 'start_time', 'end_time', 'planned_end', 'status'}
           for c in [columns[output].get(pc, {})]):
        errors.append(f'{at}: resource_observations resource key cannot be a lifecycle column')
    needs = cfg.get('needs')
    if not isinstance(needs, list) or any(not isinstance(v, str) or v not in tables for v in needs):
        errors.append(f'{at}: resource_observations needs must list existing tables')
        needs = []
    required = dependencies(cfg)
    if not required <= set(needs):
        errors.append(f'{at}: resource_observations must declare all raw inputs in needs')
    if set(needs) != required:
        errors.append(f'{at}: resource_observations needs must contain exactly its mapped raw inputs')
    resource = cfg.get('resource')
    if not isinstance(resource, dict) or set(resource) != {'start', 'end', 'available_at'}:
        errors.append(f'{at}: resource_observations resource requires start, end and available_at')
    else:
        for key in resource:
            mapped(parent, resource[key], {'timestamp'}, nullable=key == 'end')
        if any(not isinstance(v, str) for v in resource.values()) or len(set(resource.values())) != 3:
            errors.append(f'{at}: resource_observations resource time mappings must be distinct')
    sources = []
    if not isinstance(cfg.get('capacity'), dict):
        errors.append(f'{at}: resource_observations capacity must be an object')
    else:
        sources.append(('capacity', cfg['capacity']))
    for kind in ('usage', 'incidents'):
        items = cfg.get(kind)
        if not isinstance(items, list):
            errors.append(f'{at}: resource_observations {kind} must be a list')
            continue
        names = [s.get('table') for s in items if isinstance(s, dict)]
        if any(not isinstance(v, str) for v in names) or len(set(names)) != len(names):
            errors.append(f'{at}: resource_observations {kind} streams must be distinct')
        sources.extend((kind, item) for item in items)
    source_names = []
    for kind, source in sources:
        if not isinstance(source, dict) or set(source) != SOURCE[kind]:
            errors.append(f'{at}: resource_observations {kind} requires exactly {sorted(SOURCE[kind])}')
            continue
        name = source.get('table')
        if not isinstance(name, str) or name not in tables or name in {output, parent}:
            errors.append(f'{at}: resource_observations input must name a distinct existing raw table')
            continue
        source_names.append(name)
        source_pk = tables[name].get('primary_key', [])
        if len(source_pk) != 1:
            errors.append(f'{at}: resource_observations raw inputs require immutable single-column primary keys')
        for key in source_pk:
            mapped(name, key)
        reference(name, source.get('resource'), parent, pk[0])
        for key in ('start', 'end', 'completed_at', 'available_at'):
            if key in source:
                mapped(name, source[key], {'timestamp'}, nullable=key == 'end')
        value = 'value' if kind == 'capacity' else 'quantity' if kind == 'usage' else 'impact'
        mapped(name, source[value], NUMERIC)
        if kind == 'incidents':
            mapped(name, source['incident'], {'string', 'int', 'long', 'bigint'})
        if kind == 'capacity' and len(source_pk) == 1:
            reference(output, fields['capacity_source'], name, source_pk[0])
        if kind == 'usage' and (not _config_number(source['quantity_to_mbit']) or source['quantity_to_mbit'] <= 0):
            errors.append(f'{at}: resource_observations quantity_to_mbit must be finite and positive')
        mapped_names = [v for k, v in source.items() if k not in {'table', 'quantity_to_mbit'}]
        if any(not isinstance(v, str) for v in mapped_names) or len(set(mapped_names)) != len(mapped_names):
            errors.append(f'{at}: resource_observations input mappings must be distinct column names')
    if len(set(source_names)) != len(source_names):
        errors.append(f'{at}: resource_observations capacity, usage and incident tables must be distinct')
    historical = cfg.get('historical_references')
    cap_name = cfg.get('capacity', {}).get('table') if isinstance(cfg.get('capacity'), dict) else None
    if (not isinstance(historical, list) or any(not isinstance(v, str) for v in historical)
            or not isinstance(cap_name, str) or set(historical) != {parent, cap_name}):
        errors.append(f'{at}: resource_observations requires resource and capacity historical_references for ledger publication')
    version = cfg.get('producer_version')
    if not isinstance(version, str) or not version.strip():
        errors.append(f'{at}: resource_observations producer_version must be a nonempty string')
    if type(cfg.get('output_decimal_places')) is not int or cfg['output_decimal_places'] != 4:
        errors.append(f'{at}: resource_observations output_decimal_places must be 4 for native DOUBLE serialization')
    for option in ('publication_lag_hours', 'peak_factor'):
        value = cfg.get(option)
        if not _config_number(value) or value < 0 or (option == 'publication_lag_hours' and value > timedelta.max.total_seconds() / 3600):
            errors.append(f'{at}: resource_observations {option} must be finite and nonnegative within timestamp range')
    for option in ('background_pct', 'residual_pct'):
        pair = cfg.get(option)
        if (not isinstance(pair, list) or len(pair) != 2 or any(not _config_number(v) for v in pair)
                or pair[0] > pair[1] or not isfinite(pair[1] - pair[0])
                or (option == 'background_pct' and (pair[0] < 0 or pair[1] > 100))):
            errors.append(f'{at}: resource_observations {option} must be a finite ordered pair (background within 0..100)')
    if not errors:
        errors.extend(_dependency_errors(spec, binding, cfg, at, reads))
    return errors


def _input_columns(builder, cfg):
    columns = defaultdict(set)
    columns[cfg['parent']].update([builder.key(cfg['parent']), *cfg['resource'].values()])
    for kind in ('capacity', 'usage', 'incidents'):
        sources = [cfg[kind]] if kind == 'capacity' else cfg[kind]
        for source in sources:
            columns[source['table']].update([builder.key(source['table']),
                *(v for k, v in source.items() if k not in {'table', 'quantity_to_mbit'})])
    return columns


def _signature(builder, cfg, data):
    # repr retains scalar types and timezone offsets, and sorting removes input-order dependence.
    return {name: tuple(sorted(repr(tuple((col, row.get(col)) for col in sorted(cols))) for row in data[name]))
            for name, cols in _input_columns(builder, cfg).items()}


def _timestamp(row, column, label, nullable=False):
    value = row.get(column)
    if value is None and nullable:
        return None
    value = _utc(value)
    if value is None:
        raise ValueError(f'resource_observations {label}: invalid timestamp {column}')
    return value


def _number(row, column, label, minimum=0, maximum=float('inf'), positive=False):
    value = row.get(column)
    if not _finite(value) or not minimum <= value <= maximum or positive and value == 0:
        raise ValueError(f'resource_observations {label}: invalid numeric input {column}')
    return float(value)


def _keyed_rows(builder, name, data):
    key = builder.key(name)
    col = next(c for c in builder.tables[name]['columns'] if c['name'] == key)
    seen = set()
    for row in data[name]:
        value = row.get(key)
        if value is None or not _valid_scalar(col, value):
            raise ValueError(f'resource_observations {name}: invalid immutable source key')
        try:
            if value in seen:
                raise ValueError(f'resource_observations {name}: duplicate immutable source key')
            seen.add(value)
        except TypeError as exc:
            raise ValueError(f'resource_observations {name}: invalid immutable source key') from exc
        yield value, row


def _prepare(builder, cfg, data):
    resources, capacity, usage, incidents = {}, defaultdict(list), defaultdict(list), defaultdict(dict)
    r = cfg['resource']
    for key, row in _keyed_rows(builder, cfg['parent'], data):
        start = _timestamp(row, r['start'], cfg['parent'])
        end = _timestamp(row, r['end'], cfg['parent'], True)
        available = _timestamp(row, r['available_at'], cfg['parent'])
        if end is not None and end < start:
            raise ValueError('resource_observations: invalid resource effective interval')
        resources[key] = (row, start, end, available)
    for kind in ('capacity', 'usage', 'incidents'):
        for source in [cfg[kind]] if kind == 'capacity' else cfg[kind]:
            name = source['table']
            incident_owners = {}
            for key, row in _keyed_rows(builder, name, data):
                owner = row.get(source['resource'])
                try:
                    known = owner in resources
                except TypeError:
                    known = False
                if not known:
                    raise ValueError(f'resource_observations {name}: unknown resource reference')
                available = _timestamp(row, source['available_at'], name)
                if kind == 'usage':
                    completed = _timestamp(row, source['completed_at'], name)
                    if available < completed:
                        raise ValueError(f'resource_observations {name}: usage availability precedes completion')
                    quantity = _number(row, source['quantity'], name) * source['quantity_to_mbit']
                    if not isfinite(quantity):
                        raise ValueError(f'resource_observations {name}: converted usage is not finite')
                    usage[(owner, completed.date())].append((repr((name, key)), available, quantity))
                    continue
                start = _timestamp(row, source['start'], name)
                end = _timestamp(row, source['end'], name, True)
                if end is not None and end < start:
                    raise ValueError(f'resource_observations {name}: invalid effective interval')
                if kind == 'capacity':
                    value = _number(row, source['value'], name, positive=True)
                    if value != row[source['value']]:
                        raise ValueError('resource_observations: raw capacity cannot be copied exactly as a public DOUBLE')
                    capacity[owner].append((key, start, end, available, value))
                else:
                    if start > available or end is not None and end > available:
                        raise ValueError(f'resource_observations {name}: incident revision exposes future event information')
                    incident = row.get(source['incident'])
                    col = next(c for c in builder.tables[name]['columns'] if c['name'] == source['incident'])
                    if incident is None or not _valid_scalar(col, incident):
                        raise ValueError(f'resource_observations {name}: invalid stable incident identity')
                    if incident in incident_owners and incident_owners[incident] != owner:
                        raise ValueError(f'resource_observations {name}: incident revisions cannot move resources')
                    incident_owners[incident] = owner
                    value = _number(row, source['impact'], name, maximum=1)
                    incidents[owner].setdefault((name, incident), []).append((key, start, end, available, value))
    for name, names in _input_columns(builder, cfg).items():
        columns = {c['name']: c for c in builder.tables[name]['columns']}
        for row in data[name]:
            for column in sorted(names):
                value = row.get(column)
                col = columns[column]
                if value is None and col.get('nullable', True):
                    continue
                if not _valid_scalar(col, value):
                    raise ValueError(f'resource_observations {name}: invalid mapped input type or bounds {column}')
    return resources, capacity, usage, incidents


def _incident_loss(groups, start, end, publication):
    intervals = []
    for identity in sorted(groups, key=repr):
        known = [revision for revision in groups[identity] if revision[3] <= publication]
        if not known:
            continue
        latest_time = max(revision[3] for revision in known)
        latest = [revision for revision in known if revision[3] == latest_time]
        if len(latest) != 1:
            return None
        _, opened, closed, _, impact = latest[0]
        left, right = max(opened, start), min(closed or end, end)
        if left < right and impact > 0:
            intervals.append((left, right, impact))
    boundaries = sorted({point for left, right, _ in intervals for point in (left, right)})
    return fsum((right - left).total_seconds() * max(
        (impact for opened, closed, impact in intervals if opened <= left and right <= closed), default=0.)
        for left, right in zip(boundaries, boundaries[1:]))


def build(builder, cfg, data, world, rng, *, record=True):
    """Build publication-time ledger skeletons using same-day, published raw facts."""
    resources, capacities, usage, incidents = _prepare(builder, cfg, data)
    out, counts = [], Counter()
    first = world.start_ts - timedelta(days=world.lookback_days(cfg['table']))
    for identity in sorted(resources, key=repr):
        parent, effective, retired, known = resources[identity]
        start = first
        while start <= world.end_ts:
            counts['candidate_windows'] += 1
            end = start + timedelta(days=1)
            try:
                publication = end + timedelta(hours=cfg['publication_lag_hours'])
            except OverflowError as exc:
                raise ValueError('resource_observations: publication exceeds timestamp range') from exc
            if publication > world.end_ts:
                counts['unpublished'] += 1
            elif effective > start or retired is not None and retired < end:
                counts['resource_not_effective'] += 1
            elif known > start:
                counts['resource_unavailable'] += 1
            else:
                covering = [v for v in capacities[identity] if v[1] <= start and (v[2] is None or v[2] >= end)]
                eligible = [v for v in covering if v[3] <= start]
                if not eligible:
                    counts['capacity_unavailable' if covering else 'capacity_missing'] += 1
                elif len(eligible) != 1:
                    counts['capacity_ambiguous'] += 1
                else:
                    lost = _incident_loss(incidents[identity], start, end, publication)
                    if lost is None:
                        counts['incident_ambiguous'] += 1
                    else:
                        version, _, _, _, capacity = eligible[0]
                        completed = sorted((key, qty) for key, available, qty in usage[(identity, start.date())]
                                           if available <= publication)
                        try:
                            quantity = fsum(qty for _, qty in completed)
                            load = 100. * (quantity / capacity / 86400.)
                            low, high = cfg['background_pct']
                            background = low + (high - low) * rng.uniform(cfg['table'], identity, cfg['producer_version'], 'background')
                            low, high = cfg['residual_pct']
                            residual = low + (high - low) * rng.uniform(cfg['table'], identity, start.date(), cfg['producer_version'], 'residual')
                            peak = background + cfg['peak_factor'] * load + residual
                        except OverflowError as exc:
                            raise ValueError('resource_observations: nonfinite synthetic calculation') from exc
                        if not all(isfinite(v) for v in (quantity, load, background, residual, peak)):
                            raise ValueError('resource_observations: nonfinite synthetic calculation')
                        values = dict(day=start.date(), window_start=start, window_end=end, available_at=publication,
                                      producer_version=cfg['producer_version'], capacity_source=version, capacity_mbps=capacity,
                                      usage_count=len(completed), usage_mbit=quantity, sample_load_pct=load,
                                      background_pct=background, residual_pct=residual,
                                      peak_utilization_pct=max(0., min(100., peak)), incident_lost_seconds=lost,
                                      availability_pct=100. * (1. - lost / 86400.))
                        values = {semantic: round(value, cfg['output_decimal_places']) if FIELDS[semantic] == 'double' else value
                                  for semantic, value in values.items()}
                        if values['capacity_mbps'] != capacity:
                            raise ValueError('resource_observations: capacity must be exactly representable at declared public precision')
                        columns = {c['name']: c for c in builder.tables[cfg['table']]['columns']}
                        if any(not _valid_scalar(columns[cfg['fields'][semantic]], value) for semantic, value in values.items()):
                            raise ValueError('resource_observations: output violates declared type, bounds or allowed values')
                        out.append(builder.skeleton(cfg, parent, publication, values,
                            repr((identity, start.date(), cfg['producer_version']))))
                        counts['generated'] += 1
            start = end
    if record:
        if not hasattr(builder, 'observation_diagnostics'):
            builder.observation_diagnostics = {}
            builder.observation_inputs = {}
            builder.observation_expected = {}
        builder.observation_diagnostics[cfg['table']] = dict(sorted(counts.items()))
        builder.observation_inputs[cfg['table']] = _signature(builder, cfg, data)
        builder.observation_expected[cfg['table']] = deepcopy([row['__preset'] for row in out])
    return out


def validate_readback(builder, data, world, rng):
    """Reject changed inputs or transformed outputs after all native postprocessing."""
    for name, before in getattr(builder, 'observation_expected', {}).items():
        cfg = builder.by_table[name]
        if _signature(builder, cfg, data) != builder.observation_inputs[name]:
            raise ValueError(f'resource_observations {name}: public source inputs changed after production')
        expected = [row['__preset'] for row in build(builder, cfg, data, world, rng, record=False)]
        actual = [{col: row.get(col) for col in [cfg['parent_column'], *cfg['fields'].values()]} for row in data[name]]
        columns = {col['name']: col for col in builder.tables[name]['columns']}
        if any(not _valid_scalar(columns[col], value) for row in actual for col, value in row.items()):
            raise ValueError(f'resource_observations {name}: final public ledger has invalid types or bounds')
        order = lambda row: repr((row[cfg['parent_column']], row[cfg['fields']['day']]))
        if sorted(expected, key=order) != sorted(before, key=order) or sorted(actual, key=order) != sorted(expected, key=order):
            raise ValueError(f'resource_observations {name}: final public ledger differs from its producer')
        if any(row.get('__start') != row[cfg['fields']['available_at']] or row.get('__end') is not None for row in data[name]):
            raise ValueError(f'resource_observations {name}: final ledger publication lifetime changed')
