"""Generic additive records and declared lifecycle ownership in catalog packs."""
from copy import deepcopy
from datetime import date, datetime

import pytest

from telco_synthetic_data_framework.behavior_records import validate_inherited_lifecycle
from telco_synthetic_data_framework.generate import World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.packs import Packs
from telco_synthetic_data_framework.spec import complete_spec


def fixture(pack=False, inherited=True, finite=False):
    spec = complete_spec(spec_from_ddl('''
        CREATE TABLE demo.reference_item (
          item_id STRING NOT NULL PRIMARY KEY, name STRING NOT NULL,
          valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
        CREATE TABLE demo.sales_plan (
          plan_id STRING NOT NULL PRIMARY KEY, item_id STRING NOT NULL,
          name STRING NOT NULL, payment_type STRING NOT NULL, lifecycle_status STRING NOT NULL,
          valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP,
          FOREIGN KEY (item_id) REFERENCES demo.reference_item (item_id));
    ''', name='reference-records'))
    item, plan = spec['tables']
    for table in spec['tables']:
        for column in table['columns']:
            if column['name'] == 'valid_from': column['role'] = 'start_time'
            if column['name'] == 'valid_to': column['role'] = 'end_time'
    for column in plan['columns']:
        if column['name'] == 'payment_type': column.update(role='category', allowed_values=['postpaid', 'prepaid'])
        if column['name'] == 'lifecycle_status': column.update(role='status', allowed_values=['active', 'retired'])
    volume = {'rows': 12, 'age_days': [2500, 3000]}
    if finite:
        item['end_share'] = 1.0
    else:
        volume['catalog_entries'] = [{'item_id': 'REFERENCE', 'name': 'Reference Item'}]
    cfg = {'kind': 'records', 'table': plan['name'], 'parent': item['name'],
           'parent_column': 'item_id', 'needs': [item['name']], 'augment': True,
           'fields': {'start': 'valid_from', 'end': 'valid_to'},
           'preset': {'lifecycle_status': 'active', 'payment_type': 'postpaid'}}
    if inherited: cfg['lifetime'] = 'inherit'
    if not finite: cfg['where'] = {'item_id': ['REFERENCE']}
    binding = {'behaviors': [cfg], 'concepts': {}}
    if pack:
        binding['concepts']['offering'] = {'table': plan['name'], 'columns': {
            'id': 'plan_id', 'name': 'name', 'payment_type': 'payment_type', 'end': 'valid_to'}}
        binding['parameters'] = {'newest_offerings': 0, 'retired_offering_share': 1.0}
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=20,
                  volumes={item['name']: volume,
                           plan['name']: {'per': item['name'], 'via': ['item_id'], 'mean': 1.2}})
    return spec, world, binding


def public(rows):
    return [{key: value for key, value in row.items() if not key.startswith('__')} for row in rows]


def test_generic_augmentation_preserves_every_ordinary_row_and_key():
    spec, world, binding = fixture()
    ordinary = deepcopy(binding)
    ordinary['behaviors'] = []
    before = generate(spec, world, ordinary)
    after = generate(spec, world, binding)
    assert before['demo.reference_item'] == after['demo.reference_item']
    baseline = before['demo.sales_plan']
    assert public(after['demo.sales_plan'][:len(baseline)]) == public(baseline)
    assert len(after['demo.sales_plan']) == len(baseline) + 1
    assert after == generate(spec, world, binding)
    addition = after['demo.sales_plan'][-1]
    reference = next(row for row in after['demo.reference_item'] if row['item_id'] == 'REFERENCE')
    assert addition['valid_from'] == reference['valid_from']
    assert addition['valid_to'] is None and addition['lifecycle_status'] == 'active'


def test_renamed_pack_keeps_ordinary_retirement_and_inherited_reference_lifetime():
    spec, world, binding = fixture(pack=True)
    ordinary = deepcopy(binding)
    ordinary['behaviors'] = []
    baseline = generate(spec, world, ordinary)['demo.sales_plan']
    after = generate(spec, world, binding)['demo.sales_plan']
    fields = ('plan_id', 'valid_from', 'valid_to', 'lifecycle_status')
    assert [tuple(row[k] for k in fields) for row in baseline] == [
        tuple(row[k] for k in fields) for row in after[:len(baseline)]]
    assert any(row['valid_to'] is not None and row['lifecycle_status'] == 'retired' for row in baseline)
    assert after[-1]['valid_to'] is None and after[-1]['lifecycle_status'] == 'active'
    assert not validate_inherited_lifecycle({'demo.sales_plan': after})


def test_finite_inherited_records_retain_their_parent_boundaries():
    spec, world, binding = fixture(pack=True, finite=True)
    data = generate(spec, world, binding)
    parents = {row['item_id']: row for row in data['demo.reference_item']}
    owned = [row for row in data['demo.sales_plan'] if row.get('__meta', {}).get('records_lifecycle')]
    assert len(owned) == len(parents) == 12
    for row in owned:
        parent = parents[row['item_id']]
        assert row['valid_from'] == parent['valid_from']
        assert row['valid_to'] == parent['valid_to'] is not None
        assert row['lifecycle_status'] == 'active'


