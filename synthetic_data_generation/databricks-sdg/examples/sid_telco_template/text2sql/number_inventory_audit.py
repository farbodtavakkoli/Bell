"""Public-column audit of telephone allocation, service type and current custody."""
from collections import Counter,defaultdict
from datetime import date,datetime,time

TELEPHONE={'mobile_voice':'mobile','mobile_data':'mobile','messaging':'mobile','voip':'geographic'}

def instant(value):
    if value is None:return None
    if isinstance(value,datetime):return value.replace(tzinfo=None)
    if isinstance(value,date):return datetime.combine(value,time.min)
    return datetime.fromisoformat(str(value).replace('Z','+00:00')).replace(tzinfo=None)

def audit_number_inventory(data,as_of):
    """Validate the reference scenario's explicit one-line-per-product, no-reuse model."""
    as_of=instant(as_of)
    products={r['product_id']:r for r in data['commercial.product']}
    offerings={r['product_offering_id']:r for r in data['commercial.product_offering']}
    product_specs={r['product_specification_id']:r for r in data['commercial.product_specification']}
    specs={r['service_specification_id']:r for r in data['service.service_specification']}
    numbers={r['phone_number_id']:r for r in data['network.msisdn']}
    services={r['customer_facing_service_id']:r for r in data['service.customer_facing_service']}
    issues=[];allocated=defaultdict(list);references=defaultdict(list);counts=Counter()
    def issue(kind,key):issues.append({'kind':kind,'key':key})
    if len(numbers)!=len(data['network.msisdn']):issue('duplicate_number_id',None)
    strings=[r['phone_number'] for r in numbers.values()]
    if len(strings)!=len(set(strings)):issue('duplicate_telephone_string',None)
    for key,number in numbers.items():
        owner=number.get('allocation_product_id');assigned=instant(number.get('assigned_at'))
        counts[number['number_status']]+=1
        if owner is None:
            if assigned is not None:issue('unallocated_assignment_date',key)
            if number['number_status'] not in {'available','reserved'}:issue('unallocated_custody_state',key)
            continue
        allocated[owner].append(number)
        product=products.get(owner)
        if product is None:issue('missing_allocation_product',key);continue
        offering=offerings.get(product['product_offering_id'])
        ps=product_specs.get(offering['product_specification_id']) if offering else None
        family=ps.get('product_family') if ps else None
        if family not in {'mobile','voip'} or not offering or offering.get('offering_type')!='plan':issue('nontelephone_product_allocation',key)
        expected='mobile' if family=='mobile' else 'geographic'
        if number['number_type']!=expected:issue('allocation_number_type',key)
        if assigned!=instant(product['start_date']):issue('allocation_start',key)
        ended=instant(product.get('termination_date'))
        released=product.get('product_status')=='terminated' and ended is not None and ended<=as_of
        state=('ported_out' if product.get('termination_reason')=='port_out' else 'quarantined') if released else 'assigned'
        if number['number_status']!=state:issue('allocation_custody_state',key)
    for product in products.values():
        offering=offerings.get(product['product_offering_id'])
        ps=product_specs.get(offering['product_specification_id']) if offering else None
        if offering and offering.get('offering_type')=='plan' and ps and ps.get('product_family') in {'mobile','voip'}:
            if len(allocated[product['product_id']])!=1:issue('telephone_product_allocation_count',product['product_id'])
    active=0;shared=0
    for key,service in services.items():
        spec=specs.get(service['service_specification_id'])
        kind=spec.get('service_type') if spec else None
        number_id=service.get('phone_number_id')
        if kind not in TELEPHONE:
            if number_id is not None:issue('nontelephone_service_number',key)
            continue
        if number_id is None:issue('telephone_service_without_number',key);continue
        number=numbers.get(number_id)
        if number is None:issue('missing_service_number',key);continue
        references[number_id].append(service)
        if number.get('allocation_product_id')!=service['product_id']:issue('service_allocation_product',key)
        if number['number_type']!=TELEPHONE[kind]:issue('service_number_type',key)
        start,end=instant(service['start_date']),instant(service.get('end_date'))
        assigned=instant(number.get('assigned_at'))
        if assigned is None or start is None or assigned>start:issue('service_before_number_assignment',key)
        if start is not None and start<=as_of and (end is None or as_of<end):
            active+=1
            if number['number_status']!='assigned':issue('live_service_number_not_assigned',key)
    for key,rows in references.items():
        if len(rows)>1:shared+=1
        if len({r['product_id'] for r in rows})>1:issue('number_reused_across_products',key)
        if len({products[r['product_id']]['customer_id'] for r in rows if r['product_id'] in products})>1:issue('number_reused_across_customers',key)
    completed=Counter()
    for request in data.get('network.number_portability_request',[]):
        if request.get('request_status')!='completed':continue
        key=request['number_portability_request_id'];completed[request['direction']]+=1
        service=services.get(request.get('customer_facing_service_id'))
        number=numbers.get(request.get('phone_number_id'))
        if not service or not number:issue('completed_port_missing_allocation',key);continue
        product=products.get(service['product_id'])
        if number.get('allocation_product_id')!=service['product_id'] or request['phone_number_id']!=service.get('phone_number_id'):
            issue('completed_port_allocation',key)
        if not product or request.get('customer_id')!=product['customer_id']:issue('completed_port_customer',key)
        if request['direction']=='port_out' and instant(request.get('completed_at')) is not None and instant(request['completed_at'])<=as_of and number['number_status']!='ported_out':
            issue('completed_port_out_custody',key)
    return {'passed':not issues,'public_columns_only':True,'as_of':as_of.isoformat(),'numbers':len(numbers),
            'allocated_products':len(allocated),'spare_numbers':sum(r.get('allocation_product_id') is None for r in numbers.values()),
            'live_telephone_services':active,'same_product_shared_numbers':shared,'number_status_counts':dict(counts),
            'completed_port_counts':dict(completed),'violations':issues,'scenario_assumptions':{
                'one_telephone_line_per_telephone_product':True,'mobile_data_uses_msisdn':True,'number_recycling':False,
                'ordinary_voip_number_type':'geographic','spare_stock':'illustrative available inventory, not an operator measurement'}}
