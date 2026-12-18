"""Reporting coverage has public bounds and independent settlement stages."""
from copy import deepcopy
from datetime import date, datetime, time, timedelta
import json
from pathlib import Path
import re
import sqlite3

import pytest
import sqlglot
from sqlglot import exp

from telco_synthetic_data_framework.controls import compile_checks
from telco_synthetic_data_framework.generate import KeyedRandom, World, generate
from telco_synthetic_data_framework.reporting_intervals import apply, validate
from telco_synthetic_data_framework.spec import validate_spec


SNAPSHOT = datetime(2026, 3, 31, 23, 59, 59)


def case(kind='date'):
    parent = lambda name: {'name': name, 'primary_key': ['id'], 'columns': [
        {'name': 'id', 'type': 'string', 'nullable': False, 'role': 'identifier'},
        {'name': 'valid_from', 'type': 'timestamp', 'nullable': False, 'role': 'start_time'},
        {'name': 'valid_to', 'type': 'timestamp', 'nullable': True, 'role': 'end_time'}]}
    spec = {'spec_version': '1.0', 'name': 'reporting_fixture', 'tables': [parent('ref.contract'), parent('ref.account'), {
        'name': 'fact.statement', 'primary_key': ['id'], 'columns': [
            {'name': 'id', 'type': 'string', 'nullable': False, 'role': 'identifier'},
            {'name': 'contract', 'type': 'string', 'nullable': False, 'role': 'foreign_key'},
            {'name': 'account', 'type': 'string', 'nullable': False, 'role': 'foreign_key'},
            {'name': 'from_day', 'type': kind, 'nullable': False, 'role': 'event_date' if kind == 'date' else 'event_time'},
            {'name': 'through_day', 'type': kind, 'nullable': False, 'role': 'event_date' if kind == 'date' else 'event_time'},
            {'name': 'stage', 'type': 'string', 'nullable': False, 'role': 'category',
             'allowed_values': ['calculated', 'invoiced', 'disputed', 'paid'],
             'value_weights': {'calculated': 1, 'invoiced': 1, 'disputed': 1, 'paid': 1}}],
        'foreign_keys': [{'columns': [name], 'references_table': 'ref.' + target, 'references_columns': ['id']}
                         for name, target in [('contract', 'contract'), ('account', 'account')]],
        'temporal_order': [['from_day', 'through_day']],
        'reporting_intervals': [{'start': 'from_day', 'end': 'through_day', 'duration_days': [1, 31], 'within': [
            {'start': 'contract.valid_from', 'end': 'contract.valid_to'},
            {'start': 'account.valid_from', 'end': 'account.valid_to'}]}]}]}
    data = {'ref.contract': [{'id': 'C', 'valid_from': datetime(2026, 1, 1), 'valid_to': datetime(2026, 4, 1)}],
            'ref.account': [{'id': 'A', 'valid_from': datetime(2026, 1, 1), 'valid_to': None}],
            'fact.statement': [{'id': 'S', 'contract': 'C', 'account': 'A', 'from_day': date(2026, 1, 2),
                                'through_day': date(2026, 1, 2), 'stage': 'disputed'}]}
    if kind == 'timestamp':
        data['fact.statement'][0].update(from_day=datetime(2026, 1, 2), through_day=datetime(2026, 1, 2))
    return spec, data


def select(spec, data):
    table = spec['tables'][-1]
    row = data['fact.statement'][0]
    def resolve(path):
        link, field = path.split('.')
        return next((r for r in data['ref.' + link] if r['id'] == row.get(link)), {}).get(field)
    return apply(table, row, resolve, KeyedRandom(7), (table['name'], row['id']), SNAPSHOT)


