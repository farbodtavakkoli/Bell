"""Controlled identity reservations without altering published rows or merging owners."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone

import pytest

from telco_synthetic_data_framework.identity_relationships import group_edges, reserve, validate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import dependency_order
from telco_synthetic_data_framework.generate import World, generate, public_rows


def fixture():
    spec = spec_from_ddl('''
      CREATE TABLE people.identity (identity_key STRING NOT NULL PRIMARY KEY, identity_kind STRING NOT NULL,
        known_since TIMESTAMP NOT NULL, identity_until TIMESTAMP);
      CREATE TABLE people.role (role_key STRING NOT NULL PRIMARY KEY,
        identity_ref STRING NOT NULL REFERENCES people.identity(identity_key),
        role_kind STRING NOT NULL, role_since TIMESTAMP NOT NULL, role_until TIMESTAMP);
      CREATE TABLE business.account (account_key STRING NOT NULL PRIMARY KEY,
        role_ref STRING NOT NULL REFERENCES people.role(role_key),
        joined DATE NOT NULL, account_until TIMESTAMP, segment STRING NOT NULL);
      CREATE TABLE operations.contact (contact_key STRING NOT NULL PRIMARY KEY,
        actor_ref STRING NOT NULL REFERENCES people.role(role_key));
    ''', name='identity-reservation-native')
    for table in spec['tables']:
        for col in table['columns']:
            col['role'] = 'other'
            if col['name'] in {'known_since', 'role_since', 'joined'}:
                col['role'] = 'created_at' if col['name'] == 'known_since' else 'start_time'
            elif col['name'] in {'identity_until', 'role_until', 'account_until'}:
                col['role'] = 'end_time'
    cfg = dict(table='business.account', reference='role_ref', start='joined', end='account_until',
        start_precision='calendar_day', key_namespace='customer-role-v1',
        identity=dict(table='people.identity', key='identity_key', start='known_since', end='identity_until'),
        roles=dict(table='people.role', key='role_key', identity='identity_ref', kind='role_kind',
                   required_value='customer', start='role_since', end='role_until'))
    data = {'people.identity': [dict(identity_key='party-a', identity_kind='individual',
        known_since=datetime(2026, 1, 1), identity_until=None)],
        'people.role': [dict(role_key='original-a', identity_ref='party-a', role_kind='agent',
                            role_since=datetime(2026, 1, 2), role_until=None)]}
    plans = [dict(account_key='account-a', role_ref='original-a', joined=date(2026, 1, 3), account_until=None, segment='consumer')]
    return spec, cfg, data, plans


def plan(spec, cfg, data, plans):
    assert validate(spec, {'identity_relationships': [cfg]}) == []
    return reserve(cfg, {t['name']: t for t in spec['tables']}, plans, data)


def test_new_same_party_role_is_planned_without_mutating_original_roles_or_customer_plans():
    spec, cfg, data, plans = fixture()
    before = deepcopy((data, plans))
    assignments, skeletons, report = plan(spec, cfg, data, plans)
    assert (data, plans) == before
    assert len(skeletons) == 1 and report['counts'] == {'created': 1}
    row = skeletons[0]['__preset']
    assert row['role_key'] == assignments['account-a']
    assert row['identity_ref'] == 'party-a' and row['role_kind'] == 'customer'
    assert row['role_since'] == datetime(2026, 1, 3) and row['role_until'] is None
    assert report['relationships'][0]['exact_subday_coverage_claimed'] is False


def test_unique_fully_covering_customer_role_is_reused():
    spec, cfg, data, plans = fixture()
    data['people.role'][0]['role_kind'] = 'customer'
    assignments, skeletons, report = plan(spec, cfg, data, plans)
    assert assignments == {'account-a': 'original-a'} and not skeletons
    assert report['counts'] == {'reused': 1}


def test_multiple_fully_covering_compatible_roles_are_ambiguous():
    spec, cfg, data, plans = fixture()
    data['people.role'][0]['role_kind'] = 'customer'
    data['people.role'].append({**data['people.role'][0], 'role_key': 'second'})
    with pytest.raises(ValueError, match='ambiguous'):
        plan(spec, cfg, data, plans)


def test_two_customers_on_one_party_receive_distinct_roles_and_reordering_is_stable():
    spec, cfg, data, plans = fixture()
    data['people.role'][0]['role_kind'] = 'customer'
    plans.append({**plans[0], 'account_key': 'account-b'})
    first = plan(spec, cfg, data, plans)
    assert len(set(first[0].values())) == 2
    assert first[0]['account-a'] == 'original-a'
    assert first[2]['counts'] == {'created': 1, 'reused': 1}
    plans.reverse()
    data['people.role'].reverse()
    assert first == plan(spec, cfg, data, plans)


def test_shorter_existing_role_is_retained_and_a_new_covering_role_is_planned():
    spec, cfg, data, plans = fixture()
    data['people.role'][0].update(role_kind='customer', role_until=datetime(2026, 1, 4))
    plans[0]['account_until'] = datetime(2026, 1, 5)
    before = deepcopy(data['people.role'])
    _, skeletons, _ = plan(spec, cfg, data, plans)
    assert data['people.role'] == before
    assert skeletons[0]['__preset']['role_until'] == datetime(2026, 1, 5)


@pytest.mark.parametrize('owner_start,role_start', [(datetime(2026, 1, 3, 12), datetime(2026, 1, 3, 13)),
    (datetime(2026, 1, 1), datetime(2026, 1, 3, 13))])
def test_same_day_creation_keeps_timestamps_and_reports_uncertainty(owner_start, role_start):
    spec, cfg, data, plans = fixture()
    data['people.identity'][0]['known_since'] = owner_start
    data['people.role'][0].update(role_kind='customer', role_since=role_start)
    before = deepcopy(data)
    assignments, skeletons, report = plan(spec, cfg, data, plans)
    assert data == before and not skeletons and assignments['account-a'] == 'original-a'
    assert report['counts']['same_day_creation_uncertain'] == 1
    assert report['relationships'][0]['exact_subday_coverage_claimed'] is False


def test_new_role_does_not_backdate_identity_created_later_on_relationship_day():
    spec, cfg, data, plans = fixture()
    data['people.identity'][0]['known_since'] = datetime(2026, 1, 3, 12)
    data['people.role'][0]['role_since'] = datetime(2026, 1, 3, 12)
    _, skeletons, report = plan(spec, cfg, data, plans)
    assert skeletons[0]['__preset']['role_since'] == datetime(2026, 1, 3, 12)
    assert report['counts']['same_day_creation_uncertain'] == 1


@pytest.mark.parametrize('change,match', [
    ({'known_since': datetime(2026, 1, 4)}, 'lifetime'),
    ({'identity_until': datetime(2026, 1, 4)}, 'lifetime'),
    ({'known_since': datetime(2026, 1, 3, 12), 'identity_until': datetime(2026, 1, 3, 11)}, 'interval')])
def test_true_identity_lifetime_conflicts_fail_closed(change, match):
    spec, cfg, data, plans = fixture()
    data['people.identity'][0].update(change)
    with pytest.raises(ValueError, match=match):
        plan(spec, cfg, data, plans)


@pytest.mark.parametrize('which', ['role', 'identity', 'duplicate_customer'])
def test_missing_identity_supply_or_duplicate_customer_keys_fail_closed(which):
    spec, cfg, data, plans = fixture()
    if which == 'role':
        plans[0]['role_ref'] = 'missing'
    elif which == 'identity':
        data['people.identity'] = []
    else:
        plans.append(deepcopy(plans[0]))
    with pytest.raises(ValueError):
        plan(spec, cfg, data, plans)


def test_role_consumers_wait_for_group_completion_and_cycles_are_rejected():
    spec, cfg, _, _ = fixture()
    binding = {'identity_relationships': [cfg]}
    edges = group_edges(spec, binding)
    assert ('operations.contact', 'business.account') in edges
    order = dependency_order(spec, edges)
    assert order.index('people.role') < order.index('business.account') < order.index('operations.contact')
    binding['behaviors'] = [dict(table='business.account', needs=['operations.contact'])]
    assert any('cyclic reservation group ordering' in error for error in validate(spec, binding))


def test_controlled_thousand_identity_reservations_have_exact_unique_owner_supply():
    spec, cfg, data, plans = fixture()
    party, role, customer = data['people.identity'][0], data['people.role'][0], plans[0]
    data['people.identity'] = [{**party, 'identity_key': f'party-{i}'} for i in range(1000)]
    data['people.role'] = [{**role, 'role_key': f'role-{i}', 'identity_ref': f'party-{i}'} for i in range(1000)]
    plans = [{**customer, 'account_key': f'customer-{i}', 'role_ref': f'role-{i}'} for i in range(1000)]
    assignments, skeletons, report = plan(spec, cfg, data, plans)
    assert len(assignments) == len(set(assignments.values())) == len(skeletons) == 1000
    owners = {r['__preset']['identity_ref'] for r in skeletons}
    assert owners == {p['identity_key'] for p in data['people.identity']}
    assert report['counts'] == {'created': 1000}


def native_fixture():
    spec, cfg, _, _ = fixture()
    for table in spec['tables']:
        for col in table['columns']:
            if col['name'] == 'identity_kind':
                col.update(allowed_values=['individual', 'organization'], role='category')
            elif col['name'] == 'role_kind':
                col.update(allowed_values=['customer', 'agent'], role='category')
            elif col['name'] == 'segment':
                col.update(allowed_values=['consumer', 'small_business', 'enterprise', 'government', 'wholesale'], role='category',
                    weights_by={'by': 'role_ref.identity_ref.identity_kind', 'values': {
                        'individual': {'consumer': .75, 'small_business': .17},
                        'organization': {'small_business': .17, 'enterprise': .08/3, 'government': .08/3, 'wholesale': .08/3}}})
    root = 'people.identity'
    roles = dict(kind='records', table='people.role', parent=root, parent_column='identity_ref', fields={},
        needs=[root], lifetime='inherit', preset={'role_kind': 'agent'},
        source_paths={'role_since': 'known_since', 'role_until': 'identity_until'})
    customer = {'table': 'business.account', 'columns': {'id': 'account_key', 'start': 'joined',
                 'end': 'account_until', 'segment': 'segment'}}
    binding = {'concepts': {'customer': customer}, 'behaviors': [roles], 'identity_relationships': [cfg]}
    world = World(seed=11, start=date(2026, 1, 1), end=date(2026, 1, 5), customers=12,
        volumes={root: {'rows': 12, 'age_days': [10, 40]},
                 'people.role': {'per': root, 'total': 12, 'exact': True},
                 'business.account': {'per': 'people.role', 'total': 12, 'exact': True},
                 'operations.contact': {'per': 'people.role', 'total': 24, 'exact': True}})
    return spec, cfg, binding, world


def test_native_group_is_planned_before_target_and_any_other_role_consumer(monkeypatch):
    from telco_synthetic_data_framework.identity_relationships import IdentityPlanner
    spec, cfg, binding, world = native_fixture()
    before_publish = IdentityPlanner.publish_plan
    captured = {}
    def checked(self, name, plans, data, world, rng, finalize):
        assert name not in data and 'operations.contact' not in data
        captured['original_roles'] = deepcopy(data['people.role'])
        captured['plan_dates'] = [(r['account_key'], r['joined'], r['account_until']) for r in plans]
        return before_publish(self, name, plans, data, world, rng, finalize)
    monkeypatch.setattr(IdentityPlanner, 'publish_plan', checked)
    diagnostics = {}
    data = generate(spec, world, binding, diagnostics=diagnostics)
    assert data['people.role'][:12] == captured['original_roles']
    assert [(r['account_key'], r['joined'], r['account_until']) for r in data['business.account']] == captured['plan_dates']
    assert len(data['people.role']) == 24 and len(data['business.account']) == 12
    report = diagnostics['identity_relationships']['business.account']
    assert report['counts']['created'] == 12
    roles = {r['role_key']: r for r in data['people.role']}
    parties = {r['identity_key']: r for r in data['people.identity']}
    assert len({r['role_ref'] for r in data['business.account']}) == 12
    for customer in data['business.account']:
        role = roles[customer['role_ref']]
        assert role['role_kind'] == 'customer'
        kind = parties[role['identity_ref']]['identity_kind']
        assert customer['segment'] in ({'consumer', 'small_business'} if kind == 'individual' else
                                     {'small_business', 'enterprise', 'government', 'wholesale'})
    assert any(r['actor_ref'].startswith('reserved-') for r in data['operations.contact'])


def test_native_omitted_mapping_preserves_all_original_party_role_and_customer_keys_and_business_dates():
    spec, cfg, binding, world = native_fixture()
    plain_binding = deepcopy(binding)
    plain_binding.pop('identity_relationships')
    plain = generate(spec, world, plain_binding)
    active = generate(spec, world, binding)
    assert active['people.identity'] == plain['people.identity']
    assert active['people.role'][:len(plain['people.role'])] == plain['people.role']
    a = [(r['account_key'], r['joined'], r['account_until']) for r in active['business.account']]
    b = [(r['account_key'], r['joined'], r['account_until']) for r in plain['business.account']]
    assert a == b
    old_roles = {r['role_key']: r for r in plain['people.role']}
    new_roles = {r['role_key']: r for r in active['people.role']}
    assert {r['account_key']: old_roles[r['role_ref']]['identity_ref'] for r in plain['business.account']} == {
            r['account_key']: new_roles[r['role_ref']]['identity_ref'] for r in active['business.account']}


def test_explicit_conditional_segment_weights_are_honored_with_and_without_identity_mapping():
    spec, _, binding, world = native_fixture()
    for active in (True, False):
        given = deepcopy(binding)
        if not active:
            given.pop('identity_relationships')
        data = generate(spec, world, given)
        roles = {r['role_key']: r for r in data['people.role']}
        parties = {r['identity_key']: r for r in data['people.identity']}
        for row in data['business.account']:
            kind = parties[roles[row['role_ref']]['identity_ref']]['identity_kind']
            assert row['segment'] in ({'consumer', 'small_business'} if kind == 'individual' else
                                     {'small_business', 'enterprise', 'government', 'wholesale'})


def test_unknown_identity_kind_fails_closed_in_conditional_pack_shaping():
    spec, _, binding, world = native_fixture()
    column = next(c for t in spec['tables'] for c in t['columns'] if c['name'] == 'identity_kind')
    column['allowed_values'] = ['unmapped-kind']
    with pytest.raises(ValueError, match='unknown context'):
        generate(spec, world, binding)


def test_instant_start_requires_exact_utc_coverage_and_preserves_end_microseconds():
    spec, cfg, data, plans = fixture()
    cfg['start_precision'] = 'instant'
    next(c for t in spec['tables'] for c in t['columns'] if c['name'] == 'joined')['type'] = 'timestamp'
    start = datetime(2026, 1, 3, 0, 0, 0, 123456)
    end = start + timedelta(microseconds=1)
    offset = timezone(timedelta(hours=-5))
    plans[0].update(joined=start.replace(tzinfo=timezone.utc).astimezone(offset), account_until=end)
    data['people.role'][0].update(role_kind='customer', role_since=start, role_until=end)
    assignments, skeletons, report = plan(spec, cfg, data, plans)
    assert assignments['account-a'] == 'original-a' and not skeletons
    assert report['relationships'][0]['exact_subday_coverage_claimed'] is True
    data['people.role'][0]['role_since'] += timedelta(microseconds=1)
    _, skeletons, _ = plan(spec, cfg, data, plans)
    assert skeletons[0]['__preset']['role_since'] == start
    assert skeletons[0]['__preset']['role_until'] == end


def test_calendar_day_boundary_uses_utc_day_but_end_coverage_is_exact():
    spec, cfg, data, plans = fixture()
    data['people.role'][0].update(role_kind='customer', role_since=datetime(2026, 1, 3, 23, 59, 59, 999999),
        role_until=datetime(2026, 1, 4))
    plans[0]['account_until'] = datetime(2026, 1, 4)
    assert not plan(spec, cfg, data, plans)[1]
    plans[0]['account_until'] += timedelta(microseconds=1)
    assert len(plan(spec, cfg, data, plans)[1]) == 1
    data['people.role'][0]['role_since'] = datetime(2026, 1, 4)
    data['people.role'][0]['role_until'] = None
    assert len(plan(spec, cfg, data, plans)[1]) == 1


@pytest.mark.parametrize('change,match', [
    ({'role_since': datetime(2025, 12, 31)}, 'exact identity lifetime'),
    ({'role_until': datetime(2026, 1, 1)}, 'role public interval'),
    ({'role_kind': None}, 'role kind'),
    ({'role_key': ''}, 'nonempty')])
def test_invalid_original_roles_are_rejected_without_repair(change, match):
    spec, cfg, data, plans = fixture()
    data['people.role'][0].update(change)
    original = deepcopy(data)
    with pytest.raises(ValueError, match=match):
        plan(spec, cfg, data, plans)
    assert data == original


@pytest.mark.parametrize('field,value,match', [
    ('start_precision', 'day', 'start_precision'), ('table', [], 'distinct'),
    ('roles.key', [], 'mapped'), ('roles.required_value', None, 'required_value'),
    ('identity.end', 'missing', 'mapped'), ('key_namespace', '', 'namespace')])
def test_malformed_mappings_fail_validation(field, value, match):
    spec, cfg, _, _ = fixture()
    if '.' in field:
        owner, column = field.split('.')
        cfg[owner][column] = value
    else:
        cfg[field] = value
    errors = validate(spec, {'identity_relationships': [cfg]})
    assert errors and any(match in e for e in errors)


def test_schema_constraints_and_mutating_followups_are_rejected():
    spec, cfg, _, _ = fixture()
    cases = []
    no_fk = deepcopy(spec)
    next(t for t in no_fk['tables'] if t['name'] == cfg['table'])['foreign_keys'] = []
    cases.append((no_fk, {'identity_relationships': [cfg]}, 'foreign key'))
    extra = deepcopy(spec)
    next(t for t in extra['tables'] if t['name'] == cfg['roles']['table'])['columns'].append(
        dict(name='extra', type='string', nullable=True, role='other'))
    cases.append((extra, {'identity_relationships': [cfg]}, 'five distinct'))
    for option, item, message in [
        ('derived', {cfg['table']: {}}, 'derived'),
        ('effects', [dict(table=cfg['table'], column=cfg['reference'])], 'deferred'),
        ('effects', [dict(to=cfg['table'])], 'follow-up'),
        ('snapshot_states', [dict(table=cfg['roles']['table'], state=cfg['roles']['kind'])], 'snapshot')]:
        cases.append((spec, {'identity_relationships': [cfg], option: item}, message))
    for given_spec, binding, message in cases:
        assert any(message in e for e in validate(given_spec, binding))


@pytest.mark.parametrize('published', ['business.account', 'operations.contact'])
def test_runtime_publication_guards_reject_early_consumers_or_published_targets(published):
    from telco_synthetic_data_framework.identity_relationships import IdentityPlanner
    spec, cfg, data, plans = fixture()
    data[published] = []
    planner = IdentityPlanner(spec, {'identity_relationships': [cfg]})
    with pytest.raises(ValueError, match='unpublished|before group completion'):
        planner.publish_plan(cfg['table'], plans, data, None, None, None)


@pytest.mark.parametrize('column,value', [('role_kind', 'agent'), ('role_since', datetime(2025, 1, 1)),
    ('role_key', 'changed'), ('identity_ref', 'changed'), ('role_until', datetime(2026, 1, 4))])
def test_ordinary_finalizer_must_preserve_reserved_public_fields(column, value):
    from telco_synthetic_data_framework.identity_relationships import IdentityPlanner
    spec, cfg, data, plans = fixture()
    _, _, _, world = native_fixture()
    before = deepcopy((data, plans))
    def altered(table, row, **kwargs):
        row.update(__start=kwargs['start'], __end=kwargs['ended'])
        row[column] = value
    with pytest.raises(ValueError, match='finalization changed'):
        IdentityPlanner(spec, {'identity_relationships': [cfg]}).publish_plan(
            cfg['table'], plans, data, world, None, altered)
    assert (data, plans) == before


@pytest.mark.parametrize('change', ['original_kind', 'reserved_kind', 'reserved_owner', 'reserved_key',
    'reserved_start', 'reserved_end', 'role_missing', 'role_duplicate', 'party', 'customer_key',
    'customer_reference', 'customer_start', 'customer_end', 'customer_missing', 'customer_duplicate', 'segment'])
def test_final_public_readback_rejects_changed_identity_relationships(monkeypatch, change):
    from telco_synthetic_data_framework.identity_relationships import IdentityPlanner
    spec, _, binding, world = native_fixture()
    original = IdentityPlanner.validate_readback
    captured = {}
    def capture(self, data):
        original(self, data)
        captured['planner'] = self
    monkeypatch.setattr(IdentityPlanner, 'validate_readback', capture)
    data = generate(spec, world, binding)
    planner = captured['planner']
    role = data['people.role'][-1]
    customer = data['business.account'][0]
    if change == 'original_kind':
        data['people.role'][0]['role_kind'] = 'customer'
    elif change.startswith('reserved_'):
        field, value = {'reserved_kind': ('role_kind', 'agent'), 'reserved_owner': ('identity_ref', 'missing'),
            'reserved_key': ('role_key', 'changed'), 'reserved_start': ('role_since', datetime(2025, 1, 1)),
            'reserved_end': ('role_until', datetime(2027, 1, 1))}[change]
        role[field] = value
    elif change == 'role_missing':
        data['people.role'].pop()
    elif change == 'role_duplicate':
        data['people.role'].append(deepcopy(role))
    elif change == 'party':
        data['people.identity'][0]['known_since'] += timedelta(microseconds=1)
    elif change.startswith('customer_'):
        if change == 'customer_missing':
            data['business.account'].pop()
        elif change == 'customer_duplicate':
            data['business.account'].append(deepcopy(customer))
        else:
            field, value = {'customer_key': ('account_key', 'changed'), 'customer_reference': ('role_ref', 'missing'),
                'customer_start': ('joined', date(2025, 1, 1)), 'customer_end': ('account_until', datetime(2027, 1, 1))}[change]
            customer[field] = value
    elif change == 'segment':
        customer['segment'] = 'incompatible'
    with pytest.raises(ValueError, match='identity_relationships'):
        original(planner, data)


def test_other_required_parent_coverage_uses_public_clocks_not_internal_metadata():
    from telco_synthetic_data_framework.identity_relationships import IdentityPlanner
    from telco_synthetic_data_framework.generate import finalize_row
    spec, cfg, data, plans = fixture()
    parent = deepcopy(spec['tables'][0])
    parent['name'] = 'other.parent'
    parent['foreign_keys'] = []
    spec['tables'].append(parent)
    account = next(t for t in spec['tables'] if t['name'] == cfg['table'])
    account['columns'].append(dict(name='other_ref', type='string', nullable=False, role='other'))
    account['foreign_keys'].append(dict(columns=['other_ref'], references_table=parent['name'],
                                       references_columns=['identity_key']))
    plans[0]['other_ref'] = 'other'
    plans[0]['account_until'] = datetime(2026, 1, 5)
    data[parent['name']] = [dict(identity_key='other', known_since=datetime(2026, 1, 1),
        identity_until=datetime(2026, 1, 4), __start=datetime(2025, 1, 1), __end=None)]
    assert not validate(spec, {'identity_relationships': [cfg]})
    _, _, _, world = native_fixture()
    from telco_synthetic_data_framework.generate import KeyedRandom
    before = deepcopy((data, plans))
    with pytest.raises(ValueError, match='required parent lifetime'):
        IdentityPlanner(spec, {'identity_relationships': [cfg]}).publish_plan(
            cfg['table'], plans, data, world, KeyedRandom(11), finalize_row)
    assert (data, plans) == before
    parent['columns'][2]['type'] = 'date'
    assert any('public TIMESTAMP clocks' in e for e in validate(spec, {'identity_relationships': [cfg]}))


def test_renamed_tables_and_columns_preserve_the_same_reservation_contract():
    spec, cfg, data, plans = fixture()
    replacements = {t['name']: 'renamed.' + t['name'].split('.')[-1] for t in spec['tables']}
    replacements.update({c['name']: 'x_' + c['name'] for t in spec['tables'] for c in t['columns']})
    def rename(value):
        if isinstance(value, dict):
            return {replacements.get(k, k): rename(v) for k, v in value.items()}
        if isinstance(value, list):
            return [rename(v) for v in value]
        return replacements.get(value, value) if isinstance(value, str) else value
    changed_spec, changed_cfg = rename(spec), rename(cfg)
    assignments, skeletons, _ = plan(changed_spec, changed_cfg, rename(data), rename(plans))
    assert len(assignments) == len(skeletons) == 1
    assert skeletons[0]['__preset']['x_identity_ref'] == 'party-a'


@pytest.mark.parametrize('setting', [{}, None, {'by': 'missing', 'values': {}},
    {'by': 'role_ref.identity_ref.identity_kind', 'values': {'individual': {'consumer': -1},
                                                          'organization': {'enterprise': -1}}}])
def test_explicit_invalid_conditional_weights_never_fall_back_to_pack_defaults(setting):
    spec, _, binding, world = native_fixture()
    next(c for t in spec['tables'] for c in t['columns'] if c['name'] == 'segment')['weights_by'] = setting
    with pytest.raises(ValueError, match='conditional segment'):
        generate(spec, world, binding)


def test_conditional_weight_total_must_be_finite():
    from telco_synthetic_data_framework.identity_relationships import validate_conditional_value
    spec, _, data, plans = fixture()
    with pytest.raises(ValueError, match='invalid conditional'):
        validate_conditional_value({t['name']: t for t in spec['tables']}, data, 'business.account', plans[0], 'segment',
            {'by': 'segment', 'values': {'consumer': {'consumer': 1e308, 'small_business': 1e308}}})


def test_conditional_integer_values_are_checked_after_the_declared_type_cast():
    from telco_synthetic_data_framework.identity_relationships import validate_conditional_value
    spec, _, data, plans = fixture()
    account = next(t for t in spec['tables'] if t['name'] == 'business.account')
    account['columns'].append(dict(name='rank', type='int', nullable=False, role='category'))
    row = {**plans[0], 'rank': 2}
    tables = {t['name']: t for t in spec['tables']}
    validate_conditional_value(tables, data, account['name'], row, 'rank',
                               {'by': 'segment', 'values': {'consumer': {'1': 0, '2': 1}}})


def test_native_short_customer_roles_are_preserved_while_private_business_dates_remain_unchanged():
    spec, _, binding, world = native_fixture()
    world.churn_share = 0
    source = binding['behaviors'][0]
    source['preset'].update(role_kind='customer', role_until='2026-01-02T00:00:00Z')
    source['source_paths'].pop('role_until')
    plain_binding = deepcopy(binding)
    plain_binding.pop('identity_relationships')
    plain = generate(spec, world, plain_binding)
    active = generate(spec, world, binding)
    assert active['people.role'][:12] == plain['people.role']
    assert all(r['role_until'] == datetime(2026, 1, 2) for r in plain['people.role'])
    assert len(active['people.role']) == 24
    assert all(r['role_until'] is None for r in active['people.role'][12:])
    fields = ('account_key', 'joined', 'account_until')
    assert [tuple(r[f] for f in fields) for r in plain['business.account']] == [
            tuple(r[f] for f in fields) for r in active['business.account']]
