"""Public DATE coverage includes its final microsecond without extending TIMESTAMPs."""
from datetime import date, datetime
import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
module = importlib.util.spec_from_file_location('campaign_audit_dates', ROOT /
    'examples/sid_telco_template/text2sql/campaign_eligibility_audit.py')
audit = importlib.util.module_from_spec(module)
module.loader.exec_module(audit)


def fixture(at, *, kind='retention', closed=date(2026, 1, 31), campaign_end=date(2026, 1, 31)):
    return {
        'commercial.party': [{'party_id': 'p'}],
        'commercial.party_role': [{'party_role_id': 'r', 'party_id': 'p'}],
        'commercial.customer': [{'customer_id': 'c', 'party_role_id': 'r',
            'customer_since': date(2026, 1, 1), 'closed_at': closed}],
        'commercial.market_segment': [],
        'commercial.campaign': [{'marketing_campaign_id': 'm', 'campaign_type': kind,
            'start_date': date(2026, 1, 1), 'end_date': campaign_end}],
        'commercial.campaign_response': [{'campaign_response_id': 'x', 'party_id': 'p',
            'marketing_campaign_id': 'm', 'customer_id': 'c', 'responded_at': at,
            'response_type': 'sent', 'product_order_id': None}],
    }


@pytest.mark.parametrize('raw', [date(2026, 1, 31), '2026-01-31'])
def test_date_end_includes_final_microsecond(raw):
    data = fixture(datetime(2026, 1, 31, 23, 59, 59, 999999), closed=raw, campaign_end=raw)
    assert audit.audit_campaign_eligibility(data)['passed']


@pytest.mark.parametrize('raw', [date(2026, 1, 31), '2026-01-31'])
def test_date_customer_context_closes_at_next_midnight(raw):
    data = fixture(datetime(2026, 2, 1), closed=raw, campaign_end=date(2026, 2, 2))
    with pytest.raises(AssertionError, match='contact_customer_not_effective'):
        audit.audit_campaign_eligibility(data)


@pytest.mark.parametrize('raw', [date(2026, 1, 31), '2026-01-31'])
def test_campaign_date_end_does_not_extend_into_next_day(raw):
    data = fixture(datetime(2026, 2, 1), closed=None, campaign_end=raw)
    with pytest.raises(AssertionError, match='contact_outside_campaign_interval'):
        audit.audit_campaign_eligibility(data)


@pytest.mark.parametrize('raw', [date(2026, 1, 31), '2026-01-31'])
def test_win_back_after_complete_date_day_starts_next_midnight(raw):
    data = fixture(datetime(2026, 2, 1), kind='win_back', closed=raw, campaign_end=date(2026, 2, 2))
    assert audit.audit_campaign_eligibility(data)['passed']


@pytest.mark.parametrize('kind', ['retention', 'win_back'])
def test_exact_timestamp_end_is_not_an_eligible_contact(kind):
    at = datetime(2026, 1, 31, 12, 34, 56, 123456)
    data = fixture(at, kind=kind, closed=at)
    with pytest.raises(AssertionError, match=('contact_customer_not_effective' if kind == 'retention'
                                            else 'win_back_requires_prior_closed_relationship')):
        audit.audit_campaign_eligibility(data)
