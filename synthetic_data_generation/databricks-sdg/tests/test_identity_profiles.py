"""Schema-mapped institutional display names without identity or population changes."""
from copy import deepcopy

import pytest

from telco_synthetic_data_framework.generate import KeyedRandom, generate
from telco_synthetic_data_framework.identity_profiles import IdentityProfiles, validate
from telco_synthetic_data_framework.identity_relationships import IdentityPlanner
from test_identity_relationships import fixture as identity_fixture, native_fixture


def rule():
    return {'table': 'business.account', 'category': 'segment', 'identity_name': 'display_label',
            'identity_kind': {'column': 'identity_kind', 'values': ['organization']},
            'cases': {'government': {'templates': ['{place} Public Health Authority', '{place} County Council'],
                                     'pools': {'place': ['Clearwater', 'Maple Grove', 'Pine Ridge']}}}}


def fixture():
    spec, group, data, plans = identity_fixture()
    identity = spec['tables'][0]
    identity['columns'].append({'name': 'display_label', 'type': 'string', 'role': 'name', 'nullable': False})
    next(c for c in identity['columns'] if c['name'] == 'identity_kind').update(
        role='category', allowed_values=['individual', 'organization'])
    next(c for c in spec['tables'][2]['columns'] if c['name'] == 'segment').update(
        role='category', allowed_values=['consumer', 'government', 'enterprise'])
    data['people.identity'][0].update(identity_kind='organization', display_label='Unrelated Corporate Label')
    plans[0]['segment'] = 'government'
    binding = {'identity_relationships': [group], 'identity_profiles': [rule()]}
    assert not validate(spec, binding)
    return spec, binding, data, plans


def test_private_plan_changes_only_declared_display_name_and_no_source_plans_or_roles():
    spec, binding, data, plans = fixture()
    before, original_plans = deepcopy(data), deepcopy(plans)
    names = IdentityProfiles(spec, binding)
    names.prepare('business.account', plans, data, KeyedRandom(11))
    value = data['people.identity'][0].pop('display_label')
    before['people.identity'][0].pop('display_label')
    assert data == before and plans == original_plans
    assert value.endswith(('Public Health Authority', 'County Council'))
    assert 'Corporate' not in value


def test_nonmatching_people_and_company_customers_remain_byte_equivalent():
    spec, binding, data, plans = fixture()
    plans[0]['segment'] = 'enterprise'
    person = {**data['people.identity'][0], 'identity_key': 'person', 'identity_kind': 'individual', 'display_label': 'Avery Morgan'}
    data['people.identity'].append(person)
    data['people.role'].append({**data['people.role'][0], 'role_key': 'person-role', 'identity_ref': 'person'})
    plans.append({**plans[0], 'account_key': 'person-account', 'role_ref': 'person-role', 'segment': 'consumer'})
    before = deepcopy((data, plans))
    IdentityProfiles(spec, binding).prepare('business.account', plans, data, KeyedRandom(11))
    assert (data, plans) == before


def test_government_category_on_person_fails_without_changing_any_identity():
    spec, binding, data, plans = fixture()
    data['people.identity'][0]['identity_kind'] = 'individual'
    before = deepcopy((data, plans))
    with pytest.raises(ValueError, match='incompatible with identity kind'):
        IdentityProfiles(spec, binding).prepare('business.account', plans, data, KeyedRandom(11))
    assert (data, plans) == before


def test_names_are_keyed_to_exact_identity_and_stable_under_reordering():
    outputs = []
    for reverse in [False, True]:
        spec, binding, data, plans = fixture()
        for index in range(1, 8):
            data['people.identity'].append({**data['people.identity'][0], 'identity_key': f'owner-{index}'})
            data['people.role'].append({**data['people.role'][0], 'role_key': f'role-{index}', 'identity_ref': f'owner-{index}'})
            plans.append({**plans[0], 'account_key': f'account-{index}', 'role_ref': f'role-{index}'})
        if reverse:
            plans.reverse()
            for rows in data.values():
                rows.reverse()
        IdentityProfiles(spec, binding).prepare('business.account', plans, data, KeyedRandom(11))
        outputs.append({row['identity_key']: row['display_label'] for row in data['people.identity']})
    assert outputs[0] == outputs[1] and len(set(outputs[0].values())) > 1


