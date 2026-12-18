"""Optional resource/day performance from absolute demand, capacity and incident exposure."""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from math import fsum

from .network_realism import bounded_lognormal, draw, finite, pair_errors, weighted_exposure

FIELDS = {'day', 'traffic_gb', 'voice_minutes', 'utilization', 'availability', 'drop_rate', 'throughput'}
OPTIONS = {'kind', 'table', 'parent', 'parent_column', 'needs', 'fields', 'capacity', 'technology',
           'peak_factors', 'background_demand', 'traffic', 'incidents', 'healthy_availability_pct',
           'healthy_drop_rate', 'congestion_drop_rate', 'throughput_fraction', 'congestion_penalty'}


def dependencies(cfg):
    result = {cfg.get('parent')}
    for source in cfg.get('traffic', []) if isinstance(cfg.get('traffic'), list) else []:
        if isinstance(source, dict):
            result.add(source.get('table'))
    incident = cfg.get('incidents', {})
    if isinstance(incident, dict):
        result.update([incident.get('table'), incident.get('links')])
    return {name for name in result if isinstance(name, str)}


def validate(spec, binding, cfg, at):
    tables = {t['name']: t for t in spec['tables']}
    errors = []
    if set(cfg) != OPTIONS:
        errors.append(f'{at}: network_load requires exactly {sorted(OPTIONS)}')
    output, parent = cfg.get('table'), cfg.get('parent')
    if not isinstance(output, str) or output not in tables or not isinstance(parent, str) or parent not in tables or output == parent:
        return errors + [f'{at}: network_load requires distinct existing output and parent']
    pk = tables[parent].get('primary_key', [])
    if len(pk) != 1:
        return errors + [f'{at}: network_load parent requires a single-column primary key']
    cols = {name: {c['name']: c for c in table['columns']} for name, table in tables.items()}
    def column(table, name, numeric=False):
        col = cols.get(table, {}).get(name) if isinstance(name, str) else None
        if not col or numeric and col['type'] not in {'double','long','int'} and not col['type'].startswith('decimal'):
            errors.append(f'{at}: network_load invalid mapped column {table}.{name}')
        return col or {}
    def reference(table, name, target):
        column(table, name)
        if target not in tables or len(tables[target].get('primary_key', [])) != 1 or not any(
            f['columns'] == [name] and f['references_table'] == target and f['references_columns'] == tables[target]['primary_key']
            for f in tables.get(table, {}).get('foreign_keys', [])):
            errors.append(f'{at}: network_load requires exact single-key ownership {table}.{name} -> {target}')
    reference(output, cfg.get('parent_column'), parent)
    fields = cfg.get('fields')
    if not isinstance(fields, dict) or set(fields) != FIELDS:
        return errors + [f'{at}: network_load requires every semantic field mapping']
    if len(set(fields.values())) != len(fields) or cfg.get('parent_column') in fields.values():
        errors.append(f'{at}: network_load field mappings must be distinct')
    if set(tables[output].get('primary_key', [])) != {cfg.get('parent_column'), fields['day']}:
        errors.append(f'{at}: network_load output primary key must be parent and day')
    if set(cols[output]) != {cfg.get('parent_column'), *fields.values()}:
        errors.append(f'{at}: network_load must map every output column')
    for semantic, mapped in fields.items():
        col = column(output, mapped, semantic != 'day')
        if semantic == 'day' and col.get('type') != 'date':
            errors.append(f'{at}: network_load day must be DATE')
    column(parent, cfg.get('capacity'), True)
    tech = column(parent, cfg.get('technology'))
    factors = cfg.get('peak_factors')
    if (not isinstance(factors, dict) or not tech.get('allowed_values') or set(factors) != set(tech['allowed_values'])
            or any(not finite(v) or v < 1 for v in factors.values())):
        errors.append(f'{at}: network_load peak_factors requires every technology and finite factors >= 1')
    demand = cfg.get('background_demand')
    if not isinstance(demand, dict) or set(demand) != {'median_mbps','spread','bounds_mbps','weekend_factor','day_factor'}:
        errors.append(f'{at}: network_load background_demand requires median_mbps, spread, bounds_mbps, weekend_factor, day_factor')
    else:
        errors.extend(pair_errors(demand['bounds_mbps'], f'{at}.bounds_mbps'))
        errors.extend(pair_errors(demand['day_factor'], f'{at}.day_factor'))
        for key in ('median_mbps','spread','weekend_factor'):
            if not finite(demand[key]) or demand[key] < 0:
                errors.append(f'{at}: network_load {key} must be finite and nonnegative')
        if not errors and not demand['bounds_mbps'][0] <= demand['median_mbps'] <= demand['bounds_mbps'][1]:
            errors.append(f'{at}: network_load median must lie within background bounds')
    for key, low, high in [('healthy_availability_pct',0,100),('healthy_drop_rate',0,1)]:
        errors.extend(pair_errors(cfg.get(key), f'{at}.{key}', low, high))
    for key in ('congestion_drop_rate','throughput_fraction','congestion_penalty'):
        if not finite(cfg.get(key)) or not 0 <= cfg[key] <= 1:
            errors.append(f'{at}: network_load {key} must be finite within 0..1')
    sources = cfg.get('traffic')
    if not isinstance(sources, list):
        errors.append(f'{at}: network_load traffic must be a list')
    else:
        for source in sources:
            if not isinstance(source, dict) or set(source) != {'table','resource','time','quantities'} or source.get('table') not in tables:
                errors.append(f'{at}: network_load traffic requires table, resource, time and quantities')
                continue
            name = source['table'];reference(name, source['resource'], parent)
            if column(name, source['time']).get('type') != 'timestamp':
                errors.append(f'{at}: network_load traffic time must be TIMESTAMP')
            quantities = source['quantities']
            if not isinstance(quantities, list) or not quantities:
                errors.append(f'{at}: network_load quantities must be a nonempty list');continue
            for q in quantities:
                if not isinstance(q, dict) or set(q) != {'column','to_mbit','to_voice_minutes','where'}:
                    errors.append(f'{at}: network_load quantity requires column, conversions and where');continue
                column(name, q['column'], True)
                for key in ('to_mbit','to_voice_minutes'):
                    if not finite(q[key]) or q[key] < 0:
                        errors.append(f'{at}: network_load quantity conversion must be finite and nonnegative')
                if not isinstance(q['where'], dict):
                    errors.append(f'{at}: network_load quantity where must be a mapped value filter')
                else:
                    for key, values in q['where'].items():
                        column(name,key)
                        if not isinstance(values,list) or not values:
                            errors.append(f'{at}: network_load where values must be nonempty lists')
    incident = cfg.get('incidents')
    if not isinstance(incident, dict) or set(incident) != {'table','links','resource','incident','start','end','type','loss_fractions'} or incident.get('table') not in tables or incident.get('links') not in tables:
        errors.append(f'{at}: network_load requires complete incident and exact resource-link mappings')
    else:
        reference(incident['links'], incident['resource'], parent)
        reference(incident['links'], incident['incident'], incident['table'])
        for key in ('start','end'):
            if column(incident['table'],incident[key]).get('type') != 'timestamp':
                errors.append(f'{at}: network_load incident dates must be TIMESTAMP')
        kind = column(incident['table'],incident['type'])
        fractions = incident['loss_fractions']
        if (not isinstance(fractions,dict) or not kind.get('allowed_values') or set(fractions) != set(kind['allowed_values'])
                or any(not finite(v) or not 0 <= v <= 1 for v in fractions.values())):
            errors.append(f'{at}: network_load loss_fractions requires every incident type within 0..1')
    needs = cfg.get('needs')
    if not isinstance(needs,list) or set(needs) != dependencies(cfg):
        errors.append(f'{at}: network_load needs must contain exactly the mapped input tables')
    if not errors:
        from .resource_observations import _graph
        graph = _graph(spec, binding)
        pending, ancestors = list(dependencies(cfg)), set()
        while pending:
            name = pending.pop()
            if name not in ancestors:
                ancestors.add(name)
                pending.extend(graph.get(name, ()))
        if output in ancestors or ancestors & set(binding.get('derived', {})):
            errors.append(f'{at}: network_load inputs must have acyclic upstream raw ancestry')
        if any(other.get('table') in ancestors and (other.get('kind') in {'executions','outcomes','resource_observations','network_load'}
                   or 'latest_available' in other) for other in binding.get('behaviors', [])):
            errors.append(f'{at}: network_load cannot read feedback or evidence-consumer ancestry')
        if len({source['table'] for source in sources}) != len(sources):
            errors.append(f'{at}: network_load traffic source tables must be distinct')
        for source in sources:
            if len(tables[source['table']].get('primary_key', [])) != 1:
                errors.append(f'{at}: network_load traffic requires immutable single-column primary keys')
            if len({q['column'] for q in source['quantities']}) != len(source['quantities']):
                errors.append(f'{at}: network_load quantity columns must be distinct within each source')
        for name in (incident['table'], incident['links']):
            if len(tables[name].get('primary_key', [])) != 1:
                errors.append(f'{at}: network_load incidents and links require single-column primary keys')
        reads = {parent:{cfg['capacity'],cfg['technology']}, incident['table']:{incident['start'],incident['end'],incident['type']},
                 incident['links']:{incident['resource'],incident['incident']}}
        for source in sources:
            reads[source['table']] = {source['resource'],source['time'],*(q['column'] for q in source['quantities']),
                                      *(key for q in source['quantities'] for key in q['where'])}
        if any(effect.get('type') == 'scale' and not effect.get('factors') and effect.get('column') in reads.get(effect.get('table'), set())
               for effect in binding.get('effects', [])):
            errors.append(f'{at}: network_load cannot read inputs with deferred mutations')
        if any(state.get('state') in reads.get(state.get('table'),set()) for state in binding.get('snapshot_states', [])):
            errors.append(f'{at}: network_load cannot read inputs with deferred state mutations')
        if not finite(demand['bounds_mbps'][1]*demand['day_factor'][1]*demand['weekend_factor']*86400.):
            errors.append(f'{at}: network_load background demand arithmetic must remain finite')
        if any(not cols[output][fields[key]].get('nullable',True) for key in ('utilization','drop_rate','throughput')):
            errors.append(f'{at}: network_load capacity-dependent output fields must permit unknown capacity as NULL')
    return errors


