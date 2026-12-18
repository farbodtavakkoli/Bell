"""Care credits follow real service ownership and preserve lifecycle contracts."""
from copy import deepcopy
from datetime import date, datetime
import importlib.util
import json
from pathlib import Path

from telco_synthetic_data_framework.controls import compile_checks
from telco_synthetic_data_framework.effects import follow_up_skeletons, validate_effects
from telco_synthetic_data_framework.generate import KeyedRandom, World
from telco_synthetic_data_framework.packs import Packs

ROOT = Path(__file__).resolve().parents[1]
SPEC = json.loads((ROOT / 'examples/sid_telco_template/schema_spec.json').read_text())
loader = importlib.util.spec_from_file_location('care_credit', ROOT / 'examples/sid_telco_template/source/care_credit.py')
MODULE = importlib.util.module_from_spec(loader)
loader.loader.exec_module(MODULE)


def row(**values):
    return {'__start': datetime(2025, 1, 1), '__end': None, **values}


def fixture():
    data = {
        'commercial.customer': [row(customer_id='C1'), row(customer_id='C2')],
        'commercial.billing_account': [row(billing_account_id='A1'), row(billing_account_id='A2')],
        'commercial.product': [row(product_id='P1', customer_id='C1', billing_account_id='A1'),
                               row(product_id='P2', customer_id='C2', billing_account_id='A2')],
        'service.customer_facing_service': [row(customer_facing_service_id='S1', product_id='P1'),
                                           row(customer_facing_service_id='S2', product_id='P2')],
        'service.service_problem': [row(service_problem_id='F1', customer_facing_service_id='S1', problem_category='no_service'),
                                   row(service_problem_id='F2', customer_facing_service_id='S2', problem_category='slow_speed')],
        'operations.customer_interaction': [], 'operations.trouble_ticket': [],
    }
    for i in range(300):
        data['operations.customer_interaction'].append(row(
            customer_interaction_id=f'I{i}', customer_id='C1', customer_facing_service_id='S1',
            service_problem_id='F1', interaction_reason='technical', interaction_outcome='ticket_created',
            __start=datetime(2026, 1, 15, 10), __end=datetime(2026, 1, 15, 10, 20)))
        data['operations.trouble_ticket'].append(row(
            trouble_ticket_id=f'T{i}', customer_id='C1', customer_facing_service_id='S1',
            customer_interaction_id=f'I{i}', service_problem_id='F1', ticket_type='technical',
            __start=datetime(2026, 1, 15, 10), __end=datetime(2026, 1, 16, 10)))
    world = World(seed=37, start=date(2026, 1, 1), end=date(2026, 1, 31), customers=2,
                  volumes={'billing.adjustment': MODULE.VOLUMES['billing.adjustment'],
                           'operations.nps_survey': {'per': 'commercial.customer', 'mean': 0}})
    binding = {'concepts': {}, 'effects': deepcopy(MODULE.ADDITIONAL_EFFECTS)}
    return data, world, binding


def skeletons(target, data, world, binding):
    return follow_up_skeletons(Packs(binding, SPEC), target, data, world, KeyedRandom(world.seed))


def test_config_is_valid_and_only_evidence_creates_operational_credit_types():
    assert not validate_effects(SPEC, {'effects': MODULE.ADDITIONAL_EFFECTS})
    settings = MODULE.SETTINGS['billing.adjustment']['columns']['adjustment_type']
    for weights in [settings['value_weights'], *settings['weights_by']['values'].values()]:
        assert weights['credit'] > 0 and weights['debit'] > 0
        assert all(weights[name] == 0 for name in ['outage_credit', 'sla_credit', 'dispute_credit', 'goodwill_credit'])
    assert MODULE.VOLUMES['billing.adjustment']['per_customer'] == .03


