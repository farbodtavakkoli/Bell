from copy import deepcopy
from datetime import date, datetime, timedelta
from pathlib import Path
import importlib.util
import json

import pytest

from telco_synthetic_data_framework.behavior_records import build_records, validate_records
from telco_synthetic_data_framework.behaviors import Behaviors, validate
from telco_synthetic_data_framework.generate import KeyedRandom, World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.effects import follow_up_skeletons, validate_effects
from telco_synthetic_data_framework.packs import Packs


ROOT = Path(__file__).resolve().parents[1]


def fixture_records():
    spec = spec_from_ddl('''
        CREATE TABLE source.owner (id STRING PRIMARY KEY, mode STRING, threshold DOUBLE);
        CREATE TABLE source.job (id STRING PRIMARY KEY, owner STRING REFERENCES source.owner(id));
        CREATE TABLE source.evidence (id STRING PRIMARY KEY, owner STRING REFERENCES source.owner(id), kind STRING);
        CREATE TABLE result.record (id STRING PRIMARY KEY, job STRING NOT NULL REFERENCES source.job(id),
            evidence STRING REFERENCES source.evidence(id), score DOUBLE, latency INT, outcome STRING);
    ''', name='mapped-records')
    cfg = {'kind': 'records', 'table': 'result.record', 'parent': 'source.job', 'fields': {},
           'needs': ['source.job', 'source.evidence'], 'after_hours': [1, 1],
           'source_paths': {'score': 'owner.threshold'}, 'numeric_ranges': {'latency': [10, 20]},
           'preset': {'outcome': 'review'},
           'rules': [{'where': {'owner.mode': ['execute']}, 'preset': {'outcome': 'permit'}}],
           'reference_choices': {'evidence': {'table': 'source.evidence',
                'match': {'owner': 'owner'}, 'where': {'kind': ['runbook']}, 'required': True}}}
    start = datetime(2026, 1, 1)
    def row(identifier, **values):
        return {'id': identifier, '__start': start, '__end': None, **values}
    data = {'source.owner': [row('a', mode='execute', threshold=65.), row('b', mode='observe', threshold=75.)],
            'source.job': [row('j1', owner='a'), row('j2', owner='b')],
            'source.evidence': [row('ea', owner='a', kind='runbook'), row('eb', owner='b', kind='runbook'),
                                row('unrelated', owner='a', kind='marketing')]}
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1, volumes={})
    return spec, cfg, data, world


def test_records_join_same_owner_and_copy_correlated_values_deterministically():
    spec, cfg, data, world = fixture_records()
    assert validate_records(spec, {}, cfg, 'cfg') == []
    assert validate(spec, {'behaviors': [cfg]}) == []
    first = Behaviors(spec, {'behaviors': [cfg]}, None).build('result.record', data, world, KeyedRandom(7))
    assert [(r['__preset']['job'], r['__preset']['evidence'], r['__preset']['score'], r['__preset']['outcome'])
            for r in first] == [('j1', 'ea', 65., 'permit'), ('j2', 'eb', 75., 'review')]
    assert all(r['__start'] == datetime(2026, 1, 1, 1) for r in first)
    assert all(type(r['__preset']['latency']) is int and 10 <= r['__preset']['latency'] <= 20 for r in first)
    data['source.evidence'].reverse()
    second = build_records(Behaviors(spec, {}, None), cfg, data, world, KeyedRandom(7))
    assert first == second


def test_missing_or_not_yet_active_required_evidence_never_borrows_another_owner():
    spec, cfg, data, world = fixture_records()
    data['source.evidence'] = [data['source.evidence'][0]]
    data['source.evidence'][0]['__start'] = datetime(2026, 1, 1, 2)
    assert not build_records(Behaviors(spec, {}, None), cfg, data, world, KeyedRandom(7))
    cfg['reference_choices']['evidence']['required'] = False
    rows = build_records(Behaviors(spec, {}, None), cfg, data, world, KeyedRandom(7))
    assert len(rows) == 2 and all(r['__preset']['evidence'] is None for r in rows)


def test_inherited_intervals_preserve_history_and_require_full_reference_coverage():
    spec, cfg, data, world = fixture_records()
    start, end = datetime(2025, 11, 1), datetime(2025, 12, 1)
    cfg.update(lifetime='inherit', after_hours=[0, 0])
    for rows in data.values():
        for row in rows:
            row.update(__start=start, __end=end)
    data['source.evidence'][1]['__end'] = start + timedelta(days=1)
    rows = build_records(Behaviors(spec, {}, None), cfg, data, world, KeyedRandom(7))
    assert len(rows) == 1
    assert (rows[0]['__start'], rows[0]['__end']) == (start, end)
    assert rows[0]['__preset']['evidence'] == 'ea'


