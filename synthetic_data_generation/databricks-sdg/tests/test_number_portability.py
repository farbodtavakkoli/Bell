from copy import deepcopy
from datetime import datetime
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.util.spec_from_file_location('number_portability_audit', ROOT / 'examples/sid_telco_template/text2sql/number_portability_audit.py')
audit_module = importlib.util.module_from_spec(loader)
loader.loader.exec_module(audit_module)


def _public_data():
    start, ended = datetime(2026, 1, 1), datetime(2026, 1, 12)
    return {
        'commercial.product': [dict(product_id='P1', customer_id='C1', termination_reason='port_out',
                                    product_status='terminated', termination_date=ended),
                               dict(product_id='P2', customer_id='C1', termination_reason=None,
                                    product_status='active', termination_date=None)],
        'service.customer_facing_service': [dict(customer_facing_service_id='S1', product_id='P1', phone_number_id='N1',
                                                start_date=start, end_date=ended, service_status='terminated'),
                                           dict(customer_facing_service_id='S2', product_id='P2', phone_number_id='N2',
                                                start_date=start, end_date=None, service_status='active')],
        'commercial.product_order': [dict(product_order_id='PO2', customer_id='C1')],
        'service.service_order': [dict(service_order_id='SO2', product_order_id='PO2')],
        'service.service_order_item': [dict(service_order_item_id='I2', service_order_id='SO2',
                                           customer_facing_service_id='S2', action='add', item_status='completed', completed_at=ended)],
        'network.number_portability_request': [
            dict(number_portability_request_id='R1', customer_facing_service_id='S1', customer_id='C1', phone_number_id='N1',
                 direction='port_out', request_status='completed', requested_at=datetime(2026, 1, 11), completed_at=ended,
                 source_service_order_item_id=None),
            dict(number_portability_request_id='R2', customer_facing_service_id='S2', customer_id='C1', phone_number_id='N2',
                 direction='port_in', request_status='completed', requested_at=datetime(2026, 1, 11), completed_at=ended,
                 source_service_order_item_id='I2')],
    }


def test_public_audit_supports_completed_ports_in_both_directions_without_whole_customer_churn():
    result = audit_module.audit_number_portability(_public_data())
    assert result['passed'] and result['requests'] == 2
    assert result['direction_status_counts'] == {'port_out:completed': 1, 'port_in:completed': 1}


@pytest.mark.parametrize('table,key,value,message', [
    ('network.number_portability_request', 'customer_id', 'C2', 'portability_owner'),
    ('network.number_portability_request', 'phone_number_id', 'N2', 'portability_number'),
    ('network.number_portability_request', 'requested_at', datetime(2026, 1, 13), 'portability_after_service'),
    ('commercial.product', 'termination_reason', 'price', 'without_termination'),
    ('commercial.product', 'termination_date', datetime(2026, 1, 11), 'product_end'),
    ('service.customer_facing_service', 'service_status', 'active', 'without_termination'),
])
def test_public_audit_rejects_false_outbound_identity_or_lifecycle(table, key, value, message):
    data = _public_data()
    data[table][0][key] = value
    with pytest.raises(AssertionError, match=message):
        audit_module.audit_number_portability(data)


@pytest.mark.parametrize('table,key,value,message', [
    ('service.service_order_item', 'action', 'modify', 'without_add'),
    ('service.service_order_item', 'item_status', 'failed', 'without_add'),
    ('service.service_order_item', 'customer_facing_service_id', 'S1', 'inbound_port_service'),
    ('service.service_order_item', 'completed_at', datetime(2026, 1, 13), 'inbound_port_completion'),
    ('commercial.product_order', 'customer_id', 'C2', 'inbound_port_order_owner'),
])
def test_public_audit_rejects_false_inbound_completion_provenance(table, key, value, message):
    data = _public_data()
    data[table][0][key] = value
    with pytest.raises(AssertionError, match=message):
        audit_module.audit_number_portability(data)


def test_ordinary_port_attempts_do_not_claim_source_or_completed_status():
    data = _public_data()
    for request in data['network.number_portability_request']:
        request.update(request_status='rejected', completed_at=None, source_service_order_item_id=None)
    assert audit_module.audit_number_portability(data)['passed']
    data['network.number_portability_request'][0]['completed_at'] = datetime(2026, 1, 12)
    with pytest.raises(AssertionError, match='unfinished_port_has_completion'):
        audit_module.audit_number_portability(data)


