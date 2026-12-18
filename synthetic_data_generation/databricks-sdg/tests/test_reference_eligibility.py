"""Conditional references: dates, identity, deterministic routing and contracts."""
from copy import deepcopy
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import re
import sqlite3

import pytest
import sqlglot
from sqlglot import exp

from telco_synthetic_data_framework.controls import compile_checks
from telco_synthetic_data_framework.generate import KeyedRandom, World, generate
from telco_synthetic_data_framework.reference_eligibility import ReferenceEligibility, validate
from test_campaign_eligibility import campaign_case, PUBLIC_AUDIT


AT = datetime(2026, 1, 2, 12)


def case():
    spec, binding, _ = campaign_case()
    full = json.loads((Path(__file__).resolve().parents[1] /
                       'examples/sid_telco_template/schema_spec.json').read_text())
    binding['reference_eligibility'] = deepcopy(full['generation']['binding']['reference_eligibility'])
    binding['reference_eligibility'][0].pop('source_reference')
    data = {
        'commercial.party': [{'party_id': 'P'}, {'party_id': 'OTHER'}, {'party_id': 'PROSPECT'}],
        'commercial.party_role': [{'party_role_id': 'R', 'party_id': 'P'},
                                  {'party_role_id': 'OTHER-R', 'party_id': 'OTHER'}],
        'commercial.customer': [
            {'customer_id': 'A', 'party_role_id': 'R', 'customer_since': date(2025, 1, 1),
             'closed_at': None, 'customer_segment': 'consumer'},
            {'customer_id': 'CLOSED', 'party_role_id': 'R', 'customer_since': date(2020, 1, 1),
             'closed_at': datetime(2026, 1, 1), 'customer_segment': 'consumer'},
            {'customer_id': 'OTHER-C', 'party_role_id': 'OTHER-R', 'customer_since': date(2020, 1, 1),
             'closed_at': None, 'customer_segment': 'enterprise'},
        ],
        'commercial.market_segment': [{'market_segment_id': 'MS', 'segment_type': 'consumer'}],
        'commercial.campaign': [
            {'marketing_campaign_id': kind, 'campaign_type': kind, 'market_segment_id': 'MS',
             'start_date': date(2025, 1, 1), 'end_date': date(2027, 1, 1)}
            for kind in ['retention', 'upsell', 'win_back', 'acquisition', 'awareness']],
        'commercial.campaign_response': [
            {'campaign_response_id': kind, 'marketing_campaign_id': kind,
             'party_id': 'PROSPECT' if kind == 'acquisition' else 'P',
             'responded_at': AT, 'response_type': 'sent', 'customer_id': None}
            for kind in ['retention', 'upsell', 'win_back', 'acquisition', 'awareness']],
    }
    return spec, binding, data


def select(spec, binding, data):
    diagnostics = {}
    ReferenceEligibility(spec, binding, diagnostics).apply('commercial.campaign_response', data, KeyedRandom(7))
    return diagnostics['reference_eligibility']['commercial.campaign_response']


def test_public_records_select_current_former_and_null_prospective_context():
    spec, binding, data = case()
    assert validate(spec, binding) == []
    result = select(spec, binding, data)
    ids = {row['campaign_response_id']: row['customer_id'] for row in data['commercial.campaign_response']}
    assert ids == {'retention': 'A', 'upsell': 'A', 'win_back': 'CLOSED', 'acquisition': None, 'awareness': 'A'}
    assert result['input_rows'] == result['output_rows'] == 5
    assert PUBLIC_AUDIT.audit_campaign_eligibility(data)['passed'] is True


