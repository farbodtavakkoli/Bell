"""Optional catalog scope, inherited follow-ups and grouped choices use mapped names."""
from copy import deepcopy
from datetime import date, datetime

import pytest

from telco_synthetic_data_framework.behavior_records import build_records, validate_records
from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.effects import validate_effects
from telco_synthetic_data_framework.generate import KeyedRandom, World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.packs import Packs
from telco_synthetic_data_framework.spec import complete_spec


def fixture(add=False):
    spec = complete_spec(spec_from_ddl('''
      CREATE TABLE registry.kind (key STRING PRIMARY KEY, name STRING NOT NULL,
        valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
      CREATE TABLE market.option (key STRING PRIMARY KEY,
        kind_key STRING NOT NULL REFERENCES registry.kind(key), name STRING NOT NULL,
        saleable BOOLEAN NOT NULL, payment_type STRING NOT NULL, monthly DOUBLE NOT NULL,
        lifecycle_status STRING NOT NULL, valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
      CREATE TABLE buyers.party (key STRING PRIMARY KEY, joined_at TIMESTAMP NOT NULL, closed_at TIMESTAMP);
      CREATE TABLE ledger.holding (key STRING PRIMARY KEY,
        buyer STRING NOT NULL REFERENCES buyers.party(key),
        option_key STRING NOT NULL REFERENCES market.option(key),
        started_at TIMESTAMP NOT NULL, ended_at TIMESTAMP, state STRING NOT NULL);
    ''', name='mapped-catalog-scope'))
    for table in spec['tables']:
        for column in table['columns']:
            if column['name'] in {'valid_from', 'joined_at', 'started_at'}: column['role'] = 'start_time'
            if column['name'] in {'valid_to', 'closed_at', 'ended_at'}: column['role'] = 'end_time'
            if column['name'] == 'lifecycle_status': column.update(role='status', allowed_values=['active', 'retired'])
            if column['name'] == 'state': column.update(role='status', allowed_values=['active', 'terminated', 'suspended'])
            if column['name'] == 'payment_type': column.update(role='category', allowed_values=['postpaid', 'prepaid'])
            if column['name'] == 'monthly': column.update(role='amount', minimum=0, maximum=10000)
    cfg = {'kind': 'records', 'table': 'market.option', 'parent': 'registry.kind',
           'parent_column': 'kind_key', 'needs': ['registry.kind'], 'fields': {'start': 'valid_from', 'end': 'valid_to'},
           'augment': True, 'lifetime': 'inherit',
           'preset': {'saleable': True, 'name': 'Standalone', 'payment_type': 'postpaid', 'lifecycle_status': 'active'}}
    binding = {'concepts': {
        'customer': {'table': 'buyers.party', 'columns': {'id': 'key', 'start': 'joined_at', 'end': 'closed_at'}},
        'offering': {'table': 'market.option', 'columns': {'id': 'key', 'name': 'name', 'price': 'monthly',
                                                        'payment_type': 'payment_type', 'end': 'valid_to'}},
        'subscription': {'table': 'ledger.holding', 'columns': {'id': 'key', 'customer': 'buyer',
             'offering': 'option_key', 'start': 'started_at', 'end': 'ended_at', 'status': 'state'}},
    }, 'behaviors': [cfg], 'parameters': {'plan_change_share_per_quarter': 1.0}}
    effect = {'type': 'follow_up', 'from': 'registry.kind', 'to': 'market.option', 'share': 1.,
              'after_hours': [0, 0], 'lifetime': 'inherit', 'fields': {'start': 'valid_from', 'end': 'valid_to'},
              'preset': {'saleable': False, 'name': 'Catalog Package', 'monthly': 200.,
                         'payment_type': 'postpaid', 'lifecycle_status': 'active'}}
    if add:
        binding['effects'] = [effect]
        binding['parameters']['single_line_offering_where'] = {'saleable': [True]}
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=30,
        volumes={'registry.kind': {'rows': 4, 'age_days': [3000, 3000]},
                 'market.option': {'per': 'registry.kind', 'via': ['kind_key'], 'mean': 0},
                 'buyers.party': {'rows': 30, 'age_days': [1000, 1000]}})
    return spec, world, binding, effect


def test_catalog_only_additions_cannot_shift_any_standalone_subscription_or_plan_history():
    spec, world, before_binding, _ = fixture()
    before = generate(spec, world, before_binding)
    _, _, after_binding, _ = fixture(add=True)
    after = generate(spec, world, after_binding)
    assert before['registry.kind'] == after['registry.kind']
    assert before['buyers.party'] == after['buyers.party']
    assert before['ledger.holding'] == after['ledger.holding']
    options = {row['key']: row for row in after['market.option']}
    assert before['market.option'] == [row for row in after['market.option'] if row['saleable']]
    assert any(row.get('__meta', {}).get('plan_history') for row in after['ledger.holding'])
    for row in after['ledger.holding']:
        assert options[row['option_key']]['saleable']
        assert all(options[key]['saleable'] for _, key in row.get('__meta', {}).get('plan_history') or [])
    assert after == generate(spec, world, after_binding)


