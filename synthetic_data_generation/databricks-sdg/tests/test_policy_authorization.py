"""Incident-linked authorization and contextual follow-up values."""
from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import Decimal
import hashlib
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.behaviors import Behaviors, validate
from telco_synthetic_data_framework.effects import follow_up_skeletons, validate_effects
from telco_synthetic_data_framework.generate import KeyedRandom, World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.packs import Packs, draft_binding


ROOT = Path(__file__).resolve().parents[1]


def condition_fixture():
    spec = spec_from_ddl('''
        CREATE TABLE operator.rule (id STRING PRIMARY KEY, minimum DOUBLE, mode STRING);
        CREATE TABLE operator.evidence (id STRING PRIMARY KEY, rule STRING REFERENCES operator.rule(id),
            score DOUBLE, cause STRING);
        CREATE TABLE operator.decision (id STRING PRIMARY KEY, rule STRING NOT NULL REFERENCES operator.rule(id),
            evidence STRING NOT NULL REFERENCES operator.evidence(id), result STRING, summary STRING);
    ''', name='authorization-options')
    effect = {'type': 'follow_up', 'from': 'operator.evidence', 'to': 'operator.decision',
              'via': ['operator.evidence.rule'], 'share': 1, 'after_hours': [0, 0],
              'numeric_conditions': [{'source': 'score', 'operator': 'gte', 'parent': 'minimum'}],
              'text_templates': {'summary': {'template': 'Evidence {evidence}: {cause}. Mode {mode}.',
                    'source_paths': {'evidence': 'id', 'cause': 'cause'}, 'parent_paths': {'mode': 'mode'}}},
              'preset': {'result': 'permit'}}
    at = datetime(2026, 1, 10)
    data = {'operator.rule': [{'id': 'R', 'minimum': .8, 'mode': 'execute', '__start': at, '__end': None}],
            'operator.evidence': [{'id': 'E', 'rule': 'R', 'score': .8, 'cause': 'congestion', '__start': at, '__end': None}]}
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 1, 31), customers=1,
                  volumes={'operator.decision': {'per': 'operator.rule', 'mean': 0}})
    return spec, effect, data, world


@pytest.mark.parametrize('score,operator,expected', [(.8, 'gte', 1), (.79, 'gte', 0), (.79, 'lt', 1), (.8, 'lt', 0),
                                                   (Decimal('.80'), 'gte', 1), (None, 'gte', 0), (float('nan'), 'gte', 0), (True, 'gte', 0)])
def test_condition_threshold_is_inclusive_and_missing_values_fail_closed(score, operator, expected):
    spec, effect, data, world = condition_fixture()
    data['operator.evidence'][0]['score'] = score
    effect['numeric_conditions'][0]['operator'] = operator
    assert not validate_effects(spec, {'effects': [effect]})
    before = deepcopy(data)
    rows = follow_up_skeletons(Packs({'effects': [effect]}, spec), 'operator.decision', data, world, KeyedRandom(7))
    assert len(rows) == expected
    if rows:
        assert rows[0]['__preset']['summary'] == 'Evidence E: congestion. Mode execute.'
        assert rows[0]['__preset']['evidence'] == 'E'
    if score is not None and score == score:
        assert data == before


def test_contextual_templates_skip_missing_context_and_do_not_change_keyed_identity():
    spec, effect, data, world = condition_fixture()
    packs = lambda: Packs({'effects': [effect]}, spec)
    first = follow_up_skeletons(packs(), 'operator.decision', data, world, KeyedRandom(7))
    del effect['text_templates']
    plain = follow_up_skeletons(packs(), 'operator.decision', data, world, KeyedRandom(7))
    assert first[0]['__i'] == plain[0]['__i'] and first[0]['__start'] == plain[0]['__start']
    assert first[0]['__parent'] is plain[0]['__parent']
    effect['text_templates'] = {'summary': {'template': '{cause}', 'source_paths': {'cause': 'cause'}}}
    data['operator.evidence'][0]['cause'] = None
    assert not follow_up_skeletons(packs(), 'operator.decision', data, world, KeyedRandom(7))


