"""Exact day bounds for fractional, disjoint serving-cell exposures."""
from datetime import datetime, timedelta
import math

import pytest

from test_mobile_quality import fixture, project, public_audit

# Microsecond partitions deliberately exercise double summation at closed bounds.
DURATION_PARTS = (1988465476, 6800585140, 4031977576, 71394159215, 2184812593)
METRIC_PARTS = (3105715039, 16921414926, 26562211662, 17486983476, 22323674897)


def fractional_day_fixture():
    data = fixture()
    data['service.mobile_serving_association'] = []
    data['network.radio_cell_performance_daily'] = [dict(radio_cell_id='R1', measure_date='2026-01-01',
        availability_pct=100., avg_user_throughput_mbps=100000., dropped_call_rate=1.)]
    for service_id, parts in [('D', DURATION_PARTS), ('V', DURATION_PARTS), ('A', METRIC_PARTS), ('U', (86400000000,))]:
        left = datetime(2026, 1, 1)
        assert sum(parts) == 86400000000
        for index, micros in enumerate(parts):
            right = left + timedelta(microseconds=micros)
            data['service.mobile_serving_association'].append(dict(mobile_serving_association_id=f'{service_id}-{index}',
                customer_facing_service_id=service_id, radio_cell_id='R1', valid_from=left, valid_to=right))
            left = right
    return data


def test_fractional_full_day_preserves_exact_duration_and_metric_bounds():
    result = project(fractional_day_fixture())
    for row in result['service.mobile_service_performance_daily']:
        assert row['observed_seconds'] == row['availability_observed_seconds'] == 86400.
        assert row['availability_pct'] == 100.
        if row['customer_facing_service_id'] == 'V':
            assert row['drop_observed_seconds'] == 86400. and row['dropped_call_rate'] == 1.
            assert row['throughput_observed_seconds'] == 0 and row['avg_user_throughput_mbps'] is None
        else:
            assert row['throughput_observed_seconds'] == 86400. and row['avg_user_throughput_mbps'] == 100000.
            assert row['drop_observed_seconds'] == 0 and row['dropped_call_rate'] is None
    for row in result['service.service_quality_measurement']:
        if row['measurement_scope'] == 'serving_cell_proxy':
            assert row['observed_seconds'] == 86400.
    assert public_audit(result)['passed']


@pytest.mark.parametrize('table,column,upper', [
    ('service.mobile_quality_sample', 'observed_seconds', 86400.),
    ('service.mobile_service_performance_daily', 'observed_seconds', 86400.),
    ('service.mobile_service_performance_daily', 'availability_observed_seconds', 86400.),
    ('service.mobile_service_performance_daily', 'throughput_observed_seconds', 86400.),
    ('service.mobile_service_performance_daily', 'drop_observed_seconds', 86400.),
    ('service.mobile_service_performance_daily', 'availability_pct', 100.),
    ('service.mobile_service_performance_daily', 'avg_user_throughput_mbps', 100000.),
    ('service.mobile_service_performance_daily', 'dropped_call_rate', 1.),
    ('service.service_quality_measurement', 'observed_seconds', 86400.),
])
def test_public_audit_rejects_even_one_float_step_outside_declared_bounds(table, column, upper):
    result = project(fractional_day_fixture())
    row = max(result[table], key=lambda value: value.get(column) or 0)
    row[column] = math.nextafter(upper, math.inf)
    with pytest.raises(AssertionError):
        public_audit(result)


@pytest.mark.parametrize('column', ['availability_observed_seconds', 'throughput_observed_seconds', 'drop_observed_seconds'])
def test_public_audit_rejects_null_metric_coverage_denominators(column):
    result = project(fractional_day_fixture())
    result['service.mobile_service_performance_daily'][0][column] = None
    with pytest.raises(AssertionError):
        public_audit(result)