def test_outage_credit_keeps_ticket_and_actual_service_billing_account():
    data, world, binding = fixture()
    credits = [r for r in skeletons('billing.adjustment', data, world, binding)
               if r['__preset']['adjustment_type'] == 'outage_credit']
    assert 100 < len(credits) < 220  # Credit eligibility does not imply universal compensation.
    tickets = {t['trouble_ticket_id']: t for t in data['operations.trouble_ticket']}
    for r in credits:
        p = r['__preset']; source = tickets[p['trouble_ticket_id']]
        assert r['__parent']['billing_account_id'] == 'A1'
        assert p['customer_bill_id'] is None
        assert 2 <= p['amount'] <= 30
        hours = (r['__start'] - source['__start']).total_seconds() / 3600
        assert .1 <= hours <= 1 and r['__start'] < source['__end']
    assert credits == [r for r in skeletons('billing.adjustment', data, world, binding)
                       if r['__preset']['adjustment_type'] == 'outage_credit']


def test_outage_credit_requires_a_no_service_problem_and_active_owned_billing_route():
    data, world, binding = fixture()
    binding['effects'] = [e for e in binding['effects'] if e.get('preset', {}).get('adjustment_type') == 'outage_credit']
    data['service.service_problem'][0]['problem_category'] = 'slow_speed'
    assert not skeletons('billing.adjustment', data, world, binding)
    data['service.service_problem'][0]['problem_category'] = 'no_service'
    data['commercial.billing_account'][0]['__end'] = datetime(2026, 1, 14)
    # Another customer's open account must not substitute for the closed service account.
    assert not skeletons('billing.adjustment', data, world, binding)
    data['commercial.billing_account'][0]['__end'] = None
    for ticket in data['operations.trouble_ticket']:
        ticket['customer_facing_service_id'] = None
    assert not skeletons('billing.adjustment', data, world, binding)


def test_billing_care_contacts_create_account_matched_dispute_credits_without_unrelated_tickets():
    data, world, binding = fixture()
    data['operations.trouble_ticket'] = []
    for contact in data['operations.customer_interaction']:
        contact.update(interaction_reason='billing', interaction_outcome='resolved')
    credits = skeletons('billing.adjustment', data, world, binding)
    assert 40 < len(credits) < 120
    for r in credits:
        assert r['__parent']['billing_account_id'] == 'A1'
        assert r['__preset']['adjustment_type'] == 'dispute_credit'
        assert r['__preset']['trouble_ticket_id'] is None
        assert r['__preset']['customer_bill_id'] is None
        assert 10 <= r['__preset']['amount'] <= 90
    for contact in data['operations.customer_interaction']:
        contact['interaction_outcome'] = 'abandoned'
    assert not skeletons('billing.adjustment', data, world, binding)


def test_contact_experience_csat_links_ticket_creating_interaction_during_contact():
    data, world, binding = fixture()
    surveys = skeletons('operations.nps_survey', data, world, binding)
    assert 90 < len(surveys) < 180
    contacts = {r['customer_interaction_id']: r for r in data['operations.customer_interaction']}
    for survey in surveys:
        source = contacts[survey['__preset']['customer_interaction_id']]
        assert survey['__preset']['survey_type'] == 'csat'
        assert survey['__parent']['customer_id'] == source['customer_id']
        assert source['__start'] <= survey['__start'] <= source['__end']
    # This survey measures the contact, not satisfaction after eventual repair.
    for source in data['operations.customer_interaction']:
        source['interaction_outcome'] = 'abandoned'
    assert not skeletons('operations.nps_survey', data, world, binding)


def test_new_recipe_adds_no_check_disabling_or_lifecycle_exceptions():
    baseline = deepcopy(SPEC)
    baseline['generation']['binding']['effects'] = [e for e in baseline['generation']['binding']['effects']
                                                   if e not in MODULE.ADDITIONAL_EFFECTS]
    assert compile_checks(SPEC, lambda name: f'`{name}`') == compile_checks(baseline, lambda name: f'`{name}`')
    assert 'disabled_checks' not in MODULE.SETTINGS
    assert not any('historical_references' in e for e in MODULE.ADDITIONAL_EFFECTS)