@pytest.mark.parametrize('change', [
    {'numeric_conditions': None}, {'numeric_conditions': [{'source': 'cause', 'operator': 'gte', 'parent': 'minimum'}]},
    {'numeric_conditions': [{'source': 'score', 'operator': 'unknown', 'parent': 'minimum'}]},
    {'numeric_conditions': [{'source': 'score', 'operator': ['gte'], 'parent': 'minimum'}]},
    {'text_templates': []}, {'text_templates': {'id': {'template': 'unrelated'}}},
    {'text_templates': {'summary': {'template': '{id.__class__}', 'source_paths': {'id': 'id'}}}},
    {'text_templates': {'summary': {'template': '{id!r}', 'source_paths': {'id': 'id'}}}},
    {'text_templates': {'summary': {'template': '{id}', 'source_paths': {'id': 'missing'}}}},
    {'text_templates': {'summary': {'template': '{unknown}', 'source_paths': {'id': 'id'}}}},
])
def test_invalid_followup_value_configuration_is_rejected(change):
    spec, effect, _, _ = condition_fixture()
    effect.update(change)
    assert validate_effects(spec, {'effects': [effect]})


def execution_fixture():
    spec = spec_from_ddl('''
        CREATE TABLE operator.proposal (id STRING PRIMARY KEY, mode STRING, action STRING, proposed_at TIMESTAMP);
        CREATE TABLE operator.authority (id STRING PRIMARY KEY, proposal STRING REFERENCES operator.proposal(id),
            outcome STRING, evaluated_at TIMESTAMP);
        CREATE TABLE operator.execution (id STRING PRIMARY KEY, proposal STRING NOT NULL REFERENCES operator.proposal(id),
            operation STRING, status STRING, executed_at TIMESTAMP);
    ''', name='mapped-authority')
    cfg = {'kind': 'executions', 'table': 'operator.execution', 'parent': 'operator.proposal',
           'needs': ['operator.proposal', 'operator.authority'], 'fields': {'action': 'operation', 'state': 'status', 'time': 'executed_at'},
           'mode_path': 'mode', 'action_path': 'action', 'failure_share': 0,
           'authorization': {'table': 'operator.authority', 'reference': 'proposal', 'decision': 'outcome',
                             'permit_value': 'permit', 'time': 'evaluated_at'}}
    at = datetime(2026, 1, 10)
    data = {'operator.proposal': [{'id': 'P', 'mode': 'execute', 'action': 'rebalance', '__start': at, '__end': None}],
            'operator.authority': [{'id': 'D', 'proposal': 'P', 'outcome': 'permit', 'evaluated_at': at + timedelta(minutes=12)}]}
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 1, 31), customers=1, volumes={})
    return spec, cfg, data, world


def test_execution_requires_exact_permit_and_follows_its_evaluation_time():
    spec, cfg, data, world = execution_fixture()
    assert not validate(spec, {'behaviors': [cfg]})
    rows = Behaviors(spec, {'behaviors': [cfg]}, None).build(cfg['table'], data, world, KeyedRandom(7))
    assert len(rows) == 1 and rows[0]['__start'] == datetime(2026, 1, 10, 0, 12)
    assert rows[0]['__parent'] is data['operator.proposal'][0]