def build(ctx, cfg, data, world, rng):
    traffic = defaultdict(list)
    for source in cfg['traffic']:
        for row in data[source['table']]:
            at = row[source['time']]
            traffic[(row.get(source['resource']), at.date())].append((at, source, row))
    inc = cfg['incidents']
    events = {r[ctx.key(inc['table'])]:r for r in data[inc['table']]}
    links = defaultdict(set)
    for row in data[inc['links']]:
        if row.get(inc['resource']) is not None and row.get(inc['incident']) is not None:
            links[row[inc['resource']]].add(row[inc['incident']])
    out = []
    for parent in ctx.parents(cfg, data):
        identity = parent[ctx.key(cfg['parent'])]
        capacity = parent.get(cfg['capacity'])
        known_capacity = finite(capacity) and capacity > 0
        tech = parent[cfg['technology']]
        demand = cfg['background_demand']
        background = bounded_lognormal(demand['median_mbps'], demand['spread'], demand['bounds_mbps'], rng, cfg['table'], identity, 'background-mbps')
        healthy_availability = draw(cfg['healthy_availability_pct'], rng, cfg['table'], identity, 'availability')
        healthy_drop = draw(cfg['healthy_drop_rate'], rng, cfg['table'], identity, 'drop-rate')
        for day in range((world.end-world.start).days+1):
            midnight = world.start_ts + timedelta(days=day)
            start, end = max(midnight,parent['__start']), min(midnight+timedelta(days=1),parent['__end'] or midnight+timedelta(days=1))
            if end <= start:
                continue
            seconds = (end-start).total_seconds()
            observed, voice = [], []
            for at, source, row in traffic.get((identity,midnight.date()), []):
                if not start <= at < end:
                    continue
                for q in source['quantities']:
                    if not all(row.get(k) in values for k, values in q['where'].items()):
                        continue
                    quantity = row.get(q['column']) or 0.
                    if not finite(quantity) or quantity < 0:
                        raise ValueError('network_load requires finite nonnegative traffic quantities')
                    observed.append(quantity*q['to_mbit']);voice.append(quantity*q['to_voice_minutes'])
            factor = draw(demand['day_factor'], rng, cfg['table'], identity, midnight.date(), 'day-demand')
            if midnight.weekday() >= 5:
                factor *= demand['weekend_factor']
            total_mbit = fsum(observed) + background*factor*seconds
            utilization = min(100.,100.*(total_mbit/seconds)*cfg['peak_factors'][tech]/capacity) if known_capacity else None
            intervals = []
            for identifier in sorted(links.get(identity,()), key=str):
                event = events.get(identifier)
                if event is not None:
                    intervals.append((event[inc['start']],event.get(inc['end']),{'loss':inc['loss_fractions'][event[inc['type']]]}))
            loss = min(1.,max(0.,weighted_exposure(intervals,start,end).get('loss',0.)))
            u = utilization/100. if known_capacity else None
            values = {'day':midnight.date(), 'traffic_gb':total_mbit/8000., 'voice_minutes':fsum(voice),
                      'utilization':utilization, 'availability':healthy_availability*(1.-loss),
                      'drop_rate':min(1.,healthy_drop+cfg['congestion_drop_rate']*u**4+loss*.1) if known_capacity else None,
                      'throughput':capacity*cfg['throughput_fraction']*(1.-cfg['congestion_penalty']*u**2)*(1.-loss) if known_capacity else None}
            columns = {col['name']:col for col in ctx.tables[cfg['table']]['columns']}
            for metric, value in values.items():
                if metric == 'day' or value is None:
                    continue
                column = columns[cfg['fields'][metric]]
                if (not finite(value) or value < column.get('minimum',float('-inf'))
                        or value > column.get('maximum',float('inf'))):
                    raise ValueError(f'network_load {metric} exceeds its declared finite output range')
            out.append(ctx.skeleton(cfg,parent,start,values,f'{identity}.{midnight.date()}'))
    return out


def validate_readback(ctx, data, world, rng):
    """Fail if final reference reconciliation changed inputs or owned output facts."""
    from .generate import _cast
    for cfg in ctx.binding.get('behaviors', []):
        if cfg.get('kind') != 'network_load':
            continue
        columns = {col['name']:col for col in ctx.tables[cfg['table']]['columns']}
        keys = ctx.tables[cfg['table']]['primary_key']
        expected = [{name:_cast(columns[name],value) for name,value in row['__preset'].items()}
                    for row in build(ctx,cfg,data,world,rng)]
        actual = [{name:row.get(name) for name in columns} for row in data[cfg['table']]]
        identity = lambda row:tuple(row[name] for name in keys)
        if sorted(expected,key=identity) != sorted(actual,key=identity):
            raise ValueError(f"network_load {cfg['table']}: final public inputs or owned facts changed after generation")