def test_reference_recipe_preserves_completed_incoming_and_outgoing_provenance():
    spec = json.loads((ROOT / 'examples/sid_telco_template/schema_spec.json').read_text())
    effects = [effect for effect in spec['generation']['binding']['effects']
               if effect.get('to') == 'network.number_portability_request']
    assert len(effects) == 2
    incoming, outgoing = effects
    assert incoming['from'] == 'service.service_order_item' and incoming['share'] == .25
    assert incoming['where'] == {'action': ['add'], 'item_status': ['completed']}
    assert incoming['source_paths'] == {'completed_at': 'completed_at'}
    assert incoming['preset']['direction'] == 'port_in' and incoming['preset']['request_status'] == 'completed'
    assert outgoing['where'] == {'termination_reason': ['port_out'], 'product_status': ['terminated']}
    assert outgoing['source_paths'] == {'completed_at': 'termination_date'}
    assert incoming['distinct_by'] == outgoing['distinct_by'] == ['phone_number_id']
    assert incoming['order_by'] == outgoing['order_by'] == ['completed_at']


@pytest.mark.parametrize('direction', ['port_in', 'port_out'])
@pytest.mark.parametrize('different_completion', [False, True])
def test_public_audit_rejects_multiple_physical_completions_even_for_distinct_cfs_or_times(direction, different_completion):
    data = _public_data()
    original = next(row for row in data['network.number_portability_request'] if row['direction'] == direction)
    repeated = deepcopy(original)
    repeated['number_portability_request_id'] = 'R-duplicate'
    repeated['customer_facing_service_id'] = 'S-representation'
    service = deepcopy(next(row for row in data['service.customer_facing_service']
                            if row['customer_facing_service_id'] == original['customer_facing_service_id']))
    service['customer_facing_service_id'] = 'S-representation'
    data['service.customer_facing_service'].append(service)
    if different_completion:
        repeated['completed_at'] = datetime(2026, 1, 13)
    data['network.number_portability_request'].append(repeated)
    with pytest.raises(AssertionError, match='duplicate_physical_port_completion'):
        audit_module.audit_number_portability(data)


def test_distinct_ordinary_attempts_remain_valid_for_the_same_allocated_number():
    data = _public_data()
    for index, state in enumerate(['submitted', 'confirmed', 'rejected', 'cancelled']):
        attempt = deepcopy(data['network.number_portability_request'][1])
        attempt.update(number_portability_request_id=f'A-{index}', request_status=state,
                       completed_at=None, source_service_order_item_id=None)
        data['network.number_portability_request'].append(attempt)
    assert audit_module.audit_number_portability(data)['requests'] == 6


def _physical_recipe_rows(data, spec):
    from datetime import date
    from telco_synthetic_data_framework.effects import follow_up_skeletons, validate_effects
    from telco_synthetic_data_framework.generate import KeyedRandom, World
    from telco_synthetic_data_framework.packs import Packs
    effects = deepcopy([effect for effect in spec['generation']['binding']['effects']
                        if effect.get('to') == 'network.number_portability_request'])
    for effect in effects:
        effect['share'] = 1
        effect['after_hours'] = [-24, -24]
    binding = {'concepts': {}, 'effects': effects}
    assert validate_effects(spec, binding) == []
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=2,
        volumes={'network.number_portability_request': spec['generation']['volumes']['network.number_portability_request']})
    return follow_up_skeletons(Packs(binding, spec), 'network.number_portability_request', data, world, KeyedRandom(7))


def _physical_recipe_fixture():
    from test_number_inventory import fixture
    spec, data = fixture()
    for service in data['service.customer_facing_service']:
        service['__end'] = service['end_date']
    original = next(row for row in data['service.customer_facing_service'] if row['customer_facing_service_id'] == 'S5')
    duplicate = deepcopy(original)
    duplicate['customer_facing_service_id'] = 'S5-extra-representation'
    data['service.customer_facing_service'].append(duplicate)
    data['service.service_order_item'] = []
    for key, service, day in [('I-later', 'S1', 20), ('I-tie-B', 'S2', 10), ('I-tie-A', 'S1', 10)]:
        end = datetime(2026, 1, day)
        data['service.service_order_item'].append(dict(service_order_item_id=key,
            customer_facing_service_id=service, action='add', item_status='completed',
            completed_at=end, __start=datetime(2026, 1, 1), __end=end))
    return spec, data