def violations(spec, data):
    connection = sqlite3.connect(':memory:')
    ref = lambda name: '"' + name.replace('.', '__') + '"'
    connection.create_function('UNIX_MICROS', 1, lambda value: int((datetime.fromisoformat(value) - datetime(1970, 1, 1)).total_seconds() * 1_000_000) if value else None)
    for table in spec['tables']:
        columns = [c['name'] for c in table['columns']]
        connection.execute('CREATE TABLE ' + ref(table['name']) + ' (' + ','.join('"' + c + '" TEXT' for c in columns) + ')')
        for row in data[table['name']]:
            values = [row.get(c) for c in columns]
            values = [v.isoformat(sep=' ') if isinstance(v, datetime) else v.isoformat() if isinstance(v, date) else v for v in values]
            connection.execute('INSERT INTO ' + ref(table['name']) + ' VALUES (' + ','.join('?' for _ in values) + ')', values)
    result = {}
    for check in compile_checks(spec, ref):
        if check['kind'] != 'reporting_interval':
            continue
        tree = sqlglot.parse_one(check['sql'], read='spark')
        tree = tree.transform(lambda n: exp.Anonymous(this='DATETIME', expressions=[n.this])
                              if isinstance(n, exp.Cast) and 'TIMESTAMP' in n.args['to'].sql() else n)
        tree = tree.transform(lambda n: exp.Anonymous(this='DATETIME', expressions=[n.this, exp.Literal.string('+1 day')])
                              if isinstance(n, exp.Add) and isinstance(n.expression, exp.Interval) else n)
        result[check['check_id']] = connection.execute(tree.sql(dialect='sqlite')).fetchone()[0]
    connection.close()
    return result


@pytest.mark.parametrize('kind', ['date', 'timestamp'])
def test_public_bounds_positive_duration_and_determinism(kind):
    spec, data = case(kind)
    assert validate(spec) == []
    again = deepcopy(data)
    assert select(spec, data) and select(spec, again)
    assert data == again
    assert not any(violations(spec, data).values())
    assert data['fact.statement'][0]['stage'] == 'disputed'


def test_date_bounds_include_entire_final_calendar_day():
    spec, data = case()
    for parent in ['ref.contract', 'ref.account']:
        data[parent][0].update(valid_from=date(2026, 1, 2), valid_to=date(2026, 1, 2))
        for column in spec['tables'][['ref.contract', 'ref.account'].index(parent)]['columns']:
            if column['name'] != 'id': column['type'] = 'date'
    assert select(spec, data)
    assert data['fact.statement'][0]['from_day'] == data['fact.statement'][0]['through_day'] == date(2026, 1, 2)
    assert not any(violations(spec, data).values())


def test_renamed_tables_columns_and_paths_keep_public_interval_semantics():
    spec, data = case()
    assert select(spec, data)
    replacements = {'ref.contract':'custom.contract_record', 'ref.account':'custom.account_record',
                    'fact.statement':'custom.period_record', 'contract':'agreement_ref', 'account':'ledger_ref',
                    'from_day':'released_at', 'through_day':'closed_at',
                    'valid_from':'effective_start', 'valid_to':'effective_stop'}
    pattern = re.compile(r'(?<![A-Za-z0-9_])(?:' + '|'.join(map(re.escape, sorted(replacements,key=len,reverse=True))) + r')(?![A-Za-z0-9_])')
    def rename(value):
        if isinstance(value,str): return pattern.sub(lambda match: replacements[match.group()],value)
        if isinstance(value,list): return [rename(v) for v in value]
        if isinstance(value,dict): return {rename(k):rename(v) for k,v in value.items()}
        return value
    renamed_spec, renamed_data = rename(spec), rename(data)
    assert validate(renamed_spec) == []
    assert not any(violations(renamed_spec, renamed_data).values())
    table = renamed_spec['tables'][-1]
    row = renamed_data[table['name']][0]
    original_start = row['released_at']
    by_name = {t['name']:t for t in renamed_spec['tables']}
    def resolve(path):
        name, value = table['name'], row
        parts = path.split('.')
        for part in parts[:-1]:
            fk = next(f for f in by_name[name]['foreign_keys'] if f['columns']==[part])
            name = fk['references_table']
            value = next(r for r in renamed_data[name] if r[fk['references_columns'][0]]==value[part])
        return value.get(parts[-1])
    assert apply(table,row,resolve,KeyedRandom(7),(table['name'],row['id']),SNAPSHOT)
    assert row['released_at']==original_start
    assert not any(violations(renamed_spec,renamed_data).values())