def test_conflicting_categories_on_shared_identity_fail_atomically():
    spec, binding, data, plans = fixture()
    plans.append({**plans[0], 'account_key': 'second', 'segment': 'enterprise'})
    before = deepcopy((data, plans))
    with pytest.raises(ValueError, match='conflicting categories'):
        IdentityProfiles(spec, binding).prepare('business.account', plans, data, KeyedRandom(11))
    assert (data, plans) == before


def test_two_customers_for_one_institution_share_its_one_keyed_display_name():
    spec, binding, data, plans = fixture()
    plans.append({**plans[0], 'account_key': 'second'})
    names = IdentityProfiles(spec, binding)
    names.prepare('business.account', plans, data, KeyedRandom(11))
    assert names.reports == {'business.account': 1}


@pytest.mark.parametrize('failure', ['missing_role', 'missing_identity', 'duplicate_identity', 'duplicate_role', 'duplicate_source', 'published_source'])
def test_missing_duplicate_or_published_ownership_fails_without_changes(failure):
    spec, binding, data, plans = fixture()
    if failure == 'missing_role': data['people.role'] = []
    elif failure == 'missing_identity': data['people.identity'] = []
    elif failure == 'duplicate_identity': data['people.identity'] *= 2
    elif failure == 'duplicate_role': data['people.role'] *= 2
    elif failure == 'duplicate_source': plans *= 2
    else: data['business.account'] = plans
    before = deepcopy((data, plans))
    with pytest.raises(ValueError, match='identity_profiles'):
        IdentityProfiles(spec, binding).prepare('business.account', plans, data, KeyedRandom(11))
    assert (data, plans) == before


@pytest.mark.parametrize('failure', ['name', 'category', 'owner'])
def test_final_public_readback_rejects_name_or_ownership_drift(failure):
    spec, binding, data, plans = fixture()
    names = IdentityProfiles(spec, binding)
    names.prepare('business.account', plans, data, KeyedRandom(11))
    data['business.account'] = plans
    names.validate_readback(data)
    if failure == 'name': data['people.identity'][0]['display_label'] = 'Wrong Name'
    elif failure == 'category': plans[0]['segment'] = 'enterprise'
    else: data['people.role'][0]['identity_ref'] = 'missing'
    with pytest.raises(ValueError, match='identity_profiles'):
        names.validate_readback(data)


@pytest.mark.parametrize('mutate', [
    lambda s, b: b.update(identity_profiles={}),
    lambda s, b: b['identity_profiles'][0].update(extra=True),
    lambda s, b: b['identity_profiles'][0].update(table='unknown'),
    lambda s, b: b['identity_profiles'][0].update(category='unknown'),
    lambda s, b: b['identity_profiles'][0].update(identity_name='identity_key'),
    lambda s, b: s['tables'][0].update(unique_keys=[['display_label']]),
    lambda s, b: b['identity_profiles'][0].update(identity_kind={'column': 'identity_kind', 'values': ['missing']}),
    lambda s, b: b['identity_profiles'][0]['cases'].update(missing=b['identity_profiles'][0]['cases']['government']),
    lambda s, b: b['identity_profiles'][0]['cases']['government'].update(templates=['{place.upper} Council']),
    lambda s, b: b['identity_profiles'][0]['cases']['government'].update(templates=['{place!r} Council']),
    lambda s, b: b['identity_profiles'][0]['cases']['government'].update(templates=['{place:>10} Council']),
    lambda s, b: b['identity_profiles'][0]['cases']['government'].update(templates=['{missing} Council']),
    lambda s, b: b['identity_profiles'][0]['cases']['government'].update(pools={'place': []}),
    lambda s, b: b['identity_profiles'].append(deepcopy(b['identity_profiles'][0])),
    lambda s, b: b['identity_relationships'].append({**b['identity_relationships'][0], 'table': 'other-group'}),
])
def test_invalid_or_unsafe_mappings_are_rejected(mutate):
    spec, binding, _, _ = fixture()
    mutate(spec, binding)
    assert validate(spec, binding)


