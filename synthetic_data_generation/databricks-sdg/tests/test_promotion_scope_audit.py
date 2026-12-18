"""Public enrollment history distinguishes real eligibility from current stock."""
from copy import deepcopy
from datetime import date, datetime
import importlib.util
from pathlib import Path

import pytest

path=Path(__file__).resolve().parents[1]/'examples/sid_telco_template/text2sql/promotion_scope_audit.py'
loader=importlib.util.spec_from_file_location('historical_promotion_audit',path)
module=importlib.util.module_from_spec(loader)
loader.loader.exec_module(module)


def data():
    return {'commercial.product':[dict(product_id='P',product_offering_id='NEW',product_status='active')],
            'commercial.product_offering_history':[
                dict(product_id='P',product_offering_id='OLD',valid_from=datetime(2026,1,1),valid_to=datetime(2026,2,1)),
                dict(product_id='P',product_offering_id='NEW',valid_from=datetime(2026,2,1),valid_to=None)],
            'commercial.promotion':[dict(promotion_id='PROMO',product_offering_id='OLD',valid_from=date(2026,1,1),valid_to=date(2026,1,31))],
            'commercial.product_price_alteration':[dict(product_price_alteration_id='A',product_id='P',promotion_id='PROMO',
                valid_from=datetime(2026,1,20),valid_to=datetime(2026,3,1))]}


def kinds(rows):
    return [item['kind'] for item in module.audit_promotion_scope(rows)['violations']]


def test_enrollment_before_plan_change_uses_its_unique_historical_offer_without_mutation():
    rows=data();before=deepcopy(rows)
    result=module.audit_promotion_scope(rows)
    assert result['passed'] and result['promotion_links_checked']==1
    assert rows==before


def test_terminated_product_uses_effective_history_instead_of_unrelated_current_stock():
    rows=data();rows['commercial.product'][0].update(product_status='terminated',termination_date=datetime(2026,2,1))
    rows['commercial.product_offering_history']=rows['commercial.product_offering_history'][:1]
    assert module.audit_promotion_scope(rows)['passed']


@pytest.mark.parametrize('table', ['commercial.promotion','commercial.product_offering_history'])
def test_wrong_historical_offer_fails_even_if_the_current_stock_matches(table):
    rows=data();rows[table][0]['product_offering_id']='NEW'
    assert 'offer_scope_mismatch' in kinds(rows)


def test_history_boundary_excludes_ended_offer_and_includes_new_offer():
    rows=data();rows['commercial.product_price_alteration'][0]['valid_from']=datetime(2026,2,1)
    rows['commercial.promotion'][0].update(product_offering_id='NEW',valid_to=date(2026,2,1))
    assert module.audit_promotion_scope(rows)['passed']
    rows['commercial.promotion'][0]['product_offering_id']='OLD'
    assert 'offer_scope_mismatch' in kinds(rows)


@pytest.mark.parametrize('alteration,passed',[(datetime(2026,1,31,23,59,59,999999),True),(datetime(2026,2,1),False)])
def test_date_only_enrollment_end_includes_the_complete_final_day(alteration,passed):
    rows=data();rows['commercial.product_price_alteration'][0]['valid_from']=alteration
    assert module.audit_promotion_scope(rows)['passed'] is passed


def test_overlapping_or_duplicate_effective_history_fails_instead_of_choosing_a_row():
    rows=data();rows['commercial.product_offering_history'].append(deepcopy(rows['commercial.product_offering_history'][0]))
    assert 'ambiguous_effective_offering_history' in kinds(rows)


@pytest.mark.parametrize('change', ['no_table','empty','gap'])
def test_missing_effective_history_never_falls_back_to_current_stock(change):
    rows=data();rows['commercial.product'][0]['product_offering_id']='OLD'
    if change=='no_table':rows.pop('commercial.product_offering_history')
    elif change=='empty':rows['commercial.product_offering_history']=[]
    else:rows['commercial.product_offering_history'][0]['valid_to']=datetime(2026,1,19)
    assert 'missing_effective_offering_history' in kinds(rows)


@pytest.mark.parametrize('end',[datetime(2026,1,1),datetime(2025,12,31)])
def test_nonpositive_history_interval_is_invalid(end):
    rows=data();rows['commercial.product_offering_history'][0]['valid_to']=end
    assert 'invalid_offering_history_interval' in kinds(rows)


def test_unrestricted_promotion_keeps_unique_history_and_enrollment_requirements():
    rows=data();rows['commercial.promotion'][0]['product_offering_id']=None
    assert module.audit_promotion_scope(rows)['passed']
    rows['commercial.product_offering_history']=[]
    assert not module.audit_promotion_scope(rows)['passed']