def test_actual_physical_recipe_emits_one_incoming_and_one_actual_release_with_canonical_provenance():
    spec, data = _physical_recipe_fixture()
    before = deepcopy(data)
    rows = _physical_recipe_rows(data, spec)
    assert len(rows) == 2
    incoming = next(row for row in rows if row['__preset']['direction'] == 'port_in')
    outgoing = next(row for row in rows if row['__preset']['direction'] == 'port_out')
    assert incoming['__preset']['source_service_order_item_id'] == 'I-tie-A'
    assert incoming['__parent']['customer_facing_service_id'] == 'S1'
    assert incoming['__preset']['completed_at'] == datetime(2026, 1, 10)
    assert outgoing['__parent']['customer_facing_service_id'] == 'S5'
    assert outgoing['__preset']['completed_at'] == datetime(2026, 2, 1)
    assert data == before


def test_actual_physical_recipe_omits_outbound_handoff_when_no_service_survives_to_actual_release():
    spec, data = _physical_recipe_fixture()
    for service in data['service.customer_facing_service']:
        if service['product_id'] == 'P3':
            service['end_date'] = service['__end'] = datetime(2026, 1, 31, 12)
    assert all(row['__preset']['direction'] != 'port_out' for row in _physical_recipe_rows(data, spec))


def test_public_audit_rejects_service_release_before_actual_allocation_release():
    data = _public_data()
    data['commercial.product'][0]['termination_date'] = datetime(2026, 1, 13)
    with pytest.raises(AssertionError, match='outbound_port_product_end'):
        audit_module.audit_number_portability(data)


@pytest.mark.parametrize('status,end,expected', [
    ('inactive', datetime(2026, 2, 1), True),
    ('terminated', datetime(2026, 2, 1), True),
    ('inactive', None, False),
    ('terminated', None, False),
    ('inactive', datetime(2026, 1, 31, 12), False),
    ('active', datetime(2026, 2, 1), False),
])
def test_actual_outbound_cause_requires_declared_final_status_and_real_release_end(status, end, expected):
    spec, data = _physical_recipe_fixture()
    for service in data['service.customer_facing_service']:
        if service['product_id'] == 'P3':
            service.update(service_status=status, end_date=end, __end=end)
    rows = [row for row in _physical_recipe_rows(data, spec) if row['__preset']['direction'] == 'port_out']
    assert bool(rows) is expected
    if expected:
        assert len(rows) == 1 and rows[0]['__preset']['completed_at'] == datetime(2026, 2, 1)


@pytest.mark.parametrize('end,passed', [(datetime(2026, 1, 12), True), (None, False), (datetime(2026, 1, 11), False)])
def test_public_audit_accepts_inactive_only_with_the_exact_actual_release(end, passed):
    data = _public_data()
    data['service.customer_facing_service'][0].update(service_status='inactive', end_date=end)
    if passed:
        assert audit_module.audit_number_portability(data)['passed']
    else:
        with pytest.raises(AssertionError, match='outbound_port_end'):
            audit_module.audit_number_portability(data)


def test_number_port_extension_preserves_other_effect_keyed_positions(monkeypatch):
    import sys
    source = ROOT / 'examples/sid_telco_template/source'
    sys.path.insert(0, str(source))
    loader = importlib.util.spec_from_file_location('portability_source_assembly', source / 'full_schema.py')
    assembly = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(assembly)
    saved = json.loads((source / 'generation.json').read_text())
    # Check this contribution independently of extensions appended after it.
    modules = [m for m in assembly.contributions() if m.__name__ != 'number_inventory']
    monkeypatch.setattr(assembly, 'contributions', lambda: modules)
    actual = assembly.generation(saved)['binding']['effects']
    monkeypatch.setattr(assembly, 'contributions', lambda: [m for m in modules if m.__name__ != 'number_portability'])
    baseline = assembly.generation(saved)['binding']['effects']
    index = next(i for i, module in enumerate(modules) if module.__name__ == 'number_portability')
    added = modules[index].ADDITIONAL_EFFECTS
    later = [effect for module in modules[index + 1:] for effect in getattr(module, 'ADDITIONAL_EFFECTS', [])]
    insertion = len(baseline) - len(later)
    assert baseline[insertion:] == later
    assert len(added) == 2 and len(actual) == len(baseline) + 2
    assert actual[:insertion] == baseline[:insertion]
    assert actual[insertion:insertion + 2] == added
    assert all(effect['to'] == 'network.number_portability_request' for effect in added)
    assert actual[insertion + 2:] == baseline[insertion:]