def native():
    spec, group, binding, world = native_fixture()
    spec['tables'][0]['columns'].append({'name': 'display_label', 'type': 'string', 'role': 'name', 'nullable': False})
    segment = next(c for t in spec['tables'] for c in t['columns'] if c['name'] == 'segment')
    segment['weights_by']['values']['organization'] = {'government': 1}
    binding['identity_profiles'] = [rule()]
    return spec, binding, world


def test_native_generation_preserves_all_other_fields_and_empty_option_behavior():
    spec, binding, world = native()
    assert not validate(spec, binding)
    legacy = deepcopy(binding); legacy.pop('identity_profiles')
    empty = {**legacy, 'identity_profiles': []}
    before = generate(spec, deepcopy(world), legacy)
    assert before == generate(spec, deepcopy(world), empty)
    diagnostics = {}
    after = generate(spec, deepcopy(world), binding, diagnostics=diagnostics)
    assert after == generate(spec, deepcopy(world), binding)
    named = 0
    for table in before:
        for old, new in zip(before[table], after[table]):
            if table == 'people.identity' and old['display_label'] != new['display_label']:
                assert new['identity_kind'] == old['identity_kind'] == 'organization'
                assert new['display_label'].endswith(('Public Health Authority', 'County Council'))
                assert {k: v for k, v in old.items() if k != 'display_label'} == {k: v for k, v in new.items() if k != 'display_label'}
                named += 1
            else:
                assert old == new
    assert named > 0 and diagnostics['identity_profiles'] == {'business.account': named}


def test_existing_identity_readback_still_rejects_a_post_boundary_name_change(monkeypatch):
    spec, binding, world = native()
    original = IdentityPlanner.validate_readback
    captured = {}
    def capture(self, data):
        original(self, data)
        captured['planner'] = self
    monkeypatch.setattr(IdentityPlanner, 'validate_readback', capture)
    data = generate(spec, world, binding)
    data['people.identity'][0]['display_label'] = 'Changed After Capture'
    with pytest.raises(ValueError, match='published source identities changed'):
        original(captured['planner'], data)


def with_alias(spec, binding, data=None):
    spec['tables'].append({'name': 'people.institution', 'primary_key': ['identity_ref'],
        'columns': [{'name': 'identity_ref', 'type': 'string', 'role': 'foreign_key', 'nullable': False},
                    {'name': 'registered_label', 'type': 'string', 'role': 'name', 'nullable': False},
                    {'name': 'public_label', 'type': 'string', 'role': 'name', 'nullable': False},
                    {'name': 'sector', 'type': 'string', 'role': 'category', 'nullable': False,
                     'allowed_values': ['commercial', 'public']}],
        'foreign_keys': [{'columns': ['identity_ref'], 'references_table': 'people.identity',
                          'references_columns': ['identity_key']}]})
    binding['identity_profiles'][0]['aliases'] = [{'table': 'people.institution', 'reference': 'identity_ref',
        'columns': ['registered_label', 'public_label'], 'assignments': {'sector': {'government': 'public'}}}]
    if data is not None:
        data['people.institution'] = [{'identity_ref': row['identity_key'], 'registered_label': 'Old Legal Label',
                                     'public_label': 'Old Trading Label', 'sector': 'commercial'}
                                    for row in data['people.identity'] if row['identity_kind'] == 'organization']


