"""Memoized status vocabulary preserves contextual lifecycle classification."""

import re

import pytest

from telco_synthetic_data_framework.spec import FINAL_WORDS, _final_vocabulary_match, is_final


@pytest.mark.parametrize('value', [None, True, 12, 'PAID', 'pre_paid', 'awaiting-paid',
                                  'work completed', 'unpaid', 'rejected', 'retired',
                                  'in_service', 'pending', 'xclosed', 'CLOSED_pending'])
@pytest.mark.parametrize('words', [FINAL_WORDS, ('paid',), ('closed', 'complete'), (), ['a.b', 'paid']])
def test_matches_original_regex_vocabulary(value, words):
    expected = any(re.search(rf'(?:^|[_\s-]){re.escape(word)}', str(value).lower()) for word in words)
    assert is_final(value, words) == expected
    assert is_final(value, words) == expected


def test_custom_vocabulary_and_normalized_status_are_separate_cache_keys():
    _final_vocabulary_match.cache_clear()
    assert is_final('CUSTOM', ('custom',))
    assert not is_final('CUSTOM', ('other',))
    before = _final_vocabulary_match.cache_info()
    assert is_final('custom', ('custom',))
    assert _final_vocabulary_match.cache_info().hits == before.hits + 1


@pytest.mark.parametrize('value', ['installed', 'deployed', 'in_service'])
def test_table_metadata_is_rechecked_after_vocabulary_cache_is_warm(value):
    table = {'name': 'operations.installation_attempt', 'columns': [
        {'name': 'completed_at', 'role': 'end_time', 'type': 'timestamp'}]}
    expected = is_final(value)
    assert is_final(value, table=table) == expected
    table['columns'][0]['name'] = 'retired_at'
    assert not is_final(value, table=table)
    table['columns'][0]['name'] = 'completed_at'
    assert is_final(value, table=table) == expected
    assert is_final(value) == expected


def test_changed_inventory_status_metadata_is_not_cached():
    table = {'name': 'network.asset', 'columns': [
        {'name': 'completed_at', 'role': 'end_time', 'type': 'timestamp'},
        {'name': 'state', 'role': 'status', 'allowed_values': ['installed', 'failed']}]}
    assert is_final('installed', table=table)
    table['columns'][1]['allowed_values'].append('retired')
    assert not is_final('installed', table=table)
    table['columns'][1]['allowed_values'].remove('retired')
    assert is_final('installed', table=table)


def test_cache_retention_is_bounded_and_contains_no_rows_or_tables():
    _final_vocabulary_match.cache_clear()
    for i in range(4100):
        is_final('state' + str(i), ('done',))
    info = _final_vocabulary_match.cache_info()
    assert info.maxsize == info.currsize == 4096
