"""Public-output regressions for the canonical autonomous recipe."""
from copy import deepcopy
import re

import pytest

from telco_synthetic_data_framework.generate import generate, public_rows
from sid_autonomous_response_audit import audit_responses
from test_policy_authorization import native_autonomous_fixture


def public(data):
    return {name: public_rows(rows) for name, rows in data.items()}


@pytest.mark.parametrize('technology', ['fixed', 'mobile'])
@pytest.mark.parametrize('action', ['rebalance_traffic', 'restart_interface'])
def test_native_public_response_and_trace_audit(technology, action):
    spec, binding, world, data = native_autonomous_fixture(technology, action=action)
    assert audit_responses(public(data), seed=world.seed)['inferences'] == 36
    assert data == generate(spec, world, binding)
    autonomous = ('intent.', 'policy.', 'automation.', 'ai.', 'agentic.', 'knowledge.')
    assert not [(name, field, value) for name, rows in public(data).items() if name.startswith(autonomous)
                for row in rows for field, value in row.items()
                if isinstance(value, str) and re.search(r'(scenario|baseline|counterfactual|simulat|synthetic)', value, re.I)]


@pytest.mark.parametrize('technology', ['fixed', 'mobile'])
def test_changing_only_the_intent_goal_does_not_change_inference_or_prediction(technology):
    spec, binding, world, data = native_autonomous_fixture(technology)
    cfg = next(c for c in binding['behaviors'] if c['table'] == 'intent.intent')
    cfg['numeric_ranges']['target_utilization_pct'] = [30, 30]
    changed = generate(spec, world, binding)
    assert all(r['target_utilization_pct'] == 30 for r in changed['intent.intent'])
    assert data['ai.model_inference'] == changed['ai.model_inference']
    assert data['ai.prediction'] == changed['ai.prediction']
    assert audit_responses(public(changed), seed=world.seed)['inferences'] == 36


@pytest.mark.parametrize('corruption', [
    'estimate', 'prediction', 'request', 'response', 'memory', 'memory_reference',
    'decision', 'authority_reference', 'authority_reason', 'threshold',
])
def test_public_audit_rejects_corrupted_response_or_context(corruption):
    _, _, world, native = native_autonomous_fixture()
    data = deepcopy(public(native))
    audit_responses(data, seed=world.seed)
    if corruption == 'estimate':
        data['ai.model_inference'][0]['predicted_utilization_pct'] += .01
    elif corruption == 'prediction':
        data['ai.prediction'][0]['predicted_value'] += .01
    elif corruption in {'request', 'response'}:
        row = next(r for r in data['agentic.agent_interaction'] if r['interaction_type'] == 'tool_' + corruption)
        row['content_summary'] += ' unrelated'
    elif corruption == 'memory':
        data['agentic.agent_memory'][0]['memory_summary'] += ' unrelated'
    elif corruption == 'memory_reference':
        data['agentic.agent_memory'][0]['knowledge_object_id'] = data['agentic.agent_memory'][-1]['knowledge_object_id']
    elif corruption == 'decision':
        data['agentic.agent_decision'][0]['reason_summary'] += ' unrelated'
    elif corruption == 'authority_reference':
        data['agentic.agent_decision'][0]['policy_decision_id'] = data['agentic.agent_decision'][-1]['policy_decision_id']
    elif corruption == 'authority_reason':
        row = data['policy.policy_decision'][0]
        row['reason_code'] = 'observation_only' if row['reason_code'] != 'observation_only' else 'execution_allowed'
    elif corruption == 'threshold':
        data['policy.policy_rule'][0]['minimum_confidence'] += .001
    with pytest.raises(AssertionError):
        audit_responses(data, seed=world.seed)
