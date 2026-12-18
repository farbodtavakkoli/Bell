"""Intent, policy, AI, agent and knowledge records for simulated network operations.

Operational incidents remain the source of recommendations. Model evidence,
policy authority, agent traces, actions and measured outcomes retain explicit
links, including unsuccessful actions and escalations.
"""
import re

VALIDITY = [
    'valid_from TIMESTAMP nn | Beginning of the effective interval',
    'valid_to TIMESTAMP | End of the effective interval, empty while current',
]

COLUMNS = {
    'intent.intent': [
        'radio_cell_id STRING -> network.radio_cell | Managed mobile cell, empty for fixed-access intents',
        'intent_name STRING nn | Operator objective name',
        'intent_status STRING nn in(active,retired) | Lifecycle state of the objective',
    ],
    'policy.policy': ['policy_name STRING nn | Name of the operator authorization policy'],
    'ai.recommendation': ['recommendation_summary STRING nn | Explanation of the proposed network action'],
    'automation.automation_action': [
        'action_scope STRING nn in(network_element) | Network element scope of the recorded action',
    ],
}

COLUMN_OVERRIDES = {
    'intent.intent': {'access_node_id': 'access_node_id STRING -> network.access_node | Managed fixed-access node, empty for mobile intents'},
}
TABLE_DESCRIPTIONS = {'intent.intent': 'Optional desired network outcome attached to one fixed-access node or mobile radio cell.'}
TABLE_CHECKS = {name: [
    ('one_network_target', '(access_node_id is not null and radio_cell_id is null) or (access_node_id is null and radio_cell_id is not null)')]
    for name in ('intent.intent', 'intent.intent_target')}

