"""Typed numeric follow-ups preserve causal eligibility and authorization."""
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.effects import follow_up_skeletons, validate_effects
from telco_synthetic_data_framework.followup_numeric import sample_ranges, validate_ranges
from telco_synthetic_data_framework.generate import KeyedRandom, World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.packs import Packs


ROOT = Path(__file__).resolve().parents[1]


def absent_fixture():
    spec = spec_from_ddl('''
        CREATE TABLE ops.asset (id STRING NOT NULL PRIMARY KEY);
        CREATE TABLE ops.fault (id STRING NOT NULL PRIMARY KEY,
            asset STRING NOT NULL REFERENCES ops.asset(id), opened_at TIMESTAMP);
        CREATE TABLE ops.advice (id STRING NOT NULL PRIMARY KEY,
            asset STRING NOT NULL REFERENCES ops.asset(id),
            fault STRING NOT NULL REFERENCES ops.fault(id), score DOUBLE, issued_at TIMESTAMP);
    ''', name='numeric-followup-compatibility')
    effect = {'type': 'follow_up', 'from': 'ops.fault', 'to': 'ops.advice',
              'via': ['ops.fault.asset'], 'share': .8, 'after_hours': [1, 3], 'preset': {'score': .9}}
    binding = {'concepts': {}, 'effects': [effect]}
    world = World(seed=37, start=date(2026, 1, 1), end=date(2026, 1, 31), customers=1,
                  volumes={'ops.asset': {'rows': 3}, 'ops.fault': {'per': 'ops.asset', 'mean': 4},
                           'ops.advice': {'per': 'ops.asset', 'mean': 0}})
    return spec, binding, world


def output_digest():
    spec, binding, world = absent_fixture()
    data = generate(spec, world, binding)
    assert data['ops.advice']
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def table(kind='double'):
    return {'a.target': {'primary_key': ['id'], 'foreign_keys': [{'columns': ['parent']}],
        'columns': [{'name': 'id', 'type': 'long'}, {'name': 'parent', 'type': 'long'},
                    {'name': 'score', 'type': kind, 'minimum': 0, 'maximum': 1},
                    {'name': 'text', 'type': 'string'}]}}


@pytest.mark.parametrize('ranges', [None, False, [], 'score', {'score': None}, {'score': [0]},
    {'score': [0, 1, 2]}, {'score': [True, 1]}, {'score': [0, float('nan')]},
    {'score': [0, float('inf')]}, {'score': [1, 0]}, {'score': [-.1, .9]}, {'score': [0, 1.1]},
    {'missing': [0, 1]}, {'text': [0, 1]}, {'id': [0, 1]}, {'parent': [0, 1]}])
def test_invalid_ranges_fail(ranges):
    assert validate_ranges(table(), {'to': 'a.target', 'numeric_ranges': ranges}, 'effects[0]')


@pytest.mark.parametrize('option', ['preset', 'source_paths', 'parent_paths', 'text_templates'])
def test_conflicting_assignments_fail(option):
    effect = {'to': 'a.target', 'numeric_ranges': {'score': [.65, .95]}, option: {'score': 'other'}}
    assert any('overlap' in error for error in validate_ranges(table(), effect, 'effects[0]'))


def test_evidence_conflict_and_numeric_enumeration_fail():
    effect = {'to': 'a.target', 'numeric_ranges': {'score': [.65, .95]},
              'latest_available': {'copy': {'score': 'confidence'}}}
    assert any('overlap' in error for error in validate_ranges(table(), effect, 'effects[0]'))
    tables = table()
    tables['a.target']['columns'][2]['allowed_values'] = [0, 1]
    assert validate_ranges(tables, {'to': 'a.target', 'numeric_ranges': {'score': [0, 1]}}, 'effects[0]')


@pytest.mark.parametrize('kind,bounds,valid', [('int', [0, 1], True), ('int', [0, .5], False),
    ('long', [0, 2**63], False), ('bigint', [-(2**63), 2**63-1], False),
    ('long', [-(2**53), 2**53], True),
    ('double', [0, 10**500], False), ('double', [2**53+1, 2**53+1], False),
    ('float', [.5, 1], False), ('float', [.1, 1], False), ('float', [0, 1e39], False),
    ('double', [.80001, .80002], False),
    ('decimal(4,2)', [.65, .95], True), ('decimal(4,2)', [.651, .95], False),
    ('decimal(2,2)', [0, 1], False), ('decimal(38,0)', [10**37, 10**38-1], False),
    ('decimal', [0, 1], False), ('decimal(2,3)', [0, 1], False)])
