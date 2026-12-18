"""Causal copies preserve declared identity and completion clocks without guessing."""
from copy import deepcopy
from datetime import date, datetime

import pytest

from telco_synthetic_data_framework.effects import follow_up_skeletons, validate_effects
from telco_synthetic_data_framework.generate import KeyedRandom, World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.packs import Packs


def _row(**values):
    return {'__start': datetime(2026, 1, 1), '__end': None, **values}


def _fixture():
    spec = spec_from_ddl('''
        CREATE TABLE org.party (party_id STRING PRIMARY KEY);
        CREATE TABLE asset.number (number_id STRING PRIMARY KEY);
        CREATE TABLE asset.line (
            line_id STRING PRIMARY KEY, owner_id STRING NOT NULL, number_id STRING,
            FOREIGN KEY(owner_id) REFERENCES org.party(party_id),
            FOREIGN KEY(number_id) REFERENCES asset.number(number_id));
        CREATE TABLE work.provision (
            provision_id STRING PRIMARY KEY, line_id STRING NOT NULL,
            completed_at TIMESTAMP, score DOUBLE,
            FOREIGN KEY(line_id) REFERENCES asset.line(line_id));
        CREATE TABLE work.transfer (
            transfer_id STRING PRIMARY KEY, line_id STRING NOT NULL,
            owner_id STRING NOT NULL, number_id STRING NOT NULL, provision_id STRING,
            requested_at TIMESTAMP NOT NULL, completed_at TIMESTAMP, score DOUBLE,
            note STRING, state STRING,
            FOREIGN KEY(line_id) REFERENCES asset.line(line_id),
            FOREIGN KEY(owner_id) REFERENCES org.party(party_id),
            FOREIGN KEY(number_id) REFERENCES asset.number(number_id),
            FOREIGN KEY(provision_id) REFERENCES work.provision(provision_id));
    ''', name='copied_events')
    transfer = next(t for t in spec['tables'] if t['name'] == 'work.transfer')
    next(c for c in transfer['columns'] if c['name'] == 'completed_at')['role'] = 'end_time'
    effect = {'type': 'follow_up', 'from': 'work.provision', 'to': 'work.transfer',
              'via': ['work.provision.line_id'], 'from_time': 'end', 'after_hours': [-24, -24],
              'share': 1, 'source_paths': {'completed_at': 'completed_at', 'score': 'score'},
              'parent_paths': {'owner_id': 'owner_id', 'number_id': 'number_id'},
              'preset': {'state': 'completed'}}
    binding = {'concepts': {}, 'effects': [effect]}
    world = World(seed=9, start=date(2026, 1, 1), end=date(2026, 1, 31), customers=2,
                  volumes={'work.transfer': {'per': 'asset.line', 'mean': 0}})
    data = {'org.party': [_row(party_id='O1'), _row(party_id='O2')],
            'asset.number': [_row(number_id='N1'), _row(number_id='N2')],
            'asset.line': [_row(line_id='L1', owner_id='O1', number_id='N1'),
                           _row(line_id='L2', owner_id='O2', number_id='N2')],
            'work.provision': [_row(provision_id='P1', line_id='L1', score=4.5,
                                    completed_at=datetime(2026, 1, 12), __end=datetime(2026, 1, 12))]}
    return spec, binding, world, data


def _rows(spec, binding, world, data):
    return follow_up_skeletons(Packs(binding, spec), 'work.transfer', data, world, KeyedRandom(world.seed))


def test_copies_use_the_actual_source_and_routed_parent_under_renamed_tables():
    spec, binding, world, data = _fixture()
    assert validate_effects(spec, binding) == []
    result = _rows(spec, binding, world, data)
    assert len(result) == 1
    assert result[0]['__start'] == datetime(2026, 1, 11)
    assert result[0]['__end'] == datetime(2026, 1, 12)
    assert result[0]['__preset'] == {'state': 'completed', 'provision_id': 'P1',
                                    'owner_id': 'O1', 'number_id': 'N1',
                                    'completed_at': datetime(2026, 1, 12), 'score': 4.5}
    assert result == _rows(spec, binding, world, data)


@pytest.mark.parametrize('column', ['owner_id', 'number_id'])
def test_missing_required_copied_identity_suppresses_event(column):
    spec, binding, world, data = _fixture()
    data['asset.line'][0][column] = None
    assert _rows(spec, binding, world, data) == []


def test_missing_optional_copy_stays_null_instead_of_becoming_a_random_value():
    spec, binding, world, data = _fixture()
    data['work.provision'][0]['score'] = None
    assert _rows(spec, binding, world, data)[0]['__preset']['score'] is None


@pytest.mark.parametrize('completion', [datetime(2026, 1, 10), datetime(2026, 2, 1)])
def test_copied_completion_cannot_precede_request_or_exceed_snapshot(completion):
    spec, binding, world, data = _fixture()
    data['work.provision'][0]['completed_at'] = completion
    assert _rows(spec, binding, world, data) == []


