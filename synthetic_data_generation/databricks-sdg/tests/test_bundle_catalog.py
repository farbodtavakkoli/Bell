"""Catalog packages preserve standalone sales and use dated component evidence."""
from copy import deepcopy
from datetime import date
import importlib.util
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.behaviors import validate
from telco_synthetic_data_framework.effects import validate_effects
from telco_synthetic_data_framework.generate import World, draft_volumes, generate
from telco_synthetic_data_framework.packs import Packs, draft_binding

ROOT = Path(__file__).resolve().parents[1]
FULL = json.loads((ROOT / 'examples/sid_telco_template/schema_spec.json').read_text())
NAMES = {'commercial.product_specification', 'commercial.product_offering',
         'commercial.product_spec_service_spec', 'commercial.product_offering_price',
         'commercial.market_segment', 'service.service_specification', 'commercial.bundled_product_offering'}
loader = importlib.util.spec_from_file_location('public_bundle_catalog', ROOT /
    'examples/sid_telco_template/text2sql/bundle_catalog_audit.py')
AUDIT = importlib.util.module_from_spec(loader)
loader.loader.exec_module(AUDIT)


def fixture(seed=5, before=False):
    spec = deepcopy(FULL)
    spec['tables'] = [table for table in spec['tables'] if table['name'] in NAMES]
    binding = draft_binding(FULL)
    binding['concepts'] = {name: item for name, item in binding['concepts'].items() if item['table'] in NAMES}
    binding['behaviors'] = [item for item in binding['behaviors'] if item['table'] in NAMES]
    binding['effects'] = [item for item in binding['effects'] if item.get('table') in NAMES
                          or item.get('from') in NAMES and item.get('to') in NAMES]
    for key in ['snapshot_states', 'identity_relationships', 'identity_profiles', 'reference_eligibility', 'temporal_references']:
        binding[key] = []
    binding['derived'] = {}
    feedback = binding.pop('repair_feedback', None)
    assert feedback is not None and all(feedback[section]['table'] not in NAMES
                                        for section in ['response', 'ticket', 'work', 'attendance', 'customer'])
    binding['parameters'].pop('financial_timeline', None)
    assert not any(item.get('kind') == 'network_load' for item in binding['behaviors'])
    # Catalog fixtures exclude optional journeys whose mapped tables are absent.
    for option, section in [('roaming_trips', None), ('exclusive_supply', None), ('commercial_funnel', 'quote'), ('commercial_promotions', 'source'),
                            ('subscriber_resources', 'resource')]:
        unrelated = binding['parameters'].pop(option, None)
        if unrelated is not None:
            mapped_table = unrelated['table'] if section is None else unrelated[section]['table']
            assert mapped_table not in NAMES
    assert not {'roaming_trips', 'commercial_promotions', 'commercial_funnel', 'exclusive_supply', 'subscriber_resources'} & binding['parameters'].keys()
    spec['generation']['binding'] = binding
    spec['generation']['volumes'] = {name: item for name, item in spec['generation']['volumes'].items() if name in NAMES}
    if before:
        binding['behaviors'] = [b for b in binding['behaviors'] if b['table'] != 'commercial.bundled_product_offering']
        binding['effects'] = [e for e in binding['effects'] if e.get('to') != 'commercial.product_offering'
                              and e.get('by') != 'commercial.product_offering.is_bundle']
        next(b for b in binding['behaviors'] if b['table'] == 'commercial.product_offering_price').pop('rules')
        binding['parameters'].pop('single_line_offering_where')
    world = World(seed=seed, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=20,
                  history_years=6, volumes=draft_volumes(spec, 20))
    assert not validate(spec, binding)
    assert not validate_effects(spec, binding)
    return spec, world, binding


def public(data):
    return {name: [{k: v for k, v in row.items() if not k.startswith('__')} for row in rows]
            for name, rows in data.items()}


@pytest.mark.parametrize('seed', [1, 5, 11, 29])
def test_declared_packages_have_distinct_nonbundle_components_and_full_monthly_prices(seed):
    spec, world, binding = fixture(seed)
    data = generate(spec, world, binding)
    result = AUDIT.audit_bundle_catalog(public(data))
    assert result['passed'], result['violations']
    assert (result['bundles'], result['memberships']) == (2, 4)
    assert data == generate(spec, world, binding)


def test_default_catalog_bug_is_observable_without_question_or_judge_feedback():
    spec, world, binding = fixture(before=True)
    data = generate(spec, world, binding)
    result = AUDIT.audit_bundle_catalog(public(data))
    assert not result['passed']
    assert any(value.startswith('nonbundle_parent:') for value in result['violations'])


def test_bundle_additions_preserve_every_existing_standalone_row_and_public_price():
    old_spec, old_world, old_binding = fixture(before=True)
    new_spec, new_world, new_binding = fixture()
    before, after = generate(old_spec, old_world, old_binding), generate(new_spec, new_world, new_binding)
    for name in NAMES - {'commercial.bundled_product_offering'}:
        key = next(table['primary_key'][0] for table in old_spec['tables'] if table['name'] == name)
        old_rows, new_rows = {row[key]: row for row in public(before)[name]}, {row[key]: row for row in public(after)[name]}
        assert all(new_rows.get(identity) == row for identity, row in old_rows.items()), name


@pytest.mark.parametrize('scope', [[], {}, {'missing': [True]}, {'is_bundle': []}, {'is_bundle': ['false']}])
def test_invalid_single_line_scopes_fail_before_generation(scope):
    spec, _, binding = fixture()
    binding['parameters']['single_line_offering_where'] = scope
    with pytest.raises(ValueError):
        Packs(binding, spec)


@pytest.mark.parametrize('change', ['nonbundle', 'self', 'quantity', 'missing_component', 'duplicate',
                                   'nested', 'late_component', 'missing_price', 'installed', 'history'])
def test_public_audit_rejects_independent_semantic_corruptions(change):
    spec, world, binding = fixture()
    data = public(generate(spec, world, binding))
    links = data['commercial.bundled_product_offering']
    offers = {row['product_offering_id']: row for row in data['commercial.product_offering']}
    link = links[0]
    bundle = offers[link['bundle_product_offering_id']]
    if change == 'nonbundle': bundle['is_bundle'] = False
    if change == 'self': link['component_product_offering_id'] = link['bundle_product_offering_id']
    if change == 'quantity': link.update(min_quantity=2, max_quantity=1)
    if change == 'missing_component': links.pop(0)
    if change == 'duplicate': links.append(deepcopy(link))
    if change == 'nested': offers[link['component_product_offering_id']]['is_bundle'] = True
    if change == 'late_component': offers[link['component_product_offering_id']]['valid_from'] = '2027-01-01'
    if change == 'missing_price':
        data['commercial.product_offering_price'] = [row for row in data['commercial.product_offering_price']
                                                   if row['product_offering_id'] != link['bundle_product_offering_id']]
    if change == 'installed': data['commercial.product'] = [{'product_offering_id': link['bundle_product_offering_id']}]
    if change == 'history': data['commercial.product_offering_history'] = [{'product_offering_id': link['bundle_product_offering_id']}]
    assert not AUDIT.audit_bundle_catalog(data)['passed']