def test_midnight_exactly_bounds_a_whole_date_but_final_microsecond_does_not():
    spec, data = case()
    data['ref.account'][0]['valid_to'] = datetime(2026, 1, 3)
    assert select(spec, data)
    assert data['fact.statement'][0]['through_day'] == date(2026, 1, 2)
    short = deepcopy(data)
    short['ref.account'][0]['valid_to'] -= timedelta(microseconds=1)
    assert not select(spec, short)
    assert violations(spec, short)['reporting_interval:fact.statement:0:within1:end'] == 1


def test_timestamp_subsecond_duration_and_exact_public_endpoint():
    spec, data = case('timestamp')
    start = datetime(2026, 1, 2, 12, 0, 0, 123456)
    data['fact.statement'][0]['from_day'] = start
    data['ref.account'][0]['valid_to'] = start + timedelta(microseconds=2)
    days = 2 / 86400000000
    spec['tables'][-1]['reporting_intervals'][0]['duration_days'] = [days, days]
    assert select(spec, data)
    assert data['fact.statement'][0]['through_day'] == start + timedelta(microseconds=2)
    data['ref.account'][0]['valid_to'] -= timedelta(microseconds=1)
    assert not select(spec, data)


@pytest.mark.parametrize('change', [
    lambda d: d['ref.account'][0].update(valid_from=None),
    lambda d: d['ref.account'][0].update(valid_from='bad-date'),
    lambda d: d['ref.account'][0].update(valid_to=datetime(2025, 1, 1)),
    lambda d: d['ref.account'][0].update(valid_from=datetime(2026, 1, 3), valid_to=datetime(2026, 1, 3)),
    lambda d: d['ref.account'].clear(),
    lambda d: d['ref.account'][0].update(valid_from=datetime(2027, 1, 1)),
])
def test_missing_invalid_empty_or_unavailable_public_intervals_suppress(change):
    spec, data = case()
    change(data)
    assert not select(spec, data)


@pytest.mark.parametrize('parent,side,value', [
    ('ref.contract', 'valid_from', datetime(2027, 1, 1)),
    ('ref.account', 'valid_from', datetime(2027, 1, 1)),
    ('ref.contract', 'valid_to', datetime(2026, 1, 1)),
    ('ref.account', 'valid_to', datetime(2026, 1, 1)),
])
def test_each_mapped_public_bound_is_checked(parent, side, value):
    spec, data = case()
    assert select(spec, data)
    data[parent][0][side] = value
    assert any(violations(spec, data).values())


@pytest.mark.parametrize('kind', ['date', 'timestamp'])
def test_duration_and_public_corruption_are_rejected(kind):
    spec, data = case(kind)
    assert select(spec, data)
    row = data['fact.statement'][0]
    row['through_day'] = row['from_day'] - timedelta(days=1)
    assert all(v == 1 for v in violations(spec, data).values())
    row['through_day'] = row['from_day'] + timedelta(days=40)
    assert all(v == 1 for v in violations(spec, data).values())
    row['through_day'] = None
    assert all(v == 1 for v in violations(spec, data).values())


@pytest.mark.parametrize('change,expected', [
    (lambda c: c.update(start='absent'), 'output columns'),
    (lambda c: c.update(end='from_day'), 'distinct'),
    (lambda c: c.update(duration_days=[0, 1]), 'positive'),
    (lambda c: c.update(duration_days=[3, 1]), 'positive'),
    (lambda c: c.update(duration_days=[1.5, 2]), 'integral'),
    (lambda c: c.update(within=[]), 'nonempty'),
    (lambda c: c['within'][0].update(start='contract.absent'), 'unknown public'),
    (lambda c: c['within'][0].update(start='contract.id'), 'dates or timestamps'),
    (lambda c: c['within'][0].update(start='from_day'), 'foreign key'),
    (lambda c: c.update(unknown=True), 'required'),
])
def test_invalid_configurations_fail_early(change, expected):
    spec, _ = case()
    change(spec['tables'][-1]['reporting_intervals'][0])
    assert any(expected in error for error in validate(spec))
    with pytest.raises(ValueError, match='reporting intervals'):
        compile_checks(spec, lambda name: '"' + name + '"')


