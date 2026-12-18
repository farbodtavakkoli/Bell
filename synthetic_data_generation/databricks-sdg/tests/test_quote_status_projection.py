"""Configured quote expiry preserves decisions and uses the public date boundary."""
from copy import deepcopy
from datetime import date, datetime
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.generate import KeyedRandom, finalize_row


class ForceLegacyLapse(KeyedRandom):
    def uniform(self, *parts):
        return 0.0


@pytest.mark.parametrize('state', ['accepted', 'rejected', 'cancelled', 'pending', 'expired'])
@pytest.mark.parametrize('deadline', [date(2026, 1, 31), date(2026, 3, 31), date(2026, 4, 1)])
def test_ordinary_finalization_applies_explicit_quote_expiry_without_overwriting_decisions(state, deadline):
    root=Path(__file__).resolve().parents[1]
    spec=json.loads((root/'examples/sid_telco_template/schema_spec.json').read_text())
    table=next(t for t in spec['tables'] if t['name']=='commercial.quote')
    start=datetime(2026, 1, 1);snapshot=datetime(2026, 3, 31, 23, 59, 59)
    preset={'quote_id':'Q','party_id':'P','sales_channel_id':'C','quote_status':state,
        'total_monthly_amount':50.0,'total_one_time_amount':0.0,'created_at':start,'valid_until':deadline}
    row={**deepcopy(preset),'__meta':{'commercial_funnel_fields':list(preset)}}
    finalize_row(table,row,start=start,ended=None,limit=snapshot,key=('quote',1),index=0,
        rng=ForceLegacyLapse(5),snapshot=snapshot,parents={},resolve=lambda _:None,preset=preset,catalog_entry=True)
    if state in {'accepted','rejected','cancelled'}:
        assert row['quote_status']==state
    elif deadline<snapshot.date():
        assert row['quote_status']=='expired'
    else:
        assert row['quote_status'] in table['expiry']['open_values']
    assert row['created_at'].date()<=row['valid_until']


def test_unconfigured_planned_end_retains_existing_lapse_heuristic():
    start=datetime(2026,1,1);snapshot=datetime(2026,3,31,23,59,59)
    table={'name':'sales.proposal','columns':[
        {'name':'id','type':'string','role':'identifier'},
        {'name':'state','type':'string','role':'status','allowed_values':['pending','accepted','expired']},
        {'name':'expires','type':'date','role':'planned_end'}],'primary_key':['id']}
    row={'id':'Q','state':'pending','expires':date(2026,1,31)}
    finalize_row(table,row,start=start,ended=None,limit=snapshot,key=('quote',1),index=0,
        rng=ForceLegacyLapse(5),snapshot=snapshot,parents={},resolve=lambda _:None,preset={},catalog_entry=True)
    assert row['state']=='expired'


def test_funnel_uses_date_only_validity_through_the_snapshot_day():
    from test_commercial_funnel import source_data
    from telco_synthetic_data_framework.commercial_funnel import CommercialFunnel
    from telco_synthetic_data_framework.commercial_promotions import CommercialPromotions
    spec,world,binding,data=source_data()
    world.start=date(2026,3,1);world.end=date(2026,3,31)
    cfg=binding['parameters']['commercial_funnel'];cfg['quote_valid_days']=30

    class SnapshotDayQuote(KeyedRandom):
        def uniform(self,*parts):
            if parts[0]=='funnel-quote-time':return 0.0
            if parts[0]=='funnel-quote-decision':return 0.75
            return super().uniform(*parts)

    rng=SnapshotDayQuote(5)
    base=CommercialPromotions(spec,binding,world,rng);funnel=CommercialFunnel(spec,binding,world,rng,base)
    funnel.count=lambda *args:1
    funnel.events={}
    quotes=funnel.quote_rows(data)
    assert quotes
    for quote in quotes:
        assert quote['__preset']['expires']==world.end
        assert quote['__preset']['state']=='pending'