def test_type_representability(kind, bounds, valid):
    tables = table(kind)
    tables['a.target']['columns'][2].pop('minimum')
    tables['a.target']['columns'][2].pop('maximum')
    errors = validate_ranges(tables, {'to': 'a.target', 'numeric_ranges': {'score': bounds}}, 'effects[0]')
    assert not errors if valid else errors


@pytest.mark.parametrize('kind,bounds,expected_type', [('int', [2, 7], int), ('long', [2, 7], int),
    ('double', [.65, .95], float), ('decimal(4,2)', [.65, .95], float)])
def test_keyed_sampling_is_typed_bounded_and_order_independent(kind, bounds, expected_type):
    columns = {'score': {'name': 'score', 'type': kind}, 'other': {'name': 'other', 'type': kind}}
    for i in range(50):
        first, second = {}, {}
        sample_ranges(columns, {'score': bounds, 'other': bounds}, KeyedRandom(73), (i, 's', 'p'), first)
        sample_ranges(columns, {'other': bounds, 'score': bounds}, KeyedRandom(73), (i, 's', 'p'), second)
        assert first == second
        value = first['score']
        assert type(value) is expected_type
        assert Decimal(str(bounds[0])) <= Decimal(str(value)) <= Decimal(str(bounds[1]))
        if kind.startswith('decimal'):
            assert Decimal(str(value)) * 100 == int(Decimal(str(value)) * 100)


def test_fixed_ranges_empty_option_and_absent_option_preserve_output():
    for kind, value in [('int', 3), ('double', .8), ('decimal(4,2)', .8)]:
        preset = {}
        sample_ranges({'score': {'type': kind}}, {'score': [value, value]}, KeyedRandom(7), ('x',), preset)
        assert Decimal(str(preset['score'])) == Decimal(str(value))
    spec, binding, world = absent_fixture()
    original = generate(spec, world, binding)
    binding['effects'][0]['numeric_ranges'] = {}
    assert generate(spec, world, binding) == original
    assert output_digest() == '9530977fff9e7604404c279485c1fe559abe8f561083fae0662230fed896c41e'


def test_invalid_numeric_option_fails_before_generation():
    spec, binding, world = absent_fixture()
    binding['effects'][0].pop('preset')
    binding['effects'][0]['numeric_ranges'] = {'score': [True, 1]}
    assert validate_effects(spec, binding)
    with pytest.raises(ValueError, match='binding effects'):
        generate(spec, world, binding)


@pytest.mark.parametrize('kind,bounds', [
    ('decimal(4,2)', [.65, .95]), ('decimal(4,2)', [.66, .67]),
    ('decimal(15,2)', [9999999999999.98, 9999999999999.99]),
    ('double', [.8001, .8002]), ('long', [2**53-1, 2**53]), ('int', [2**31-2, 2**31-1])])
def test_full_generation_keeps_supported_values_within_exact_declared_bounds(kind, bounds):
    spec, binding, world = absent_fixture()
    column = next(column for table in spec['tables'] if table['name'] == 'ops.advice'
                  for column in table['columns'] if column['name'] == 'score')
    column.update(type=kind, minimum=bounds[0], maximum=bounds[1])
    binding['effects'][0].pop('preset')
    binding['effects'][0]['numeric_ranges'] = {'score': bounds}
    data = generate(spec, world, binding)
    assert data['ops.advice']
    low, high = map(lambda value: Decimal(str(value)), bounds)
    for row in data['ops.advice']:
        value = row['score']
        assert low <= Decimal(str(value)) <= high
        if kind.startswith('decimal'):
            scale = int(kind.split(',')[1].rstrip(')'))
            exact = Decimal(str(value))
            assert exact.quantize(Decimal(1).scaleb(-scale)) == exact
            assert Decimal(str(round(float(value), 2))) == exact
        assert type(value) is (int if kind in {'int', 'long'} else float)
    assert data == generate(spec, world, binding)


@pytest.mark.parametrize('kind,bounds', [
    ('decimal(38,0)', [10**38-2, 10**38-1]), ('decimal(16,2)', [0, 1]),
    ('decimal(4,3)', [.651, .659]), ('double', [.80001, .80002]),
    ('long', [2**53+1, 2**53+2]), ('float', [.5, 1])])
