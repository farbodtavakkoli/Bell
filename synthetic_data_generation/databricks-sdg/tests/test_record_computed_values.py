"""Schema-independent action responses and trace text use exact mapped evidence."""
from copy import deepcopy
from datetime import date, datetime

import pytest

from telco_synthetic_data_framework.behavior_records import build_records, validate_records
from telco_synthetic_data_framework.behaviors import Behaviors
from telco_synthetic_data_framework.generate import KeyedRandom, World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


def fixture():
    spec = spec_from_ddl('''
        CREATE TABLE tenant.scope (scope_key STRING NOT NULL PRIMARY KEY, goal DOUBLE);
        CREATE TABLE events.case_file (case_key STRING NOT NULL PRIMARY KEY,
            owner STRING NOT NULL REFERENCES tenant.scope(scope_key),
            sampled_load DOUBLE, action STRING, family STRING);
        CREATE TABLE library.note (note_key STRING NOT NULL PRIMARY KEY,
            owner STRING NOT NULL REFERENCES tenant.scope(scope_key), version_number INT);
        CREATE TABLE traces.assessment (trace_key STRING NOT NULL PRIMARY KEY,
            case_ref STRING NOT NULL REFERENCES events.case_file(case_key),
            note_ref STRING NOT NULL REFERENCES library.note(note_key),
            sampled_feature DOUBLE, estimate DOUBLE, stage STRING, summary STRING);
    ''', name='renamed-response-model')
    output = next(t for t in spec['tables'] if t['name'] == 'traces.assessment')
    next(c for c in output['columns'] if c['name'] == 'estimate').update(minimum=0, maximum=100)
    cfg = {'kind': 'records', 'table': 'traces.assessment', 'parent': 'events.case_file',
           'fields': {}, 'needs': ['events.case_file', 'library.note'],
           'source_paths': {'sampled_feature': 'sampled_load'}, 'preset': {'stage': 'response'},
           'reference_choices': {'note_ref': {'table': 'library.note',
               'match': {'owner': 'owner'}, 'required': True}},
           'numeric_transforms': {'estimate': {
               'baseline': {'record_path': 'sampled_feature'},
               'responses': [
                   {'where': {'action': ['balance'], 'family': ['copper']}, 'factor': [.6, .8]},
                   {'where': {'action': ['balance'], 'family': ['radio']}, 'factor': [.8, .9]}],
               'residual': [-1, 1], 'clip': [0, 100]}},
           'text_templates': {'summary': {
               'template': 'Case {case}: note {note} version {version}; simulated feature {load}, estimate {estimate}.',
               'parent_paths': {'case': 'case_key', 'load': 'sampled_load'},
               'record_paths': {'note': 'note_ref', 'version': 'note_ref.version_number', 'estimate': 'estimate'}}}}
    start = datetime(2026, 1, 1)

    def row(**values):
        return {'__start': start, '__end': None, **values}

    data = {'tenant.scope': [row(scope_key='one', goal=35.), row(scope_key='two', goal=70.)],
            'events.case_file': [row(case_key='case-a', owner='one', sampled_load=90., action='balance', family='copper'),
                                 row(case_key='case-b', owner='two', sampled_load=80., action='balance', family='radio')],
            'library.note': [row(note_key='note-a', owner='one', version_number=3),
                             row(note_key='note-b', owner='two', version_number=7)]}
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 1, 31), customers=1, volumes={})
    return spec, cfg, data, world


def build(spec, cfg, data, world, seed=7):
    assert not validate_records(spec, {}, cfg, 'cfg')
    return build_records(Behaviors(spec, {}, None), cfg, data, world, KeyedRandom(seed))


