"""Explicit relative timestamps preserve their source clock near the snapshot."""
from copy import deepcopy
from datetime import date,datetime,timedelta
import pytest
from telco_synthetic_data_framework.generate import World,generate,KeyedRandom,finalize_row


def table():
    return {'name':'ops.notification','primary_key':['id'],'foreign_keys':[],
      'columns':[{'name':'id','type':'string','nullable':False,'role':'identifier'},
        {'name':'scheduled','type':'timestamp','nullable':False,'role':'event_time','offset':{'from':'sent','hours':[0,0]}},
        {'name':'sent','type':'timestamp','nullable':False,'role':'created_at'},
        {'name':'complete','type':'timestamp','nullable':False,'role':'event_time','offset':{'from':'sent','hours':[0,0]}}],
      'temporal_order':[['scheduled','sent'],['sent','complete']]}


@pytest.mark.parametrize('microseconds',[0,1,123456,999999])
def test_temporary_schedule_cannot_move_the_event_clock_past_the_snapshot(microseconds):
    t=table();at=datetime(2026,10,30,23,59,59,microseconds);end=datetime(2026,10,31,23,59,59,999999)
    row={'id':'n1','scheduled':at+timedelta(days=4),'sent':at,'complete':at}
    finalize_row(t,row,start=at,ended=None,limit=end,key=('ops.notification','n1'),index=0,
                 rng=KeyedRandom(7),snapshot=end,parents=[],resolve=lambda *a:None,preset={})
    assert row['sent']==row['scheduled']==row['complete']==row['__start']==at


def test_generated_messages_keep_complete_current_period_chronology():
    spec={'name':'offset-clock','tables':[table()]}
    world=World(seed=31,start=date(2026,8,1),end=date(2026,10,31),customers=10,
                volumes={'ops.notification':{'rows':1500,'in_window':True,'churn_share':0}})
    data=generate(spec,world,{})['ops.notification']
    assert len(data)==1500
    assert all(world.start_ts<=r['scheduled']<=r['sent']<=r['complete']<=world.end_ts for r in data)
    assert data==generate(deepcopy(spec),world,{})['ops.notification']


def test_omitting_offsets_retains_ordinary_ordering():
    t=table()
    for c in t['columns']:c.pop('offset',None)
    at=datetime(2026,9,1);end=datetime(2026,10,31,23,59,59)
    row={'id':'n1','scheduled':at+timedelta(days=1),'sent':at,'complete':at}
    finalize_row(t,row,start=at,ended=None,limit=end,key=('ops.notification','n1'),index=0,
                 rng=KeyedRandom(7),snapshot=end,parents=[],resolve=lambda *a:None,preset={})
    assert row['scheduled']<=row['sent']<=row['complete']<=end