@pytest.mark.parametrize('case', ['deny', 'recommend', 'missing', 'unrelated', 'duplicate', 'observe', 'advice_mode', 'old', 'late'])
def test_unauthorized_or_ambiguous_execution_fails_closed(case):
    spec, cfg, data, world = execution_fixture()
    if case in {'deny', 'recommend'}: data['operator.authority'][0]['outcome'] = case
    if case == 'missing': data['operator.authority'] = []
    if case == 'unrelated': data['operator.authority'][0]['proposal'] = 'OTHER'
    if case == 'duplicate': data['operator.authority'].append(dict(data['operator.authority'][0]))
    if case in {'observe', 'advice_mode'}: data['operator.proposal'][0]['mode'] = 'observe' if case == 'observe' else 'recommend'
    if case == 'old': data['operator.authority'][0]['evaluated_at'] = datetime(2026, 1, 9)
    if case == 'late': data['operator.authority'][0]['evaluated_at'] = datetime(2026, 2, 1)
    assert not Behaviors(spec, {'behaviors': [cfg]}, None).build(cfg['table'], data, world, KeyedRandom(7))


@pytest.mark.parametrize('change', [{'table': 'missing'}, {'table': []}, {'reference': []}, {'reference': 'outcome'}, {'time': 'outcome'}, {'permit_value': ''}])
def test_invalid_authorization_mapping_fails_validation(change):
    spec, cfg, _, _ = execution_fixture()
    cfg['authorization'].update(change)
    assert validate(spec, {'behaviors': [cfg]})


def test_omitting_authorization_retains_the_existing_execution_mode_behavior():
    spec, cfg, data, world = execution_fixture()
    del cfg['authorization']
    data['operator.authority'] = []
    rows = Behaviors(spec, {'behaviors': [cfg]}, None).build(cfg['table'], data, world, KeyedRandom(7))
    assert len(rows) == 1 and rows[0]['__start'] == datetime(2026, 1, 10, 0, 6)


def test_reference_recipe_retains_original_effect_positions_and_uses_recorded_authority():
    new = json.loads((ROOT / 'examples/sid_telco_template/schema_spec.json').read_text())
    current = new['generation']['binding']['effects']
    # The original 55 keyed effect positions form a compatibility contract.
    structure = [(e.get('type'), e.get('from'), e.get('to'), e.get('table')) for e in current[:55]]
    assert hashlib.sha256(json.dumps(structure, sort_keys=True).encode()).hexdigest() == '914d58eea08cc4b8393ce06c63624cc130a5e09d712fdf3cb760f7dc9288990f'
    action = next(c for c in new['generation']['binding']['behaviors'] if c['table'] == 'automation.automation_action')
    assert action['authorization']['table'] == 'policy.policy_decision'
    assert not validate(new, draft_binding(new))


