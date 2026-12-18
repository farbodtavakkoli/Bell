"""Declared null rules remain valid after generic pack shaping and match effects."""

from copy import deepcopy
from datetime import date, datetime

from telco_synthetic_data_framework.generate import KeyedRandom, World, generate, public_rows
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.packs import Packs


def fixture(with_rule=True):
    spec = spec_from_ddl('''
        CREATE TABLE catalog.family (key STRING NOT NULL PRIMARY KEY, category STRING);
        CREATE TABLE catalog.entry (key STRING NOT NULL PRIMARY KEY,
            family STRING NOT NULL REFERENCES catalog.family(key), class STRING, cycle STRING);
        CREATE TABLE audit.reading (key STRING NOT NULL PRIMARY KEY,
            entry STRING NOT NULL REFERENCES catalog.entry(key), observed_cycle STRING);
    ''', name='conditional-match-boundary')
    columns = {t['name']: {c['name']: c for c in t['columns']} for t in spec['tables']}
    columns['catalog.family']['category'].update(role='category', allowed_values=['hardware'])
    columns['catalog.entry']['class'].update(role='category', allowed_values=['periodic', 'single'],
                                            value_weights={'periodic': 1, 'single': 0})
    columns['catalog.entry']['cycle'].update(role='category', allowed_values=['cycle'], null_share=0)
    if with_rule:
        columns['catalog.entry']['cycle']['null_when'] = {'class': ['single']}
    effect = {'type': 'match', 'table': 'catalog.entry', 'column': 'class',
              'by': 'catalog.family.category', 'map': {'hardware': ['single']}}
    binding = {'concepts': {}, 'effects': [effect], 'behaviors': [
        {'kind': 'records', 'table': 'audit.reading', 'parent': 'catalog.entry',
         'fields': {}, 'needs': ['catalog.entry'], 'source_paths': {'observed_cycle': 'cycle'}}]}
    world = World(seed=73, start=date(2026, 1, 1), end=date(2026, 1, 31), customers=1,
                  volumes={'catalog.family': {'rows': 1},
                           'catalog.entry': {'per': 'catalog.family', 'mean': 4},
                           'audit.reading': {'per': 'catalog.entry', 'mean': 0}})
    return spec, binding, world


def rows():
    at = datetime(2025, 1, 1)
    return {'catalog.family': [{'key': 'f', 'category': 'hardware', '__start': at, '__end': None}],
            'catalog.entry': [{'key': 'e', 'family': 'f', 'class': 'periodic', 'cycle': 'cycle',
                               '__start': at, '__end': None}]}


def test_class_rematch_clears_incompatible_field_before_downstream_records_read_it():
    spec, binding, world = fixture()
    data = generate(spec, world, binding)
    entries, readings = data['catalog.entry'], data['audit.reading']
    assert entries and readings and len(entries) == len(readings)
    assert all(r['class'] == 'single' and r['cycle'] is None for r in entries)
    assert all(r['observed_cycle'] is None for r in readings)
    assert data == generate(spec, world, binding)


def test_ordered_matches_finish_before_conditional_nulls_are_reapplied():
    spec, binding, world = fixture()
    binding['effects'].append({**binding['effects'][0], 'map': {'hardware': ['periodic']}})
    data = generate(spec, world, binding)
    assert data['catalog.entry'] and data['audit.reading']
    assert all(r['class'] == 'periodic' and r['cycle'] == 'cycle' for r in data['catalog.entry'])
    assert all(r['observed_cycle'] == 'cycle' for r in data['audit.reading'])


def test_deferred_match_clears_incompatible_field_before_post_consumers():
    spec, binding, world = fixture()
    data = rows()

    class Consumer(Packs):
        def _post_body(self, data, rng):
            assert data['catalog.entry'][0]['cycle'] is None

    packs = Consumer(binding, spec)
    family = data.pop('catalog.family')
    packs.after_table('catalog.entry', data, world, KeyedRandom(73))
    assert data['catalog.entry'][0]['class'] == 'periodic'
    assert not packs.__dict__['_matched']
    data['catalog.family'] = family
    packs.post(data, KeyedRandom(73))
    assert data['catalog.entry'][0]['class'] == 'single'
    assert data['catalog.entry'][0]['cycle'] is None


def test_deferred_ordered_matches_do_not_clear_a_field_needed_by_the_final_state():
    spec, binding, world = fixture()
    binding['effects'].append({**binding['effects'][0], 'map': {'hardware': ['periodic']}})
    packs, data = Packs(binding, spec), rows()
    family = data.pop('catalog.family')
    packs.after_table('catalog.entry', data, world, KeyedRandom(73))
    data['catalog.family'] = family
    packs.post(data, KeyedRandom(73))
    assert data['catalog.entry'][0]['class'] == 'periodic'
    assert data['catalog.entry'][0]['cycle'] == 'cycle'


def test_condition_turning_false_does_not_invent_a_missing_value():
    spec, binding, world = fixture()
    binding['effects'][0]['map'] = {'hardware': ['periodic']}
    packs, data = Packs(binding, spec), rows()
    data['catalog.entry'][0].update({'class': 'single', 'cycle': None})
    packs.after_table('catalog.entry', data, world, KeyedRandom(73))
    assert data['catalog.entry'][0]['class'] == 'periodic'
    assert data['catalog.entry'][0]['cycle'] is None


def test_shaping_without_matches_reapplies_declared_null_rules(monkeypatch):
    spec, binding, world = fixture()
    binding.update(effects=[], concepts={'offering': {'table': 'catalog.entry', 'columns': {'id': 'key'}}})
    packs, data = Packs(binding, spec), rows()
    monkeypatch.setattr(packs, '_shape_offerings', lambda entries, rng: entries[0].update({'class': 'single'}))
    packs.after_table('catalog.entry', data, world, KeyedRandom(73))
    assert data['catalog.entry'][0]['cycle'] is None


def test_omitting_null_rule_preserves_existing_field_values():
    spec, binding, world = fixture(with_rule=False)
    data = generate(spec, world, binding)
    assert data['catalog.entry'] and data['audit.reading']
    assert all(r['class'] == 'single' and r['cycle'] == 'cycle' for r in data['catalog.entry'])
    assert all(r['observed_cycle'] == 'cycle' for r in data['audit.reading'])


def test_omitting_effects_preserves_unmatched_public_rows():
    spec, binding, world = fixture()
    binding['effects'] = []
    without_rule = deepcopy(spec)
    del next(c for t in without_rule['tables'] if t['name'] == 'catalog.entry'
             for c in t['columns'] if c['name'] == 'cycle')['null_when']
    first = generate(spec, world, binding)
    second = generate(without_rule, world, binding)
    assert {n: public_rows(r) for n, r in first.items()} == {n: public_rows(r) for n, r in second.items()}
