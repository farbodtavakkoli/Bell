"""Production mobile-quality SQL on independent, deliberately sparse evidence."""
from copy import deepcopy
from datetime import date, datetime, timedelta
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys

import pytest
import sqlglot
from sqlglot import exp

ROOT = Path(__file__).resolve().parents[1]
SPEC = json.loads((ROOT / 'examples/sid_telco_template/schema_spec.json').read_text())


def timestamp(value):
    if value is None:
        return None
    return datetime.fromisoformat(str(value)).isoformat(' ', timespec='microseconds')


def portable_sql(query):
    query = query.replace('{start}', "DATE '2026-01-01'").replace('{end}', "DATE '2026-01-03'")
    query = re.sub(r'\{([\w.]+)\}', lambda m: m[1].replace('.', '__'), query)
    tree = sqlglot.parse_one(query, read='spark')
    # Expand the literal INLINE array into equivalent UNION branches. Values,
    # predicates, joins, grouping and weights are the actual production AST.
    for cte in list(tree.find_all(exp.CTE)):
        select = cte.this
        laterals = select.args.get('laterals') or []
        if not laterals:
            continue
        assert len(laterals) == 1 and isinstance(laterals[0].this, exp.Inline)
        alias = laterals[0].alias
        branches = []
        for struct in laterals[0].this.this.expressions:
            branch = select.copy()
            branch.set('laterals', None)
            columns = []
            for column in branch.expressions:
                if isinstance(column, exp.Column) and isinstance(column.this, exp.Star) and column.table == alias:
                    columns.extend(exp.alias_(item.expression.copy(), item.this.name) for item in struct.expressions)
                else:
                    columns.append(column)
            branch.set('expressions', columns)
            branches.append(branch)
        union = branches[0]
        for branch in branches[1:]:
            union = exp.Union(this=union, expression=branch, distinct=False)
        cte.set('this', union)

    def primitives(node):
        if isinstance(node, (exp.Cast, exp.TryCast)):
            kind = str(node.args['to'].this).split('.')[-1]
            if kind in {'TIMESTAMP', 'TIMESTAMPTZ'}:
                return exp.Anonymous(this='TS', expressions=[node.this])
            if kind == 'DATE':
                return exp.Anonymous(this='DAY', expressions=[node.this])
        if isinstance(node, exp.TsOrDsAdd):
            return exp.Anonymous(this='DAY_ADD', expressions=[node.this, node.expression])
        if (isinstance(node, exp.Add) and isinstance(node.this, exp.Column)
                and node.this.name == 'measure_date' and isinstance(node.expression, exp.Literal)):
            return exp.Anonymous(this='DAY_ADD', expressions=[node.this, node.expression])
        if isinstance(node, exp.UnixMicros):
            return exp.Anonymous(this='MICROS', expressions=[node.this])
        if isinstance(node, exp.Add) and isinstance(node.expression, exp.Interval):
            interval = node.expression
            return exp.Anonymous(this='SHIFT', expressions=[node.this, interval.this,
                                 exp.Literal.string(interval.args['unit'].name)])
        return node
    for _ in range(3):
        tree = tree.transform(primitives)
    return tree.sql(dialect='sqlite')


class MinBy:
    def __init__(self):
        self.key, self.value = None, None

    def step(self, value, key):
        if key is not None and (self.key is None or key < self.key):
            self.key, self.value = key, value

    def finalize(self):
        return self.value


