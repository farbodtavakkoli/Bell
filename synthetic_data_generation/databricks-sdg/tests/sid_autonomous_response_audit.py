"""Independent audit of public SID response estimates and contextual trace fields.

The response coefficients are synthetic model decisions. No measured telemetry or
calibrated model accuracy is inferred by this audit.
"""
import hashlib
from math import isfinite


def audit_responses(data, seed=7):
    keys = {
        'intent.intent': 'network_intent_id', 'policy.policy': 'automation_policy_id',
        'policy.policy_rule': 'policy_rule_id', 'policy.policy_decision': 'policy_decision_id',
        'ai.recommendation': 'remediation_recommendation_id', 'ai.model_inference': 'model_inference_id',
        'ai.prediction': 'prediction_id', 'agentic.agent_task': 'agent_task_id',
        'knowledge.knowledge_object': 'knowledge_object_id', 'knowledge.knowledge_source': 'knowledge_source_id'}
    indexes = {name: {r[key]: r for r in data[name]} for name, key in keys.items()}

    def get(table, key):
        return indexes[table][key]

    def draw(*parts):
        payload = '|'.join(str(p) for p in (seed, *parts)).encode()
        return int.from_bytes(hashlib.blake2b(payload, digest_size=8).digest(), 'big') / 2 ** 64

    for inference in data['ai.model_inference']:
        rec = get('ai.recommendation', inference['remediation_recommendation_id'])
        policy = get('policy.policy', rec['automation_policy_id'])
        intent = get('intent.intent', policy['network_intent_id'])
        fixed, mobile = intent.get('access_node_id') is not None, intent.get('radio_cell_id') is not None
        assert fixed != mobile, 'An inference requires exactly one intent resource'
        factors = ({'rebalance_traffic': (.68, .86), 'restart_interface': (.80, .95)} if fixed else
                   {'rebalance_traffic': (.72, .90), 'restart_interface': (.82, .97)})
        low, high = factors[policy['allowed_action']]
        key = ('ai.model_inference', rec['remediation_recommendation_id'], 0, 0, 'predicted_utilization_pct')
        factor = low + (high - low) * draw(*key, 'response-factor')
        residual = -3 + 6 * draw(*key, 'response-residual')
        observed = inference['observed_utilization_pct']
        assert isfinite(observed) and 80 <= observed <= 99
        expected = round(min(100, max(0, float(observed) * factor + residual)), 4)
        assert inference['predicted_utilization_pct'] == expected, 'Response must use the simulated feature and declared action model'
        assert inference['confidence'] == rec['confidence']
    for prediction in data['ai.prediction']:
        inference = get('ai.model_inference', prediction['model_inference_id'])
        assert prediction['predicted_value'] == inference['predicted_utilization_pct']
        assert prediction['confidence'] == inference['confidence']
    audit_context(data)
    return {'inferences': len(data['ai.model_inference']), 'predictions': len(data['ai.prediction'])}


def audit_context(data):
    keys = {
        'intent.intent': 'network_intent_id', 'policy.policy': 'automation_policy_id',
        'policy.policy_rule': 'policy_rule_id', 'policy.policy_decision': 'policy_decision_id',
        'ai.recommendation': 'remediation_recommendation_id', 'ai.model_inference': 'model_inference_id',
        'ai.prediction': 'prediction_id', 'agentic.agent_task': 'agent_task_id',
        'knowledge.knowledge_object': 'knowledge_object_id', 'knowledge.knowledge_source': 'knowledge_source_id'}
    indexes = {name: {r[key]: r for r in data[name]} for name, key in keys.items()}

    def get(table, key):
        return indexes[table][key]

    for interaction in data['agentic.agent_interaction']:
        task = get('agentic.agent_task', interaction['agent_task_id'])
        inference = get('ai.model_inference', task['model_inference_id'])
        incident, identifier = task['network_incident_id'], task['model_inference_id']
        if interaction['interaction_type'] == 'tool_request':
            expected = f'Incident {incident}: request utilization_pct input feature for inference {identifier}.'
        else:
            assert interaction['interaction_type'] == 'tool_response'
            expected = (f"Incident {incident}: inference {identifier} used input utilization {inference['observed_utilization_pct']} "
                        f"percent and estimated {inference['predicted_utilization_pct']} percent after action, "
                        f"with confidence {inference['confidence']}.")
        assert interaction['content_summary'] == expected, 'Interaction text must describe its exact recorded inference'
        assert interaction['interacted_at'] >= task['created_at'] >= inference['inferred_at']
    for memory in data['agentic.agent_memory']:
        task = get('agentic.agent_task', memory['agent_task_id'])
        inference = get('ai.model_inference', task['model_inference_id'])
        rec = get('ai.recommendation', inference['remediation_recommendation_id'])
        obj = get('knowledge.knowledge_object', memory['knowledge_object_id'])
        source = get('knowledge.knowledge_source', obj['knowledge_source_id'])
        assert source['automation_policy_id'] == rec['automation_policy_id'] and obj['object_type'] == 'runbook'
        expected = (f"Incident {task['network_incident_id']}: retained runbook {obj['knowledge_object_id']}, "
                    f"object version {obj['version_number']}, source {source['knowledge_source_id']}, "
                    f"source version {source['source_version']}.")
        assert memory['memory_summary'] == expected, 'Memory must name the exact policy-scoped runbook and versions'
        assert memory['recorded_at'] >= task['created_at']
    for decision in data['agentic.agent_decision']:
        task = get('agentic.agent_task', decision['agent_task_id'])
        prediction = get('ai.prediction', decision['prediction_id'])
        inference = get('ai.model_inference', task['model_inference_id'])
        rec = get('ai.recommendation', inference['remediation_recommendation_id'])
        authority = get('policy.policy_decision', decision['policy_decision_id'])
        rule = get('policy.policy_rule', authority['policy_rule_id'])
        policy = get('policy.policy', rule['automation_policy_id'])
        assert prediction['model_inference_id'] == task['model_inference_id']
        assert authority['remediation_recommendation_id'] == rec['remediation_recommendation_id']
        assert authority['network_incident_id'] == task['network_incident_id'] == rec['network_incident_id']
        assert policy['automation_policy_id'] == rec['automation_policy_id']
        expected_result = ({'observe': ('deny', 'observation_only'), 'recommend': ('recommend', 'recommendation_only'),
                            'execute': ('permit', 'execution_allowed')}[policy['policy_mode']]
                           if policy['policy_mode'] == 'observe' or rec['confidence'] >= rule['minimum_confidence'] else
                           ('deny', 'confidence_below_threshold'))
        assert (authority['decision'], authority['reason_code']) == expected_result
        assert decision['decision_type'] == authority['decision']
        expected = (f"Incident {authority['network_incident_id']}: policy decision {authority['policy_decision_id']} "
                    f"is {authority['decision']}, reason {authority['reason_code']}. Confidence {rec['confidence']}. "
                    f"Required minimum {rule['minimum_confidence']}. Prediction {prediction['prediction_id']} "
                    f"estimates {prediction['predicted_value']} percent.")
        assert decision['reason_summary'] == expected, 'Decision text must name exact recorded authority and threshold'
        assert decision['decided_at'] >= authority['evaluated_at'] >= rec['recommended_at']
    return {'inferences': len(data['ai.model_inference']), 'predictions': len(data['ai.prediction']),
            'interactions': len(data['agentic.agent_interaction']), 'memories': len(data['agentic.agent_memory']),
            'decisions': len(data['agentic.agent_decision'])}