@pytest.mark.parametrize('mode,boundary,keep', [
    ('effective', AT - timedelta(microseconds=1), False),
    ('effective', AT, False), ('effective', AT + timedelta(microseconds=1), True),
    ('closed_before', AT - timedelta(microseconds=1), True),
    ('closed_before', AT, False), ('closed_before', AT + timedelta(microseconds=1), False),
])
def test_timestamp_boundaries_do_not_move_events(mode, boundary, keep):
    spec, binding, data = case()
    cfg = binding['reference_eligibility'][0]
    kind = 'retention' if mode == 'effective' else 'win_back'
    data['commercial.campaign_response'] = [next(row for row in data['commercial.campaign_response']
                                               if row['marketing_campaign_id'] == kind)]
    data['commercial.customer'] = [data['commercial.customer'][0]]
    data['commercial.customer'][0]['closed_at'] = boundary
    diagnostics = select(spec, binding, data)
    assert bool(data['commercial.campaign_response']) is keep
    assert diagnostics['suppressed_rows'] == int(not keep)
    if keep:
        assert data['commercial.campaign_response'][0]['responded_at'] == AT


def test_date_ends_include_the_whole_final_day():
    spec, binding, data = case()
    for table in spec['tables']:
        if table['name'] == 'commercial.customer':
            next(c for c in table['columns'] if c['name'] == 'closed_at')['type'] = 'date'
    data['commercial.customer'] = [data['commercial.customer'][0]]
    data['commercial.customer'][0]['closed_at'] = AT.date()
    data['commercial.campaign_response'] = [data['commercial.campaign_response'][0]]
    select(spec, binding, data)
    assert len(data['commercial.campaign_response']) == 1


def test_multiple_relationships_and_future_append_invariance():
    spec, binding, data = case()
    data['commercial.customer'].append({**data['commercial.customer'][0], 'customer_id': 'A2'})
    future = deepcopy(data)
    future['commercial.customer'].insert(0, {**data['commercial.customer'][0], 'customer_id': 'FUTURE',
                                            'customer_since': date(2027, 1, 1)})
    future['commercial.customer'].reverse()
    select(spec, binding, data)
    select(spec, binding, future)
    assert future['commercial.campaign_response'] == data['commercial.campaign_response']
    assert {row['customer_id'] for row in data['commercial.campaign_response']} <= {'A', 'A2', 'CLOSED', None}


def test_declared_null_target_segment_does_not_invent_a_segment_requirement():
    spec, binding, data = case()
    data['commercial.campaign'][0]['market_segment_id'] = None
    data['commercial.customer'][0]['customer_segment'] = 'enterprise'
    select(spec, binding, data)
    assert next(row for row in data['commercial.campaign_response']
                if row['campaign_response_id'] == 'retention')['customer_id'] == 'A'


def test_missing_required_context_suppresses_rows_and_retains_prospective_opportunities():
    spec, binding, data = case()
    data['commercial.customer'] = []
    result = select(spec, binding, data)
    assert {row['campaign_response_id'] for row in data['commercial.campaign_response']} == {'acquisition', 'awareness'}
    assert result['suppressed_rows'] == 3
    assert all(row['customer_id'] is None for row in data['commercial.campaign_response'])


@pytest.mark.parametrize('change,expected', [
    (lambda c: c.update(column='absent'), 'nullable single-column'),
    (lambda c: c.update(time_column='absent'), 'unknown mapped path'),
    (lambda c: c.update(time_column='response_type'), 'event time must'),
    (lambda c: c.update(match={'absent': 'party_id'}), 'unknown mapped path'),
    (lambda c: c.update(match={'customer_segment': 'absent'}), 'unknown mapped path'),
    (lambda c: c['cases'][0].update(mode='current_snapshot'), 'mode must'),
    (lambda c: c['cases'][0].update(required='yes'), 'explicit boolean'),
    (lambda c: c['cases'][0].update(effective_interval={'start': 'customer_since'}), 'needs start and end'),
    (lambda c: c['cases'][0].update(effective_interval={'start': 'customer_segment', 'end': 'closed_at'}), 'date or timestamp'),
    (lambda c: c['cases'][0].update(when={'absent': ['retention']}), 'unknown mapped path'),
    (lambda c: c.update(typo=True), 'unknown options'),
])
def test_invalid_mappings_fail_before_generation(change, expected):
    spec, binding, data = case()
    change(binding['reference_eligibility'][0])
    assert any(expected in error for error in validate(spec, binding))


