"""Payment channels follow explicit method compatibility in a mapped schema."""
from copy import deepcopy

import pytest

from telco_synthetic_data_framework.generate import KeyedRandom
from telco_synthetic_data_framework.packs import Packs
from test_financial_timeline import fixture


COMPATIBLE = {
    'card': ['online', 'app', 'store', 'phone'],
    'autopay_card': ['autopay'],
    'autopay_bank': ['autopay'],
    'bank_transfer': ['online', 'app'],
    'cash_retail': ['store'],
    'check': ['mail', 'store'],
    'digital_wallet': ['app', 'online', 'store'],
}
METHODS = list(COMPATIBLE)
CHANNELS = ['autopay', 'online', 'app', 'store', 'mail', 'phone']


def mapped_packs(mapping):
    baseline, _ = fixture()
    spec = {'tables': deepcopy(list(baseline.tables.values()))}
    cash = next(table for table in spec['tables'] if table['name'] == 'money.cash')
    cash['columns'].extend([
        {'name': 'tender', 'type': 'string', 'allowed_values': METHODS},
        {'name': 'route', 'type': 'string', 'allowed_values': CHANNELS},
    ])
    binding = deepcopy(baseline.binding)
    binding['concepts']['payment']['columns'].update(method='tender', channel='route')
    binding['parameters']['payment_method_channels'] = mapping
    binding['parameters']['payment_method_words'] = {
        'autopay': ['autopay'], 'prompt': ['card', 'wallet', 'online', 'app'],
        'late': ['transfer', 'cash', 'check', 'store', 'mail', 'phone'],
    }
    return Packs(binding, spec)


def outputs(packs):
    rng = KeyedRandom(11)
    return [packs._payment_way(str(account), profile, index, METHODS, CHANNELS, rng)
            for account in range(90) for profile in ('autopay', 'prompt', 'late')
            for index in range(3)]


def test_explicit_channels_keep_every_tender_and_pair_physically_compatible():
    result = outputs(mapped_packs(COMPATIBLE))
    assert {row['tender'] for row in result} == set(METHODS)
    assert all(row['route'] in COMPATIBLE[row['tender']] for row in result)
    assert result == outputs(mapped_packs(COMPATIBLE))


def test_omitted_policy_preserves_method_selection_and_already_compatible_channels():
    original = outputs(mapped_packs(None))
    compatible = outputs(mapped_packs(COMPATIBLE))
    assert any(row['route'] not in COMPATIBLE[row['tender']] for row in original)
    for before, after in zip(original, compatible):
        assert before['tender'] == after['tender']
        if before['route'] in COMPATIBLE[before['tender']]:
            assert before == after


@pytest.mark.parametrize('mapping', [
    {}, [], False, {'card': ['online']},
    {**COMPATIBLE, 'unsupported': ['online']},
    {**COMPATIBLE, 'card': []},
    {**COMPATIBLE, 'card': 'online'},
    {**COMPATIBLE, 'card': ['unknown']},
    {**COMPATIBLE, 'card': ['online', 'online']},
    {**COMPATIBLE, 'card': [None]},
    {**COMPATIBLE, 'card': [{}]},
])
def test_invalid_policy_fails_before_rows_are_generated(mapping):
    with pytest.raises(ValueError, match='payment_method_channels must map every'):
        mapped_packs(mapping)


def test_policy_requires_both_mapped_enum_columns():
    packs = mapped_packs(None)
    binding = deepcopy(packs.binding)
    binding['parameters']['payment_method_channels'] = COMPATIBLE
    del binding['concepts']['payment']['columns']['channel']
    with pytest.raises(ValueError, match='payment_method_channels must map every'):
        Packs(binding, {'tables': list(packs.tables.values())})
