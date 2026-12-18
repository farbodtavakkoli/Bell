"""The normalized reference scenario retains one coherent customer ownership graph."""
from collections import defaultdict
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.generate import World, generate, public_rows


@pytest.fixture(scope='module')
def published_world():
    root = Path(__file__).resolve().parents[1] / 'examples' / 'tmf_oda_multidomain'
    spec, world, binding = [json.loads((root / name).read_text())
                            for name in ['schema_spec.json', 'world.json', 'binding.json']]
    data = generate(spec, World.from_dict(world), binding)
    from _association_projection_probe import expected_projections
    data.update(expected_projections(spec,data,binding,world))
    return {name: public_rows(rows) for name, rows in data.items()}


def owners(data):
    customer_party = {row['id']: row['engaged_party_id'] for row in data['oda_inventory.customer']}
    role_party = {row['id']: row['engaged_party_id'] for row in data['oda_party.party_role__party']}
    accounts, roles, billing = defaultdict(set), defaultdict(set), defaultdict(set)
    for row in data['oda_inventory.customer_account']:
        accounts[row['account_id']].add(customer_party[row['customer_id']])
    for row in data['oda_account_billing.account_related_party']:
        roles[row['account_id']].add(role_party[row['related_party_id']])
    for row in data['oda_account_billing.billing_account_related_party']:
        billing[row['billing_account_id']].add(role_party[row['related_party_id']])
    return accounts, roles, billing


def test_customer_and_role_paths_assign_the_same_account_owner(published_world):
    data = published_world
    accounts, roles, billing = owners(data)
    assert len(accounts) == len(data['oda_inventory.account']) == 500
    assert dict(accounts) == dict(roles)
    assert all(len(group) == 1 for group in accounts.values())
    assert len(billing) == len(data['oda_account_billing.billing_account']) == 500
    assert set.union(*billing.values()) == set.union(*accounts.values())


def test_cash_receipts_belong_to_the_billed_customer(published_world):
    data = published_world
    accounts, _, billing = owners(data)
    bills = {row['id']: row for row in data['oda_account_billing.customer_bill']}
    applications = {row['id']: row for row in data['oda_account_billing.applied_payment']}
    payments = {row['id']: row for row in data['oda_account_billing.payment']}
    assert len(payments) > 0
    for link in data['oda_account_billing.customer_bill_applied_payment']:
        bill = bills[link['customer_bill_id']]
        payment = payments[applications[link['applied_payment_id']]['payment_id']]
        assert billing[bill['billing_account_id']] == accounts[payment['account_id']]


def test_consumption_facts_use_one_correct_physical_measure_per_event(published_world):
    data = published_world
    offers = {r['id']:r['name'] for r in data['oda_inventory.product_offering']}
    products = {r['id'] for r in data['oda_inventory.product']
                if offers[r['product_offering_id']] not in {'Mobile Roaming Add-on','Fixed Security Add-on'}}
    events = {r['id']: r for r in data['oda_usage.cdr']}
    facts = defaultdict(list)
    for row in data['oda_usage.cdr_characteristic']:
        facts[row['cdr_id']].append(row)
    names = {'data': ('volume_mb', 1, 750), 'voice': ('duration_seconds', 30, 600),
             'sms': ('message_count', 1, 1)}
    assert {r['product_ref_id'] for r in events.values()} == products
    assert set(facts) == set(events)
    for identity, event in events.items():
        assert len(facts[identity]) == 1
        measure = facts[identity][0]
        name, low, high = names[event['cdr_type']]
        assert measure['name'] == name and measure['value_type'] == 'number'
        assert low <= measure['value_number'] <= high
        assert event['amount_unit'] == 'USD'
        assert event['tax_included_rating_amount_unit'] == 'USD'


def test_quote_conversions_preserve_identity_and_chronology(published_world):
    data = published_world
    quotes = {r['id']: r for r in data['oda_product_order.quote']}
    orders = {r['id']: r for r in data['oda_product_order.product_order']}
    links = data['oda_product_order.product_order_quote']
    assert {r['quote_id'] for r in data['oda_product_order.quote_related_party']} == set(quotes)
    assert len({r['quote_id'] for r in links}) == len(links) > 0
    for link in links:
        assert quotes[link['quote_id']]['quote_date'] <= orders[link['product_order_id']]['creation_date']


