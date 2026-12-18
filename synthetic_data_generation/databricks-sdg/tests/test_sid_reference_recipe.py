"""The reference scenario activates its complete declared workload from shared source."""
from copy import deepcopy
from datetime import date
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from telco_synthetic_data_framework.generate import draft_volumes
from telco_synthetic_data_framework.packs import DEFAULT_PARAMETERS, draft_binding

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'examples/sid_telco_template'


@pytest.fixture
def recipe(monkeypatch):
    monkeypatch.syspath_prepend(str(EXAMPLE / 'source'))
    loader = importlib.util.spec_from_file_location('sid_reference_recipe', EXAMPLE / 'source/reference_recipe.py')
    module = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(module)
    return module


def source():
    return json.loads((EXAMPLE / 'schema_spec.json').read_text())


def test_complete_reference_activation_and_sampling_assumptions(recipe):
    spec, binding, world = recipe.prepare()
    assert (world['customers'], world['seed'], world['start'], world['end']) == (1000, 5, '2026-01-01', '2026-03-31')
    assert (world['churn_share'], world['history_years'], world['net_growth_share']) == (.035, 6, .015)
    assert binding['parameters']['segment_profiles']['enterprise']['subscriptions'] == 18
    assert binding['parameters']['credit_posting']['posting_probability'] == .85
    assert binding['parameters']['event_category_preferences'] == [{
        'table': 'charging.balance_top_up', 'column': 'top_up_channel',
        'entity': 'prepay_balance_id.product_id', 'independent_share': .1}]
    assert binding['parameters']['subscription_cancellation_exposure'] == 'admitted_time'
    assert binding['parameters']['collection_timeline']['reminder_after_days'] == 30
    assert binding['parameters']['payment_method_channels']['cash_retail'] == ['store']
    assert 'wallet' in binding['parameters']['payment_method_words']['prompt']
    assert 'phone' in binding['parameters']['payment_method_words']['late']
    visits = [item for item in binding['behaviors'] if item['kind'] == 'visits' and item['table'] == 'operations.appointment']
    assert len(visits) == 1 and visits[0]['execution']['work_minutes'] == [135, 240]
    assert visits[0]['ticket_completion']['reference'] == 'trouble_ticket_id'
    contacts = [item for item in binding['effects'] if item.get('type') == 'follow_up'
                and item.get('from') == 'service.service_problem' and item.get('to') == 'operations.customer_interaction']
    assert len(contacts) == 2 and all('channel' not in item['preset'] for item in contacts)
    assert not [item for item in binding['effects'] if item.get('type') == 'scale' and item.get('table') == 'billing.collection_case']
    business = [item for item in binding['effects'] if item.get('type') == 'scale'
                and item.get('by') == 'commercial.product_specification.product_line']
    assert len(business) == 1 and business[0]['factors']['business_connectivity'] == 16
    assert world['volumes']['commercial.quote']['mean'] == .65
    assert world['volumes']['commercial.campaign_response']['mean'] == 2
    assert world['volumes']['billing.account_credit_event'] == {'rows': 0}
    assert 'posting_status' in binding['derived']['commercial.sla_violation']
    prices = next(table for table in spec['tables'] if table['name'] == 'commercial.product_offering_price')
    columns = {column['name']: column for column in prices['columns']}
    assert columns['amount']['ranges']['values']['recurring|fiber_broadband'] == [50, 200]
    assert columns['recurring_period']['weights_by']['values']['fiber_broadband'] == {'month': 1, 'year': 0}


def test_population_dates_and_seed_are_caller_choices_with_ratio_scaling(recipe):
    _, _, ordinary = recipe.prepare()
    _, _, small = recipe.prepare(customers=100, start=date(2026, 1, 1), end='2026-01-03', seed=11)
    assert (small['customers'], small['start'], small['end'], small['seed']) == (100, '2026-01-01', '2026-01-03', 11)
    assert small['volumes']['commercial.customer']['total'] == 100
    assert small['volumes']['network.customer_premises_equipment']['total'] == 160
    assert small['volumes']['commercial.quote']['mean'] == ordinary['volumes']['commercial.quote']['mean']


def test_setup_catalog_assumption_preserves_all_business_controls_and_sampling(recipe, monkeypatch):
    from telco_synthetic_data_framework.controls import compile_checks
    from telco_synthetic_data_framework.benchmarks import compile_concept_checks, compile_benchmarks
    enabled = recipe.prepare()
    manifest = recipe.scenario()
    manifest['activations'].remove('physical_business_setup_fees')
    monkeypatch.setattr(recipe, 'scenario', lambda: deepcopy(manifest))
    baseline = recipe.prepare()
    assert enabled[0] == baseline[0] and enabled[2] == baseline[2]
    assert enabled[1]['parameters'] == baseline[1]['parameters']
    assert enabled[1]['effects'][:-2] == baseline[1]['effects']
    ref = lambda name: '`' + name.replace('.', '__') + '`'
    for compiler in [compile_checks, compile_concept_checks, compile_benchmarks]:
        if compiler is compile_checks:
            before = compiler(baseline[0], ref, binding=baseline[1])
            after = compiler(enabled[0], ref, binding=enabled[1])
        else:
            before = compiler(baseline[0], baseline[1], ref)
            after = compiler(enabled[0], enabled[1], ref)
        assert after == before