def test_exact_institution_aliases_share_complete_name_and_explicit_category():
    spec, binding, data, plans = fixture()
    with_alias(spec, binding, data)
    assert not validate(spec, binding)
    before = deepcopy((data, plans))
    names = IdentityProfiles(spec, binding)
    names.prepare('business.account', plans, data, KeyedRandom(11))
    name = data['people.identity'][0]['display_label']
    assert data['people.institution'][0] == {'identity_ref': 'party-a', 'registered_label': name, 'public_label': name, 'sector': 'public'}
    assert plans == before[1] and data['people.role'] == before[0]['people.role']
    data['business.account'] = plans
    names.validate_readback(data)
    data['people.institution'][0]['sector'] = 'commercial'
    with pytest.raises(ValueError, match='profile output or alias'):
        names.validate_readback(data)


@pytest.mark.parametrize('failure', ['missing_alias', 'duplicate_alias', 'wrong_owner'])
def test_alias_ownership_errors_fail_without_partial_changes(failure):
    spec, binding, data, plans = fixture()
    with_alias(spec, binding, data)
    if failure == 'missing_alias': data['people.institution'] = []
    elif failure == 'duplicate_alias': data['people.institution'] *= 2
    else: data['people.institution'][0]['identity_ref'] = 'another-party'
    before = deepcopy((data, plans))
    with pytest.raises(ValueError, match='identity_profiles'):
        IdentityProfiles(spec, binding).prepare('business.account', plans, data, KeyedRandom(11))
    assert (data, plans) == before


@pytest.mark.parametrize('change', ['bad_key', 'bad_name', 'key_assignment', 'undeclared_category', 'undeclared_case', 'name_as_category'])
def test_alias_configuration_rejects_identity_or_schema_changes(change):
    spec, binding, data, plans = fixture()
    with_alias(spec, binding, data)
    alias = binding['identity_profiles'][0]['aliases'][0]
    if change == 'bad_key': alias['reference'] = 'public_label'
    elif change == 'bad_name': alias['columns'] = ['identity_ref']
    elif change == 'key_assignment': alias['assignments'] = {'identity_ref': {'government': 'public'}}
    elif change == 'undeclared_category': alias['assignments'] = {'sector': {'government': 'invalid'}}
    elif change == 'undeclared_case': alias['assignments'] = {'sector': {'missing': 'public'}}
    else: alias['assignments'] = {'public_label': {'government': 'public'}}
    assert validate(spec, binding)


def test_native_institution_profile_preserves_every_undeclared_value():
    spec, binding, world = native()
    with_alias(spec, binding)
    world.volumes['people.institution'] = {'per': 'people.identity', 'mean': 1, 'where': {'identity_kind': ['organization']}}
    legacy = deepcopy(binding); legacy.pop('identity_profiles')
    before = generate(spec, deepcopy(world), legacy)
    after = generate(spec, deepcopy(world), binding)
    institutions = {row['identity_ref']: row for row in after['people.institution']}
    for row in after['people.identity']:
        if row['identity_kind'] == 'organization':
            alias = institutions[row['identity_key']]
            assert alias['registered_label'] == alias['public_label'] == row['display_label']
            assert alias['sector'] == 'public'
    allowed = {'people.identity': {'display_label'}, 'people.institution': {'registered_label', 'public_label', 'sector'}}
    for table in before:
        assert [{k: v for k, v in row.items() if k not in allowed.get(table, set())} for row in before[table]] == [
                {k: v for k, v in row.items() if k not in allowed.get(table, set())} for row in after[table]]


def test_alias_dependency_order_is_enforced():
    spec, binding, data, plans = fixture()
    with_alias(spec, binding, data)
    names = IdentityProfiles(spec, binding)
    names.check_order(['people.identity', 'people.role', 'people.institution', 'business.account', 'operations.contact'])
    with pytest.raises(ValueError, match='dependencies'):
        names.check_order(['people.identity', 'people.role', 'business.account', 'people.institution', 'operations.contact'])