def test_exactly_one_case_is_required():
    spec, binding, data = case()
    binding['reference_eligibility'][0]['cases'].append(deepcopy(binding['reference_eligibility'][0]['cases'][0]))
    with pytest.raises(ValueError, match='exactly one case'):
        select(spec, binding, data)
    binding['reference_eligibility'][0]['cases'] = []
    assert any('nonempty list' in error for error in validate(spec, binding))


@pytest.mark.parametrize('change', [
    lambda c: c.update(source_reference='customer_id'),
    lambda c: c.update(time_column='customer_id.customer_since'),
    lambda c: c.update(match={'customer_id': 'customer_id'}),
    lambda c: c['cases'][0].update(when={'customer_id.customer_segment': ['consumer']}),
])
def test_source_paths_cannot_depend_on_managed_outputs(change):
    spec, binding, _ = case()
    change(binding['reference_eligibility'][0])
    assert any('cannot depend on an eligibility-managed output' in error for error in validate(spec, binding))


def test_deferred_cycle_is_rejected_before_rows_are_generated():
    spec, binding, _ = case()
    source = next(t for t in spec['tables'] if t['name'] == 'commercial.campaign_response')
    source['columns'].append({'name': 'late_id', 'type': 'string', 'nullable': True})
    source['foreign_keys'].append({'columns': ['late_id'], 'references_table': 'custom.late',
                                  'references_columns': ['late_id']})
    spec['tables'].append({'name': 'custom.late', 'primary_key': ['late_id'], 'columns': [
        {'name': 'late_id', 'type': 'string', 'nullable': False},
        {'name': 'response_id', 'type': 'string', 'nullable': False}], 'foreign_keys': [
            {'columns': ['response_id'], 'references_table': source['name'],
             'references_columns': ['campaign_response_id']}]})
    with pytest.raises(ValueError, match='does not support deferred cyclic references'):
        generate(spec, World(seed=7, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=8,
                             volumes={}), binding)


def contract_violations(spec, binding, data):
    """Execute the emitted predicates in SQLite with temporal casts adapted."""
    connection = sqlite3.connect(':memory:')
    table_ref = lambda name: '"' + name.replace('.', '__') + '"'
    for table in spec['tables']:
        name, columns = table['name'], [c['name'] for c in table['columns']]
        connection.execute('CREATE TABLE ' + table_ref(name) + ' (' + ','.join('"' + c + '" TEXT' for c in columns) + ')')
        for row in data.get(name, []):
            values = [row.get(c) for c in columns]
            values = [v.isoformat(sep=' ') if isinstance(v, datetime) else v.isoformat() if isinstance(v, date) else v
                      for v in values]
            connection.execute('INSERT INTO ' + table_ref(name) + ' VALUES (' + ','.join('?' for _ in values) + ')', values)
    result = {}
    for check in compile_checks(spec, table_ref, binding=binding):
        if check['kind'] != 'reference_eligibility':
            continue
        tree = sqlglot.parse_one(check['sql'], read='spark')
        tree = tree.transform(lambda node: exp.Anonymous(this='DATETIME', expressions=[node.this])
            if isinstance(node, exp.Cast) and 'TIMESTAMP' in node.args['to'].sql() else node)
        tree = tree.transform(lambda node: exp.Anonymous(this='DATETIME', expressions=[node.this, exp.Literal.string('+1 day')])
            if isinstance(node, exp.Add) and isinstance(node.expression, exp.Interval) else node)
        result[check['check_id']] = connection.execute(tree.sql(dialect='sqlite')).fetchone()[0]
    connection.close()
    return result


def test_compiled_case_contracts_accept_public_good_rows():
    spec, binding, data = case()
    select(spec, binding, data)
    assert all(value == 0 for value in contract_violations(spec, binding, data).values())