def test_source_defaults_and_other_schemas_are_untouched_and_results_are_independent(recipe):
    spec = source()
    before = deepcopy(spec)
    parameters = deepcopy(DEFAULT_PARAMETERS)
    ordinary_binding, ordinary_volumes = draft_binding(spec), draft_volumes(spec, 1000)
    first, second = recipe.prepare(spec), recipe.prepare(spec)
    assert first == second
    first[1]['parameters']['payment_method_channels']['card'].append('invalid')
    assert 'invalid' not in second[1]['parameters']['payment_method_channels']['card']
    assert spec == before and DEFAULT_PARAMETERS == parameters
    assert draft_binding(spec) == ordinary_binding and draft_volumes(spec, 1000) == ordinary_volumes
    for example in ['mobile_operator', 'cable_operator', 'fibre_operator', 'sid_convergent_operator', 'satellite_operator']:
        other = json.loads((ROOT / 'examples' / example / 'schema_spec.json').read_text())
        assert 'credit_posting' not in draft_binding(other).get('parameters', {})


@pytest.mark.parametrize('options', [
    {'customers': True}, {'customers': 0}, {'customers': 1.5}, {'seed': False},
    {'start': 'invalid'}, {'end': '2025-12-31'}, {'start': '2026-02-30'},
])
def test_invalid_dimensions_fail_without_mutating_source(recipe, options):
    spec = source()
    before = deepcopy(spec)
    with pytest.raises(ValueError):
        recipe.prepare(spec, **options)
    assert spec == before


def test_changed_or_duplicate_source_selectors_fail_explicitly(recipe):
    spec = source()
    effect = next(item for item in spec['generation']['binding']['effects']
                  if item.get('type') == 'scale' and item.get('by') == 'commercial.product_specification.product_line')
    effect['factors']['business_connectivity'] = 23
    with pytest.raises(ValueError, match='Reference source changed'):
        recipe.prepare(spec)
    spec = source()
    effect = next(item for item in spec['generation']['binding']['effects']
                  if item.get('type') == 'scale' and item.get('by') == 'commercial.product_specification.product_line')
    spec['generation']['binding']['effects'].append(deepcopy(effect))
    with pytest.raises(ValueError, match='exactly once'):
        recipe.prepare(spec)


def test_unknown_or_duplicate_manifest_activations_are_rejected(recipe, monkeypatch):
    for names in [['consumer_fiber_monthly_pricing', 'unknown'], ['consumer_fiber_monthly_pricing'] * 2]:
        manifest = recipe.scenario()
        manifest['activations'] = names
        monkeypatch.setattr(recipe, 'scenario', lambda: deepcopy(manifest))
        with pytest.raises(ValueError, match='Unknown or duplicate'):
            recipe.prepare()


def test_fresh_project_receipt_is_deterministic_and_existing_files_are_protected(recipe, tmp_path):
    left, right = tmp_path / 'one', tmp_path / 'two'
    first, second = recipe.write_project(left, customers=10), recipe.write_project(right, customers=10)
    assert first == second
    assert sorted(path.name for path in left.iterdir()) == ['binding.json', 'recipe.json', 'scenario.json', 'schema_spec.json', 'world.json']
    assert {path.name: path.read_bytes() for path in left.iterdir()} == {path.name: path.read_bytes() for path in right.iterdir()}
    assert str(tmp_path) not in (left / 'recipe.json').read_text()
    before = {path.name: path.read_bytes() for path in left.iterdir()}
    with pytest.raises(ValueError, match='new or empty'):
        recipe.write_project(left)
    assert before == {path.name: path.read_bytes() for path in left.iterdir()}


def test_cli_prepares_inputs_without_an_engine_or_connection(tmp_path):
    output = tmp_path / 'project'
    result = subprocess.run([sys.executable, str(EXAMPLE / 'source/reference_recipe.py'), '--out', str(output),
                             '--customers', '25', '--start', '2026-01-01', '--end', '2026-01-03'],
                            cwd=ROOT, env={**os.environ, 'PYTHONPATH': str(ROOT / 'src')}, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)['recipe_version'] == '1.0'
    assert json.loads((output / 'world.json').read_text())['customers'] == 25


def test_scenario_contains_no_execution_target():
    manifest = json.loads((EXAMPLE / 'scenarios/reference.json').read_text())
    assert not {'workspace', 'catalog', 'profile', 'experiment', 'output', 'project_path'} & set(manifest)
    text = json.dumps(manifest).lower()
    assert not any(value in text for value in ['/users/', 'fevm', 'databricks.com', 'review_log', 'rounds/'])