def native_autonomous_fixture(technology='fixed', confidence=.9, action='rebalance_traffic'):
    from test_mapped_records import load_autonomous
    module = load_autonomous()
    full = json.loads((ROOT / 'examples/sid_telco_template/schema_spec.json').read_text())
    roots = spec_from_ddl('''
        CREATE TABLE network.access_node (access_node_id STRING NOT NULL PRIMARY KEY);
        CREATE TABLE network.radio_cell (radio_cell_id STRING NOT NULL PRIMARY KEY);
        CREATE TABLE operations.incident (network_incident_id STRING NOT NULL PRIMARY KEY,
            root_cause_category STRING NOT NULL, started_at TIMESTAMP NOT NULL, resolved_at TIMESTAMP);
        CREATE TABLE operations.alarm (resource_alarm_id STRING NOT NULL PRIMARY KEY,
            network_incident_id STRING NOT NULL REFERENCES operations.incident(network_incident_id),
            access_node_id STRING REFERENCES network.access_node(access_node_id),
            radio_cell_id STRING REFERENCES network.radio_cell(radio_cell_id),
            alarm_type STRING NOT NULL, raised_at TIMESTAMP NOT NULL, cleared_at TIMESTAMP);
    ''', name='incident-authority-fixture')
    for table in roots['tables']:
        for column in table['columns']:
            if column['name'] == 'root_cause_category':column.update(allowed_values=['congestion', 'equipment_failure'])
            if column['name'] in {'started_at', 'raised_at'}:column['role'] = 'event_time'
            if column['name'] in {'resolved_at', 'cleared_at'}:column['role'] = 'end_time'
    spec = {**roots, 'tables': roots['tables'] + [deepcopy(t) for t in full['tables'] if t['name'] in module.EXACT_TABLES]}
    behaviors = deepcopy(module.BEHAVIORS)
    behaviors.append(module._record('policy.policy', 'intent.intent', lifetime='inherit',
        preset={'allowed_action': action},
        variants=[{'policy_mode': mode, 'policy_name': mode + ' congestion policy'} for mode in ['observe', 'recommend', 'execute']]))
    active, inactive = ('access_node_id', 'radio_cell_id') if technology == 'fixed' else ('radio_cell_id', 'access_node_id')
    parent = 'network.access_node' if technology == 'fixed' else 'network.radio_cell'
    behaviors.append(module._record('operations.alarm', 'operations.incident', lifetime='inherit',
        preset={inactive: None, 'alarm_type': 'quality_of_service_alarm'},
        choices={active: module._choice(parent, {})}))
    behaviors += [deepcopy(module.REPLACE_BEHAVIORS['automation.automation_action']),
                  deepcopy(next(b for b in full['generation']['binding']['behaviors'] if b['table'] == 'intent.intent_outcome'))]
    next(b for b in behaviors if b['table'] == 'automation.automation_action')['failure_share'] = .5
    effects = deepcopy([e for e in full['generation']['binding']['effects'] if
                        (e.get('from') == 'operations.alarm' and e.get('to') == 'ai.recommendation') or
                        e.get('to') == 'policy.policy_decision'])
    for effect in effects:
        effect['share'] = 1
        if effect.get('to') == 'ai.recommendation':effect['numeric_ranges']['confidence'] = [confidence, confidence]
    binding = {'concepts': {}, 'behaviors': behaviors, 'effects': effects}
    volumes = {name: {'rows': 0} for name in (t['name'] for t in spec['tables'])}
    volumes.update({'network.access_node': {'rows': 2}, 'network.radio_cell': {'rows': 2},
                    'operations.incident': {'rows': 12}, 'ai.recommendation': {'per': 'policy.policy', 'mean': 0},
                    'policy.policy_decision': {'per': 'policy.policy_rule', 'mean': 0}})
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1, volumes=volumes)
    assert not validate(spec, binding)
    assert not validate_effects(spec, binding)
    return spec, binding, world, generate(spec, world, binding)


@pytest.mark.parametrize('technology', ['fixed', 'mobile'])
def test_native_incident_authority_fixture_has_no_orphan_denials(technology):
    spec, binding, world, data = native_autonomous_fixture(technology)
    recommendations = {r['remediation_recommendation_id']: r for r in data['ai.recommendation']}
    decisions = {r['policy_decision_id']: r for r in data['policy.policy_decision']}
    assert recommendations and data['policy.policy_exception'] and data['automation.automation_action']
    assert len(recommendations) == len(decisions)
    for exception in data['policy.policy_exception']:
        decision = decisions[exception['policy_decision_id']]
        rec = recommendations[decision['remediation_recommendation_id']]
        assert decision['decision'] == 'deny' and decision['network_incident_id'] == rec['network_incident_id']
        assert exception['raised_at'] > decision['evaluated_at'] >= rec['recommended_at']
    assert all('recommendation_summary-' not in row['recommendation_summary'] for row in recommendations.values())


@pytest.mark.parametrize('confidence,actions', [(.799, 0), (.8, 12)])
def test_native_confidence_gate_denies_below_threshold_and_permits_at_boundary(confidence, actions):
    _, _, _, data = native_autonomous_fixture(confidence=confidence)
    assert len(data['automation.automation_action']) == actions
    denials = [d for d in data['policy.policy_decision'] if d['decision'] == 'deny']
    assert len(data['policy.policy_exception']) == len(denials)
    assert sum(d['reason_code'] == 'confidence_below_threshold' for d in denials) == (24 if actions == 0 else 0)