@pytest.mark.parametrize('finite', [False, True])
def test_inherited_followups_retain_open_or_exact_finite_source_lifetimes(finite):
    spec, world, binding, _ = fixture(add=True)
    if finite: spec['tables'][0]['end_share'] = 1.0
    data = generate(spec, world, binding)
    owners = {row['key']: row for row in data['registry.kind']}
    packages = [row for row in data['market.option'] if not row['saleable']]
    assert len(packages) == len(owners)
    for row in packages:
        owner = owners[row['kind_key']]
        assert (row['valid_from'], row['valid_to'], row['__start'], row['__end']) == (
            owner['valid_from'], owner['valid_to'], owner['__start'], owner['__end'])
        assert bool(row['valid_to']) == finite


@pytest.mark.parametrize('mutate', [
    lambda e: e.update(after_hours=[0, 1]), lambda e: e.update(from_time='end'),
    lambda e: e.update(lifetime='event'), lambda e: e.update(fields={}),
    lambda e: e.update(fields=[]), lambda e: e['fields'].update(end='monthly'),
    lambda e: e['fields'].update(extra='name'), lambda e: e['preset'].update(valid_to=None),
    lambda e: e.update(via=['market.option.kind_key']),
    lambda e: e.update(**{'from': 'buyers.party'}),
])
def test_invalid_inherited_followups_fail_validation(mutate):
    spec, _, binding, effect = fixture()
    mutate(effect)
    assert validate_effects(spec, {**binding, 'effects': [effect]})


def test_empty_single_line_scope_fails_instead_of_generating_missing_required_references():
    spec, world, binding, _ = fixture(add=True)
    binding['parameters']['single_line_offering_where'] = {'saleable': [False]}
    binding['effects'] = []
    with pytest.raises(ValueError, match='leaves no eligible'):
        generate(spec, world, binding)


def test_json_timestamp_scope_matches_public_values_without_mutating_input_settings():
    spec, _, binding, _ = fixture()
    binding['parameters']['single_line_offering_where'] = {'valid_from': ['2026-01-01T00:00:00']}
    original = deepcopy(binding)
    rows = [{'valid_from': datetime(2026, 1, 1)}, {'valid_from': datetime(2025, 1, 1)}]
    assert Packs(binding, spec)._single_line_offerings(rows) == rows[:1]
    assert binding == original


def grouped():
    spec = spec_from_ddl('''
      CREATE TABLE original.owner (id STRING PRIMARY KEY);
      CREATE TABLE original.choice (id STRING PRIMARY KEY, family STRING);
      CREATE TABLE output.link (id STRING PRIMARY KEY, owner_id STRING NOT NULL REFERENCES original.owner(id),
        choice_id STRING NOT NULL REFERENCES original.choice(id));
    ''', name='mapped-groups')
    cfg = {'kind': 'records', 'table': 'output.link', 'parent': 'original.owner', 'fields': {},
           'needs': ['original.owner', 'original.choice'], 'lifetime': 'inherit', 'expand_choice': 'choice_id',
           'reference_choices': {'choice_id': {'table': 'original.choice', 'select_one_per': 'family'}}}
    def row(key, **values): return {'id': key, '__start': datetime(2020, 1, 1), '__end': None, **values}
    data = {'original.owner': [row('P')], 'original.choice': [row('A1', family='A'), row('A2', family='A'), row('B1', family='B')]}
    return spec, cfg, data, World(seed=7, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1, volumes={})


def test_grouped_expansion_selects_one_eligible_choice_per_public_group_with_stable_keys():
    spec, cfg, data, world = grouped()
    assert not validate_records(spec, {}, cfg, 'cfg')
    builder = Behaviors(spec, {}, None)
    before = deepcopy(data)
    rows = build_records(builder, cfg, data, world, KeyedRandom(7))
    assert len(rows) == 2 and len({row['__i'] for row in rows}) == 2
    selected = {row['__preset']['choice_id'] for row in rows}
    assert len(selected & {'A1', 'A2'}) == 1 and 'B1' in selected
    data['original.choice'].reverse()
    assert rows == build_records(builder, cfg, data, world, KeyedRandom(7))
    assert sorted(data['original.choice'], key=lambda r: r['id']) == before['original.choice']
    cfg['reference_choices']['choice_id'].pop('select_one_per')
    assert len(build_records(builder, cfg, data, world, KeyedRandom(7))) == 3


@pytest.mark.parametrize('group', ['', 'missing', [], 'owner_id'])
def test_bad_group_paths_are_rejected(group):
    spec, cfg, _, _ = grouped()
    cfg['reference_choices']['choice_id']['select_one_per'] = group
    assert validate_records(spec, {}, cfg, 'cfg')


def test_missing_group_evidence_is_rejected_and_nonexpanded_group_option_is_invalid():
    spec, cfg, data, world = grouped()
    data['original.choice'][0]['family'] = None
    with pytest.raises(ValueError, match='missing select_one_per'):
        build_records(Behaviors(spec, {}, None), cfg, data, world, KeyedRandom(7))
    cfg.pop('expand_choice')
    assert validate_records(spec, {}, cfg, 'cfg')