def project(data, names=None, *, queries=None):
    output = deepcopy(data)
    names = names or ('service.mobile_quality_sample', 'service.mobile_service_performance_daily',
                      'service.service_quality_measurement', 'service.service_degradation_event')
    queries = queries or SPEC['generation']['binding']['derived']
    with sqlite3.connect(':memory:') as connection:
        connection.row_factory = sqlite3.Row
        connection.create_function('TS', 1, timestamp)
        connection.create_function('DAY', 1, lambda v: str(v)[:10] if v is not None else None)
        connection.create_function('DAY_ADD', 2, lambda v, n: str(date.fromisoformat(str(v)[:10]) + timedelta(days=int(n))) if v is not None else None)
        connection.create_function('MICROS', 1, lambda v: ((datetime.fromisoformat(str(v))-datetime(1970, 1, 1)) // timedelta(microseconds=1)) if v is not None else None)
        connection.create_function('SHIFT', 3, lambda v, n, u: (datetime.fromisoformat(str(v))+timedelta(**{u.lower().rstrip('s')+'s': float(n)})).isoformat(' ', timespec='microseconds') if v is not None else None)
        connection.create_aggregate('MIN_BY', 2, MinBy)
        connection.create_aggregate('ARG_MIN', 2, MinBy)
        for table in SPEC['tables']:
            columns = [column['name'] for column in table['columns']]
            definitions = ','.join('"'+c['name']+'" '+('REAL' if c['type'].startswith(('int', 'double', 'decimal', 'bigint')) else 'TEXT') for c in table['columns'])
            connection.execute('CREATE TABLE '+table['name'].replace('.', '__')+' ('+definitions+')')
            values = []
            for row in output.get(table['name'], []):
                values.append([timestamp(row.get(key)) if isinstance(row.get(key), datetime)
                               else str(row[key]) if isinstance(row.get(key), date) else row.get(key) for key in columns])
            if values:
                connection.executemany('INSERT INTO '+table['name'].replace('.', '__')+' VALUES ('+','.join('?' for _ in columns)+')', values)
        for name in names:
            result = [dict(row) for row in connection.execute(portable_sql(queries[name]))]
            output[name] = result
            if result:
                columns = list(result[0])
                connection.executemany('INSERT INTO '+name.replace('.', '__')+' ('+','.join(columns)+') VALUES ('+','.join('?' for _ in columns)+')', [list(row.values()) for row in result])
    return output


def fixture():
    services = [('D', 'mobile_data'), ('V', 'mobile_voice'), ('A', 'mobile_data'),
                ('U', 'mobile_data'), ('N', 'mobile_data'), ('C', 'mobile_data'), ('F', 'fiber_broadband')]
    data = {
        'service.service_specification': [{'service_specification_id': kind, 'service_type': kind} for kind in {kind for _, kind in services}],
        'service.customer_facing_service': [{'customer_facing_service_id': key, 'service_specification_id': kind,
                                            'start_date': '2026-01-01 00:00:00.000000'} for key, kind in services],
        'service.mobile_serving_association': [], 'network.radio_cell_performance_daily': [],
        'commercial.sla_violation': [],
        'service.service_performance_daily': [{'customer_facing_service_id': 'F', 'measure_date': '2026-01-01',
            'avg_download_mbps': 55., 'sold_download_mbps': 100., 'avg_latency_ms': 120., 'availability_pct': 96., 'dropped_call_rate': .15}],
        'service.service_problem': [{'service_problem_id': 'P-D', 'customer_facing_service_id': 'D',
            'detected_at': '2026-01-01 08:00:00.000000', 'impact_level': 'minor'}],
    }
    for day in ('2026-01-01', '2026-01-02'):
        for cell, availability, throughput, drop in [('R1', 96., 20., .01), ('R2', 100., None, .09), ('R3', None, None, None)]:
            data['network.radio_cell_performance_daily'].append(dict(radio_cell_id=cell, measure_date=day,
                availability_pct=availability, avg_user_throughput_mbps=throughput, dropped_call_rate=drop))
    def association(key, service, cell, start, stop):
        data['service.mobile_serving_association'].append(dict(mobile_serving_association_id=key,
            customer_facing_service_id=service, radio_cell_id=cell, valid_from=start, valid_to=stop))
    association('D1', 'D', 'R1', '2026-01-01 00:00:00.000000', '2026-01-01 06:00:00.000000')
    association('D2', 'D', 'R2', '2026-01-01 06:00:00.000000', '2026-01-02 00:00:00.000000')
    association('V1', 'V', 'R1', '2026-01-01 00:00:00.000000', '2026-01-01 12:00:00.000000')
    association('V2', 'V', 'R2', '2026-01-01 12:00:00.000000', '2026-01-01 18:00:00.000000')
    association('A1', 'A', 'R1', '2026-01-01 00:00:00.000000', '2026-01-01 12:00:00.000000')
    association('A2', 'A', 'R2', '2026-01-01 06:00:00.000000', '2026-01-01 18:00:00.000000')
    association('U1', 'U', 'R3', '2026-01-01 00:00:00.000000', '2026-01-02 00:00:00.000000')
    association('N1', 'N', 'NO-RADIO-EVIDENCE', '2026-01-01 00:00:00.000000', '2026-01-02 00:00:00.000000')
    association('C1', 'C', 'R1', '2026-01-01 23:00:00.000000', '2026-01-02 02:00:00.000000')
    next(row for row in data['service.customer_facing_service'] if row['customer_facing_service_id'] == 'C')['end_date'] = '2026-01-02 00:00:00.000123'
    return data


def test_actual_sql_preserves_microseconds_bounds_weights_and_unknown_metrics():
    before = fixture()
    result = project(before)
    assert fixture() == before
    proxies = {row['customer_facing_service_id']: row for row in result['service.mobile_service_performance_daily'] if row['measure_date'] == '2026-01-01'}
    assert set(proxies) == {'D', 'V', 'U', 'C'}
    assert proxies['D']['availability_pct'] == 99.
    assert proxies['D']['avg_user_throughput_mbps'] == 20.
    assert proxies['D']['throughput_observed_seconds'] == 21600.
    assert proxies['D']['dropped_call_rate'] is None and proxies['D']['drop_observed_seconds'] == 0
    assert proxies['V']['dropped_call_rate'] == pytest.approx((.01*12+.09*6)/18)
    assert proxies['V']['avg_user_throughput_mbps'] is None
    assert proxies['U']['availability_pct'] is None and proxies['U']['availability_observed_seconds'] == 0
    tiny = next(row for row in result['service.mobile_quality_sample'] if row['measure_date'] == '2026-01-02')
    assert tiny['observed_seconds'] == pytest.approx(.000123, abs=1e-12)
    assert tiny['window_end'] == '2026-01-02 00:00:00.000123'


def test_proxy_scope_applicability_and_no_false_degradation():
    result = project(fixture())
    quality = result['service.service_quality_measurement']
    proxies = [row for row in quality if row['measurement_scope'] == 'serving_cell_proxy']
    assert proxies and any(row['is_breached'] for row in proxies)
    assert all(row['service_performance_service_id'] is None and row['mobile_service_performance_daily_id'] and row['observed_seconds'] > 0 for row in proxies)
    assert all(row['metric_name'] not in {'latency', 'download_throughput'} for row in proxies)
    assert all(row['customer_facing_service_id'] == 'V' for row in proxies if row['metric_name'] == 'dropped_call_rate')
    assert not any(row['customer_facing_service_id'] in {'A', 'U', 'N'} for row in quality)
    fixed = [row for row in quality if row['measurement_scope'] == 'service']
    assert {row['metric_name'] for row in fixed} == {'download_throughput', 'latency', 'availability'}
    events = result['service.service_degradation_event']
    assert {row['customer_facing_service_id'] for row in events if row['event_type'] == 'measured_threshold'} == {'F'}
    assert any(row['service_problem_id'] == 'P-D' and row['event_type'] == 'service_problem' for row in events)


def test_proxy_threshold_cannot_create_contractual_sla_credit():
    from test_sla_lineage import fixture as sla_fixture, run_sla
    data = sla_fixture()
    assert run_sla(data)
    for row in data['service.service_quality_measurement']:
        row['measurement_scope'] = 'serving_cell_proxy'
    assert run_sla(data) == []


def test_fixed_applicable_rows_preserve_source_values_and_identities():
    current = project(fixture(), names=('service.service_quality_measurement',))
    expected = {'download_throughput': (55., 70., 'mbps', 'below'), 'latency': (120., 100., 'millisecond', 'above'),
                'availability': (96., 99., 'percent', 'below')}
    for row in current['service.service_quality_measurement']:
        metric = row['metric_name']
        assert row['service_quality_measurement_id'] == 'QUALITY-F-2026-01-01-' + metric
        assert (row['metric_value'], row['threshold_value'], row['unit_of_measure'], row['breach_direction']) == expected[metric]
        assert row['service_performance_service_id'] == 'F' and row['mobile_service_performance_daily_id'] is None
    sys.path.insert(0, str(ROOT / 'examples/sid_telco_template/source'))
    try:
        from business_projections import DERIVED as baseline
        previous = project(fixture(), names=('service.service_quality_measurement',), queries=baseline)
    finally:
        sys.path.pop(0)
    retained = [row for row in previous['service.service_quality_measurement'] if row['metric_name'] != 'dropped_call_rate']
    assert retained
    for before, after in zip(retained, current['service.service_quality_measurement'], strict=True):
        assert before == {key: after[key] for key in before}


def test_direct_mobile_measurements_coexist_with_proxy_ids_and_scopes():
    data = fixture()
    for identifier in ('D', 'V'):
        data['service.service_performance_daily'].append({**data['service.service_performance_daily'][0],
            'customer_facing_service_id': identifier})
    result = project(data)
    quality = result['service.service_quality_measurement']
    assert len({row['service_quality_measurement_id'] for row in quality}) == len(quality)
    for identifier in ('D', 'V'):
        same_day = [row for row in quality if row['customer_facing_service_id'] == identifier and row['measure_date'] == '2026-01-01']
        assert {row['measurement_scope'] for row in same_day} == {'service', 'serving_cell_proxy'}
        assert all(row['service_quality_measurement_id'].startswith('QUALITY-PROXY-') for row in same_day if row['measurement_scope'] == 'serving_cell_proxy')
    assert any(row['customer_facing_service_id'] == 'V' and row['metric_name'] == 'dropped_call_rate'
               and row['measurement_scope'] == 'service' for row in quality)
    assert public_audit(result)['passed']


def test_scope_source_check_rejects_scope_flips_and_mixed_sources():
    sys.path.insert(0, str(ROOT / 'examples/sid_telco_template/source'))
    try:
        import mobile_quality
        check = dict(mobile_quality.TABLE_CHECKS['service.service_quality_measurement'])['one_quality_source']
    finally:
        sys.path.pop(0)
    projected = project(fixture())['service.service_quality_measurement']
    with sqlite3.connect(':memory:') as connection:
        for row in projected:
            def passes(value):
                selected = ','.join(':'+key+' AS '+key for key in value)
                return bool(connection.execute('SELECT '+check+' FROM (SELECT '+selected+')', value).fetchone()[0])
            assert passes(row)
            flipped = {**row, 'measurement_scope': 'service' if row['measurement_scope'] == 'serving_cell_proxy' else 'serving_cell_proxy'}
            assert not passes(flipped)
            assert not passes({**row, 'service_performance_service_id': row['customer_facing_service_id'],
                               'mobile_service_performance_daily_id': 'MOBILE-QOS-D-2026-01-01'})


def test_check_builder_ignores_escaped_literals_but_rejects_unknown_identifiers(tmp_path):
    source = tmp_path / 'source'
    shutil.copytree(ROOT / 'examples/sid_telco_template/source', source,
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    shutil.copy(ROOT / 'examples/sid_telco_template/description.md', tmp_path / 'description.md')
    module = source / 'mobile_quality.py'
    original = module.read_text()
    environment = {**os.environ, 'PYTHONPATH': str(ROOT / 'src'), 'PYTHONDONTWRITEBYTECODE': '1'}
    module.write_text(original + "\nTABLE_CHECKS['service.service_quality_measurement'].append(('quoted_literal', \"measurement_scope='serv''ice' or measurement_scope='service'\"))\n")
    valid = subprocess.run([sys.executable, str(source / 'build.py')], env=environment, capture_output=True, text=True)
    assert valid.returncode == 0, valid.stdout + valid.stderr
    module.write_text(original + "\nTABLE_CHECKS['service.service_quality_measurement'].append(('bad_column', 'unknown_quality_field is null'))\n")
    invalid = subprocess.run([sys.executable, str(source / 'build.py')], env=environment, capture_output=True, text=True)
    assert invalid.returncode != 0 and 'unknown_quality_field' in invalid.stdout + invalid.stderr


@pytest.mark.parametrize('change', ['no_associations', 'no_radio', 'ended_service', 'wrong_family'])
def test_missing_or_inapplicable_sources_do_not_create_mobile_observations(change):
    data = fixture()
    if change == 'no_associations': data['service.mobile_serving_association'] = []
    if change == 'no_radio': data['network.radio_cell_performance_daily'] = []
    if change == 'ended_service':
        for row in data['service.customer_facing_service']: row['end_date'] = '2025-12-31 00:00:00.000000'
    if change == 'wrong_family':
        for row in data['service.service_specification']: row['service_type'] = 'fiber_broadband'
    result = project(data)
    assert result['service.mobile_quality_sample'] == []
    assert result['service.mobile_service_performance_daily'] == []
    assert not any(row['measurement_scope'] == 'serving_cell_proxy' for row in result['service.service_quality_measurement'])


def public_audit(data):
    path = ROOT / 'examples/sid_telco_template/text2sql/mobile_quality_audit.py'
    spec = importlib.util.spec_from_file_location('mobile_quality_audit', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.audit_mobile_quality(data)


def test_independent_audit_accepts_actual_sql_and_preserves_public_data():
    data = project(fixture())
    before = deepcopy(data)
    receipt = public_audit(data)
    assert receipt['passed'] and receipt['ambiguous_service_days_excluded'] == 1
    assert receipt['sample_rows'] == len(data['service.mobile_quality_sample'])
    assert receipt['quality_rows_by_scope'] == {'service': 3, 'serving_cell_proxy': 5}
    assert data == before


@pytest.mark.parametrize('change', ['sample_service', 'sample_cell', 'sample_day', 'sample_window',
    'sample_duration', 'missing_sample', 'missing_proxy', 'wrong_weight', 'invented_unknown',
    'metric_coverage', 'wrong_scope', 'missing_quality', 'false_sla', 'false_degradation'])
def test_independent_audit_rejects_corrupt_public_outputs(change):
    data = project(fixture())
    sample = data['service.mobile_quality_sample'][0]
    proxy = data['service.mobile_service_performance_daily'][0]
    quality = next(row for row in data['service.service_quality_measurement'] if row['measurement_scope'] == 'serving_cell_proxy')
    if change == 'sample_service': sample['customer_facing_service_id'] = 'F'
    elif change == 'sample_cell': sample['radio_cell_id'] = 'R3'
    elif change == 'sample_day': sample['measure_date'] = '2026-01-03'
    elif change == 'sample_window': sample['window_end'] = timestamp(datetime.fromisoformat(sample['window_end']) + timedelta(microseconds=1))
    elif change == 'sample_duration': sample['observed_seconds'] += 1
    elif change == 'missing_sample': data['service.mobile_quality_sample'].pop()
    elif change == 'missing_proxy': data['service.mobile_service_performance_daily'].pop()
    elif change == 'wrong_weight': proxy['availability_pct'] += .5
    elif change == 'invented_unknown':
        next(row for row in data['service.mobile_service_performance_daily'] if row['customer_facing_service_id'] == 'U')['availability_pct'] = 99.
    elif change == 'metric_coverage': proxy['availability_observed_seconds'] += 1
    elif change == 'wrong_scope': quality['measurement_scope'] = 'service'
    elif change == 'missing_quality': data['service.service_quality_measurement'].pop()
    elif change == 'false_sla': data['commercial.sla_violation'].append({'service_quality_measurement_id': quality['service_quality_measurement_id']})
    elif change == 'false_degradation': data['service.service_degradation_event'].append({'service_quality_measurement_id': quality['service_quality_measurement_id']})
    with pytest.raises(AssertionError):
        public_audit(data)


@pytest.mark.parametrize('table,column', [
    ('service.mobile_quality_sample', 'observed_seconds'),
    ('service.mobile_service_performance_daily', 'observed_seconds'),
    ('service.mobile_service_performance_daily', 'availability_observed_seconds'),
    ('service.service_quality_measurement', 'observed_seconds'),
])
def test_independent_audit_detects_one_microsecond_duration_corruption(table, column):
    data = project(fixture())
    row = max(data[table], key=lambda record: record.get(column) or 0)
    assert row[column] >= 64800
    row[column] += .000001
    with pytest.raises(AssertionError):
        public_audit(data)