def test_variants_emit_distinct_roles_and_rules_have_explicit_precedence():
    spec, cfg, data, world = fixture_records()
    cfg['variants'] = [{'outcome': 'first'}, {'outcome': 'second'}]
    cfg['rules'].append({'where': {'owner.mode': ['execute']}, 'preset': {'outcome': 'final'}})
    rows = build_records(Behaviors(spec, {}, None), cfg, data, world, KeyedRandom(7))
    assert [r['__preset']['outcome'] for r in rows] == ['final', 'final', 'first', 'second']
    assert len({r['__i'] for r in rows}) == 4


def test_generate_preserves_shared_subtype_keys_and_parent_intervals():
    spec = spec_from_ddl('''
        CREATE TABLE inventory.asset (id STRING NOT NULL PRIMARY KEY, valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
        CREATE TABLE inventory.detail (id STRING NOT NULL PRIMARY KEY REFERENCES inventory.asset(id),
            valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP);
    ''', name='projected-inventory')
    for table in spec['tables']:
        table['temporal_order'] = [['valid_from', 'valid_to']]
        for column in table['columns']:
            if column['name'] in {'valid_from', 'valid_to'}:
                column['role'] = 'start_time' if column['name'] == 'valid_from' else 'end_time'
    cfg = {'kind': 'records', 'table': 'inventory.detail', 'parent': 'inventory.asset',
           'fields': {}, 'needs': ['inventory.asset'], 'lifetime': 'inherit', 'source_paths': {'id': 'id'}}
    binding = {'concepts': {}, 'behaviors': [cfg]}
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1,
                  volumes={'inventory.asset': {'rows': 8}, 'inventory.detail': {'per': 'inventory.asset', 'mean': 0}})
    data = generate(spec, world, binding)
    assets = {r['id']: r for r in data['inventory.asset']}
    assert len(data['inventory.detail']) == len(assets) == 8
    for detail in data['inventory.detail']:
        asset = assets[detail['id']]
        assert (detail['valid_from'], detail['valid_to'], detail['__start'], detail['__end']) == (
            asset['valid_from'], asset['valid_to'], asset['__start'], asset['__end'])


@pytest.mark.parametrize('change,fragment', [
    ({'source_paths': {'score': 'owner.missing'}}, 'unknown records path'),
    ({'source_paths': {'score': 'owner.mode'}}, 'incompatible records source type'),
    ({'repeat': 0}, 'positive integer'),
    ({'numeric_ranges': {'latency': [float('nan'), 3]}}, 'finite ordered'),
    ({'numeric_ranges': {'outcome': [1, 2]}}, 'numeric columns'),
    ({'after_hours': [-1, 1]}, 'nonnegative'),
    ({'lifetime': 'inherit'}, 'cannot have a delay'),
    ({'variants': []}, 'nonempty list'),
    ({'preset': {'latency': 'many'}}, 'incompatible records preset type'),
    ({'reference_choices': {'score': {'table': 'source.owner', 'match': {}}}}, 'must reference'),
])
def test_invalid_record_mappings_fail_before_generation(change, fragment):
    spec, cfg, _, _ = fixture_records()
    cfg.update(change)
    assert any(fragment in error for error in validate_records(spec, {}, cfg, 'cfg'))


def load_autonomous():
    location = ROOT / 'examples/sid_telco_template/source/autonomous_operations.py'
    module_spec = importlib.util.spec_from_file_location('autonomous_contract', location)
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    return module


def test_autonomous_contract_covers_every_exact_named_entity():
    module = load_autonomous()
    spec = json.loads((ROOT / 'examples/sid_telco_template/schema_spec.json').read_text())
    tables = {table['name']: table for table in spec['tables']}
    assert len(module.EXACT_TABLES) == 31
    assert module.EXACT_TABLES <= set(tables)
    assert len(module.TABLES) == 26
    for cfg in module.BEHAVIORS:
        assert not validate_records(spec, {}, cfg, cfg['table'])
    assert not validate_effects(spec, {'effects': module.EFFECTS})