def test_full_generation_rejects_values_unsupported_by_native_or_physical_coercion(kind, bounds):
    spec, binding, world = absent_fixture()
    column = next(column for table in spec['tables'] if table['name'] == 'ops.advice'
                  for column in table['columns'] if column['name'] == 'score')
    column.update(type=kind)
    binding['effects'][0].pop('preset')
    binding['effects'][0]['numeric_ranges'] = {'score': bounds}
    with pytest.raises(ValueError, match='survive native and publication coercion'):
        generate(spec, world, binding)


def test_numeric_followup_preserves_eligibility_and_copies_one_score_downstream():
    spec, binding, world = absent_fixture()
    baseline = generate(spec, world, binding)
    binding['effects'][0].pop('preset')
    binding['effects'][0]['numeric_ranges'] = {'score': [.65, .95]}
    extra = spec_from_ddl('''
        CREATE TABLE ops.inference (id STRING NOT NULL PRIMARY KEY,
            advice STRING NOT NULL REFERENCES ops.advice(id), score DOUBLE);
        CREATE TABLE ops.prediction (id STRING NOT NULL PRIMARY KEY,
            inference STRING NOT NULL REFERENCES ops.inference(id), score DOUBLE);
    ''', name='numeric-copies')
    spec['tables'].extend(extra['tables'])
    binding['behaviors'] = [
        {'kind': 'records', 'table': 'ops.inference', 'parent': 'ops.advice',
         'fields': {}, 'source_paths': {'score': 'score'}},
        {'kind': 'records', 'table': 'ops.prediction', 'parent': 'ops.inference',
         'fields': {}, 'source_paths': {'score': 'score'}}]
    world.volumes.update({'ops.inference': {'per': 'ops.advice', 'mean': 0},
                          'ops.prediction': {'per': 'ops.inference', 'mean': 0}})
    data = generate(spec, world, binding)
    assert data['ops.asset'] == baseline['ops.asset'] and data['ops.fault'] == baseline['ops.fault']
    without_score = lambda rows: [{key: value for key, value in row.items() if key != 'score'} for row in rows]
    assert without_score(data['ops.advice']) == without_score(baseline['ops.advice'])
    scores = {row['score'] for row in data['ops.advice']}
    assert min(scores) < .8 < max(scores) and all(.65 <= score <= .95 for score in scores)
    advice = {row['id']: row for row in data['ops.advice']}
    inference = {row['id']: row for row in data['ops.inference']}
    assert len(advice) == len(inference) == len(data['ops.prediction'])
    assert all(row['score'] == advice[row['advice']]['score'] for row in inference.values())
    assert all(row['score'] == inference[row['inference']]['score'] for row in data['ops.prediction'])
    assert data == generate(spec, world, binding)


def autonomous_fixture():
    module_path = ROOT / 'examples/sid_telco_template/source/autonomous_operations.py'
    module_spec = importlib.util.spec_from_file_location('followup_numeric_sid_source', module_path)
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    spec = spec_from_ddl('''
        CREATE TABLE operations.incident (network_incident_id STRING NOT NULL PRIMARY KEY);
        CREATE TABLE policy.policy (automation_policy_id STRING NOT NULL PRIMARY KEY,
            policy_mode STRING NOT NULL, allowed_action STRING NOT NULL);
        CREATE TABLE policy.policy_rule (policy_rule_id STRING NOT NULL PRIMARY KEY,
            automation_policy_id STRING NOT NULL REFERENCES policy.policy(automation_policy_id), minimum_confidence DOUBLE NOT NULL);
        CREATE TABLE ai.recommendation (remediation_recommendation_id STRING NOT NULL PRIMARY KEY,
            automation_policy_id STRING NOT NULL REFERENCES policy.policy(automation_policy_id),
            network_incident_id STRING NOT NULL REFERENCES operations.incident(network_incident_id),
            confidence DOUBLE NOT NULL, recommended_at TIMESTAMP NOT NULL);
        CREATE TABLE policy.policy_decision (policy_decision_id STRING NOT NULL PRIMARY KEY,
            policy_rule_id STRING NOT NULL REFERENCES policy.policy_rule(policy_rule_id),
            remediation_recommendation_id STRING NOT NULL REFERENCES ai.recommendation(remediation_recommendation_id),
            network_incident_id STRING NOT NULL REFERENCES operations.incident(network_incident_id),
            decision STRING NOT NULL, reason_code STRING NOT NULL, evaluated_at TIMESTAMP NOT NULL);
        CREATE TABLE automation.automation_action (remediation_execution_id STRING NOT NULL PRIMARY KEY,
            remediation_recommendation_id STRING NOT NULL REFERENCES ai.recommendation(remediation_recommendation_id),
            action_type STRING NOT NULL, execution_status STRING NOT NULL, executed_at TIMESTAMP NOT NULL);
    ''', name='numeric-confidence-authority')
    effects = [deepcopy(effect) for effect in module.EFFECTS + module.ADDITIONAL_EFFECTS
               if effect['to'] == 'policy.policy_decision']
    binding = {'concepts': {}, 'effects': effects}
    world = World(seed=73, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1,
                  volumes={'policy.policy_decision': {'per': 'policy.policy_rule', 'mean': 0}})
    at = datetime(2026, 2, 1)
    def row(**values):
        return {**values, '__start': at, '__end': None}
    data = {'operations.incident': [row(network_incident_id='incident')],
            'policy.policy': [], 'policy.policy_rule': [], 'ai.recommendation': []}
    for mode in ('observe', 'recommend', 'execute'):
        data['policy.policy'].append(row(automation_policy_id=mode, policy_mode=mode, allowed_action='rebalance_traffic'))
        data['policy.policy_rule'].append(row(policy_rule_id=mode, automation_policy_id=mode, minimum_confidence=.8))
        for score in (.79, .8, .81):
            data['ai.recommendation'].append(row(remediation_recommendation_id=f'{mode}-{score}',
                automation_policy_id=mode, network_incident_id='incident', confidence=score, recommended_at=at))
    return module, spec, binding, world, data