def test_contract_participation_follows_actual_party_subtypes(published_world):
    data = published_world
    organizations = {r['id'] for r in data['oda_inventory.organization']}
    customers = {r['id']: r for r in data['oda_inventory.customer']}
    agreements = {r['id']: r for r in data['oda_agreement.agreement__agreement']}
    signed = {r['customer_id'] for r in data['oda_inventory.customer_agreement']
              if agreements[r['agreement_id']]['status'] == 'active'}
    business = {k for k, r in customers.items() if r['engaged_party_id'] in organizations}
    consumer = set(customers) - business
    assert len(signed & business) / len(business) > 0.8
    assert 0.3 < len(signed & consumer) / len(consumer) < 0.7


def test_appointments_have_one_identifiable_party_and_actual_order_links(published_world):
    data = published_world
    appointments = {r['id'] for r in data['oda_engagement.appointment']}
    parties = {r['id']: r['party_id'] for r in data['oda_inventory.related_party']}
    owners = defaultdict(set)
    for row in data['oda_engagement.appointment_related_party']:
        owners[row['appointment_id']].add(parties[row['related_party_id']])
    assert set(owners) == appointments
    assert all(len(group) == 1 for group in owners.values())
    items = {r['id']: r for r in data['oda_service_order.service_order_item']}
    linked = {items[r['service_order_item_id']]['appointment_id']
              for r in data['oda_service_order.service_order_service_order_item']}
    assert len(linked & appointments) > len(appointments) / 2



def test_service_order_items_retain_real_appointments_and_services(published_world):
    data = published_world
    items = {r['id']: r for r in data['oda_service_order.service_order_item']}
    appointments = {r['id'] for r in data['oda_engagement.appointment']}
    services = {r['id'] for r in data['oda_inventory.service']}
    assert items and all(r['appointment_id'] in appointments and r['service_id'] in services for r in items.values())
    assert all(items[r['service_order_item_id']]['service_id'] in services
               for r in data['oda_service_order.service_order_service_order_item'])


def test_product_order_items_preserve_actual_product_and_plan(published_world):
    data = published_world
    products = {r['id']: r for r in data['oda_inventory.product']}
    items = data['oda_product_order.product_order_item']
    assert {r['product_id'] for r in items} == set(products)
    assert all(r['product_offering_id'] == products[r['product_id']]['product_offering_id'] for r in items)