def test_response_uses_feature_action_family_and_exact_post_choice_text():
    spec, cfg, data, world = fixture()
    rows = build(spec, cfg, data, world)
    assert len(rows) == 2
    for row, case, note, interval in zip(rows, data['events.case_file'], data['library.note'], [(53, 73), (63, 73)]):
        values = row['__preset']
        assert interval[0] <= values['estimate'] <= interval[1]
        assert values['sampled_feature'] == case['sampled_load']
        assert values['summary'] == (
            f"Case {case['case_key']}: note {note['note_key']} version {note['version_number']}; "
            f"simulated feature {case['sampled_load']}, estimate {values['estimate']}.")
    for scope in data['tenant.scope']:
        scope['goal'] = 99.
    assert rows == build(spec, cfg, data, world)
    before = rows[0]['__preset']['estimate']
    data['events.case_file'][0]['sampled_load'] = 45.
    after = build(spec, cfg, data, world)[0]['__preset']['estimate']
    assert 26 <= after <= 37 and after < before


def test_response_is_keyed_and_invariant_to_evidence_order():
    spec, cfg, data, world = fixture()
    expected = build(spec, cfg, data, world)
    data['library.note'].reverse()
    assert expected == build(spec, cfg, data, world)
    assert expected != build(spec, cfg, data, world, seed=23)
    data['events.case_file'].reverse()
    reversed_rows = build(spec, cfg, data, world)
    assert {r['__i']: r for r in expected} == {r['__i']: r for r in reversed_rows}


@pytest.mark.parametrize('value', [None, float('nan'), float('inf'), '90', True])
def test_invalid_feature_suppresses_record_without_numeric_fallback(value):
    spec, cfg, data, world = fixture()
    data['events.case_file'][0]['sampled_load'] = value
    assert [r['__preset']['case_ref'] for r in build(spec, cfg, data, world)] == ['case-b']


def test_missing_or_ambiguous_response_fails_closed_and_clipping_is_explicit():
    spec, cfg, data, world = fixture()
    model = cfg['numeric_transforms']['estimate']
    model['responses'].append(deepcopy(model['responses'][0]))
    assert [r['__preset']['case_ref'] for r in build(spec, cfg, data, world)] == ['case-b']
    model['responses'].pop()
    data['events.case_file'][0]['action'] = 'unknown'
    assert [r['__preset']['case_ref'] for r in build(spec, cfg, data, world)] == ['case-b']
    data['events.case_file'][0]['action'] = 'balance'
    model.update(residual=[200, 200])
    assert all(r['__preset']['estimate'] == 100 for r in build(spec, cfg, data, world))


def test_text_requires_exact_resolved_context_and_one_trace_stage():
    spec, cfg, data, world = fixture()
    data['library.note'][0]['version_number'] = None
    assert [r['__preset']['case_ref'] for r in build(spec, cfg, data, world)] == ['case-b']
    data['library.note'][0]['version_number'] = 3
    template = cfg['text_templates']['summary']
    template['where'] = {'stage': ['response']}
    cfg['text_templates']['summary'] = [template, {**deepcopy(template), 'where': {'stage': ['request']}}]
    cfg.pop('preset')
    cfg['variants'] = [{'stage': 'request'}, {'stage': 'response'}]
    assert len(build(spec, cfg, data, world)) == 4
    cfg['text_templates']['summary'].append(deepcopy(template))
    assert [r['__preset']['stage'] for r in build(spec, cfg, data, world)] == ['request', 'request']


def test_parent_baseline_and_ordinary_record_values_are_preserved_when_options_omitted():
    spec, cfg, data, world = fixture()
    first = build(spec, cfg, data, world)
    cfg['numeric_transforms']['estimate']['baseline'] = {'parent_path': 'sampled_load'}
    assert first == build(spec, cfg, data, world)
    cfg.pop('numeric_transforms')
    cfg.pop('text_templates')
    plain = build(spec, cfg, data, world)
    for changed, original in zip(first, plain):
        values = {k: v for k, v in changed['__preset'].items() if k not in {'estimate', 'summary'}}
        assert values == original['__preset']
        assert changed['__i'] == original['__i'] and changed['__start'] == original['__start']