@pytest.mark.parametrize('kind,column,value,expected', [
    ('retention', 'customer_id', None, 'required_customer_context_missing'),
    ('upsell', 'customer_id', None, 'required_customer_context_missing'),
    ('win_back', 'customer_id', None, 'required_customer_context_missing'),
    ('retention', 'customer_id', 'OTHER-C', 'contact_customer_party_mismatch'),
    ('win_back', 'customer_id', 'A', 'win_back_requires_prior_closed_relationship'),
    ('acquisition', 'customer_id', 'A', 'contact_customer_party_mismatch'),
])
def test_public_corruption_is_rejected_by_audit_and_emitted_case_checks(kind, column, value, expected):
    spec, binding, data = case()
    select(spec, binding, data)
    row = next(row for row in data['commercial.campaign_response'] if row['campaign_response_id'] == kind)
    row[column] = value
    with pytest.raises(AssertionError, match=expected):
        PUBLIC_AUDIT.audit_campaign_eligibility(data)
    assert any(contract_violations(spec, binding, data).values())


@pytest.mark.parametrize('change,expected', [
    (lambda d: d['commercial.customer'][0].update(closed_at=AT), 'contact_customer_not_effective'),
    (lambda d: d['commercial.customer'][0].update(customer_since=date(2027, 1, 1)), 'contact_customer_not_effective'),
    (lambda d: d['commercial.customer'][1].update(closed_at=AT), 'win_back_requires_prior_closed_relationship'),
    (lambda d: d['commercial.market_segment'][0].update(segment_type='enterprise'), 'contact_customer_segment_mismatch'),
    (lambda d: d['commercial.campaign'][0].update(campaign_type='unknown'), 'unknown_campaign_case'),
])
def test_public_time_segment_and_case_corruption_is_rejected(change, expected):
    spec, binding, data = case()
    select(spec, binding, data)
    change(data)
    with pytest.raises(AssertionError, match=expected):
        PUBLIC_AUDIT.audit_campaign_eligibility(data)
    assert any(contract_violations(spec, binding, data).values())


def test_case_contracts_detect_overlapping_cases():
    spec, binding, data = case()
    select(spec, binding, data)
    binding['reference_eligibility'][0]['cases'].append(deepcopy(binding['reference_eligibility'][0]['cases'][0]))
    result = contract_violations(spec, binding, data)
    assert result['reference_eligibility:commercial.campaign_response.customer_id:case_coverage'] == 2


def test_renamed_tables_and_columns_preserve_reference_and_temporal_semantics():
    spec, binding, data = case()
    baseline = deepcopy(data)
    select(spec, binding, baseline)
    table_map = {table['name']: 'custom.entity_' + str(i) for i, table in enumerate(spec['tables'])}
    names = ['party_id', 'party_role_id', 'customer_id', 'customer_since', 'closed_at', 'customer_segment',
             'marketing_campaign_id', 'market_segment_id', 'campaign_type', 'segment_type', 'responded_at', 'campaign_response_id']
    column_map = {name: 'field_' + str(i) for i, name in enumerate(names)}
    replacements = {**table_map, **column_map}
    pattern = re.compile(r'(?<![A-Za-z0-9_])(?:' + '|'.join(re.escape(k) for k in
        sorted(replacements, key=len, reverse=True)) + r')(?![A-Za-z0-9_])')
    def rename(value):
        if isinstance(value, str):
            return pattern.sub(lambda m: replacements[m.group()], value)
        if isinstance(value, dict):
            return {rename(key): rename(item) for key, item in value.items()}
        if isinstance(value, list):
            return [rename(item) for item in value]
        return value
    renamed_spec, renamed_binding, renamed_data = rename(spec), rename(binding), rename(data)
    assert validate(renamed_spec, renamed_binding) == []
    ReferenceEligibility(renamed_spec, renamed_binding).apply(table_map['commercial.campaign_response'], renamed_data, KeyedRandom(7))
    # Each relationship class has a single eligible candidate, so ID choices remain equal.
    assert renamed_data[table_map['commercial.campaign_response']] == rename(baseline['commercial.campaign_response'])
    assert not any(contract_violations(renamed_spec, renamed_binding, renamed_data).values())