def test_recurring_charges_match_public_product_activation_and_bill_totals(published_world):
    from decimal import Decimal, ROUND_HALF_UP
    data = published_world
    products = {r['id']: r for r in data['oda_inventory.product']}
    bills = {r['id']: r for r in data['oda_account_billing.customer_bill']}
    lines = defaultdict(list)
    cents = lambda value: int((Decimal(str(value))*100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    for line in data['oda_account_billing.applied_customer_billing_rate']:
        product = products[line['product_id']]
        assert product['start_date'] <= line['date']
        assert product['termination_date'] is None or line['date'] < product['termination_date']
        assert line['billing_account_id'] == bills[line['bill_id']]['billing_account_id']
        lines[line['bill_id']].append(line)
    assert set(lines) == set(bills)
    for identity, bill in bills.items():
        for column in ['tax_excluded_amount_value', 'tax_included_amount_value']:
            assert sum(cents(line[column]) for line in lines[identity]) == cents(bill[column])


def test_completed_receipt_status_dates_equal_received_dates(published_world):
    from datetime import datetime
    payments = published_world['oda_account_billing.payment']
    assert payments
    assert all(p['status'] == 'completed' and p['status_date'] == p['payment_date']
               and p['status_date'] <= datetime(2026,10,31,23,59,59) for p in payments)


def test_support_channels_cover_every_interaction_without_sales_roles(published_world):
    data=published_world
    wrappers={r['id']:r for r in data['oda_product_order.related_channel']}
    channels=defaultdict(list)
    for row in data['oda_engagement.party_interaction_related_channel']:
        channels[row['party_interaction_id']].append(wrappers[row['related_channel_id']])
    assert set(channels)=={r['id'] for r in data['oda_engagement.party_interaction']}
    assert all(len(rows)==1 and rows[0]['role']=='support' for rows in channels.values())
    assert all(wrappers[r['channel_id']]['role']=='sales' for r in data['oda_product_order.product_order_channel'])


def test_changes_target_actual_live_services_in_the_reporting_period(published_world):
    from datetime import datetime
    data=published_world
    changes={r['id']:r for r in data['oda_change.change_request']}
    targets={r['id']:r for r in data['oda_change.target_entity']}
    services={r['id']:r for r in data['oda_inventory.service']}
    links=data['oda_change.change_request_target_entity']
    assert len(changes)==180
    assert {r['change_request_id'] for r in links}==set(changes)
    for link in links:
        change=changes[link['change_request_id']]
        target=targets[link['target_entity_id']]
        service=services[target['service_id']]
        assert target['resource_id'] is None
        assert datetime(2026,8,1)<=change['request_date']<=datetime(2026,10,31,23,59,59)
        assert service['start_date']<=change['request_date']
        assert service['end_date'] is None or change['request_date']<service['end_date']


def test_usage_types_match_actual_access_plan_capabilities(published_world):
    data=published_world
    offers={r['id']:r['name'] for r in data['oda_inventory.product_offering']}
    products={r['id']:offers[r['product_offering_id']] for r in data['oda_inventory.product']}
    by_plan=defaultdict(set)
    for row in data['oda_usage.cdr']:
        by_plan[products[row['product_ref_id']]].add(row['cdr_type'])
    assert by_plan['Fixed Voice Home']=={'voice'}
    assert all(by_plan[plan]=={'data'} for plan in ['Fixed Fibre 100','Fixed Fibre 300','Fixed Fibre 1000','Business Dedicated Access'])
    assert 'voice' not in by_plan['IoT Mobile Connect']
    assert not by_plan['Mobile Roaming Add-on'] and not by_plan['Fixed Security Add-on']


def test_resources_have_locations_and_specification_compatible_subtypes(published_world):
    from datetime import datetime
    data=published_world
    resources={r['id']:r for r in data['oda_inventory.resource']}
    specs={r['id']:r['name'] for r in data['oda_inventory.resource_specification']}
    wrappers={r['id']:r for r in data['oda_inventory.related_place']}
    places={r['id'] for r in data['oda_inventory.place']}
    assert resources and all(wrappers[r['place_id']]['place_id'] in places for r in resources.values())
    assert all(specs[resources[r['id']]['resource_specification_id']]!='Virtual Network Function'
               for r in data['oda_inventory.physical_resource'])
    assert all(specs[resources[r['id']]['resource_specification_id']]=='Virtual Network Function'
               for r in data['oda_inventory.logical_resource'])
    assert sum(r['start_operating_date']<=datetime(2026,10,31,23,59,59)
               and (r['end_operating_date'] is None or r['end_operating_date']>datetime(2026,10,31,23,59,59))
               for r in resources.values())>len(resources)/2



def test_shipping_items_have_exact_ownership_and_actual_hardware(published_world):
    data=published_world
    orders={r['id']:r for r in data['oda_product_order.product_order']}
    shipping={r['id']:r for r in data['oda_logistics.shipping_order']}
    items={r['id']:r for r in data['oda_logistics.shipping_order_item']}
    offers={r['id']:r['name'] for r in data['oda_inventory.product_offering']}
    links=data['oda_logistics.shipping_order_shipping_order_item']
    assert shipping and len(links)==len(shipping)==len(items)
    assert {r['shipping_order_id'] for r in links}==set(shipping)
    assert {r['shipping_order_item_id'] for r in links}==set(items)
    hardware={'Wi-Fi Router','Broadband Modem','5G SIM Card','Enterprise Router'}
    assert all(offers[r['product_offering_id']] in hardware and r['quantity']=='1' for r in items.values())
    assert all(orders[r['product_order_id']]['state']=='completed'
               and orders[r['product_order_id']]['creation_date']<=r['creation_date'] for r in shipping.values())


def test_service_impact_counts_and_cause_locations_are_public_and_exact(published_world):
    from collections import Counter
    data=published_world
    problems={r['id']:r for r in data['oda_inventory.service_problem']}
    services={r['id']:r for r in data['oda_inventory.service']}
    resources={r['id']:r for r in data['oda_inventory.resource']}
    links=data['oda_inventory.service_problem_affected_service']
    counts=Counter(r['service_problem_id'] for r in links)
    assert problems and all(counts[k]==p['affected_number_of_services'] for k,p in problems.items())
    assert len(set(counts.values()))>3
    assert all(services[r['affected_service_id']]['service_specification_id']==
               services[problems[r['service_problem_id']]['root_cause_service_id']]['service_specification_id'] for r in links)
    locations={r['service_problem_id']:r['affected_location_id'] for r in data['oda_inventory.service_problem_affected_location']}
    causes={r['service_problem_id']:r['affected_resource_id'] for r in data['oda_inventory.service_problem_affected_resource']}
    assert all(causes[k]==p['root_cause_resource_id'] and
               locations[k]==resources[p['root_cause_resource_id']]['place_id'] for k,p in problems.items())


def test_commercial_order_items_and_quotes_retain_one_actual_customer(published_world):
    data=published_world
    account,_,billing=owners(data)
    products={r['id']:r for r in data['oda_inventory.product']}
    orders={r['id']:r for r in data['oda_product_order.product_order']}
    items={r['id']:r for r in data['oda_product_order.product_order_item']}
    links=data['oda_product_order.product_order_product_order_item']
    assert len({r['product_order_item_id'] for r in links})==len(links)>0
    for r in links:
        order,product=orders[r['product_order_id']],products[items[r['product_order_item_id']]['product_id']]
        assert billing[order['billing_account_id']]==account[product['billing_account_id']]
        assert product['start_date']<=order['creation_date']
        assert product['termination_date'] is None or order['creation_date']<product['termination_date']
    parties={r['id']:r['party_id'] for r in data['oda_inventory.related_party']}
    quote_party={r['quote_id']:parties[r['related_party_id']] for r in data['oda_product_order.quote_related_party']}
    converted=data['oda_product_order.product_order_quote']
    assert any(orders[r['product_order_id']]['state']!='completed' for r in converted)
    assert all(billing[orders[r['product_order_id']]['billing_account_id']]=={quote_party[r['quote_id']]} for r in converted)


def test_eligibility_events_have_current_dates_and_valid_owned_follow_on_orders(published_world):
    from datetime import datetime
    data=published_world
    _,_,billing=owners(data)
    quals={r['id']:r for r in data['oda_preorder.product_offering_qualification']}
    parties={r['id']:r['party_id'] for r in data['oda_inventory.related_party']}
    qp={r['product_offering_qualification_id']:parties[r['related_party_id']] for r in data['oda_preorder.product_offering_qualification_related_party']}
    assert set(qp)==set(quals) and len(qp)==200
    assert {q['product_offering_qualification_date'].month for q in quals.values()}=={8,9,10}
    assert all(datetime(2026,8,1)<=q['product_offering_qualification_date']<=datetime(2026,10,31,23,59,59) for q in quals.values())
    orders={r['id']:r for r in data['oda_product_order.product_order']}
    item_order={r['product_order_item_id']:orders[r['product_order_id']] for r in data['oda_product_order.product_order_product_order_item']}
    links=data['oda_product_order.product_order_item_qualification']
    assert links
    for r in links:
        q,o=quals[r['qualification_id']],item_order[r['product_order_item_id']]
        assert q['product_offering_qualification_date']<=o['creation_date']<=q['expiration_date']
        assert o['state'] not in {'failed','cancelled'}
        assert billing[o['billing_account_id']]=={qp[q['id']]}


def test_bills_products_and_iot_services_have_complete_public_ownership(published_world):
    data=published_world
    account,_,billing=owners(data)
    roles={r['id']:r['engaged_party_id'] for r in data['oda_party.party_role__party']}
    parties={r['id']:r['party_id'] for r in data['oda_inventory.related_party']}
    bills={r['id']:r for r in data['oda_account_billing.customer_bill']}
    links=data['oda_account_billing.customer_bill_related_party']
    assert {r['customer_bill_id'] for r in links}==set(bills)
    assert all({roles[r['related_party_id']]}==billing[bills[r['customer_bill_id']]['billing_account_id']] for r in links)
    products={r['id']:r for r in data['oda_inventory.product']}
    plinks=data['oda_inventory.product_related_party']
    assert {r['product_id'] for r in plinks}==set(products)
    assert all({parties[r['related_party_id']]}==account[products[r['product_id']]['billing_account_id']] for r in plinks)
    iot={r['id'] for r in data['oda_iot_ai.iot_service']}
    owners_by_service=defaultdict(set)
    for r in data['oda_iot_ai.iot_service_related_party']:owners_by_service[r['iot_service_id']].add(parties[r['related_party_id']])
    assert set(owners_by_service)==iot and all(len(v)==1 for v in owners_by_service.values())


def test_product_specifications_and_addon_links_match_actual_plans(published_world):
    data=published_world
    products={r['id']:r for r in data['oda_inventory.product']}
    offers={r['id']:r['name'] for r in data['oda_inventory.product_offering']}
    specs={r['id']:r['name'] for r in data['oda_inventory.product_specification']}
    assert all(offers[r['product_offering_id']]==specs[r['product_specification_id']] for r in products.values())
    links=data['oda_inventory.product_child_product']
    children={r['child_product_id'] for r in links}
    assert links and len(children)==len(links)
    for r in links:
        parent,child=products[r['parent_product_id']],products[r['child_product_id']]
        assert parent['billing_account_id']==child['billing_account_id']
        assert parent['id'] not in children
        assert ('Mobile' in offers[parent['product_offering_id']] and offers[child['product_offering_id']]=='Mobile Roaming Add-on'
                or 'Fixed' in offers[parent['product_offering_id']] and offers[child['product_offering_id']]=='Fixed Security Add-on')


def test_current_messages_have_actual_customer_receivers(published_world):
    from datetime import datetime
    data=published_world
    messages={r['id']:r for r in data['oda_engagement.communication_message']}
    receivers={r['id']:r['party_id'] for r in data['oda_engagement.receiver']}
    parties={r['id']:r['party_id'] for r in data['oda_inventory.related_party']}
    customers={r['engaged_party_id'] for r in data['oda_inventory.customer']}
    links=data['oda_engagement.communication_message_receiver']
    assert len(links)==len(messages)==1500
    assert {r['communication_message_id'] for r in links}==set(messages)
    assert all(parties[receivers[r['receiver_id']]] in customers for r in links)
    assert all(datetime(2026,8,1)<=r['send_time']<=datetime(2026,10,31,23,59,59)
               and r['scheduled_send_time']<=r['send_time']<=r['send_time_complete'] for r in messages.values())


def test_portfolio_sizes_vary_and_agreements_follow_real_product_tiers(published_world):
    data=published_world
    products_by_account=defaultdict(list)
    offers={r['id']:r['name'] for r in data['oda_inventory.product_offering']}
    for r in data['oda_inventory.product']:products_by_account[r['billing_account_id']].append(r)
    assert len({len(v) for v in products_by_account.values()})>2
    links=data['oda_inventory.customer_agreement']
    assert links and len({r['agreement_id'] for r in links})==len(links)
    assert len({r['customer_id'] for r in links})==len(links)
    organizations={r['id'] for r in data['oda_inventory.organization']}
    customers={r['id']:r for r in data['oda_inventory.customer']}
    accounts={r['customer_id']:r['account_id'] for r in data['oda_inventory.customer_account']}
    signed={r['customer_id'] for r in links}
    premium={'Mobile Unlimited 5G','Mobile Family 5G','Fixed Fibre 1000','Fixed Fibre Premium','Business Mobile Unlimited','Business Fixed Fibre','Business Dedicated Access'}
    consumer={k for k,c in customers.items() if c['engaged_party_id'] not in organizations}
    assert all(not offers[p['product_offering_id']].startswith('Business ')
               for c in consumer for p in products_by_account[accounts[c]])
    high={c for c in consumer if any(offers[p['product_offering_id']] in premium and p['status']=='active' for p in products_by_account[accounts[c]])}
    standard=consumer-high
    assert high and standard
    assert len(high&signed)/len(high)>len(standard&signed)/len(standard)+0.3


def test_quote_follow_on_orders_preserve_cause_owner_and_window(published_world):
    data = published_world
    quotes = {r['id']: r for r in data['oda_product_order.quote']}
    orders = {r['id']: r for r in data['oda_product_order.product_order']}
    links = data['oda_product_order.product_order_quote']
    assert .25 < len(links) / len(quotes) < .65
    assert len({r['quote_id'] for r in links}) == len(links)
    assert len({r['product_order_id'] for r in links}) == len(links)
    for link in links:
        quote, order = quotes[link['quote_id']], orders[link['product_order_id']]
        assert 24 <= (order['creation_date']-quote['quote_date']).total_seconds()/3600 <= 120
        assert order['creation_date'] <= quote['expected_fulfillment_start_date']
        assert quote['state'] == 'completed'
        assert quote['effective_quote_completion_date'] == order['creation_date']


def test_addons_have_actual_compatible_owned_parent_holdings(published_world):
    data = published_world
    products = {r['id']:r for r in data['oda_inventory.product']}
    offers = {r['id']:r['name'] for r in data['oda_inventory.product_offering']}
    links = data['oda_inventory.product_child_product']
    assert len(links)>150
    children = {r['child_product_id'] for r in links}
    assert len(children)==len(links)
    for link in links:
        parent,child=products[link['parent_product_id']],products[link['child_product_id']]
        assert parent['id'] not in children
        assert parent['billing_account_id']==child['billing_account_id']
        assert 24<=(child['start_date']-parent['start_date']).total_seconds()/3600<=720
        assert parent['termination_date']==child['termination_date']
        label=offers[child['product_offering_id']]
        assert label in {'Mobile Roaming Add-on','Fixed Security Add-on'}
        assert ('Mobile' in offers[parent['product_offering_id']]) == (label=='Mobile Roaming Add-on')


def test_business_and_premium_offerings_have_active_service_commitments(published_world):
    data=published_world
    offers={r['id']:r for r in data['oda_inventory.product_offering']}
    catalog={r['id']:r for r in data['oda_product_catalog.product_offering__product_catalog']}
    slas={r['id']:r for r in data['oda_assurance.sla']}
    assert set(offers)==set(catalog)
    for identity,offer in offers.items():
        sla=catalog[identity]['service_level_agreement_id']
        if offer['name'].startswith('Business '):assert sla is not None
        if sla is not None:assert slas[sla]['approved'] and slas[sla]['state']=='active'
    products={r['id']:r for r in data['oda_inventory.product']}
    assert any(catalog[products[r['product_id']]['product_offering_id']]['service_level_agreement_id'] is not None
               for r in data['oda_account_billing.applied_customer_billing_rate'])


def test_tickets_retain_the_actual_customer_product_and_realizing_service(published_world):
    data=published_world
    accounts,_,_=owners(data)
    related={r['id']:r['party_id'] for r in data['oda_inventory.related_party']}
    ticket_party={r['trouble_ticket_id']:related[r['related_party_id']] for r in data['oda_inventory.trouble_ticket_related_party']}
    products={r['id']:r for r in data['oda_inventory.product']}
    entities={r['id']:r for r in data['oda_inventory.related_entity']}
    tickets={r['id']:r for r in data['oda_inventory.trouble_ticket']}
    pairs={(r['product_id'],r['realizing_service_id']) for r in data['oda_inventory.product_realizing_service']}
    links=data['oda_inventory.trouble_ticket_related_entity']
    assert len({r['trouble_ticket_id'] for r in links})==len(links)>len(tickets)*.8
    for row in links:
        ticket,entity=tickets[row['trouble_ticket_id']],entities[row['related_entity_id']]
        product=products[entity['product_id']]
        assert accounts[product['billing_account_id']]=={ticket_party[ticket['id']]}
        assert (product['id'],entity['service_id']) in pairs
        assert product['start_date']<=ticket['creation_date']
        assert product['termination_date'] is None or ticket['creation_date']<product['termination_date']


def test_product_order_item_billing_accounts_resolve_actual_inventory_ownership(published_world):
    data=published_world
    account,_,billing=owners(data)
    products={r['id']:r for r in data['oda_inventory.product']}
    items=data['oda_product_order.product_order_item']
    assert len(items)==len(products)
    for item in items:
        inventory_account=products[item['product_id']]['billing_account_id']
        assert item['billing_account_id'] in billing
        assert billing[item['billing_account_id']]==account[inventory_account]
        assert item['billing_account_id']!=inventory_account


def test_eligibility_led_orders_keep_original_check_owner_and_validity(published_world):
    data=published_world
    _,_,billing=owners(data)
    quals={r['id']:r for r in data['oda_preorder.product_offering_qualification']}
    orders={r['id']:r for r in data['oda_product_order.product_order']}
    parties={r['id']:r['party_id'] for r in data['oda_inventory.related_party']}
    owners_by_check={r['product_offering_qualification_id']:parties[r['related_party_id']]
                     for r in data['oda_preorder.product_offering_qualification_related_party']}
    links=data['oda_product_order.product_order_product_offering_qualification']
    assert len({r['product_offering_qualification_id'] for r in links})==len(links)>30
    assert not {r['product_order_id'] for r in links}&{r['product_order_id'] for r in data['oda_product_order.product_order_quote']}
    causal={(r['product_order_id'],r['product_offering_qualification_id']) for r in links}
    for r in links:
        q,o=quals[r['product_offering_qualification_id']],orders[r['product_order_id']]
        assert billing[o['billing_account_id']]=={owners_by_check[q['id']]}
        assert 24<=(o['creation_date']-q['product_offering_qualification_date']).total_seconds()/3600<=168
        assert o['creation_date']<=q['expiration_date']
    item_order={r['product_order_item_id']:r['product_order_id'] for r in data['oda_product_order.product_order_product_order_item']}
    for r in data['oda_product_order.product_order_item_qualification']:
        assert (item_order[r['product_order_item_id']],r['qualification_id']) in causal



def test_every_product_has_one_typed_access_technology_from_its_actual_offering(published_world):
    data=published_world
    products={r['id']:r for r in data['oda_inventory.product']}
    offers={r['id']:r['name'] for r in data['oda_inventory.product_offering']}
    expected={
        '5G': {'Mobile Essential 5G','Mobile Plus 5G','Mobile Unlimited 5G','Mobile Family 5G',
               'Business Mobile Essential','Business Mobile Unlimited','IoT Mobile Connect',
               'IoT Mobile Fleet','Mobile Roaming Add-on','5G SIM Card'},
        'FTTP': {'Fixed Fibre 100','Fixed Fibre 300','Fixed Fibre 1000','Fixed Fibre Premium',
                 'Business Fixed Fibre','Fixed Security Add-on','Wi-Fi Router','Broadband Modem'},
        '5G fixed wireless': {'Fixed Wireless Home','Fixed Wireless Plus'},
        'DSL': {'Fixed DSL Essential'},'PSTN': {'Fixed Voice Home'},
        'Dedicated Ethernet': {'Business Dedicated Access','Enterprise Router'},
    }
    rows=data['oda_inventory.product_characteristic']
    assert len(rows)==len(products)==len({r['product_id'] for r in rows})
    for row in rows:
        assert row['name']=='access_technology' and row['value_type']=='string'
        assert row['characteristic_id']=='access_technology' and row['value_index']==0
        assert offers[products[row['product_id']]['product_offering_id']] in expected[row['value_string']]
        assert all(row[k] is None for k in ['value_integer','value_number','value_boolean','value_object'])



def test_product_equipment_location_and_customer_paths_share_actual_public_entities(published_world):
    data=published_world
    products={r['id']:r for r in data['oda_inventory.product']}
    resources={r['id']:r for r in data['oda_inventory.resource']}
    accounts={r['account_id']:r['customer_id'] for r in data['oda_inventory.customer_account']}
    wrappers=data['oda_inventory.related_entity']
    assert len(wrappers)==len(products)==len({r['product_id'] for r in wrappers})
    pairs={(r['product_id'],r['realizing_resource_id']) for r in data['oda_inventory.product_realizing_resource']}
    places={(r['product_id'],r['place_id']) for r in data['oda_inventory.product_place']}
    assert pairs=={(r['product_id'],r['resource_id']) for r in wrappers}
    assert len(pairs)==len(products)
    for row in wrappers:
        assert row['customer_id']==accounts[products[row['product_id']]['billing_account_id']]
        resource=resources[row['resource_id']]
        assert resource['resource_specification_id'] in {'RESO-02','RESO-03'}
        assert (row['product_id'],resource['place_id']) in places
    alarmed={r['alarmed_object_id'] for r in data['oda_inventory.alarm']}
    exposed={p for p,r in pairs if r in alarmed}
    assert 0<len(exposed)<len(products)


def test_incident_customer_links_follow_actual_affected_services(published_world):
    data=published_world
    entities={r['id']:r for r in data['oda_inventory.related_entity']}
    affected={(r['service_problem_id'],r['affected_service_id']) for r in data['oda_inventory.service_problem_affected_service']}
    links=data['oda_inventory.service_problem_related_entity']
    assert len(links)>0
    for row in links:
        entity=entities[row['related_entity_id']]
        assert entity['customer_id'] is not None
        assert (row['service_problem_id'],entity['service_id']) in affected
    tix={r['id']:r for r in data['oda_inventory.trouble_ticket']}
    problems={r['id']:r for r in data['oda_inventory.service_problem']}
    ticket_service={r['trouble_ticket_id']:entities[r['related_entity_id']]['service_id']
                    for r in data['oda_inventory.trouble_ticket_related_entity']}
    for row in data['oda_inventory.service_problem_trouble_ticket']:
        problem,ticket=problems[row['service_problem_id']],tix[row['trouble_ticket_id']]
        assert (problem['id'],ticket_service[ticket['id']]) in affected
        assert problem['status'] not in {'rejected','cancelled'}
        assert problem['creation_date']<=ticket['creation_date']
        assert problem['resolution_date'] is None or ticket['creation_date']<=problem['resolution_date']



def test_refunds_keep_actual_payment_owner_amount_and_method(published_world):
    from decimal import Decimal
    data=published_world
    payments={r['id']:r for r in data['oda_account_billing.payment']}
    refunds=data['oda_account_billing.refund']
    assert 1<len(refunds)<len(payments)*.1
    assert len(refunds)==len({r['payment_id'] for r in refunds})
    for r in refunds:
        source=payments[r['payment_id']]
        assert r['account_id']==source['account_id'] and r['payment_method_id']==source['payment_method_id']
        assert source['status']==r['status']=='completed'
        assert source['payment_date']<r['refund_date']<=r['status_date']
        assert 0<r['total_amount_value']<=source['amount_value']
        assert round(r['amount_value']+r['tax_amount_value'],10)==r['total_amount_value']


def test_support_channels_follow_explicit_reference_weights(published_world):
    from collections import Counter
    data=published_world
    channels={r['id']:r['name'] for r in data['oda_inventory.channel']}
    wrappers={r['id']:r for r in data['oda_product_order.related_channel']}
    counts=Counter(channels[wrappers[r['related_channel_id']]['channel_id']]
                   for r in data['oda_engagement.party_interaction_related_channel'])
    total=sum(counts.values())
    assert counts['Contact Centre']>counts['Retail Store']*2
    assert counts['Online Self Service']>counts['Retail Store']*2
    assert .02<counts['Retail Store']/total<.2



def test_service_orders_finish_in_business_time_with_conditional_actual_dates(published_world):
    from datetime import datetime
    rows=published_world['oda_service_order.service_order']
    completed=[r for r in rows if r['state']=='completed']
    assert len(completed)>len(rows)*.7
    assert any(r['state'] in {'acknowledged','inProgress'} for r in rows)
    for r in rows:
        assert (r['completion_date'] is not None)==(r['state']=='completed')
        assert (r['cancellation_date'] is not None)==(r['state'] in {'cancelled','failed'})
        assert r['order_date']<=r['start_date']<=r['requested_start_date']
        if r['completion_date']:
            parse=lambda value:value if isinstance(value,datetime) else datetime.fromisoformat(value)
            hours=(parse(r['completion_date'])-parse(r['order_date'])).total_seconds()/3600
            assert 0<hours<=240
    orders={r['id']:r for r in completed}
    items={r['id']:r for r in published_world['oda_service_order.service_order_item']}
    products={r['realizing_service_id']:r['product_id'] for r in published_world['oda_inventory.product_realizing_service']}
    assert sum(r['service_order_id'] in orders and items[r['service_order_item_id']]['service_id'] in products
               for r in published_world['oda_service_order.service_order_service_order_item'])>50



def test_fixed_service_tests_cover_actual_activation_services(published_world):
    data=published_world
    services={r['id']:r for r in data['oda_inventory.service']}
    tests=data['oda_service_order.service_test']
    assert len(tests)>100
    assert len(tests)==len({r['related_service_id'] for r in tests})
    eligible={f'SERV-{i:02}' for i in [4,5,6,7,8,9,10,11,14,15]}
    for r in tests:
        source=services[r['related_service_id']]
        assert source['service_specification_id'] in eligible
        assert source['start_date']==r['start_date_time']<r['end_date_time']
        assert r['state']=='completed'
    tested={r['related_service_id'] for r in tests}
    orders={r['id'] for r in data['oda_service_order.service_order'] if r['state']=='completed'}
    items={r['id']:r for r in data['oda_service_order.service_order_item']}
    covered=[items[r['service_order_item_id']]['service_id'] in tested
             for r in data['oda_service_order.service_order_service_order_item'] if r['service_order_id'] in orders]
    assert any(covered) and not all(covered)



def test_care_specs_provide_usable_public_issue_categories(published_world):
    from collections import Counter
    data=published_world
    specs={r['id']:r['name'].lower() for r in data['oda_inventory.trouble_ticket_specification']}
    counts=Counter('outage' if 'outage' in specs[r['trouble_ticket_specification_id']] else
                   'billing' if 'billing' in specs[r['trouble_ticket_specification_id']] else 'other'
                   for r in data['oda_inventory.trouble_ticket'])
    assert counts['outage']>10 and counts['billing']>10 and counts['other']>10
    assert sum(counts.values())==len(data['oda_inventory.trouble_ticket'])
