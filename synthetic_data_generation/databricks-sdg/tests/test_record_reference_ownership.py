"""Normalized reference choices retain ownership across distinct account keys."""
from copy import deepcopy
from datetime import datetime

import pytest

from telco_synthetic_data_framework.behavior_reference_ownership import filter_owned_candidates, validate_ownership_readback
from telco_synthetic_data_framework.behavior_records import validate_records
from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.generate import generate
from test_associated_references import fixture as account_fixture


def fixture():
    spec, binding, world = account_fixture()
    binding.pop('associated_references')
    cfg = binding['behaviors'][-1]
    cfg.update(parent='x.billing_account', parent_column='account_id', preset={},
        needs=['x.billing_account', 'x.product', 'x.inventory_account', 'x.party',
               'x.inventory_owner', 'x.billing_owner'],
        reference_choices={'product_id': {'table': 'x.product', 'required': True,
            'ownership_match': {
                'parent': {'path': 'party_id', 'association': 'x.billing_owner',
                           'owner': 'party_id', 'identity': 'party_id'},
                'candidate': {'path': 'account_id', 'association': 'x.inventory_owner',
                              'owner': 'account_id', 'identity': 'party_id'},
                'coverage': 'record'}}})
    return spec, binding, world


@pytest.mark.parametrize('seed', [842, 1935])
def test_reference_choices_preserve_actual_owner_and_determinism(seed):
    spec, binding, world = fixture()
    world.seed = seed
    data = generate(spec, world, binding)
    assert data == generate(spec, world, binding)
    products = {r['id']: r['account_id'] for r in data['x.product']}
    inventory = {r['id']: r['party_id'] for r in data['x.inventory_account']}
    billing = {r['id']: r['party_id'] for r in data['x.billing_account']}
    assert len(data['x.item']) == 50
    for row in data['x.item']:
        account = products[row['product_id']]
        assert account != row['account_id']
        assert inventory[account] == billing[row['account_id']]


@pytest.mark.parametrize('side,field,value', [
    ('parent', 'path', 'missing'),
    ('candidate', 'owner', 'missing'),
    ('candidate', 'identity', 'missing'),
    ('parent', 'association', 'missing'),
    ('candidate', 'path', 'account_id.missing'),
])
def test_invalid_ownership_paths_fail_validation(side, field, value):
    spec, binding, world = fixture()
    cfg = binding['behaviors'][-1]
    cfg['reference_choices']['product_id']['ownership_match'][side][field] = value
    errors = validate_records(spec, binding, cfg, 'records')
    assert any('ownership_match' in error for error in errors)
    with pytest.raises(ValueError, match='ownership_match'):
        generate(spec, world, binding)


@pytest.mark.parametrize('coverage', ['undated', None, True])
def test_temporal_ownership_requires_explicit_coverage(coverage):
    spec, binding, world = fixture()
    binding['behaviors'][-1]['reference_choices']['product_id']['ownership_match']['coverage'] = coverage
    with pytest.raises(ValueError, match='ownership_match'):
        generate(spec, world, binding)


@pytest.mark.parametrize('mutation', ['missing', 'ambiguous', 'expired'])
def test_missing_ambiguous_and_expired_owners_never_borrow_another_product(mutation):
    spec, binding, world = fixture()
    data = generate(spec, world, binding)
    cfg = binding['behaviors'][-1]
    choice = cfg['reference_choices']['product_id']
    parent = data['x.billing_account'][0]
    owner = next(r for r in data['x.inventory_owner'] if r['party_id'] == parent['party_id'])
    if mutation == 'missing':
        data['x.inventory_owner'].remove(owner)
    elif mutation == 'expired':
        owner['__end'] = datetime(2000, 1, 1)
    else:
        other = next(r['id'] for r in data['x.party'] if r['id'] != parent['party_id'])
        duplicate = deepcopy(owner)
        duplicate['party_id'] = other
        data['x.inventory_owner'].append(duplicate)
    builder = Behaviors(spec, binding, None)
    assert filter_owned_candidates(builder, cfg, choice, parent, data['x.product'], data,
                                   parent['__start'], parent.get('__end')) == []


def test_association_dependencies_must_be_explicit():
    spec, binding, world = fixture()
    binding['behaviors'][-1]['needs'].remove('x.inventory_owner')
    with pytest.raises(ValueError, match='declared in needs'):
        generate(spec, world, binding)


@pytest.mark.parametrize('option', ['augment', 'expand_choice', 'additional_inputs', 'lifetime_ownership'])
def test_unsupported_record_producers_fail_before_selection(option):
    spec, binding, _ = fixture()
    cfg = binding['behaviors'][-1]
    cfg[option] = True
    from telco_synthetic_data_framework.behavior_reference_ownership import validate_ownership_match
    errors = validate_ownership_match({t['name']: t for t in spec['tables']}, cfg,
                                     cfg['reference_choices']['product_id'], 'records')
    assert any('single ordinary records input' in error for error in errors)


def test_readback_detects_a_product_changed_to_another_customer():
    spec, binding, world = fixture()
    data = generate(spec, world, binding)
    builder = Behaviors(spec, binding, None)
    assert validate_ownership_readback(builder, binding, data) == []
    row, other = data['x.item'][:2]
    row['product_id'] = other['product_id']
    assert validate_ownership_readback(builder, binding, data)


def test_undated_items_validate_ownership_at_their_actual_admission_instant():
    spec, binding, world = fixture()
    dated = {'x.party', 'x.inventory_account', 'x.billing_account',
             'x.inventory_owner', 'x.billing_owner'}
    for table in spec['tables']:
        if table['name'] in dated:
            table['columns'].append({'name': 'created_at', 'type': 'timestamp',
                                     'role': 'created_at', 'nullable': False})
    for cfg in binding['behaviors']:
        if cfg['table'] in dated:
            cfg['fields'] = {'start': 'created_at'}
    data = generate(spec, world, binding)
    assert len(data['x.item']) == 50
    assert all(row['__start'] == datetime(1970, 1, 1) for row in data['x.item'])
    assert all(row['__meta']['records_ownership_admission']['start'] > datetime(1970, 1, 1)
               for row in data['x.item'])
    assert not validate_ownership_readback(Behaviors(spec, binding, None), binding, data)
    # The admission clock must still reject an ownership link that has expired.
    for row in data['x.inventory_owner']:
        row['__end'] = datetime(1970, 1, 2)
    assert validate_ownership_readback(Behaviors(spec, binding, None), binding, data)