TABLES = [
    ('intent.intent_target', 'Network element to which an operator intent applies.', [
        'intent_target_id STRING nn | Intent target identifier',
        'network_intent_id STRING nn -> intent.intent | Parent operator intent',
        'access_node_id STRING -> network.access_node | Managed fixed-access node, empty for mobile targets',
        'radio_cell_id STRING -> network.radio_cell | Managed mobile cell, empty for fixed-access targets',
        'target_type STRING nn in(network_element) | Type of managed target', *VALIDITY]),
    ('intent.intent_goal', 'Measurable utilization objective for an intent target.', [
        'intent_goal_id STRING nn | Goal identifier',
        'intent_target_id STRING nn -> intent.intent_target | Target measured by this goal',
        'metric_name STRING nn in(utilization_pct) | Metric used to judge the goal',
        'comparison_operator STRING nn in(lte) | Goal succeeds at or below the threshold',
        'target_value DOUBLE nn range(0,100) | Utilization threshold copied from the intent', *VALIDITY]),
    ('intent.intent_constraint', 'Safety boundary that limits how an intent goal can be pursued.', [
        'intent_constraint_id STRING nn | Constraint identifier',
        'intent_goal_id STRING nn -> intent.intent_goal | Goal constrained',
        'constraint_type STRING nn in(action_duration_limit) | Safety boundary',
        'maximum_seconds INT nn range(1,3600) | Maximum expected action duration',
        'requires_policy_authorization BOOLEAN nn | Whether policy approval is required', *VALIDITY]),
    ('intent.intent_execution', 'Execution of an intent goal through a recorded simulated action.', [
        'intent_execution_id STRING nn | Intent execution identifier',
        'remediation_execution_id STRING nn -> automation.automation_action | Action implementing the goal',
        'network_intent_id STRING nn -> intent.intent | Intent being pursued',
        'intent_goal_id STRING nn -> intent.intent_goal | Goal evaluated by the execution',
        'execution_state STRING nn in(succeeded,failed) | State copied from the actual action record',
        'started_at TIMESTAMP nn | Time the simulated action began']),
    ('policy.policy_rule', 'Executable authorization condition within an operator policy.', [
        'policy_rule_id STRING nn | Policy rule identifier',
        'automation_policy_id STRING nn -> policy.policy | Policy that owns this rule',
        'rule_type STRING nn in(automation_authorization) | Authorization condition',
        'allowed_action STRING nn in(rebalance_traffic,restart_interface) | Action permitted by the policy',
        'minimum_confidence DOUBLE nn range(0,1) | Minimum recommendation confidence',
        'rule_priority INT nn range(1,100) | Deterministic rule precedence', *VALIDITY]),
    ('policy.policy_decision', 'Recorded authorization evaluation of a policy rule.', [
        'policy_decision_id STRING nn | Decision identifier',
        'policy_rule_id STRING nn -> policy.policy_rule | Evaluated rule',
        'remediation_recommendation_id STRING nn -> ai.recommendation | Exact incident-scoped recommendation being authorized',
        'network_incident_id STRING nn -> operations.incident | Same incident as the evaluated recommendation',
        'decision STRING nn in(permit,recommend,deny) | Mode-specific authorization result',
        'reason_code STRING nn in(execution_allowed,recommendation_only,observation_only,confidence_below_threshold) | Policy reason',
        'evaluated_at TIMESTAMP nn | When the authorization was evaluated']),
    ('policy.policy_exception', 'Denied automatic execution retained as a policy exception for review.', [
        'policy_exception_id STRING nn | Exception identifier',
        'policy_decision_id STRING nn -> policy.policy_decision | Denied decision',
        'exception_type STRING nn in(automatic_execution_disabled) | Reason an action cannot run automatically',
        'exception_state STRING nn in(open) | Review state',
        'raised_at TIMESTAMP nn | Time the exception was recorded']),
    ('automation.automation_workflow', 'Versioned simulated network remediation workflow governed by policy.', [
        'automation_workflow_id STRING nn | Workflow identifier',
        'automation_policy_id STRING nn -> policy.policy | Governing authorization policy',
        'workflow_name STRING nn | Workflow name',
        'workflow_version STRING nn | Published workflow version',
        'workflow_state STRING nn in(active) | Workflow lifecycle state', *VALIDITY]),
    ('automation.closed_loop', 'Measured closure or escalation of an intent remediation cycle.', [
        'closed_loop_id STRING nn | Closed-loop instance identifier',
        'remediation_outcome_id STRING nn -> intent.intent_outcome | Observed result of the action',
        'automation_workflow_id STRING nn -> automation.automation_workflow | Workflow used',
        'loop_state STRING nn in(closed,escalated) | Whether the measured intent target was achieved',
        'objective_met BOOLEAN nn | Result copied from the measured outcome',
        'completed_at TIMESTAMP nn | Time the loop result became available']),
    ('automation.decision_record', 'Policy and intent execution evidence for a simulated automation action.', [
        'decision_record_id STRING nn | Automation decision identifier',
        'remediation_execution_id STRING nn -> automation.automation_action | Action whose authority is recorded',
        'policy_decision_id STRING nn -> policy.policy_decision | Authorizing policy decision',
        'intent_execution_id STRING nn -> intent.intent_execution | Execution context for the same action',
        'decision STRING nn in(permit) | Recorded action authority',
        'decided_at TIMESTAMP nn | Time the action was initiated']),
    ('ai.model', 'Registered synthetic model used to assess network remediation recommendations.', [
        'model_id STRING nn | Registered model identifier',
        'automation_policy_id STRING nn -> policy.policy | Policy context in which the model is used',
        'model_name STRING nn | Model name',
        'model_type STRING nn in(regression) | Model family',
        'prediction_target STRING nn in(utilization_pct) | Metric estimated by the model', *VALIDITY]),
    ('ai.model_version', 'Effective production version of a registered network model.', [
        'model_version_id STRING nn | Model version identifier',
        'model_id STRING nn -> ai.model | Registered model',
        'version_number INT nn range(1,1000) | Published version number',
        'deployment_state STRING nn in(production) | Deployment state',
        'artifact_uri STRING nn | Synthetic artifact location', *VALIDITY]),
    ('ai.feature', 'Feature definition required by a model version.', [
        'feature_id STRING nn | Feature definition identifier',
        'model_version_id STRING nn -> ai.model_version | Model version consuming the feature',
        'feature_name STRING nn in(utilization_pct) | Network measurement supplied to inference',
        'feature_type STRING nn in(double) | Feature value type',
        'unit_of_measure STRING nn in(percent) | Measurement unit',
        'required_feature BOOLEAN nn | Whether inference requires this feature', *VALIDITY]),
    ('ai.model_inference', 'Incident-scoped model inference with version and observed feature evidence.', [
        'model_inference_id STRING nn | Inference identifier',
        'remediation_recommendation_id STRING nn -> ai.recommendation | Recommendation assessed by this inference',
        'model_version_id STRING nn -> ai.model_version | Version active for the applicable policy',
        'network_incident_id STRING nn -> operations.incident | Operational incident being assessed',
        'observed_utilization_pct DOUBLE nn range(0,100) | Simulated pre-action utilization feature, independently sampled without telemetry provenance',
        'predicted_utilization_pct DOUBLE nn range(0,100) | Bounded synthetic action response estimated from the simulated utilization feature',
        'confidence DOUBLE nn range(0,1) | Synthetic recommendation confidence retained without a calibration claim',
        'inference_state STRING nn in(completed) | Inference execution state',
        'latency_ms INT nn range(1,100000) | Simulated model response time',
        'inferred_at TIMESTAMP nn | Time the recommendation was assessed']),
    ('ai.prediction', 'Structured utilization prediction emitted by one recorded model inference.', [
        'prediction_id STRING nn | Prediction identifier',
        'model_inference_id STRING nn -> ai.model_inference | Inference that produced this prediction',
        'metric_name STRING nn in(utilization_pct) | Predicted metric',
        'predicted_value DOUBLE nn range(0,100) | Prediction copied from the inference output',
        'confidence DOUBLE nn range(0,1) | Confidence copied from the inference',
        'predicted_at TIMESTAMP nn | Time the prediction became available']),
    ('agentic.agent', 'Simulated remediation or supervisory agent assigned to a governed workflow.', [
        'agent_id STRING nn | Agent identifier',
        'automation_workflow_id STRING nn -> automation.automation_workflow | Workflow in which the agent operates',
        'agent_name STRING nn | Agent display name',
        'agent_type STRING nn in(remediator,supervisor) | Distinct operational role',
        'agent_state STRING nn in(active) | Agent lifecycle state', *VALIDITY]),
    ('agentic.agent_role', 'Effective operational role and authority of a simulated agent.', [
        'agent_role_id STRING nn | Role assignment identifier',
        'agent_id STRING nn -> agentic.agent | Agent assigned to the role',
        'role_name STRING nn in(remediator,supervisor) | Role copied from the assigned agent',
        'permission_scope STRING nn in(policy_governed_network_operations) | Scope of policy-governed operational authority', *VALIDITY]),
    ('agentic.agent_task', 'Incident assessment task connected to a specific inference and responsible agent.', [
        'agent_task_id STRING nn | Task identifier',
        'model_inference_id STRING nn -> ai.model_inference | Inference examined by the agent',
        'agent_id STRING nn -> agentic.agent | Remediation agent for the same workflow policy',
        'network_incident_id STRING nn -> operations.incident | Same incident as the inference',
        'task_type STRING nn in(assess_incident) | Work performed by the agent',
        'task_state STRING nn in(completed) | Assessment completion state',
        'created_at TIMESTAMP nn | Time the inference was assigned for assessment']),
    ('agentic.agent_memory', 'Runbook evidence retained in an agent task context.', [
        'agent_memory_id STRING nn | Memory record identifier',
        'agent_task_id STRING nn -> agentic.agent_task | Task retaining the context',
        'knowledge_object_id STRING nn -> knowledge.knowledge_object | Applicable policy runbook retrieved by the task',
        'memory_type STRING nn in(retrieved_runbook) | Kind of recorded context',
        'memory_summary STRING nn | Short description of the retained evidence',
        'recorded_at TIMESTAMP nn | Time the task context was recorded']),
    ('agentic.agent_interaction', 'Request and response trace retained for one agent assessment task.', [
        'agent_interaction_id STRING nn | Interaction identifier',
        'agent_task_id STRING nn -> agentic.agent_task | Task producing the interaction',
        'interaction_type STRING nn in(tool_request,tool_response) | Trace stage',
        'tool_name STRING nn in(network_evidence_lookup) | Simulated evidence tool',
        'interaction_state STRING nn in(completed) | Recorded call state',
        'content_summary STRING nn | Synthetic trace description',
        'interacted_at TIMESTAMP nn | Trace event time']),
    ('agentic.agent_decision', 'Explainable agent assessment linked to model prediction and policy authority.', [
        'agent_decision_id STRING nn | Agent decision identifier',
        'agent_task_id STRING nn -> agentic.agent_task | Assessment task',
        'prediction_id STRING nn -> ai.prediction | Prediction from the same model inference',
        'policy_decision_id STRING nn -> policy.policy_decision | Decision for the same authorization policy',
        'decision_type STRING nn in(permit,recommend,deny) | Exact authorization result from the recorded policy decision',
        'reason_summary STRING nn | Explanation linking evidence to the applicable policy',
        'decided_at TIMESTAMP nn | Time the assessment decision was recorded']),
    ('agentic.agent_handover', 'Failed simulated action escalated from its remediation agent to its supervisor.', [
        'agent_handover_id STRING nn | Handover identifier',
        'remediation_execution_id STRING nn -> automation.automation_action | Failed action requiring review',
        'agent_task_id STRING nn -> agentic.agent_task | Assessment task for the same recommendation',
        'from_agent_id STRING nn -> agentic.agent | Remediation agent handing over',
        'to_agent_id STRING nn -> agentic.agent | Distinct supervisory agent receiving the handover',
        'handover_reason STRING nn in(action_failed) | Reason for escalation',
        'handover_state STRING nn in(accepted) | Supervisory receipt state',
        'handed_over_at TIMESTAMP nn | Time the failure was escalated']),
    ('knowledge.knowledge_source', 'Effective operator-authored source for synthetic remediation runbooks.', [
        'knowledge_source_id STRING nn | Knowledge source identifier',
        'automation_policy_id STRING nn -> policy.policy | Policy documented by the source',
        'source_type STRING nn in(operator_runbook) | Origin of the operational guidance',
        'source_uri STRING nn | Synthetic source location',
        'source_version STRING nn | Published source version', *VALIDITY]),
    ('knowledge.knowledge_object', 'Versioned runbook or policy guide extracted from an identified knowledge source.', [
        'knowledge_object_id STRING nn | Knowledge object identifier',
        'knowledge_source_id STRING nn -> knowledge.knowledge_source | Source and policy provenance',
        'object_type STRING nn in(runbook,policy_guide) | Type of operational knowledge',
        'title STRING nn | Knowledge object title',
        'content_text STRING nn | Synthetic operational guidance',
        'version_number INT nn range(1,1000) | Knowledge object version', *VALIDITY]),
    ('knowledge.knowledge_relationship', 'Explicit relationship from a remediation runbook to its policy guide.', [
        'knowledge_relationship_id STRING nn | Knowledge relationship identifier',
        'source_knowledge_object_id STRING nn -> knowledge.knowledge_object | Runbook that cites the guide',
        'target_knowledge_object_id STRING nn -> knowledge.knowledge_object | Distinct guide from the same source',
        'relationship_type STRING nn in(governed_by) | Meaning of the knowledge relationship', *VALIDITY]),
    ('knowledge.knowledge_evidence', 'Runbook evidence supporting an incident-scoped model assessment.', [
        'knowledge_evidence_id STRING nn | Evidence identifier',
        'model_inference_id STRING nn -> ai.model_inference | Model assessment supported by the evidence',
        'knowledge_object_id STRING nn -> knowledge.knowledge_object | Runbook applicable to the same policy',
        'network_incident_id STRING nn -> operations.incident | Same incident examined by the inference',
        'evidence_type STRING nn in(runbook_citation) | Evidence class',
        'relevance_score DOUBLE nn range(0,1) | Synthetic evidence relevance',
        'captured_at TIMESTAMP nn | Time the evidence was attached']),
]


