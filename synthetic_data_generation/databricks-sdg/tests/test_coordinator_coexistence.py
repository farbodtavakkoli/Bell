"""Shared products retain commercial, resource and travel constraints together."""
from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from coordinator_coexistence_fixture import fixture
from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.effects import apply_matches, validate_history_match_readback
from telco_synthetic_data_framework.generate import KeyedRandom, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.packs import Packs
from telco_synthetic_data_framework.spec import complete_spec
from telco_synthetic_data_framework.subscriber_resources import SubscriberResources
from telco_synthetic_data_framework.text2sql import dataset_fingerprint


def capture_packs(monkeypatch):
    captured = []
    original = Packs.__init__
    def keep(packs, *args, **kwargs):
        original(packs, *args, **kwargs)
        captured.append(packs)
    monkeypatch.setattr(Packs, '__init__', keep)
    return captured


def enabled(packs):
    assert packs.roaming_trips.table == 'activity.abroad'
    assert packs.commercial_promotions.enabled
    assert packs.subscriber_resources.enabled


@pytest.mark.parametrize('seed', [34, 77])
def test_shared_product_coordinators_preserve_independent_outputs(seed):
    spec, world, binding = fixture(seed)
    outputs = {}
    for commercial, resources in [(False, False), (True, False), (False, True), (True, True)]:
        option = deepcopy(binding)
        if not commercial:
            option['parameters']['commercial_promotions'] = None
            option['effects'] = [e for e in option['effects'] if 'history_match' not in e]
        if not resources:
            option['parameters']['subscriber_resources'] = None
        outputs[commercial, resources] = generate(spec, world, option)
    commercial_tables = ['sales.purchase', 'sales.item', 'sales.offer', 'sales.alteration',
                         'finance.invoice', 'finance.line']
    resource_tables = ['inventory.sim', 'net.realization', 'net.bridge', 'net.assignment',
                       'security.change', 'net.access_history', 'activity.event']
    for table in commercial_tables:
        assert outputs[True, False][table] == outputs[True, True][table], table
    for table in resource_tables:
        assert outputs[False, True][table] == outputs[True, True][table], table
    for table in ['people.person', 'holdings.product', 'holdings.version', 'catalog.plan',
                  'catalog.rate', 'net.component', 'activity.abroad']:
        assert all(data[table] == outputs[True, True][table] for data in outputs.values()), table
    both = outputs[True, True]
    assert both['sales.alteration'] and both['inventory.sim'] and both['activity.event']
    assert both['activity.abroad'] and both['security.change']
    assert dataset_fingerprint(both) == dataset_fingerprint(generate(spec, world, binding))


def test_omitted_and_null_options_preserve_the_same_default_fixture():
    spec, world, binding = fixture()
    for option in ['commercial_promotions', 'subscriber_resources', 'roaming_trips']:
        binding['parameters'].pop(option)
    binding['effects'] = [e for e in binding['effects'] if 'history_match' not in e]
    omitted = generate(spec, world, binding)
    for option in ['commercial_promotions', 'subscriber_resources', 'roaming_trips']:
        binding['parameters'][option] = None
    assert omitted == generate(spec, world, binding)


@pytest.mark.parametrize('admitted', [False, True])
def test_all_three_coordinators_resolve_only_temporally_admitted_usage(monkeypatch, admitted):
    spec, world, binding = fixture()
    history = complete_spec(spec_from_ddl('''CREATE TABLE net.mobile_history (
      key STRING PRIMARY KEY, component STRING NOT NULL REFERENCES net.component(key),
      cell STRING NOT NULL, began TIMESTAMP NOT NULL, ended TIMESTAMP);''', name='serving-history'))['tables'][0]
    for column in history['columns']:
        if column['name'] == 'began':
            column['role'] = 'start_time'
        elif column['name'] == 'ended':
            column['role'] = 'end_time'
    spec['tables'].append(history)
    event = next(t for t in spec['tables'] if t['name'] == 'activity.event')
    next(c for c in event['columns'] if c['name'] == 'occurred')['role'] = 'start_time'
    event['columns'].append({'name':'cell', 'type':'string', 'nullable':True})
    world.volumes['net.mobile_history'] = {'per':'net.component', 'via':['component'], 'mean':int(admitted)}
    binding['behaviors'].append({'kind':'records', 'table':'net.mobile_history', 'parent':'net.component',
        'parent_column':'component', 'fields':{'start':'began', 'end':'ended'}, 'lifetime':'inherit',
        'needs':['net.component'], 'preset':{'cell':'CELL'},
        'where':{} if admitted else {'key':['MISSING']}})
    binding['temporal_references'] = [{'table':'activity.event', 'column':'cell', 'source_column':'component',
        'history':'net.mobile_history', 'entity':'component', 'value':'cell', 'time_column':'occurred'}]
    observed = {}
    temporal, prepare = Behaviors.temporal, SubscriberResources.prepare
    def keys(rows):
        return [(s['__parent']['key'], s.get('__i'), s['__start']) for s in rows]
    def admission(behaviors, name, skeletons, anchor, data):
        before = keys(skeletons) if name == 'activity.event' else None
        result = temporal(behaviors, name, skeletons, anchor, data)
        if name == 'activity.event':
            observed['before'], observed['admitted'] = before, keys(result)
        return result
    def reservation(planner, name, skeletons, data):
        if name == planner.usage_table:
            assert 'admitted' in observed
            observed['resolved'] = keys(skeletons)
        return prepare(planner, name, skeletons, data)
    monkeypatch.setattr(Behaviors, 'temporal', admission)
    monkeypatch.setattr(SubscriberResources, 'prepare', reservation)
    captured = capture_packs(monkeypatch)
    data = generate(spec, world, binding)
    enabled(captured[-1])
    assert observed['before']
    assert observed['resolved'] == observed['admitted']
    assert bool(observed['resolved']) is admitted
    assert len(data['activity.event']) == len(observed['resolved'])
    assert data['sales.alteration'] and data['inventory.sim'] and data['activity.abroad']