def test_copied_completion_cannot_exceed_routed_parent_end():
    spec, binding, world, data = _fixture()
    data['asset.line'][0]['__end'] = datetime(2026, 1, 11, 12)
    assert _rows(spec, binding, world, data) == []
    data['asset.line'][0]['__end'] = datetime(2026, 1, 12)
    assert len(_rows(spec, binding, world, data)) == 1


@pytest.mark.parametrize('value', [float('nan'), float('inf'), float('-inf'), True])
def test_nonfinite_or_boolean_numeric_evidence_cannot_be_copied(value):
    spec, binding, world, data = _fixture()
    data['work.provision'][0]['score'] = value
    assert _rows(spec, binding, world, data) == []


@pytest.mark.parametrize('change,message', [
    ({'source_paths': []}, 'must be an object'),
    ({'source_paths': {'transfer_id': 'provision_id'}}, 'non-primary-key'),
    ({'source_paths': {'missing': 'score'}}, 'non-primary-key'),
    ({'source_paths': {'score': 'missing'}}, 'unknown follow-up'),
    ({'source_paths': {'score': 'line_id.number_id'}}, 'incompatible'),
    ({'source_paths': {'owner_id': 'line_id.number_id'}}, 'same declared referenced key'),
    ({'parent_paths': {'line_id': 'line_id'}}, 'routed parent or source'),
    ({'source_paths': {'provision_id': 'provision_id'}}, 'routed parent or source'),
    ({'source_paths': {'owner_id': 'line_id.owner_id'}}, 'must not overlap'),
    ({'preset': {'number_id': 'N2'}}, 'must not overlap'),
    ({'text_templates': {'score': {'template': 'x'}}}, 'must not overlap'),
])
def test_invalid_copies_are_rejected_before_generation(change, message):
    spec, binding, world, _ = _fixture()
    binding['effects'][0].update(deepcopy(change))
    assert any(message in error for error in validate_effects(spec, binding))
    with pytest.raises(ValueError, match=message):
        generate(spec, world, binding)


def test_copy_maps_require_an_explicit_relationship_route():
    spec, binding, _, _ = _fixture()
    binding['effects'][0].pop('via')
    assert any('explicit via path' in error for error in validate_effects(spec, binding))


def test_copied_number_obeys_allowed_values_and_bounds():
    spec, binding, world, data = _fixture()
    transfer = next(t for t in spec['tables'] if t['name'] == 'work.transfer')
    score = next(c for c in transfer['columns'] if c['name'] == 'score')
    score['maximum'] = 4
    assert _rows(spec, binding, world, data) == []
    score.pop('maximum')
    score['allowed_values'] = [1.0, 2.0]
    assert _rows(spec, binding, world, data) == []


def test_unconfigured_follow_up_values_keep_previous_skeleton_behavior():
    spec, binding, world, data = _fixture()
    binding['effects'][0].pop('source_paths')
    binding['effects'][0].pop('parent_paths')
    assert validate_effects(spec, binding) == []
    assert _rows(spec, binding, world, data)[0]['__preset'] == {'state': 'completed', 'provision_id': 'P1'}


def test_multiple_lifecycle_completion_copies_are_rejected_as_ambiguous():
    spec, binding, _, _ = _fixture()
    transfer = next(t for t in spec['tables'] if t['name'] == 'work.transfer')
    transfer['columns'].append({'name': 'closed_at', 'type': 'timestamp', 'role': 'end_time', 'nullable': True})
    binding['effects'][0]['source_paths']['closed_at'] = 'completed_at'
    assert any('at most one lifecycle end_time' in error for error in validate_effects(spec, binding))


@pytest.mark.parametrize('value', [None, True, 42, [{}]])
def test_malformed_text_templates_produces_validation_error_instead_of_type_error(value):
    spec, binding, _, _ = _fixture()
    binding['effects'][0]['text_templates'] = value
    assert any('text_templates must be an object' in error for error in validate_effects(spec, binding))


@pytest.mark.parametrize('value', [None, True, 42, []])
def test_malformed_follow_up_preset_produces_validation_error(value):
    spec, binding, _, _ = _fixture()
    binding['effects'][0]['preset'] = value
    assert any('preset must be an object' in error for error in validate_effects(spec, binding))


@pytest.mark.parametrize('source_type,target_type', [('bigint', 'int'), ('double', 'float'), ('decimal(18,4)', 'decimal(10,2)')])
def test_copied_numeric_values_cannot_narrow_the_declared_type(source_type, target_type):
    spec, binding, _, _ = _fixture()
    for table, kind in [('work.provision', source_type), ('work.transfer', target_type)]:
        cfg = next(t for t in spec['tables'] if t['name'] == table)
        next(c for c in cfg['columns'] if c['name'] == 'score')['type'] = kind
    assert any('incompatible follow-up copied types' in error for error in validate_effects(spec, binding))
