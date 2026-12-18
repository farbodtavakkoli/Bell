"""Verify number-port ownership and completion provenance from public columns."""
from collections import Counter
from datetime import datetime, timezone


def instant(value):
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed


def indexed(data, table, key):
    rows = data[table]
    result = {row[key]: row for row in rows}
    assert None not in result and len(result) == len(rows), ('portability_identity', table)
    return result


def audit_number_portability(data):
    """Require each completed port to retain its service, owner, number and cause.

    A completed outbound number port ends its referenced service. It does not imply
    whole-customer churn when that customer retains other services or products.
    """
    services = indexed(data, 'service.customer_facing_service', 'customer_facing_service_id')
    products = indexed(data, 'commercial.product', 'product_id')
    items = indexed(data, 'service.service_order_item', 'service_order_item_id')
    orders = indexed(data, 'service.service_order', 'service_order_id')
    product_orders = indexed(data, 'commercial.product_order', 'product_order_id')
    requests = indexed(data, 'network.number_portability_request', 'number_portability_request_id')
    counts = Counter()
    physical_completions = set()
    for key, request in requests.items():
        service = services[request['customer_facing_service_id']]
        product = products[service['product_id']]
        assert request['customer_id'] == product['customer_id'], ('portability_owner', key)
        assert request['phone_number_id'] == service['phone_number_id'] is not None, ('portability_number', key)
        at = instant(request['requested_at'])
        assert at >= instant(service['start_date']), ('portability_before_service', key)
        if service['end_date'] is not None:
            assert at <= instant(service['end_date']), ('portability_after_service', key)
        counts[request['direction'] + ':' + request['request_status']] += 1
        if request['request_status'] != 'completed':
            assert request['completed_at'] is None, ('unfinished_port_has_completion', key)
            assert request['source_service_order_item_id'] is None, ('unfinished_port_has_source', key)
            continue
        assert request['completed_at'] is not None, ('completed_port_missing_completion', key)
        physical_key = (request['phone_number_id'], request['direction'])
        assert physical_key not in physical_completions, ('duplicate_physical_port_completion', key)
        physical_completions.add(physical_key)
        completed = instant(request['completed_at'])
        assert at <= completed, ('portability_reversed_interval', key)
        if request['direction'] == 'port_out':
            assert request['source_service_order_item_id'] is None, ('outbound_port_has_add_item', key)
            assert (product['termination_reason'] == 'port_out' and product['product_status'] == 'terminated'
                    and service['service_status'] in {'terminated', 'inactive'}), ('outbound_port_without_termination', key)
            assert service['end_date'] is not None and completed == instant(service['end_date']), ('outbound_port_end', key)
            assert product['termination_date'] is not None and completed == instant(product['termination_date']), ('outbound_port_product_end', key)
        else:
            assert request['direction'] == 'port_in', ('unknown_port_direction', key)
            item = items[request['source_service_order_item_id']]
            order = orders[item['service_order_id']]
            product_order = product_orders[order['product_order_id']]
            assert item['action'] == 'add' and item['item_status'] == 'completed', ('inbound_port_without_add', key)
            assert item['customer_facing_service_id'] == service['customer_facing_service_id'], ('inbound_port_service', key)
            assert product_order['customer_id'] == request['customer_id'], ('inbound_port_order_owner', key)
            assert item['completed_at'] is not None and completed == instant(item['completed_at']), ('inbound_port_completion', key)
            if service['end_date'] is not None:
                assert completed <= instant(service['end_date']), ('inbound_port_after_service', key)
    return {'passed': True, 'public_columns_only': True, 'requests': len(requests),
            'direction_status_counts': dict(counts), 'owner_mismatches': 0,
            'number_mismatches': 0, 'unsupported_completed_ports': 0,
            'duplicate_physical_port_completions': 0}
