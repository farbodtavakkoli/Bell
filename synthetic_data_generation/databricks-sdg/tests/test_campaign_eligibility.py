"""Native campaign contact eligibility at the public event time."""
from copy import deepcopy
from datetime import date, datetime, time
import json
import importlib.util
from pathlib import Path

import pytest

from telco_synthetic_data_framework.generate import World, generate


ROOT = Path(__file__).resolve().parents[1]
AUDIT_MODULE = importlib.util.spec_from_file_location('public_campaign_audit', ROOT /
    'examples/sid_telco_template/text2sql/campaign_eligibility_audit.py')
PUBLIC_AUDIT = importlib.util.module_from_spec(AUDIT_MODULE)
AUDIT_MODULE.loader.exec_module(PUBLIC_AUDIT)


def campaign_case():
    full = json.loads((ROOT / 'examples/sid_telco_template/schema_spec.json').read_text())
    names = {'commercial.party', 'commercial.party_role', 'commercial.customer',
             'commercial.market_segment', 'commercial.campaign', 'commercial.campaign_response'}
    spec = deepcopy(full)
    spec.pop('generation', None)
    spec['tables'] = [table for table in spec['tables'] if table['name'] in names]
    for table in spec['tables']:
        removed = {'home_geographic_area_id', 'product_order_id'}
        table['columns'] = [c for c in table['columns'] if c['name'] not in removed]
        table['foreign_keys'] = [f for f in table.get('foreign_keys', []) if not set(f['columns']) & removed]
        if table['name'] == 'commercial.customer':
            table['end_share'] = .7
    binding = {'concepts': {}, 'behaviors': [{
        'kind': 'records', 'table': 'commercial.party_role', 'parent': 'commercial.party',
        'parent_column': 'party_id', 'fields': {'start': 'valid_from', 'end': 'valid_to'},
        'needs': ['commercial.party'], 'lifetime': 'inherit', 'preset': {'role_type': 'customer'},
    }]}
    volumes = {
        'commercial.party': {'rows': 18, 'age_days': [2000, 2000]},
        'commercial.party_role': {'per': 'commercial.party', 'mean': 0},
        'commercial.customer': {'per': 'commercial.party_role', 'via': ['party_role_id'], 'mean': .6},
        'commercial.market_segment': {'rows': 5, 'age_days': [2000, 2000]},
        'commercial.campaign': {'per': 'commercial.market_segment', 'via': ['market_segment_id'],
                                'mean': 6, 'in_window': True},
        'commercial.campaign_response': {'per': 'commercial.party', 'via': ['party_id'],
                                         'mean': 5, 'in_window': True, 'spread': 1.0},
    }
    return spec, binding, volumes


def campaign_observations(data):
    roles = {row['party_role_id']: row for row in data['commercial.party_role']}
    campaigns = {row['marketing_campaign_id']: row for row in data['commercial.campaign']}
    segments = {row['market_segment_id']: row for row in data['commercial.market_segment']}
    customers = {}
    for row in data['commercial.customer']:
        customers.setdefault(roles[row['party_role_id']]['party_id'], []).append(row)
    result = {'contacts': len(data['commercial.campaign_response']), 'retention_upsell_contacts': 0,
              'retention_upsell_without_effective_customer': 0,
              'retention_upsell_segment_mismatch': 0, 'win_back_without_closed_customer': 0,
              'acquisition_contacts': 0, 'contacts_with_multiple_customer_records': 0}
    for row in data['commercial.campaign_response']:
        campaign = campaigns[row['marketing_campaign_id']]
        at = row['responded_at']
        history = customers.get(row['party_id'], [])
        active = [c for c in history if datetime.combine(c['customer_since'], time()) <= at and
                  (c['closed_at'] is None or at < c['closed_at'])]
        former = [c for c in history if c['closed_at'] is not None and c['closed_at'] < at]
        if len(history) > 1:
            result['contacts_with_multiple_customer_records'] += 1
        if campaign['campaign_type'] in {'retention', 'upsell'}:
            result['retention_upsell_contacts'] += 1
            if not active:
                result['retention_upsell_without_effective_customer'] += 1
            elif campaign['market_segment_id'] is not None:
                target = segments[campaign['market_segment_id']]['segment_type']
                if not any(c['customer_segment'] == target for c in active):
                    result['retention_upsell_segment_mismatch'] += 1
        if campaign['campaign_type'] == 'win_back' and not former:
            result['win_back_without_closed_customer'] += 1
        if campaign['campaign_type'] == 'acquisition':
            result['acquisition_contacts'] += 1
    return result


def run_campaign_case(seed):
    spec, binding, volumes = campaign_case()
    world = World(seed=seed, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=8,
                  churn_share=.35, volumes=volumes)
    return generate(spec, world, binding)


@pytest.mark.parametrize('seed', [7, 11, 29])
def test_native_campaign_eligibility_preserves_times_and_suppresses_unsupported_contacts(seed):
    spec, binding, volumes = campaign_case()
    full = json.loads((ROOT / 'examples/sid_telco_template/schema_spec.json').read_text())
    cfg = deepcopy(full['generation']['binding']['reference_eligibility'])
    cfg[0].pop('source_reference')
    world = World(seed=seed, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=8,
                  churn_share=.35, volumes=volumes)
    baseline = generate(spec, world, binding)
    binding['reference_eligibility'] = cfg
    diagnostics = {}
    data = generate(spec, world, binding, diagnostics=diagnostics)
    observed = campaign_observations(data)
    assert observed['retention_upsell_without_effective_customer'] == 0
    assert observed['retention_upsell_segment_mismatch'] == 0
    assert observed['win_back_without_closed_customer'] == 0
    assert observed['acquisition_contacts'] > 0
    original = {row['campaign_response_id']: row for row in baseline['commercial.campaign_response']}
    assert all(row['responded_at'] == original[row['campaign_response_id']]['responded_at']
               for row in data['commercial.campaign_response'])
    assert all(data[table] == rows for table, rows in baseline.items()
               if table != 'commercial.campaign_response')
    result = diagnostics['reference_eligibility']['commercial.campaign_response']
    assert result['input_rows'] == len(original)
    assert result['output_rows'] == len(data['commercial.campaign_response'])
    assert result['suppressed_rows'] == len(original) - result['output_rows'] > 0
    public = {table: [{key: value for key, value in row.items() if not key.startswith('__')}
                      for row in rows] for table, rows in data.items()}
    assert PUBLIC_AUDIT.audit_campaign_eligibility(public)['passed'] is True


@pytest.mark.parametrize('seed', [7, 11, 29])
def test_native_campaign_baseline_exposes_time_and_segment_eligibility_gaps(seed):
    public = {table: [{key: value for key, value in row.items() if not key.startswith('__')}
                      for row in rows] for table, rows in run_campaign_case(seed).items()}
    observed = campaign_observations(public)
    assert observed['retention_upsell_without_effective_customer'] > 0
    assert observed['retention_upsell_segment_mismatch'] > 0
    assert observed['acquisition_contacts'] > 0