def _choice(table, match, where=None):
    return {'table': table, 'match': match, 'where': where or {}, 'required': True}


def _record(table, parent, *, sources=None, preset=None, choices=None, lifetime='event', **options):
    choices = choices or {}
    return {'kind': 'records', 'table': table, 'parent': parent, 'fields': {},
            'needs': sorted({parent, *(c['table'] for c in choices.values())}),
            'lifetime': lifetime, 'source_paths': sources or {}, 'preset': preset or {},
            'reference_choices': choices, **options}


REC_POLICY = 'automation_policy_id'
ACTION_POLICY = 'remediation_recommendation_id.automation_policy_id'
INFERENCE_POLICY = 'remediation_recommendation_id.automation_policy_id'
TASK_POLICY = 'model_inference_id.' + INFERENCE_POLICY
OUTCOME_POLICY = 'remediation_execution_id.' + ACTION_POLICY

BEHAVIORS = [
    _record('intent.intent', 'network.access_node', lifetime='inherit',
            parent_column='access_node_id', preset={'radio_cell_id': None, 'objective': 'reduce_congestion'},
            numeric_ranges={'target_utilization_pct': [30, 80]},
            additional_inputs=[{'parent': 'network.radio_cell', 'parent_column': 'radio_cell_id',
                                'preset': {'access_node_id': None}}]),
    _record('intent.intent_target', 'intent.intent', lifetime='inherit',
            sources={'access_node_id': 'access_node_id', 'radio_cell_id': 'radio_cell_id'},
            preset={'target_type': 'network_element'}),
    _record('intent.intent_goal', 'intent.intent_target', lifetime='inherit',
            sources={'target_value': 'network_intent_id.target_utilization_pct'},
            preset={'metric_name': 'utilization_pct', 'comparison_operator': 'lte'}),
    _record('intent.intent_constraint', 'intent.intent_goal', lifetime='inherit',
            preset={'constraint_type': 'action_duration_limit', 'maximum_seconds': 900,
                    'requires_policy_authorization': True}),
    _record('policy.policy_rule', 'policy.policy', lifetime='inherit',
            sources={'allowed_action': 'allowed_action'},
            preset={'rule_type': 'automation_authorization', 'minimum_confidence': .8, 'rule_priority': 10}),
    _record('policy.policy_exception', 'policy.policy_decision', where={'decision': ['deny']},
            after_hours=[1 / 60, 1 / 60],
            preset={'exception_type': 'automatic_execution_disabled', 'exception_state': 'open'}),
    _record('automation.automation_workflow', 'policy.policy', lifetime='inherit',
            preset={'workflow_name': 'Network congestion remediation', 'workflow_version': '1.0',
                    'workflow_state': 'active'}),
    _record('ai.model', 'policy.policy', lifetime='inherit',
            preset={'model_name': 'Network utilization response', 'model_type': 'regression',
                    'prediction_target': 'utilization_pct'}),
    _record('ai.model_version', 'ai.model', lifetime='inherit',
            preset={'version_number': 1, 'deployment_state': 'production',
                    'artifact_uri': 'models:/network-utilization/1'}),
    _record('ai.feature', 'ai.model_version', lifetime='inherit',
            preset={'feature_name': 'utilization_pct', 'feature_type': 'double',
                    'unit_of_measure': 'percent', 'required_feature': True}),
    _record('agentic.agent', 'automation.automation_workflow', lifetime='inherit',
            preset={'agent_state': 'active'},
            variants=[{'agent_type': 'remediator', 'agent_name': 'Network remediation agent'},
                      {'agent_type': 'supervisor', 'agent_name': 'Network supervision agent'}]),
    _record('agentic.agent_role', 'agentic.agent', lifetime='inherit',
            sources={'role_name': 'agent_type'}, preset={'permission_scope': 'policy_governed_network_operations'}),
    _record('knowledge.knowledge_source', 'policy.policy', lifetime='inherit',
            preset={'source_type': 'operator_runbook', 'source_uri': 'urn:operator:runbook:network-remediation:1.0',
                    'source_version': '1.0'}),
    _record('knowledge.knowledge_object', 'knowledge.knowledge_source', lifetime='inherit',
            preset={'version_number': 1},
            variants=[{'object_type': 'runbook', 'title': 'Network utilization remediation',
                       'content_text': 'Assess incident telemetry, verify policy authority, execute only an authorized action, and measure the resulting utilization.'},
                      {'object_type': 'policy_guide', 'title': 'Remediation authorization guide',
                       'content_text': 'Observation mode forbids execution. Recommendation mode permits advice. Execution mode permits the policy action with recorded evidence.'}]),
    _record('knowledge.knowledge_relationship', 'knowledge.knowledge_object', lifetime='inherit',
            parent_column='source_knowledge_object_id', where={'object_type': ['runbook']},
            choices={'target_knowledge_object_id': _choice('knowledge.knowledge_object',
                      {'knowledge_source_id': 'knowledge_source_id'}, {'object_type': ['policy_guide']})},
            preset={'relationship_type': 'governed_by'}),
    _record('ai.model_inference', 'ai.recommendation',
            sources={'network_incident_id': 'network_incident_id', 'confidence': 'confidence'},
            choices={'model_version_id': _choice('ai.model_version',
                      {'model_id.automation_policy_id': REC_POLICY})},
            numeric_ranges={'observed_utilization_pct': [80, 99], 'latency_ms': [15, 200]},
            numeric_transforms={'predicted_utilization_pct': {
                'baseline': {'record_path': 'observed_utilization_pct'},
                'responses': [
                    {'where': {'automation_policy_id.allowed_action': [action],
                               'automation_policy_id.network_intent_id.' + empty_resource: [None]},
                     'factor': factor}
                    for empty_resource, factors in [
                        ('radio_cell_id', [('rebalance_traffic', [.68, .86]), ('restart_interface', [.80, .95])]),
                        ('access_node_id', [('rebalance_traffic', [.72, .90]), ('restart_interface', [.82, .97])])]
                    for action, factor in factors],
                'residual': [-3, 3], 'clip': [0, 100]}},
            preset={'inference_state': 'completed'}),
    _record('ai.prediction', 'ai.model_inference',
            sources={'predicted_value': 'predicted_utilization_pct', 'confidence': 'confidence'},
            preset={'metric_name': 'utilization_pct'}),
    _record('knowledge.knowledge_evidence', 'ai.model_inference',
            sources={'network_incident_id': 'network_incident_id'},
            choices={'knowledge_object_id': _choice('knowledge.knowledge_object',
                      {'knowledge_source_id.automation_policy_id': INFERENCE_POLICY}, {'object_type': ['runbook']})},
            numeric_ranges={'relevance_score': [.85, .99]}, preset={'evidence_type': 'runbook_citation'}),
    _record('agentic.agent_task', 'ai.model_inference',
            sources={'network_incident_id': 'network_incident_id'},
            choices={'agent_id': _choice('agentic.agent',
                      {'automation_workflow_id.automation_policy_id': INFERENCE_POLICY}, {'agent_type': ['remediator']})},
            preset={'task_type': 'assess_incident', 'task_state': 'completed'}),
    _record('agentic.agent_memory', 'agentic.agent_task',
            choices={'knowledge_object_id': _choice('knowledge.knowledge_object',
                      {'knowledge_source_id.automation_policy_id': TASK_POLICY}, {'object_type': ['runbook']})},
            preset={'memory_type': 'retrieved_runbook'},
            text_templates={'memory_summary': {
                'template': 'Incident {incident}: retained runbook {document}, object version {version}, source {source}, source version {source_version}.',
                'parent_paths': {'incident': 'network_incident_id'},
                'record_paths': {'document': 'knowledge_object_id', 'version': 'knowledge_object_id.version_number',
                                 'source': 'knowledge_object_id.knowledge_source_id',
                                 'source_version': 'knowledge_object_id.knowledge_source_id.source_version'}}}),
    _record('agentic.agent_interaction', 'agentic.agent_task',
            preset={'tool_name': 'network_evidence_lookup', 'interaction_state': 'completed'},
            variants=[{'interaction_type': 'tool_request'}, {'interaction_type': 'tool_response'}],
            text_templates={'content_summary': [
                {'where': {'interaction_type': ['tool_request']},
                 'template': 'Incident {incident}: request utilization_pct input feature for inference {inference}.',
                 'parent_paths': {'incident': 'network_incident_id', 'inference': 'model_inference_id'}},
                {'where': {'interaction_type': ['tool_response']},
                 'template': 'Incident {incident}: inference {inference} used input utilization {observed} percent and estimated {predicted} percent after action, with confidence {confidence}.',
                 'parent_paths': {'incident': 'network_incident_id', 'inference': 'model_inference_id',
                                  'observed': 'model_inference_id.observed_utilization_pct',
                                  'predicted': 'model_inference_id.predicted_utilization_pct',
                                  'confidence': 'model_inference_id.confidence'}}]}),
    _record('agentic.agent_decision', 'policy.policy_decision',
            sources={'decision_type': 'decision'},
            choices={'agent_task_id': _choice('agentic.agent_task',
                      {'model_inference_id.remediation_recommendation_id': 'remediation_recommendation_id'}),
                     'prediction_id': _choice('ai.prediction',
                      {'model_inference_id.remediation_recommendation_id': 'remediation_recommendation_id'})},
            text_templates={'reason_summary': {
                'template': 'Incident {incident}: policy decision {decision_id} is {decision}, reason {reason}. Confidence {confidence}. Required minimum {threshold}. Prediction {prediction} estimates {estimate} percent.',
                'parent_paths': {'incident': 'network_incident_id', 'decision_id': 'policy_decision_id',
                                 'decision': 'decision', 'reason': 'reason_code',
                                 'confidence': 'remediation_recommendation_id.confidence',
                                 'threshold': 'policy_rule_id.minimum_confidence'},
                'record_paths': {'prediction': 'prediction_id', 'estimate': 'prediction_id.predicted_value'}}}),
    _record('intent.intent_execution', 'automation.automation_action',
            sources={'network_intent_id': ACTION_POLICY + '.network_intent_id',
                     'execution_state': 'execution_status'},
            choices={'intent_goal_id': _choice('intent.intent_goal',
                      {'intent_target_id.network_intent_id': ACTION_POLICY + '.network_intent_id'})}),
    _record('automation.decision_record', 'automation.automation_action',
            choices={'policy_decision_id': _choice('policy.policy_decision',
                      {'policy_rule_id.automation_policy_id': ACTION_POLICY,
                       'remediation_recommendation_id': 'remediation_recommendation_id'}, {'decision': ['permit']}),
                     'intent_execution_id': _choice('intent.intent_execution',
                      {'remediation_execution_id': 'remediation_execution_id'})},
            preset={'decision': 'permit'}),
    _record('agentic.agent_handover', 'automation.automation_action', where={'execution_status': ['failed']},
            choices={'agent_task_id': _choice('agentic.agent_task',
                      {'model_inference_id.remediation_recommendation_id': 'remediation_recommendation_id'}),
                     'from_agent_id': _choice('agentic.agent',
                      {'automation_workflow_id.automation_policy_id': ACTION_POLICY}, {'agent_type': ['remediator']}),
                     'to_agent_id': _choice('agentic.agent',
                      {'automation_workflow_id.automation_policy_id': ACTION_POLICY}, {'agent_type': ['supervisor']})},
            preset={'handover_reason': 'action_failed', 'handover_state': 'accepted'}),
    _record('automation.closed_loop', 'intent.intent_outcome',
            sources={'objective_met': 'objective_met'},
            choices={'automation_workflow_id': _choice('automation.automation_workflow',
                      {'automation_policy_id': OUTCOME_POLICY})},
            preset={'loop_state': 'escalated'},
            rules=[{'where': {'objective_met': [True]}, 'preset': {'loop_state': 'closed'}}]),
]

