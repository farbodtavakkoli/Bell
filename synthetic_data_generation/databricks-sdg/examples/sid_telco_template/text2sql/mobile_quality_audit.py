"""Independent public-record audit of direct quality and serving-cell proxies.

Call audit_mobile_quality(data) with materialized public tables. Indexes retain row
references. Association intervals visit their own days, never every radio day.
"""
from collections import defaultdict
from datetime import date, datetime, time, timedelta
import math


def _time(value):
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, time())
    return datetime.fromisoformat(str(value)) if value is not None else None


def _day(value):
    return _time(value).date()


def _same(actual, expected, *, duration=False):
    if expected is None:
        assert actual is None, ('expected_unknown', actual)
    elif isinstance(expected, (float, int)) and not isinstance(expected, bool):
        assert actual is not None and math.isclose(float(actual), float(expected), rel_tol=0 if duration else 1e-10, abs_tol=1e-7), (actual, expected)
    elif isinstance(expected, datetime):
        assert _time(actual) == expected, (actual, expected)
    elif isinstance(expected, date):
        assert _day(actual) == expected, (actual, expected)
    else:
        assert actual == expected, (actual, expected)


def _index(rows, key):
    result = {key(row): row for row in rows}
    assert len(result) == len(rows), 'Duplicate public source identity'
    return result


def _bounded(value, upper, *, positive=False):
    assert value is not None and math.isfinite(float(value)), ('nonfinite_or_missing', value)
    assert (0 < value if positive else 0 <= value) and value <= upper, ('outside_declared_range', value, upper)


