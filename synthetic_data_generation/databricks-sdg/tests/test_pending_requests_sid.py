"""Outstanding requests stay isolated in the complete reference schema."""
from datetime import date
import json
from pathlib import Path

from telco_synthetic_data_framework.generate import World,draft_volumes,generate


def test_complete_sid_native_world_keeps_explicit_request_chains_and_generic_fulfillment_separate():
    root=Path(__file__).resolve().parents[1]
    spec=json.loads((root/'examples/sid_telco_template/schema_spec.json').read_text())
    binding=spec['generation']['binding'];volumes=draft_volumes(spec,4)
    # Keep identity reservation capacity explicit for the bounded scenario.
    volumes['commercial.party']={'rows':12}
    volumes['commercial.party_role']['total']=8
    volumes['commercial.customer']['total']=4
    volumes['commercial.partner']['total']=4
    binding['parameters']['commercial_funnel']['pending_requests'].update(annual_rate=365,lead_hours=[8760,8760])
    world=World(seed=5,start=date(2026,1,1),end=date(2026,3,31),customers=4,
                history_years=6,churn_share=.035,net_growth_share=.015,volumes=volumes)
    data=generate(spec,world,binding)
    assert len(data)==199 and len(data['commercial.customer'])==4
    assert data['billing.account_credit_event']==[]
    mapped=[('commercial.product_order','product_order_id'),('commercial.product_order_item','product_order_item_id'),
            ('service.service_order','service_order_id'),('service.service_order_item','service_order_item_id')]
    request_ids={name:{r[key] for r in data[name] if r.get('__meta',{}).get('commercial_request')} for name,key in mapped}
    assert min(map(len,request_ids.values()))>0 and len({len(v) for v in request_ids.values()})==1
    for name,key,column,parent in [
        ('commercial.product_order_item','product_order_item_id','product_order_id','commercial.product_order'),
        ('service.service_order','service_order_id','product_order_id','commercial.product_order'),
        ('service.service_order_item','service_order_item_id','service_order_id','service.service_order'),
        ('service.service_order_item','service_order_item_id','product_order_item_id','commercial.product_order_item')]:
        for row in data[name]:
            assert (row[key] in request_ids[name])==(row[column] in request_ids[parent])
    ordinary=[r for r in data['service.service_order_item'] if r['service_order_item_id'] not in request_ids['service.service_order_item']]
    assert ordinary
    for row in data['service.service_order_item']:
        if row['service_order_item_id'] in request_ids['service.service_order_item']:
            assert row['customer_facing_service_id'] is None and row['completed_at'] is None