@pytest.mark.parametrize('cohort', ['commercial', 'subscriber'])
@pytest.mark.parametrize('change', ['source', 'time', 'reference'])
def test_both_protected_histories_keep_context_with_all_coordinators(monkeypatch, cohort, change):
    spec, world, binding = fixture()
    captured = capture_packs(monkeypatch)
    data = generate(spec, world, binding)
    packs = captured[-1]
    enabled(packs)
    resource = next(t for t in spec['tables'] if t['name'] == 'inventory.sim')
    resource['columns'].append({'name':'ended', 'type':'timestamp', 'nullable':True})
    for sim in data['inventory.sim']:
        sim['ended'] = None
    data['buyers.availability'] = [{'key':'H'+owner['key'], 'owner':owner['key'],
        'began':datetime(2020, 1, 1), 'ended':None, 'status':'physical'} for owner in data['holdings.product']]
    binding['effects'].append({'type':'match', 'table':'activity.event', 'column':'sim', 'attribute':'kind',
        'by':'buyers.availability.status', 'same_value':True, 'history_match':{
            'source':'component.owner', 'entity':'owner', 'start':'began', 'end':'ended', 'time_column':'occurred',
            'target_interval':{'start':'began', 'end':'ended'}}})
    apply_matches(packs, data, KeyedRandom(world.seed))
    validate_history_match_readback(packs, data)
    assert len(packs._history_match_event_context[1]) == len(data['sales.alteration']) > 0
    assert len(packs._history_match_event_context[2]) == len(data['activity.event']) > 0
    table, source, clock, reference = ('sales.alteration', 'product_id', 'began', 'offer_id') if cohort == 'commercial' else (
        'activity.event', 'component', 'occurred', 'sim')
    row = data[table][0]
    planner = packs.commercial_promotions if cohort == 'commercial' else packs.subscriber_resources
    assert planner.protects(table, reference, row)
    if change == 'source':
        row[source] = 'MISSING'
    elif change == 'time':
        row[clock] += timedelta(microseconds=1)
    else:
        row[reference] = 'MISSING'
    before = deepcopy(data)
    with pytest.raises(ValueError, match='history_match'):
        validate_history_match_readback(packs, data)
    assert data == before


@pytest.mark.parametrize('kind', ['scalar', 'reference', 'missing_null', 'missing_error'])
def test_dual_owned_fields_do_not_skip_subscriber_match_conflicts(monkeypatch, kind):
    spec, world, binding = fixture()
    captured = capture_packs(monkeypatch)
    data = generate(spec, world, binding)
    packs = captured[-1]
    enabled(packs)
    column = 'spec' if kind == 'reference' else 'status'
    effect = {'type':'match', 'table':'inventory.sim', 'column':column,
        'by':'inventory.sim.kind', 'map':{'physical':['unexpected']}}
    if kind == 'reference':
        effect.update(attribute='kind', map={'physical':['profile']}, on_missing='error')
    elif kind.startswith('missing_'):
        effect.update(map={}, on_missing=kind.split('_')[1])
    binding['effects'].append(effect)
    original = packs.commercial_promotions.protects
    monkeypatch.setattr(packs.commercial_promotions, 'protects', lambda table, field, row:
        table == 'inventory.sim' and field == column or original(table, field, row))
    row = next(r for r in data['inventory.sim'] if r.get('__meta', {}).get('subscriber_resource'))
    assert packs.commercial_promotions.protects('inventory.sim', column, row)
    assert packs.subscriber_resources.protects('inventory.sim', column, row)
    before = deepcopy(data)
    with pytest.raises(ValueError, match='subscriber_resources|no compatible reference'):
        apply_matches(packs, data, KeyedRandom(world.seed))
    assert data == before
