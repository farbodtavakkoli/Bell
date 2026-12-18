"""Post-credit projections refresh only the complete affected dependency closure."""
import pytest
from telco_synthetic_data_framework.staged_publication import _affected_derived


def test_prunes_unrelated_sources_and_keeps_transitive_dependents_in_order():
    sql = {'report.total': 'SELECT * FROM {report.left} JOIN {report.right}',
           'report.untouched': 'SELECT * FROM {source.telemetry}',
           'report.right': 'SELECT * FROM {source.bills}',
           'report.left': 'SELECT * FROM {source.bills}',
           'report.constant': "SELECT {start}, {end}"}
    result = _affected_derived(sql, {'source.bills'}, set())
    assert list(result) == ['report.right', 'report.left', 'report.total']
    assert result == {name:sql[name] for name in result}


def test_frozen_valuation_never_reexecutes_but_its_posting_outputs_invalidate_readers():
    sql = {'credit.accrual': 'SELECT * FROM {source.bills}',
           'credit.report': 'SELECT * FROM {credit.accrual}',
           'credit.summary': 'SELECT * FROM {credit.report}',
           'bill.report': 'SELECT * FROM {source.bills}'}
    result = _affected_derived(sql, {'credit.accrual', 'source.bills'}, {'credit.accrual'})
    assert list(result) == ['credit.report', 'bill.report', 'credit.summary']


def test_frozen_valuation_is_a_dependency_boundary_when_its_rows_are_unchanged():
    sql = {'credit.accrual': 'SELECT * FROM {source.bills}',
           'credit.report': 'SELECT * FROM {credit.accrual}'}
    assert _affected_derived(sql, {'source.bills'}, {'credit.accrual'}) == {}


@pytest.mark.parametrize('changed',[set(), {'unrelated.source'}, {'start','end'}])
def test_unchanged_projection_is_not_reexecuted(changed):
    sql={'report.one':'SELECT * FROM {source.bills}'}
    assert _affected_derived(sql, changed, set()) == {}


def test_all_changed_dependencies_are_retained_without_mutating_inputs():
    sql={'report.one':'SELECT * FROM {source.bills}', 'report.two':'SELECT * FROM {source.accounts}'}
    changed={'source.bills','source.accounts'}
    assert _affected_derived(sql,changed,set()) == sql
    assert changed == {'source.bills','source.accounts'}


def test_invalid_dependency_cycle_fails_before_selection():
    with pytest.raises(ValueError,match='cyclic'):
        _affected_derived({'a':'SELECT * FROM {b}', 'b':'SELECT * FROM {a}'},{'unrelated'},set())


def test_pruned_publication_matches_full_rebuild_with_frozen_credit_and_transitive_debt_reports(new_engine, monkeypatch):
    import json
    from telco_synthetic_data_framework import staged_publication
    from test_staged_credit_publication import staged_fixture
    spec, binding, world, data = staged_fixture()
    for name in ['report.independent', 'report.debt', 'report.summary']:
        spec['tables'].append({'name': name, 'primary_key': ['key'], 'columns': [
            {'name': 'key', 'type': 'string', 'nullable': False},
            {'name': 'amount', 'type': 'double', 'nullable': False}]})
        data[name] = []
    binding['derived'].update({
        'report.independent': "SELECT 'telemetry' AS key, CAST(COUNT(*) AS DOUBLE) AS amount FROM {contract.service}",
        'report.debt': "SELECT 'debt' AS key, SUM(debt) AS amount FROM {money.statement}",
        'report.summary': "SELECT 'summary' AS key, amount AS amount FROM {report.debt}"})
    engine = new_engine()
    events = []
    result = engine.publish_staged(spec, data, binding, world, progress=events.append)
    def snapshot():
        return {table['name']: sorted(json.dumps(row, sort_keys=True, default=str)
                for row in engine.rows('SELECT * FROM ' + engine.table_ref(table['name'])))
                for table in spec['tables']}
    expected = snapshot()
    assert result['recomputed_derived'] == ['report.debt', 'report.summary']
    ready = [event['table'] for event in events if event['phase'] == 'staged_table_ready']
    assert ready.count('report.independent') == 2  # Empty native stage, then initial projection.
    assert ready.count('report.debt') == ready.count('report.summary') == 3
    assert engine.rows('SELECT amount FROM ' + engine.table_ref('contract.credit'))[0]['amount'] == 20
    assert engine.rows('SELECT amount FROM ' + engine.table_ref('report.summary'))[0]['amount'] == 280
    # Compare every stored field to the previous all-projection strategy.
    monkeypatch.setattr(staged_publication, '_affected_derived',
                        lambda derived, changed, frozen: {name:sql for name,sql in derived.items() if name not in frozen})
    baseline = engine.publish_staged(spec, data, binding, world)
    assert baseline['status'] == result['status'] == 'complete'
    assert baseline['counts'] == result['counts']
    assert snapshot() == expected