def test_omitting_reference_configuration_preserves_empty_configuration_generation():
    spec, binding, volumes = campaign_case()
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=8, volumes=volumes)
    baseline = generate(spec, world, binding)
    binding['reference_eligibility'] = []
    diagnostics = {}
    assert generate(spec, world, binding, diagnostics=diagnostics) == baseline
    assert diagnostics == {}


def with_order_context():
    spec, binding, data = case()
    table = next(t for t in spec['tables'] if t['name'] == 'commercial.campaign_response')
    table['columns'].append({'name': 'product_order_id', 'type': 'string', 'nullable': True, 'role': 'foreign_key'})
    table['foreign_keys'].append({'columns': ['product_order_id'], 'references_table': 'commercial.product_order',
                                  'references_columns': ['product_order_id']})
    spec['tables'].append({'name': 'commercial.product_order', 'primary_key': ['product_order_id'],
        'columns': [{'name': 'product_order_id', 'type': 'string', 'nullable': False},
                    {'name': 'customer_id', 'type': 'string', 'nullable': False},
                    {'name': 'order_status', 'type': 'string', 'nullable': False}],
        'foreign_keys': [{'columns': ['customer_id'], 'references_table': 'commercial.customer',
                          'references_columns': ['customer_id']}]})
    binding['reference_eligibility'][0]['source_reference'] = 'product_order_id.customer_id'
    data['commercial.product_order'] = [{'product_order_id': 'O', 'customer_id': 'A', 'order_status': 'completed'}]
    data['commercial.campaign_response'][0].update(product_order_id='O', response_type='converted')
    return spec, binding, data


def test_completed_order_customer_context_is_preserved_and_corruption_rejected():
    spec, binding, data = with_order_context()
    assert validate(spec, binding) == []
    select(spec, binding, data)
    assert PUBLIC_AUDIT.audit_campaign_eligibility(data)['passed'] is True
    assert not any(contract_violations(spec, binding, data).values())
    data['commercial.product_order'][0]['customer_id'] = 'OTHER-C'
    with pytest.raises(AssertionError, match='conversion_customer_context_mismatch'):
        PUBLIC_AUDIT.audit_campaign_eligibility(data)
    assert any(contract_violations(spec, binding, data).values())


def test_ineligible_order_customer_does_not_fall_back_to_another_customer_relationship():
    spec, binding, data = with_order_context()
    data['commercial.product_order'][0]['customer_id'] = 'CLOSED'
    result = select(spec, binding, data)
    assert 'retention' not in {row['campaign_response_id'] for row in data['commercial.campaign_response']}
    assert result['suppressed_effective'] == 1


def test_missing_and_duplicate_target_identities_are_rejected():
    for identifier in ['A', None]:
        spec, binding, data = case()
        data['commercial.customer'].append({**data['commercial.customer'][0], 'customer_id': identifier})
        with pytest.raises(ValueError, match='present and unique'):
            select(spec, binding, data)


def test_all_preexisting_check_objects_remain_exact():
    root = Path(__file__).resolve().parents[1]
    full = json.loads((root / 'examples/sid_telco_template/schema_spec.json').read_text())
    baseline = deepcopy(full)
    baseline['generation']['binding'].pop('reference_eligibility')
    table = next(t for t in baseline['tables'] if t['name'] == 'commercial.campaign_response')
    table['columns'] = [c for c in table['columns'] if c['name'] != 'customer_id']
    table['foreign_keys'] = [f for f in table['foreign_keys'] if f['columns'] != ['customer_id']]
    before = {c['check_id']: c for c in compile_checks(baseline, lambda name: '`' + name + '`')}
    after = {c['check_id']: c for c in compile_checks(full, lambda name: '`' + name + '`')}
    assert before and all(after.get(key) == value for key, value in before.items())
    added = set(after) - set(before)
    assert len(added) == 6
    assert all('commercial.campaign_response' in key and ('customer_id' in key or 'customer_since' in key) for key in added)
