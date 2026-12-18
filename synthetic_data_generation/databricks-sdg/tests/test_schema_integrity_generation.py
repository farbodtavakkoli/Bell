from collections import Counter
from datetime import date

from telco_synthetic_data_framework.generate import World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec


def test_lifecycle_state_is_not_inherited_as_a_geographic_state():
    spec = spec_from_ddl('''CREATE TABLE account(id TEXT PRIMARY KEY, state TEXT CHECK(state IN ('active','inactive')));
        CREATE TABLE customer_bill(id TEXT PRIMARY KEY, account_id TEXT REFERENCES account(id),
        state TEXT CHECK(state IN ('new','sent','settled')));''', name='states')
    world = World(17, date(2026, 1, 1), date(2026, 3, 31), 80,
                  {'account': {'rows': 80}, 'customer_bill': {'rows': 100}})
    rows = generate(complete_spec(spec), world, {'concepts': {}})['customer_bill']
    assert rows and all(row['state'] in {'new', 'sent', 'settled'} for row in rows)


def test_composite_enum_keys_use_declared_values_and_remain_unique():
    spec = spec_from_ddl('''CREATE TABLE transitions (
        from_state TEXT CHECK(from_state IN ('new','active','closed')),
        to_state TEXT CHECK(to_state IN ('new','active','closed')), PRIMARY KEY(from_state,to_state));''', name='states')
    world = World(17, date(2026, 1, 1), date(2026, 3, 31), 30, {'transitions': {'rows': 30}})
    rows = generate(complete_spec(spec), world)['transitions']
    assert rows and len(rows) <= 9
    assert all(row[c] in {'new', 'active', 'closed'} for row in rows for c in ['from_state', 'to_state'])
    assert max(Counter((row['from_state'], row['to_state']) for row in rows).values()) == 1


def test_open_orders_with_alternative_end_outcomes_have_open_states():
    spec = spec_from_ddl('''CREATE TABLE service_order (id TEXT PRIMARY KEY,
        creation_date TIMESTAMP, cancellation_date TIMESTAMP, completion_date TIMESTAMP,
        state TEXT CHECK(state IN ('acknowledged','inProgress','completed','cancelled','failed')));''', name='orders')
    spec['tables'][0]['end_share'] = 0
    world = World(17, date(2026, 1, 1), date(2026, 3, 31), 100, {'service_order': {'rows': 100}})
    rows = generate(complete_spec(spec), world)['service_order']
    assert any(row['completion_date'] is None for row in rows)
    assert all(row['completion_date'] is not None for row in rows if row['state'] == 'completed')
