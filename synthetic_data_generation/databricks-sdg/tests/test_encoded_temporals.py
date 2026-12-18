from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json

import pytest

from telco_synthetic_data_framework.encoded_temporals import EncodedTemporals
from telco_synthetic_data_framework.generate import KeyedRandom, World, _text_value, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


def fixture():
    spec = spec_from_ddl('''CREATE TABLE activity.record (
        id TEXT PRIMARY KEY, created_at TIMESTAMP NOT NULL, closed_at TIMESTAMP,
        observed_at TEXT, effective_period TEXT);''', name='encoded-dates')
    models = [{'column': 'observed_at', 'format': 'iso8601', 'start': 'created_at'},
              {'column': 'effective_period', 'format': 'time_period', 'start': 'created_at', 'end': 'closed_at'}]
    return spec, {'concepts': {}, 'encoded_temporals': {'activity.record': models}}


def test_encoding_preserves_actual_instants_null_ends_and_microseconds():
    spec, binding = fixture()
    encoder = EncodedTemporals(spec, binding)
    at = datetime(2026, 8, 1, 12, 3, 4, 123456, tzinfo=timezone(timedelta(hours=2)))
    rows = [{'created_at': at, 'closed_at': at + timedelta(microseconds=1)},
            {'created_at': at, 'closed_at': None}, {'created_at': None, 'closed_at': None}]
    encoder.apply('activity.record', rows)
    assert rows[0]['observed_at'] == '2026-08-01T10:03:04.123456Z'
    assert json.loads(rows[0]['effective_period']) == {
        'startDateTime': '2026-08-01T10:03:04.123456Z', 'endDateTime': '2026-08-01T10:03:04.123457Z'}
    assert json.loads(rows[1]['effective_period'])['endDateTime'] is None
    assert rows[2]['observed_at'] is rows[2]['effective_period'] is None
    encoder.validate_readback({'activity.record': rows})
    rows[0]['closed_at'] += timedelta(microseconds=1)
    with pytest.raises(ValueError, match='changed'):
        encoder.validate_readback({'activity.record': rows})


def test_native_dates_are_midnight_utc_and_invalid_intervals_are_rejected():
    spec, binding = fixture()
    encoder = EncodedTemporals(spec, binding)
    model = binding['encoded_temporals']['activity.record'][1]
    assert json.loads(encoder.expected({'created_at': date(2026, 8, 1)}, model))['startDateTime'] == '2026-08-01T00:00:00.000000Z'
    for row in [{'created_at': None, 'closed_at': date(2026,8,1)},
                {'created_at': date(2026,8,2), 'closed_at': date(2026,8,1)},
                {'created_at': '2026-08-01'}]:
        with pytest.raises(ValueError):
            encoder.expected(row, model)


def test_generation_keeps_other_fields_and_omitting_option_keeps_existing_output():
    spec, binding = fixture()
    world = World(seed=37, start=date(2026,8,1), end=date(2026,10,31), customers=10,
                  volumes={'activity.record': {'rows': 10, 'in_window': True}})
    baseline = generate(spec, world, {'concepts': {}})
    data = generate(spec, world, binding)
    assert data == generate(spec, world, binding)
    for before, after in zip(baseline['activity.record'], data['activity.record']):
        assert {k:v for k,v in before.items() if k not in {'observed_at','effective_period'}} == {
            k:v for k,v in after.items() if k not in {'observed_at','effective_period'}}
        assert datetime.fromisoformat(after['observed_at']) == after['created_at'].replace(tzinfo=timezone.utc)
    assert baseline == generate(spec, world, {'concepts': {}})


@pytest.mark.parametrize('change', [
    {'column': 'id'}, {'column': 'missing'}, {'column': 'created_at'},
    {'format': 'unknown'}, {'format': 'iso8601', 'end': 'closed_at'},
    {'start': 'missing'}, {'start': 'observed_at'}, {'start': None},
    {'unknown': True}, {'end': 'observed_at'}, {'format': []}, {'start': []}, {'end': {}}])
def test_bad_encoding_configuration_fails_before_generation(change):
    spec, binding = fixture()
    binding['encoded_temporals']['activity.record'][0].update(change)
    with pytest.raises(ValueError):
        EncodedTemporals(spec, binding)


def test_duplicate_outputs_competing_producers_and_required_nulls_are_rejected():
    spec, binding = fixture()
    binding['encoded_temporals']['activity.record'].append(deepcopy(binding['encoded_temporals']['activity.record'][0]))
    with pytest.raises(ValueError): EncodedTemporals(spec, binding)
    binding['encoded_temporals']['activity.record'].pop()
    binding['behaviors'] = [{'kind':'records', 'table':'activity.record', 'fields':{}, 'source_paths':{'observed_at':'x'}}]
    with pytest.raises(ValueError): EncodedTemporals(spec, binding)
    binding.pop('behaviors')
    next(c for c in spec['tables'][0]['columns'] if c['name']=='observed_at')['nullable'] = False
    with pytest.raises(ValueError, match='required'):
        EncodedTemporals(spec, binding).apply('activity.record', [{'created_at':None,'closed_at':None}])


@pytest.mark.parametrize('name,length', [('post_code',5), ('authorization_code',6), ('authorisation_code',6), ('tracking_code',12)])
def test_common_code_fields_use_deterministic_digit_strings(name,length):
    rng = KeyedRandom(7)
    values = [_text_value(name, datetime(2026,8,1), rng, 'renamed.records', i) for i in range(30)]
    assert all(value.isdigit() and len(value)==length for value in values)
    assert len(set(values)) > 1
    assert values == [_text_value(name, datetime(2026,8,1), rng, 'renamed.records', i) for i in range(30)]