def test_existing_threshold_partition_and_authorization_block_denied_actions():
    module, spec, binding, world, data = autonomous_fixture()
    assert validate_effects(spec, binding) == []
    skeletons = follow_up_skeletons(Packs(binding, spec), 'policy.policy_decision', data, world, KeyedRandom(73))
    decisions = [{**row['__preset'], 'policy_decision_id': f'decision-{i}',
                  'evaluated_at': row['__start'], '__start': row['__start'], '__end': None}
                 for i, row in enumerate(skeletons)]
    assert len(decisions) == len(data['ai.recommendation']) == 9
    by_rec = {row['remediation_recommendation_id']: row for row in decisions}
    assert len(by_rec) == len(decisions)
    for rec in data['ai.recommendation']:
        mode, score = rec['automation_policy_id'], rec['confidence']
        expected = ('deny', 'observation_only') if mode == 'observe' else (
            ('deny', 'confidence_below_threshold') if score < .8 else
            ('recommend', 'recommendation_only') if mode == 'recommend' else ('permit', 'execution_allowed'))
        decision = by_rec[rec['remediation_recommendation_id']]
        assert (decision['decision'], decision['reason_code']) == expected
        assert decision['evaluated_at'] >= rec['recommended_at']
    data['policy.policy_decision'] = decisions
    cfg = module.REPLACE_BEHAVIORS['automation.automation_action']
    actions = Behaviors(spec, {'behaviors': [cfg]}, None).build(cfg['table'], data, world, KeyedRandom(73))
    assert {action['__parent']['remediation_recommendation_id'] for action in actions} == {'execute-0.8', 'execute-0.81'}
    assert all(action['__start'] >= by_rec[action['__parent']['remediation_recommendation_id']]['evaluated_at']
               for action in actions)


def test_sid_declares_variable_scenario_scores_and_preserves_confidence_copies():
    spec = json.loads((ROOT / 'examples/sid_telco_template/schema_spec.json').read_text())
    effects = [effect for effect in spec['generation']['binding']['effects']
               if effect['type'] == 'follow_up' and effect['to'] == 'ai.recommendation']
    assert len(effects) == 4
    assert all(effect['numeric_ranges'] == {'confidence': [.65, .95]} and 'preset' not in effect for effect in effects)
    behaviors = {item['table']: item for item in spec['generation']['binding']['behaviors']}
    assert behaviors['ai.model_inference']['source_paths']['confidence'] == 'confidence'
    assert behaviors['ai.prediction']['source_paths']['confidence'] == 'confidence'
    assert behaviors['policy.policy_rule']['preset']['minimum_confidence'] == .8
    module, *_ = autonomous_fixture()
    assert any('without a calibration claim' in column for entry in module.TABLES
               if entry[0] == 'ai.model_inference' for column in entry[2])