def test_native_generation_keeps_past_disputed_and_unpaid_periods_legitimate():
    spec, _ = case()
    volumes = {name: {'rows': 0, 'age_days': [2400, 2400], 'catalog_entries': [{'id': name}]}
               for name in ['ref.contract', 'ref.account']}
    volumes['fact.statement'] = {'per': 'ref.contract', 'via': ['contract'], 'exact': True, 'total': 100, 'in_window': True}
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=8, volumes=volumes)
    data = generate(spec, world)
    assert len(data['fact.statement']) == 100
    old = [r for r in data['fact.statement'] if r['through_day'] < date(2026, 3, 1)]
    assert {'disputed', 'calculated', 'invoiced', 'paid'} <= {r['stage'] for r in old}
    assert not any(violations(spec, data).values())
    assert not any(c['kind'] == 'status_end' and c['table'] == 'fact.statement' for c in compile_checks(spec, lambda n:n))
    assert generate(spec, world) == data
    plain = deepcopy(spec); plain['tables'][-1].pop('reporting_intervals')
    baseline = generate(plain, world)
    plain['tables'][-1]['reporting_intervals'] = []
    assert generate(plain, world) == baseline
    assert all(data[name] == baseline[name] for name in ['ref.contract', 'ref.account'])
    impossible = deepcopy(spec)
    impossible['tables'][-1]['reporting_intervals'][0]['duration_days'] = [1000, 1001]
    assert generate(impossible, world)['fact.statement'] == []


def test_canonical_native_change_preserves_all_other_tables_and_settlement_amounts():
    from test_commercial_integrity import canonical_case
    spec, binding, volumes = canonical_case()
    previous = deepcopy(spec)
    table = next(t for t in previous['tables'] if t['name']=='commercial.partner_settlement')
    table.pop('reporting_intervals')
    roles = {'period_start':'start_time','period_end':'end_time','settlement_status':'status'}
    for c in table['columns']:
        if c['name'] in roles: c['role']=roles[c['name']]
    world=World(seed=7,start=date(2026,1,1),end=date(2026,3,31),customers=8,volumes=volumes)
    before, after = generate(previous,world,binding),generate(spec,world,binding)
    assert all(after[name]==rows for name,rows in before.items() if name!='commercial.partner_settlement')
    old={r['partner_settlement_id']:r for r in before['commercial.partner_settlement']}
    assert all(all(row[c]==old[row['partner_settlement_id']][c]
                   for c in ['partner_agreement_id','settlement_account_id','direction','amount'])
               for row in after['commercial.partner_settlement'])


