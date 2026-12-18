import pytest

from telco_synthetic_data_framework.writers import derived_order, derive_spark, validate_derived


def test_derived_entities_can_have_derived_subtypes_in_any_configuration_order():
    spec = {'tables': [
        {'name': 'source.events', 'columns': []},
        {'name': 'usage.record', 'columns': [], 'foreign_keys': [
            {'references_table': 'source.events'}]},
        {'name': 'usage.detail', 'columns': [], 'foreign_keys': [
            {'references_table': 'usage.record'}]},
    ]}
    projections = {'usage.detail': 'SELECT * FROM {usage.record}',
                   'usage.record': 'SELECT * FROM {source.events}'}
    assert validate_derived(spec, projections) == []
    assert derived_order(projections) == ['usage.record', 'usage.detail']
    assert any('generated tables' in problem for problem in
               validate_derived(spec, {'usage.record': projections['usage.record']}))


def test_derived_cycles_are_rejected_before_any_spark_operation():
    projections = {'usage.record': 'SELECT * FROM {usage.detail}',
                   'usage.detail': 'SELECT * FROM {usage.record}'}
    spec = {'tables': [{'name': name, 'columns': []} for name in projections]}

    class UntouchedSpark:
        def sql(self, query):
            pytest.fail('A dependency cycle must fail before any writes or queries')

    assert any('cyclic' in problem for problem in validate_derived(spec, projections))
    with pytest.raises(ValueError, match='cyclic'):
        derive_spark(UntouchedSpark(), spec, projections, lambda name: name, {})


def test_derived_self_reference_is_a_cycle():
    with pytest.raises(ValueError, match='cyclic'):
        derived_order({'usage.record': 'SELECT * FROM {usage.record}'})