def audit_mobile_quality(data):
    services = _index(data['service.customer_facing_service'], lambda row: row['customer_facing_service_id'])
    specifications = _index(data['service.service_specification'], lambda row: row['service_specification_id'])
    associations = _index(data['service.mobile_serving_association'], lambda row: row['mobile_serving_association_id'])
    radio = _index(data['network.radio_cell_performance_daily'], lambda row: (row['radio_cell_id'], _day(row['measure_date'])))
    samples = _index(data['service.mobile_quality_sample'], lambda row: row['mobile_quality_sample_id'])
    daily = _index(data['service.mobile_service_performance_daily'], lambda row: row['mobile_service_performance_daily_id'])
    quality = _index(data['service.service_quality_measurement'], lambda row: row['service_quality_measurement_id'])
    direct = _index(data['service.service_performance_daily'], lambda row: (row['customer_facing_service_id'], _day(row['measure_date'])))
    for row in samples.values():
        _bounded(row['observed_seconds'], 86400, positive=True)
    for row in daily.values():
        _bounded(row['observed_seconds'], 86400, positive=True)
        for column in ('availability_observed_seconds', 'throughput_observed_seconds', 'drop_observed_seconds'):
            _bounded(row[column], 86400)
        for column, upper in (('availability_pct', 100), ('avg_user_throughput_mbps', 100000), ('dropped_call_rate', 1)):
            if row[column] is not None:
                _bounded(row[column], upper)
    for row in quality.values():
        if row['observed_seconds'] is not None:
            _bounded(row['observed_seconds'], 86400, positive=True)

    def kind(identifier):
        return specifications[services[identifier]['service_specification_id']]['service_type']

    groups = defaultdict(list)
    if radio:
        first, last = min(day for _, day in radio), max(day for _, day in radio)
        first, stop = datetime.combine(first, time()), datetime.combine(last + timedelta(days=1), time())
        for identifier, association in associations.items():
            service_id = association['customer_facing_service_id']
            service = services[service_id]
            if kind(service_id) not in {'mobile_data', 'mobile_voice'}:
                continue
            left = max(_time(association['valid_from']), _time(service['start_date']), first)
            right = min(_time(association.get('valid_to')) or stop, _time(service.get('end_date')) or stop, stop)
            day = left.date()
            while datetime.combine(day, time()) < right:
                if (association['radio_cell_id'], day) in radio:
                    start = max(left, datetime.combine(day, time()))
                    end = min(right, datetime.combine(day + timedelta(days=1), time()))
                    if start < end:
                        groups[service_id, day].append((identifier, association['radio_cell_id'], start, end))
                day += timedelta(days=1)
    ambiguous = set()
    for key, intervals in groups.items():
        previous = None
        for _, _, left, right in sorted(intervals, key=lambda interval: (interval[2], interval[3], interval[0])):
            if previous is not None and left < previous:
                ambiguous.add(key)
                break
            previous = max(previous, right) if previous else right
    for key in ambiguous:
        del groups[key]
    expected_samples = set()
    expected_daily = set()
    for (service_id, day), intervals in groups.items():
        proxy_id = 'MOBILE-QOS-' + service_id + '-' + str(day)
        expected_daily.add(proxy_id)
        assert proxy_id in daily, ('missing_mobile_service_day', proxy_id)
        row = daily[proxy_id]
        durations = []
        weights = {'availability': [0., 0.], 'throughput': [0., 0.], 'drop': [0., 0.]}
        for association_id, cell, left, right in intervals:
            sample_id = 'MOBILE-SAMPLE-' + association_id + '-' + str(day)
            expected_samples.add(sample_id)
            assert sample_id in samples, ('missing_mobile_source', sample_id)
            sample = samples[sample_id]
            seconds = (right - left) / timedelta(seconds=1)
            for column, value in {'mobile_serving_association_id': association_id,
                'customer_facing_service_id': service_id, 'radio_cell_id': cell, 'measure_date': day,
                'window_start': left, 'window_end': right, 'observed_seconds': seconds}.items():
                _same(sample[column], value, duration=column.endswith('seconds'))
            durations.append(seconds)
            performance = radio[cell, day]
            for metric, source, applicable in (
                ('availability', 'availability_pct', True),
                ('throughput', 'avg_user_throughput_mbps', kind(service_id) == 'mobile_data'),
                ('drop', 'dropped_call_rate', kind(service_id) == 'mobile_voice'),
            ):
                if applicable and performance.get(source) is not None:
                    weights[metric][0] += seconds * float(performance[source])
                    weights[metric][1] += seconds
        observed = math.fsum(durations)
        assert 0 < observed <= 86400.0000001, ('double_counted_exposure', service_id, day, observed)
        for column, value in {'customer_facing_service_id': service_id, 'measure_date': day,
            'window_start': min(interval[2] for interval in intervals), 'window_end': max(interval[3] for interval in intervals),
            'observed_seconds': observed, 'sample_count': len(intervals)}.items():
            _same(row[column], value, duration=column.endswith('seconds'))
        for metric, value_column, duration_column in (
            ('availability', 'availability_pct', 'availability_observed_seconds'),
            ('throughput', 'avg_user_throughput_mbps', 'throughput_observed_seconds'),
            ('drop', 'dropped_call_rate', 'drop_observed_seconds'),
        ):
            numerator, denominator = weights[metric]
            assert denominator <= observed + 1e-7
            _same(row[duration_column], denominator, duration=True)
            _same(row[value_column], numerator / denominator if denominator else None)
    assert set(samples) == expected_samples, 'Source completeness or ambiguous-day exclusion differs'
    assert set(daily) == expected_daily, 'Proxy completeness differs'

    expected_quality = set()
    scopes = defaultdict(int)

    def measurement(source, metric, value, threshold, direction, unit, scope, seconds=None):
        service_id, day = source['customer_facing_service_id'], _day(source['measure_date'])
        identifier = ('QUALITY-PROXY-' if scope == 'serving_cell_proxy' else 'QUALITY-') + service_id + '-' + str(day) + '-' + metric
        expected_quality.add(identifier)
        assert identifier in quality, ('missing_quality', identifier)
        row = quality[identifier]
        start, end = ((_time(source['window_start']), _time(source['window_end'])) if scope == 'serving_cell_proxy'
                      else (datetime.combine(day, time()), datetime.combine(day + timedelta(days=1), time())))
        expected = {'service_id': 'CFS-' + service_id, 'customer_facing_service_id': service_id, 'measure_date': day,
            'metric_name': metric, 'metric_value': value, 'threshold_value': threshold, 'unit_of_measure': unit,
            'breach_direction': direction, 'is_breached': value < threshold if direction == 'below' else value > threshold,
            'measurement_scope': scope, 'observed_seconds': seconds, 'window_start': start, 'window_end': end,
            'event_time': end, 'ingested_at': end + timedelta(minutes=5), 'processed_at': end + timedelta(minutes=10),
            'service_performance_service_id': service_id if scope == 'service' else None,
            'mobile_service_performance_daily_id': source['mobile_service_performance_daily_id'] if scope == 'serving_cell_proxy' else None}
        for column, value in expected.items():
            _same(row[column], value, duration=column.endswith('seconds'))
        scopes[scope] += 1

    for (service_id, _), performance in direct.items():
        for metric, field, threshold, direction, unit in (
            ('download_throughput', 'avg_download_mbps', float(performance['sold_download_mbps']) * .7 if performance.get('sold_download_mbps') is not None else None, 'below', 'mbps'),
            ('latency', 'avg_latency_ms', 100., 'above', 'millisecond'),
            ('availability', 'availability_pct', 99., 'below', 'percent'),
            ('dropped_call_rate', 'dropped_call_rate', .02, 'above', 'ratio'),
        ):
            if metric == 'dropped_call_rate' and kind(service_id) not in {'mobile_voice', 'voip'}:
                continue
            if performance.get(field) is not None and threshold is not None:
                measurement(performance, metric, float(performance[field]), threshold, direction, unit, 'service')
    for proxy in daily.values():
        for metric, field, seconds, threshold, direction, unit in (
            ('availability', 'availability_pct', 'availability_observed_seconds', 99., 'below', 'percent'),
            ('dropped_call_rate', 'dropped_call_rate', 'drop_observed_seconds', .02, 'above', 'ratio'),
        ):
            if proxy.get(field) is not None and float(proxy[seconds]) > 0:
                measurement(proxy, metric, float(proxy[field]), threshold, direction, unit, 'serving_cell_proxy', float(proxy[seconds]))
    assert set(quality) == expected_quality, 'Unexpected, duplicate or inapplicable quality observations'
    for row in data['commercial.sla_violation']:
        if row.get('service_quality_measurement_id'):
            assert quality[row['service_quality_measurement_id']]['measurement_scope'] == 'service', 'Proxy cannot support a contractual credit'
    for row in data['service.service_degradation_event']:
        if row.get('service_quality_measurement_id'):
            assert quality[row['service_quality_measurement_id']]['measurement_scope'] == 'service', 'Proxy cannot assert service degradation'
    return {'passed': True, 'sample_rows': len(samples), 'mobile_service_days': len(daily),
            'mobile_services': len({row['customer_facing_service_id'] for row in daily.values()}),
            'ambiguous_service_days_excluded': len(ambiguous), 'quality_rows_by_scope': dict(scopes),
            'source_lineage_violations': 0, 'metric_coverage_violations': 0,
            'proxy_driven_sla_or_degradation': 0}