def test_check_delta_preserves_all_unaffected_objects():
    root = Path(__file__).resolve().parents[1]
    current = json.loads((root/'examples/sid_telco_template/schema_spec.json').read_text())
    fixtures = Path(__file__).resolve().parent/'fixtures/sid_telco'
    baseline = json.loads((fixtures/'check_baseline.json').read_text())
    delta = json.loads((fixtures/'approved_check_delta.json').read_text())
    before_objects = baseline['checks']
    after_objects = compile_checks(current,lambda n:'`'+n+'`')
    from collections import Counter
    canonical = lambda values: Counter(json.dumps(value, sort_keys=True) for value in values)
    before, after = canonical(before_objects), canonical(after_objects)
    expected_removed = canonical(delta['removed_checks'])
    expected_added = canonical(delta['added_checks'])
    provenance_objects = json.loads((fixtures/'number_provenance_checks.json').read_text())['checks']
    assert {check['check_id'] for check in provenance_objects} == {
        'fk:network.number_portability_request.source_service_order_item_id->service.service_order_item',
        'before_parent_end:network.number_portability_request.requested_at<=service.service_order_item.completed_at',
        'fk:network.msisdn.allocation_product_id->commercial.product',
        'after_parent:network.msisdn.assigned_at>=commercial.product.start_date',
        'before_parent_end:network.msisdn.assigned_at<=commercial.product.termination_date',
    }
    assert sum(expected_removed.values()) == 6 and sum(expected_added.values()) == 10
    assert len(provenance_objects) == 5
    assert not expected_removed - before
    ownership_objects = json.loads((fixtures/'subscriber_ownership_checks.json').read_text())['checks']
    assert {check['check_id'] for check in ownership_objects} == {
        'fk:network.sim.allocation_product_id->commercial.product',
        'after_parent:network.sim.activated_at>=commercial.product.start_date',
        'before_parent_end:network.sim.activated_at<=commercial.product.termination_date',
        'fk:service.resource_facing_service.realization_customer_facing_service_id->service.customer_facing_service',
        'after_parent:service.resource_facing_service.start_date>=service.customer_facing_service.start_date',
        'before_parent_end:service.resource_facing_service.start_date<=service.customer_facing_service.end_date',
    }
    assert len(ownership_objects) == 6
    assert all(check['severity'] == 'hard' for check in ownership_objects)
    term_objects = json.loads((fixtures/'agreement_term_checks.json').read_text())['checks']
    assert len(term_objects) == 2 and {check['check_id'] for check in term_objects} == {
        'contract_terms:commercial.agreement:shape', 'contract_terms:commercial.agreement:calendar'}
    assert all(check['severity'] == 'hard' for check in term_objects)
    repair_objects = json.loads((fixtures/'repair_feedback_checks.json').read_text())['checks']
    assert len(repair_objects) == 4 and {check['check_id'] for check in repair_objects} == {
        'fk:operations.nps_survey.trouble_ticket_id->operations.trouble_ticket',
        'after_parent:operations.nps_survey.responded_at>=operations.trouble_ticket.created_at',
        'repair_feedback:post_completion:operations.nps_survey',
        'repair_feedback:repair_evidence:operations.nps_survey',
    }
    assert all(check['severity'] == 'hard' for check in repair_objects)
    proposal_objects = json.loads((fixtures/'proposed_deal_checks.json').read_text())
    assert len(proposal_objects) == 7 and all(c['severity'] == 'hard' for c in proposal_objects)
    credit_objects = json.loads((fixtures/'account_credit_checks.json').read_text())['checks']
    assert len(credit_objects) == 21 and all(c['severity'] == 'hard' for c in credit_objects)
    assert {c['table'] for c in credit_objects} == {
        'commercial.billing_account', 'billing.collection_case', 'billing.customer_bill',
        'commercial.sla_violation', 'billing.account_credit_event',
    }
    benefit_order_objects = json.loads((fixtures/'benefit_order_checks.json').read_text())['checks']
    assert {check['check_id'] for check in benefit_order_objects} == {
        'fk:commercial.product_price_alteration.originating_product_order_id->commercial.product_order',
        'after_parent:commercial.product_price_alteration.valid_from>=commercial.product_order.order_date',
        'before_parent_end:commercial.product_price_alteration.valid_from<=commercial.product_order.completion_date',
    }
    assert len(benefit_order_objects) == 3
    assert all(check['severity'] == 'hard' for check in benefit_order_objects)
    assert after == before - expected_removed + expected_added + canonical(provenance_objects) + canonical(ownership_objects) + canonical(term_objects) + canonical(repair_objects) + canonical(proposal_objects) + canonical(credit_objects) + canonical(benefit_order_objects)
    assert not (before - expected_removed) - after
    # Duplicate IDs can describe distinct FK paths and must retain every object.
    assert len(before_objects) > len({check['check_id'] for check in before_objects})
    b = next(t for t in current['tables'] if t['name']=='commercial.partner_settlement')
    assert len(baseline['settlement_columns']) == len(b['columns'])
    for old,new in zip(baseline['settlement_columns'],b['columns']):
        if new['name'] == 'direction':
            assert new['weights_by'] == {
                'by': ['partner_agreement_id.agreement_type',
                       'partner_agreement_id.partner_id.partner_type'],
                'values': {
                    'supply|device_manufacturer': {'payable': 1},
                    'supply|network_vendor': {'payable': 1},
                    'field_services|field_contractor': {'payable': 1},
                    'dealer_commission|authorized_dealer': {'payable': 1},
                    'wholesale_mvno|mvno': {'receivable': 1},
                },
            }
            new = {key:value for key,value in new.items() if key != 'weights_by'}
        assert {k:v for k,v in old.items() if k!='role'} == {k:v for k,v in new.items() if k!='role'}
    assert validate_spec(current) == []
