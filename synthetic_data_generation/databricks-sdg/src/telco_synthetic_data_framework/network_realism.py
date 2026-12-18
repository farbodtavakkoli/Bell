"""Opt-in exposure models using mapped public ownership and physical quantities.

No population rank or downstream judgement participates in these calculations.
"""
from __future__ import annotations

from datetime import timedelta
from math import cos, exp, fsum, isfinite, log, pi, sqrt


def finite(value):
    return type(value) in (int, float) and isfinite(value)


def pair_errors(value, label, low=0, high=None):
    if (not isinstance(value, list) or len(value) != 2 or not all(finite(v) for v in value)
            or value[0] < low or value[0] > value[1] or (high is not None and value[1] > high)):
        return [f'{label}: requires a finite ordered pair within {low}..{high}']
    return []


BASELINES = {'healthy_availability_pct': (0, 100), 'healthy_latency_ms': (0, None),
             'healthy_drop_rate': (0, 1)}
IMPACTS = {'availability_loss': (0, 1), 'latency_ms': (0, None),
           'drop_rate': (0, 1), 'speed_factor': (0, 1)}


def validate_exposure(model, table, at):
    errors = []
    if not isinstance(model, dict) or set(model) != {*BASELINES, 'impact_type', 'types'}:
        return [f'{at}: quality_exposure requires healthy metric pairs, impact_type and types']
    for key, bounds in BASELINES.items():
        errors.extend(pair_errors(model[key], f'{at}.{key}', *bounds))
    column = next((c for c in table.get('columns', []) if c['name'] == model['impact_type']), None)
    types = model['types']
    if (column is None or not column.get('allowed_values') or column.get('nullable', True)
            or not isinstance(types, dict) or set(types) != set(column['allowed_values'])):
        errors.append(f'{at}: quality_exposure impact_type requires complete nonnullable allowed-value mappings')
    if isinstance(types, dict):
        for name, rule in types.items():
            if not isinstance(rule, dict) or set(rule) != set(IMPACTS):
                errors.append(f'{at}: quality_exposure type {name} requires {sorted(IMPACTS)}')
                continue
            for key, bounds in IMPACTS.items():
                errors.extend(pair_errors(rule[key], f'{at}.{name}.{key}', *bounds))
            if not errors:
                if rule['latency_ms'][0] < model['healthy_latency_ms'][1] or rule['drop_rate'][0] < model['healthy_drop_rate'][1]:
                    errors.append(f'{at}: impact latency and drop ranges cannot improve on healthy ranges')
    return errors


def draw(pair, rng, *key):
    return pair[0] + (pair[1] - pair[0]) * rng.uniform(*key)


def baseline(model, rng, *key):
    return {name: draw(model[name], rng, *key, name) for name in BASELINES}


def weighted_exposure(intervals, start, end):
    """Integrate each metric's maximum concurrent impairment over a half-open window.

    Intervals are (start, end-or-None, metric-dict). Repeated and overlapping records
    cannot double-count duration. Empty and reversed intervals contribute nothing.
    """
    if end <= start:
        return {}
    clipped = [(max(start, a), min(end, b or end), values) for a, b, values in intervals
               if a < end and (b is None or b > a)]
    clipped = [(a, b, values) for a, b, values in clipped if a < b]
    edges = sorted({start, end, *(x for a, b, _ in clipped for x in (a, b))})
    pieces = {}
    for a, b in zip(edges, edges[1:]):
        active = [values for left, right, values in clipped if left <= a < right]
        for metric in {k for values in active for k in values}:
            pieces.setdefault(metric, []).append((b-a).total_seconds() * max(v.get(metric, 0.) for v in active))
    seconds = (end-start).total_seconds()
    return {metric: fsum(values)/seconds for metric, values in pieces.items()}


def exposure_metrics(model, healthy, impacts, key_column, start, end, rng, *key):
    intervals = []
    for impact in impacts:
        rule = model['types'][impact[model['impact_type']]]
        identity = impact[key_column]
        sampled = {name: draw(value, rng, *key, identity, name) for name, value in rule.items()}
        intervals.append((impact['__start'], impact['__end'], {
            'availability_loss': sampled['availability_loss'],
            'latency_increase': sampled['latency_ms'] - healthy['healthy_latency_ms'],
            'drop_increase': sampled['drop_rate'] - healthy['healthy_drop_rate'],
            'speed_loss': 1. - sampled['speed_factor']}))
    exposure = weighted_exposure(intervals, start, end)
    return {'availability': healthy['healthy_availability_pct'] * (1.-min(1.,max(0.,exposure.get('availability_loss', 0.)))),
            'latency': healthy['healthy_latency_ms'] + exposure.get('latency_increase', 0.),
            'drop_rate': healthy['healthy_drop_rate'] + exposure.get('drop_increase', 0.),
            'speed_factor': 1.-min(1.,max(0.,exposure.get('speed_loss', 0.)))}


def bounded_lognormal(median, spread, bounds, rng, *key):
    """Clamp in log space so finite extreme parameters cannot overflow exp."""
    if median == 0 or bounds[1] == 0:
        return bounds[0]
    z = sqrt(-2*log(max(rng.uniform(*key, 'a'), 1e-12))) * cos(2*pi*rng.uniform(*key, 'b'))
    value = log(median) + spread*z
    if value >= log(bounds[1]):
        return bounds[1]
    if bounds[0] > 0 and value <= log(bounds[0]):
        return bounds[0]
    return max(bounds[0], exp(value))