BEHAVIORS[0]['needs'].append('network.radio_cell')

VOLUMES = {cfg['table']: {'per': cfg['parent'], 'mean': 0} for cfg in BEHAVIORS}
VOLUMES['policy.policy_decision'] = {'per': 'policy.policy_rule', 'mean': 0}
EFFECTS = [
    {'type': 'follow_up', 'from': 'operations.alarm', 'to': 'ai.recommendation',
     'via': ['operations.alarm.radio_cell_id', 'intent.intent.radio_cell_id', 'policy.policy.network_intent_id'],
     'share': .7, 'after_hours': [0, 0], 'source_active_hours': .1, 'numeric_ranges': {'confidence': [.65, .95]},
     'parent_where': {'policy_mode': ['recommend', 'execute']},
     'where': {'alarm_type': ['quality_of_service_alarm', 'processing_error_alarm']}},
] + [
    {'type': 'follow_up', 'from': 'ai.recommendation', 'to': 'policy.policy_decision',
     'via': ['ai.recommendation.automation_policy_id', 'policy.policy_rule.automation_policy_id'],
     'share': 1, 'after_hours': [0, 0], 'where': {'automation_policy_id.policy_mode': [mode]},
     'numeric_conditions': [{'source': 'confidence', 'operator': 'gte', 'parent': 'minimum_confidence'}],
     'preset': {'decision': decision, 'reason_code': reason}}
    for mode, decision, reason in [('execute', 'permit', 'execution_allowed'),
                                    ('recommend', 'recommend', 'recommendation_only')]
]