@pytest.mark.parametrize('change,fragment', [
    ({'baseline': {'parent_path': 'unknown'}}, 'unknown records path'),
    ({'baseline': {'record_path': 'summary'}}, 'baseline must be numeric'),
    ({'baseline': {'record_path': 'estimate'}}, 'cannot depend on computed'),
    ({'baseline': 'sampled_load'}, 'exactly one parent_path or record_path'),
    ({'clip': [-1, 101]}, 'clip exceeds column bounds'),
    ({'clip': [100, 0]}, 'finite ordered bounds'),
    ({'clip': [.00001, 100]}, 'output precision'),
    ({'residual': [0, float('nan')]}, 'finite ordered bounds'),
    ({'responses': []}, 'nonempty list'),
    ({'responses': [{'where': {}, 'factor': [-1, 1]}]}, 'nonnegative'),
    ({'responses': [{'where': {'sampled_load': [90]}, 'factor': [0, 1]}]}, 'categorical paths'),
    ({'target': 'owner.goal'}, 'unknown numeric_transforms'),
])
def test_invalid_numeric_models_fail_validation(change, fragment):
    spec, cfg, _, _ = fixture()
    cfg['numeric_transforms']['estimate'].update(change)
    assert any(fragment in e for e in validate_records(spec, {}, cfg, 'cfg'))


@pytest.mark.parametrize('template,fragment', [
    ({'template': '{value.missing}', 'parent_paths': {'value': 'case_key'}}, 'invalid records text_templates'),
    ({'template': '{value!r}', 'parent_paths': {'value': 'case_key'}}, 'invalid records text_templates'),
    ({'template': '{value[0]}', 'parent_paths': {'value': 'case_key'}}, 'invalid records text_templates'),
    ({'template': '{value:02}', 'parent_paths': {'value': 'case_key'}}, 'invalid records text_templates'),
    ({'template': '{value}', 'record_paths': {'value': 'summary'}}, 'another template output'),
    ({'template': '{value}', 'record_paths': {'value': 'note_ref.missing'}}, 'unknown records path'),
    ({'template': '{value}', 'parent_paths': {'value': 'case_key'}, 'record_paths': {'value': 'case_ref'}}, 'unique'),
])
def test_invalid_context_mappings_fail_validation(template, fragment):
    spec, cfg, _, _ = fixture()
    cfg['text_templates']['summary'] = template
    assert any(fragment in e for e in validate_records(spec, {}, cfg, 'cfg'))


@pytest.mark.parametrize('kind', ['int', 'string', 'timestamp', 'date'])
def test_invalid_transform_output_type_reports_validation_errors(kind):
    spec, cfg, _, _ = fixture()
    output = next(t for t in spec['tables'] if t['name'] == 'traces.assessment')
    next(c for c in output['columns'] if c['name'] == 'estimate')['type'] = kind
    assert any('floating numeric column' in e for e in validate_records(spec, {}, cfg, 'cfg'))


def test_native_generation_keeps_response_and_chosen_note_context_deterministic():
    spec, cfg, _, world = fixture()
    cfg['text_templates']['summary']['parent_paths']['load'] = 'sampled_load'
    binding = {'concepts': {}, 'behaviors': [
        {'kind': 'records', 'table': 'events.case_file', 'parent': 'tenant.scope', 'fields': {},
         'needs': ['tenant.scope'], 'numeric_ranges': {'sampled_load': [80, 99]},
         'preset': {'action': 'balance', 'family': 'copper'}},
        {'kind': 'records', 'table': 'library.note', 'parent': 'tenant.scope', 'fields': {},
         'needs': ['tenant.scope'], 'lifetime': 'inherit', 'preset': {'version_number': 3}}, cfg]}
    world.volumes = {'tenant.scope': {'rows': 5}, 'events.case_file': {'per': 'tenant.scope', 'mean': 0},
                     'library.note': {'per': 'tenant.scope', 'mean': 0},
                     'traces.assessment': {'per': 'events.case_file', 'mean': 0}}
    rows = generate(spec, world, binding)
    assert rows == generate(spec, world, binding)
    assert len(rows['traces.assessment']) == 5
    notes = {r['note_key']: r for r in rows['library.note']}
    cases = {r['case_key']: r for r in rows['events.case_file']}
    for record in rows['traces.assessment']:
        case, note = cases[record['case_ref']], notes[record['note_ref']]
        assert case['owner'] == note['owner']
        assert 0 <= record['estimate'] <= 100
        assert note['note_key'] in record['summary'] and case['case_key'] in record['summary']