def test_newest_and_successor_shaping_keep_owned_rows_out_of_lifecycle_pools():
    spec, world, binding = fixture(pack=True)
    spec['tables'][1]['columns'].append(dict(name='capacity', type='int', nullable=False,
                                            role='measure', minimum=1, maximum=1000))
    binding['concepts']['offering']['columns']['allowance'] = 'capacity'
    binding['parameters'].update(newest_offerings=2, successor_offerings=True)
    ordinary = deepcopy(binding)
    ordinary['behaviors'] = []
    baseline = generate(spec, world, ordinary)['demo.sales_plan']
    after = generate(spec, world, binding)['demo.sales_plan']
    fields = ('plan_id', 'valid_from', 'valid_to', 'lifecycle_status')
    assert [tuple(row[k] for k in fields) for row in baseline] == [
        tuple(row[k] for k in fields) for row in after[:len(baseline)]]
    assert after[-1]['valid_to'] is None and after[-1]['lifecycle_status'] == 'active'


def test_event_records_without_inherit_do_not_gain_lifecycle_ownership():
    spec, world, binding = fixture(pack=True, inherited=False)
    data = generate(spec, world, binding)
    assert all('records_lifecycle' not in row.get('__meta', {}) for row in data['demo.sales_plan'])


def test_administrative_and_review_status_presets_can_change_independently():
    spec, world, binding = fixture(pack=True)
    plan = spec['tables'][1]
    plan['columns'].extend([
        dict(name='administrative_state', type='string', role='status', nullable=False,
             allowed_values=['unlocked', 'locked']),
        dict(name='review_state', type='string', role='status', nullable=False,
             allowed_values=['pending', 'approved', 'rejected'])])
    binding['behaviors'][0]['preset'].update(administrative_state='unlocked', review_state='pending')
    binding['effects'] = [
        {'type': 'match', 'table': 'demo.sales_plan', 'column': column,
         'by': 'demo.sales_plan.' + column, 'map': {old: [new]}}
        for column, old, new in [('administrative_state', 'unlocked', 'locked'),
                                 ('review_state', 'pending', 'rejected')]]
    data = generate(spec, world, binding)
    row = data['demo.sales_plan'][-1]
    assert row['administrative_state'] == 'locked' and row['review_state'] == 'rejected'
    assert row['lifecycle_status'] == 'active' and row['valid_to'] is None
    assert not {'administrative_state', 'review_state'} & row['__meta']['records_lifecycle'].keys()


def test_conflicting_effect_is_rejected_without_restoring_rows(monkeypatch):
    spec, world, binding = fixture(pack=True)
    binding['effects'] = [{'type': 'match', 'table': 'demo.sales_plan', 'column': 'lifecycle_status',
                           'by': 'demo.sales_plan.lifecycle_status', 'map': {'active': ['retired']}}]
    observed = []
    original = Packs.after_table
    def capture(self, name, data, *args, **kwargs):
        result = original(self, name, data, *args, **kwargs)
        if name == 'demo.sales_plan': observed.extend(data[name])
        return result
    monkeypatch.setattr(Packs, 'after_table', capture)
    with pytest.raises(ValueError, match='inherited records lifecycle changed'):
        generate(spec, world, binding)
    assert observed[-1]['lifecycle_status'] == 'retired'


@pytest.mark.parametrize('change', ['exact', 'additional_inputs', 'expand_choice', 'wrong_anchor', 'bad_augment'])
def test_unsupported_augmentation_fails_before_any_table_generation(change, monkeypatch):
    spec, world, binding = fixture(pack=True)
    cfg = binding['behaviors'][0]
    if change == 'exact': world.volumes['demo.sales_plan'].update(exact=True, total=20)
    elif change == 'additional_inputs': cfg['additional_inputs'] = [dict(parent='demo.reference_item', parent_column='item_id')]
    elif change == 'expand_choice': cfg['expand_choice'] = 'item_id'
    elif change == 'wrong_anchor': world.volumes['demo.sales_plan']['via'] = ['wrong_id']
    else: cfg['augment'] = 'yes'
    seen = []
    monkeypatch.setattr(Packs, 'after_table', lambda *args: seen.append(args))
    with pytest.raises(ValueError, match='augment'):
        generate(spec, world, binding)
    assert seen == []


def test_readback_is_narrow_and_does_not_rewrite_a_conflict():
    row = {'valid_from': datetime(2026, 1, 1), 'valid_to': None, 'name': 'Pack name',
           '__meta': {'records_lifecycle': {'valid_to': None}}}
    assert not validate_inherited_lifecycle({'any.catalog': [row]})
    row['valid_to'] = datetime(2026, 2, 1)
    before = deepcopy(row)
    assert validate_inherited_lifecycle({'any.catalog': [row]})
    assert row == before