RECOMMENDATION_TEXT = {
    'recommendation_summary': {
        'template': 'Review {action} for incident {incident}. Recorded cause: {cause}. Policy mode: {mode}.',
        'source_paths': {'incident': 'network_incident_id', 'cause': 'network_incident_id.root_cause_category'},
        'parent_paths': {'action': 'allowed_action', 'mode': 'policy_mode'}}}
EFFECTS[0]['text_templates'] = RECOMMENDATION_TEXT
ADDITIONAL_EFFECTS = [
    {**EFFECTS[0], 'via': ['operations.alarm.access_node_id', 'intent.intent.access_node_id', 'policy.policy.network_intent_id'],
     'parent_where': {'policy_mode': ['observe']}},
    {**EFFECTS[0], 'parent_where': {'policy_mode': ['observe']}},
    {'type': 'follow_up', 'from': 'ai.recommendation', 'to': 'policy.policy_decision',
     'via': ['ai.recommendation.automation_policy_id', 'policy.policy_rule.automation_policy_id'],
     'share': 1, 'after_hours': [0, 0], 'where': {'automation_policy_id.policy_mode': ['observe']},
     'preset': {'decision': 'deny', 'reason_code': 'observation_only'}},
    {'type': 'follow_up', 'from': 'ai.recommendation', 'to': 'policy.policy_decision',
     'via': ['ai.recommendation.automation_policy_id', 'policy.policy_rule.automation_policy_id'],
     'share': 1, 'after_hours': [0, 0], 'where': {'automation_policy_id.policy_mode': ['recommend', 'execute']},
     'numeric_conditions': [{'source': 'confidence', 'operator': 'lt', 'parent': 'minimum_confidence'}],
     'preset': {'decision': 'deny', 'reason_code': 'confidence_below_threshold'}},
]
REPLACE_BEHAVIORS = {
    'automation.automation_action': {
        'kind': 'executions', 'table': 'automation.automation_action', 'parent': 'ai.recommendation',
        'needs': ['ai.recommendation', 'policy.policy_decision'],
        'fields': {'action': 'action_type', 'state': 'execution_status', 'time': 'executed_at'},
        'mode_path': 'automation_policy_id.policy_mode', 'action_path': 'automation_policy_id.allowed_action',
        'failure_share': .15,
        'authorization': {'table': 'policy.policy_decision', 'reference': 'remediation_recommendation_id',
                          'decision': 'decision', 'permit_value': 'permit', 'time': 'evaluated_at'}}}


