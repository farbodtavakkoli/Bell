"""Independent campaign eligibility and denominator audit from public rows."""
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone


def _require(condition, code, *details):
    if not condition:
        raise AssertionError((code, *details))


def _time(value, end=False):
    if value is None:
        return None
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, date):
        result = datetime.combine(value, time())
        if end:
            result += timedelta(days=1)
    else:
        result = datetime.fromisoformat(str(value))
        if end and len(str(value)) == 10:
            result += timedelta(days=1)
    return result.astimezone(timezone.utc).replace(tzinfo=None) if result.tzinfo else result


def _is_date(value):
    return ((isinstance(value, date) and not isinstance(value, datetime))
            or isinstance(value, str) and len(value) == 10)


def _index(data, table, key):
    result = {}
    for row in data[table]:
        identifier = row.get(key)
        _require(identifier is not None, 'missing_public_identity', table, key)
        _require(identifier not in result, 'duplicate_public_identity', table, identifier)
        result[identifier] = row
    return result


def audit_campaign_eligibility(data):
    parties = _index(data, 'commercial.party', 'party_id')
    roles = _index(data, 'commercial.party_role', 'party_role_id')
    customers = _index(data, 'commercial.customer', 'customer_id')
    segments = _index(data, 'commercial.market_segment', 'market_segment_id')
    campaigns = _index(data, 'commercial.campaign', 'marketing_campaign_id')
    contacts = _index(data, 'commercial.campaign_response', 'campaign_response_id')
    orders = _index(data, 'commercial.product_order', 'product_order_id') if 'commercial.product_order' in data else {}
    history = defaultdict(list)

    def owner(customer):
        _require(customer.get('party_role_id') in roles, 'customer_missing_role', customer.get('customer_id'))
        party = roles[customer['party_role_id']].get('party_id')
        _require(party in parties, 'role_missing_party', customer['party_role_id'])
        return party

    def interval(customer):
        start, end = _time(customer.get('customer_since')), _time(customer.get('closed_at'), end=True)
        _require(start is not None and (end is None or start <= end),
                 'invalid_customer_interval', customer.get('customer_id'))
        return start, end

    for customer in customers.values():
        interval(customer)
        history[owner(customer)].append(customer)
    counts, outcomes = Counter(), Counter()
    audience, prospective = set(), set()
    for identifier, row in contacts.items():
        party = row.get('party_id')
        _require(party in parties, 'contact_missing_party', identifier)
        campaign_id = row.get('marketing_campaign_id')
        _require(campaign_id in campaigns, 'contact_missing_campaign', identifier)
        campaign = campaigns[campaign_id]
        at = _time(row.get('responded_at'))
        _require(at is not None, 'contact_missing_time', identifier)
        begin, end = _time(campaign.get('start_date')), _time(campaign.get('end_date'), end=True)
        _require(begin is not None and begin <= at and (end is None or at < end),
                 'contact_outside_campaign_interval', identifier)
        kind = campaign.get('campaign_type')
        _require(kind in {'retention', 'upsell', 'win_back', 'acquisition', 'awareness'},
                 'unknown_campaign_case', identifier, kind)
        _require('customer_id' in row, 'missing_public_customer_context_column', identifier)
        context_id = row.get('customer_id')
        customer = customers.get(context_id)
        if kind in {'retention', 'upsell', 'win_back'}:
            _require(customer is not None, 'required_customer_context_missing', identifier, kind)
        if context_id is not None:
            _require(customer is not None, 'contact_customer_reference_missing', identifier)
            _require(owner(customer) == party, 'contact_customer_party_mismatch', identifier)
            start, stop = interval(customer)
            if kind == 'win_back':
                _require(stop is not None and start <= at and (stop <= at if _is_date(customer.get('closed_at')) else stop < at),
                         'win_back_requires_prior_closed_relationship', identifier)
            else:
                _require(start <= at and (stop is None or at < stop),
                         'contact_customer_not_effective', identifier)
            if kind in {'retention', 'upsell', 'win_back'} and campaign.get('market_segment_id') is not None:
                segment = segments.get(campaign['market_segment_id'])
                _require(segment is not None, 'campaign_segment_missing', campaign_id)
                _require(customer.get('customer_segment') == segment.get('segment_type'),
                         'contact_customer_segment_mismatch', identifier)
        else:
            active = [c for c in history[party] if interval(c)[0] <= at and
                      (interval(c)[1] is None or at < interval(c)[1])]
            _require(not active, 'optional_customer_context_missing', identifier)
            prospective.add(party)
        order_id = row.get('product_order_id')
        if row.get('response_type') == 'converted':
            _require(order_id in orders, 'conversion_order_missing', identifier)
            order = orders[order_id]
            _require(order.get('order_status') == 'completed', 'conversion_order_not_completed', identifier)
            _require(context_id is not None and order.get('customer_id') == context_id,
                     'conversion_customer_context_mismatch', identifier)
        else:
            _require(order_id is None, 'nonconversion_has_order', identifier)
        counts[kind] += 1
        outcomes[row.get('response_type')] += 1
        audience.add((campaign_id, party))
    return {'passed': True, 'contact_outcome_rows': len(contacts),
            'distinct_campaign_party_pairs': len(audience),
            'repeat_contact_outcome_rows': len(contacts) - len(audience),
            'distinct_parties': len({row['party_id'] for row in contacts.values()}),
            'parties_without_effective_customer_context': len(prospective),
            'rows_by_campaign_type': dict(counts), 'rows_by_outcome': dict(outcomes),
            'eligibility_violations': 0,
            'denominator_semantics': 'Each row is a recorded contact or outcome. Distinct campaign-party pairs are observed audience members. Sent and response rows are not independently linked exposure/outcome cohorts; no conversion rate is inferred.'}
