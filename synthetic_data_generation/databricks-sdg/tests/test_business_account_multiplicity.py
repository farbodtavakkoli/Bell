"""Business account populations support department hierarchies inside each customer."""
from collections import Counter
from copy import deepcopy
from datetime import date
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.generate import World, generate


EXAMPLE = Path(__file__).parents[1] / 'examples/sid_telco_template'


def fixture(seed):
    sid = json.loads((EXAMPLE / 'schema_spec.json').read_text())
    tables = {table['name']: table for table in sid['tables']}
    customer = {'name': 'commercial.customer', 'columns': [
        {'name': 'customer_id', 'type': 'string', 'nullable': False, 'role': 'identifier'},
        {'name': 'customer_segment', 'type': 'string', 'nullable': False, 'role': 'category',
         'allowed_values': ['consumer', 'small_business', 'enterprise', 'government']},
        {'name': 'customer_since', 'type': 'date', 'nullable': False, 'role': 'start_time'},
        {'name': 'closed_at', 'type': 'timestamp', 'nullable': True, 'role': 'end_time'}],
        'primary_key': ['customer_id']}
    spec = {'name': 'business-account-fixture', 'tables': [customer,
        deepcopy(tables['commercial.customer_account']),
        deepcopy(tables['commercial.account_relationship'])]}
    cfg = next(item for item in sid['generation']['binding']['behaviors']
               if item.get('table') == 'commercial.account_relationship')
    binding = {'concepts': {}, 'behaviors': [deepcopy(cfg)]}
    volume = deepcopy(sid['generation']['volumes']['commercial.customer_account'])
    world = World(seed=seed, start=date(2026, 1, 1), end=date(2026, 3, 31),
                  customers=160, volumes={'commercial.customer': {'rows': 160},
                    'commercial.customer_account': volume,
                    'commercial.account_relationship': {
                        'per': 'commercial.customer_account',
                        'via': ['child_customer_account_id'], 'mean': 0}})
    return spec, binding, world


@pytest.mark.parametrize('seed', [1, 7, 23])
def test_organizational_accounts_enable_fanout_without_cross_customer_or_lifetime_leaks(seed):
    spec, binding, world = fixture(seed)
    baseline_world = deepcopy(world)
    baseline_world.volumes['commercial.customer_account'].pop('scale_by')
    baseline = generate(spec, baseline_world, binding)
    data = generate(spec, world, binding)
    customers = {row['customer_id']: row for row in data['commercial.customer']}
    accounts = {row['customer_account_id']: row for row in data['commercial.customer_account']}
    baseline_counts = Counter(row['customer_id'] for row in baseline['commercial.customer_account'])
    assert max(baseline_counts.values()) <= 2
    counts = Counter(row['customer_id'] for row in accounts.values())
    for segment in ['small_business', 'enterprise', 'government']:
        assert any(count >= 3 and customers[key]['customer_segment'] == segment
                   for key, count in counts.items())
    consumers = {key for key, row in customers.items() if row['customer_segment'] == 'consumer'}
    assert [row for row in data['commercial.customer_account'] if row['customer_id'] in consumers] == [
        row for row in baseline['commercial.customer_account'] if row['customer_id'] in consumers]
    parents = Counter()
    edges = {}
    for edge in data['commercial.account_relationship']:
        parent = accounts[edge['parent_customer_account_id']]
        child = accounts[edge['child_customer_account_id']]
        assert parent['customer_id'] == child['customer_id']
        assert parent['customer_account_id'] != child['customer_account_id']
        assert customers[parent['customer_id']]['customer_segment'] != 'consumer'
        assert parent['__start'] <= edge['__start'] == child['__start']
        assert parent['__end'] is None or edge['__end'] is not None and parent['__end'] >= edge['__end']
        assert edge['__end'] == child['__end']
        parents[parent['customer_account_id']] += 1
        edges[child['customer_account_id']] = parent['customer_account_id']
    assert max(parents.values()) >= 2
    for start in edges:
        node, seen = start, set()
        while node in edges:
            assert node not in seen
            seen.add(node)
            node = edges[node]
    assert data == generate(spec, world, binding)


def test_account_scenario_is_present_in_canonical_generation_source():
    import runpy
    module = runpy.run_path(str(EXAMPLE / 'source/business_projections.py'))
    sid = json.loads((EXAMPLE / 'schema_spec.json').read_text())
    assert module['VOLUMES']['commercial.customer_account'] == sid['generation']['volumes']['commercial.customer_account']