def _settings(name, description, columns):
    settings = {'table': {'description': description}, 'columns': {}}
    for column in columns:
        body = column.partition('|')[0]
        tokens = body.split()
        field, dtype = tokens[:2]
        values = re.search(r'in\(([^)]+)\)', body)
        bounds = re.search(r'range\(([^)]+)\)', body)
        role = ('foreign_key' if '->' in body else 'identifier' if field.endswith('_id') else
                'start_time' if field == 'valid_from' else 'end_time' if field == 'valid_to' else
                'event_time' if dtype == 'TIMESTAMP' else 'category' if values else
                'name' if field.endswith('_name') or field == 'title' else 'other')
        cfg = {'role': role}
        if values:
            cfg['allowed_values'] = values.group(1).split(',')
        if bounds:
            cfg['minimum'], cfg['maximum'] = map(float, bounds.group(1).split(','))
        settings['columns'][field] = cfg
    if 'valid_from' in settings['columns']:
        settings['table']['temporal_order'] = [['valid_from', 'valid_to']]
    return settings


SETTINGS = {name: _settings(name, description, columns) for name, description, columns in TABLES}
for _name, _columns in COLUMNS.items():
    SETTINGS.setdefault(_name, {'table': {}, 'columns': {}})['columns'].update(
        _settings(_name, '', _columns)['columns'])
SETTINGS['intent.intent']['columns']['intent_status']['role'] = 'status'

EXACT_TABLES = {
    'intent.intent', 'intent.intent_target', 'intent.intent_goal', 'intent.intent_constraint',
    'intent.intent_execution', 'intent.intent_outcome',
    'policy.policy', 'policy.policy_rule', 'policy.policy_decision', 'policy.policy_exception',
    'automation.automation_workflow', 'automation.automation_action', 'automation.closed_loop', 'automation.decision_record',
    'ai.model', 'ai.model_version', 'ai.model_inference', 'ai.feature', 'ai.prediction', 'ai.recommendation',
    'agentic.agent', 'agentic.agent_role', 'agentic.agent_task', 'agentic.agent_memory',
    'agentic.agent_interaction', 'agentic.agent_decision', 'agentic.agent_handover',
    'knowledge.knowledge_object', 'knowledge.knowledge_source', 'knowledge.knowledge_relationship', 'knowledge.knowledge_evidence',
}