def test_autonomous_traces_keep_policy_incident_prediction_agent_and_outcome_links():
    module = load_autonomous()
    spec = json.loads((ROOT / 'examples/sid_telco_template/schema_spec.json').read_text())
    tables = {table['name']: table for table in spec['tables']}
    start = datetime(2026, 1, 1)
    def row(identifier, key, **values):
        return {key: identifier, '__start': start, '__end': None, **values}
    data = {'network.access_node': [], 'intent.intent': [], 'policy.policy': [],
            'operations.incident': [], 'ai.recommendation': [],
            'automation.automation_action': [], 'intent.intent_outcome': []}
    for node in range(2):
        data['network.access_node'].append(row(f'n{node}', 'access_node_id'))
        data['intent.intent'].append(row(f'i{node}', 'network_intent_id', access_node_id=f'n{node}', target_utilization_pct=65.+node))
        data['operations.incident'].append(row(f'inc{node}', 'network_incident_id', access_node_id=f'n{node}'))
        for mode in ['observe', 'recommend', 'execute']:
            policy = f'p{node}-{mode}'
            data['policy.policy'].append(row(policy, 'automation_policy_id', network_intent_id=f'i{node}', policy_mode=mode, allowed_action='rebalance_traffic'))
            for failed in ([False] if mode == 'observe' else [False, True]):
                rec = f'r{node}-{mode}-{failed}'
                data['ai.recommendation'].append(row(rec, 'remediation_recommendation_id', network_incident_id=f'inc{node}', automation_policy_id=policy, confidence=.9))
                if mode != 'execute':
                    continue
                action = f'a{node}-{failed}'
                data['automation.automation_action'].append(row(action, 'remediation_execution_id',
                    remediation_recommendation_id=rec, execution_status='failed' if failed else 'succeeded'))
                data['automation.automation_action'][-1]['__start'] = start + timedelta(minutes=6)
                data['intent.intent_outcome'].append(row(f'o{node}-{failed}', 'remediation_outcome_id',
                    remediation_execution_id=action, objective_met=not failed))
                data['intent.intent_outcome'][-1]['__start'] = start + timedelta(minutes=36)
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=1, volumes=module.VOLUMES)
    # This fixture already supplies the intents and policies used by its traces.
    remaining = [cfg for cfg in deepcopy(module.BEHAVIORS) if cfg['table'] != 'intent.intent']
    remaining.append({'table': 'policy.policy_decision', 'parent': 'policy.policy_rule',
                      'needs': ['policy.policy_rule', 'ai.recommendation'], 'effect_only': True})
    while remaining:
        ready = [cfg for cfg in remaining if set(cfg['needs']) <= set(data)]
        assert ready, 'The autonomous causal graph must have no generation cycles'
        for cfg in ready:
            builder = Behaviors(spec, {}, None)
            skeletons = [] if cfg.get('effect_only') else build_records(builder, cfg, data, world, KeyedRandom(7))
            if cfg.get('effect_only'):
                skeletons += follow_up_skeletons(Packs({'effects': module.EFFECTS + module.ADDITIONAL_EFFECTS}, spec), cfg['table'], data, world, KeyedRandom(7))
            result = []
            for index, skeleton in enumerate(skeletons):
                record = dict(skeleton['__preset'])
                record[cfg.get('parent_column') or builder.fk(cfg['table'], cfg['parent'])] = skeleton['__parent'][builder.key(cfg['parent'])]
                record[tables[cfg['table']]['primary_key'][0]] = f'{cfg["table"]}:{index}'
                record.update(__start=skeleton['__start'], __end=skeleton.get('__end'))
                for col in tables[cfg['table']]['columns']:
                    if col.get('role') in {'event_time', 'start_time', 'created_at'}:
                        record[col['name']] = skeleton['__start']
                    elif col.get('role') == 'end_time':
                        record[col['name']] = skeleton.get('__end')
                result.append(record)
            data[cfg['table']] = result
            remaining.remove(cfg)
    assert all(data[name] for name in module.EXACT_TABLES)
    lookup = {name: {r[tables[name]['primary_key'][0]]: r for r in rows} for name, rows in data.items()}
    for inference in data['ai.model_inference']:
        rec = lookup['ai.recommendation'][inference['remediation_recommendation_id']]
        version = lookup['ai.model_version'][inference['model_version_id']]
        model = lookup['ai.model'][version['model_id']]
        assert model['automation_policy_id'] == rec['automation_policy_id']
        assert inference['network_incident_id'] == rec['network_incident_id']
    for decision in data['agentic.agent_decision']:
        task = lookup['agentic.agent_task'][decision['agent_task_id']]
        prediction = lookup['ai.prediction'][decision['prediction_id']]
        assert prediction['model_inference_id'] == task['model_inference_id']
        rule = lookup['policy.policy_rule'][lookup['policy.policy_decision'][decision['policy_decision_id']]['policy_rule_id']]
        inference = lookup['ai.model_inference'][task['model_inference_id']]
        rec = lookup['ai.recommendation'][inference['remediation_recommendation_id']]
        assert rule['automation_policy_id'] == rec['automation_policy_id']
        authority = lookup['policy.policy_decision'][decision['policy_decision_id']]
        assert authority['remediation_recommendation_id'] == rec['remediation_recommendation_id']
        assert authority['network_incident_id'] == rec['network_incident_id']
    assert len(data['policy.policy_exception']) == 2
    assert len(data['agentic.agent_handover']) == 2
    for handover in data['agentic.agent_handover']:
        assert handover['from_agent_id'] != handover['to_agent_id']
        assert lookup['agentic.agent'][handover['from_agent_id']]['agent_type'] == 'remediator'
        assert lookup['agentic.agent'][handover['to_agent_id']]['agent_type'] == 'supervisor'
        assert lookup['automation.automation_action'][handover['remediation_execution_id']]['execution_status'] == 'failed'
    for loop in data['automation.closed_loop']:
        assert (loop['loop_state'] == 'closed') == loop['objective_met']
