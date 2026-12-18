"""Optional severity bounds keep profile dispositions within their reviewed scope."""
from copy import deepcopy

import pytest

from telco_synthetic_data_framework.evaluate.detectors import apply_triage, release_status
from telco_synthetic_data_framework.evaluate.profile import config_for


KEY = 'attribute_determines_attribute|lab.measurement|name,unit'
REASON = 'Reviewed measurement definition.'


def finding(severity):
    return {'finding_key': KEY, 'detector': 'attribute_determines_attribute',
            'severity': severity, 'object_name': 'lab.measurement', 'columns': 'name,unit',
            'message': 'The measurement definition fixes its unit.',
            'evidence_json': '{"mapping": {"utilization": {"percent": 400}}}'}


def rule():
    return {'finding_key_pattern': r'^attribute_determines_attribute\|lab\.measurement\|name,unit$',
            'reason': REASON}


def config(disposition, entry):
    return config_for({'tables': []}, {disposition + '_findings': [entry]})


@pytest.mark.parametrize('disposition', ['accepted', 'deferred'])
def test_medium_review_leaves_same_key_high_open_and_blocking(disposition):
    settings = config(disposition, {**rule(), 'max_severity': 'medium'})
    inputs = [finding('medium'), finding('high')]
    before = deepcopy(inputs)
    medium, high = apply_triage(inputs, settings)
    assert medium == {**inputs[0], 'status': disposition, 'triage_reason': REASON}
    assert high == {**inputs[1], 'status': 'open', 'triage_reason': None}
    assert inputs == before
    assert release_status([medium], settings)['passed']
    assert not release_status([high], settings)['passed']


@pytest.mark.parametrize('disposition', ['accepted', 'deferred'])
@pytest.mark.parametrize('bound,eligible', [
    ('low', {'low'}), ('medium', {'low', 'medium'}), ('high', {'low', 'medium', 'high'}),
])
def test_explicit_bound_includes_only_its_severity_and_lower(disposition, bound, eligible):
    settings = config(disposition, {**rule(), 'max_severity': bound})
    for severity in ('low', 'medium', 'high'):
        [actual] = apply_triage([finding(severity)], settings)
        applies = severity in eligible
        assert actual['status'] == (disposition if applies else 'open')
        assert actual['triage_reason'] == (REASON if applies else None)
        assert actual['severity'] == severity


@pytest.mark.parametrize('disposition', ['accepted', 'deferred'])
@pytest.mark.parametrize('severity', ['low', 'medium', 'high'])
def test_omitted_bound_preserves_legacy_matching(disposition, severity):
    settings = config(disposition, rule())
    [actual] = apply_triage([finding(severity)], settings)
    assert actual == {**finding(severity), 'status': disposition, 'triage_reason': REASON}


@pytest.mark.parametrize('disposition', ['accepted', 'deferred'])
@pytest.mark.parametrize('bound', ['urgent', '', None, ['medium'], {}, 1, True])
def test_malformed_bound_is_rejected_even_without_findings(disposition, bound):
    settings = config(disposition, {**rule(), 'max_severity': bound})
    with pytest.raises(ValueError, match=disposition + r'_findings\[0\].*max_severity.*low, medium or high'):
        apply_triage([], settings)


def test_ineligible_accepted_rule_does_not_mask_eligible_deferred_rule():
    settings = config_for({'tables': []}, {
        'accepted_findings': [{**rule(), 'max_severity': 'low'}],
        'deferred_findings': [{**rule(), 'max_severity': 'medium', 'reason': 'Further measurement required.'}],
    })
    [actual] = apply_triage([finding('medium')], settings)
    assert actual['status'] == 'deferred'
    assert actual['triage_reason'] == 'Further measurement required.'


def test_legacy_accepted_rule_keeps_precedence_over_deferred_rule():
    settings = config_for({'tables': []}, {
        'accepted_findings': [rule()],
        'deferred_findings': [{**rule(), 'max_severity': 'medium'}],
    })
    [actual] = apply_triage([finding('medium')], settings)
    assert actual['status'] == 'accepted'


def test_severity_bound_does_not_broaden_key_matching():
    settings = config('accepted', {**rule(), 'max_severity': 'medium'})
    unrelated = {**finding('medium'), 'finding_key': KEY + ',other'}
    [actual] = apply_triage([unrelated], settings)
    assert actual == {**unrelated, 'status': 'open', 'triage_reason': None}


@pytest.mark.parametrize('severity', ['unknown', None, [], {}])
def test_unknown_severity_does_not_match_a_bounded_rule(severity):
    [actual] = apply_triage([finding(severity)], config('accepted', {**rule(), 'max_severity': 'high'}))
    assert actual['status'] == 'open'
    assert actual['triage_reason'] is None


@pytest.mark.parametrize('disposition', ['accepted', 'deferred'])
def test_missing_severity_does_not_match_a_bounded_rule(disposition):
    missing = finding('medium')
    missing.pop('severity')
    [actual] = apply_triage([missing], config(disposition, {**rule(), 'max_severity': 'high'}))
    assert actual == {**missing, 'status': 'open', 'triage_reason': None}


@pytest.mark.parametrize('disposition', ['accepted', 'deferred'])
def test_missing_severity_keeps_legacy_unbounded_matching(disposition):
    missing = finding('medium')
    missing.pop('severity')
    [actual] = apply_triage([missing], config(disposition, rule()))
    assert actual == {**missing, 'status': disposition, 'triage_reason': REASON}
