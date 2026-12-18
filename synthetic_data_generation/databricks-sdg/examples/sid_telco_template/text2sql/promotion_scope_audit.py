"""Read-only public offer and enrollment-window audit for promotion attribution."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone


def _at(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value
    if isinstance(value, date):
        return datetime.combine(value, time())
    return _at(datetime.fromisoformat(str(value).replace('Z', '+00:00')))


def audit_promotion_scope(data):
    products = {r['product_id']: r for r in data.get('commercial.product', [])}
    promotions = {r['promotion_id']: r for r in data.get('commercial.promotion', [])}
    histories = defaultdict(list)
    for history in data.get('commercial.product_offering_history', []):
        histories[history.get('product_id')].append(history)
    checked, violations = 0, []
    for row in data.get('commercial.product_price_alteration', []):
        promotion_id = row.get('promotion_id')
        if promotion_id is None:
            continue
        checked += 1
        identifier = row.get('product_price_alteration_id')

        def flag(kind):
            violations.append({'alteration_id': identifier, 'kind': kind})

        product = products.get(row.get('product_id'))
        promotion = promotions.get(promotion_id)
        if product is None:
            flag('missing_product')
        if promotion is None:
            flag('missing_promotion')
        if product is None or promotion is None:
            continue
        event, opened, closed = _at(row.get('valid_from')), _at(promotion.get('valid_from')), _at(promotion.get('valid_to'))
        effective = []
        for history in histories[row['product_id']]:
            start, end = _at(history.get('valid_from')), _at(history.get('valid_to'))
            if start is None or end is not None and end <= start:
                flag('invalid_offering_history_interval')
                continue
            if event is not None and start <= event and (end is None or event < end):
                effective.append(history)
        if event is not None:
            if not effective:
                flag('missing_effective_offering_history')
            elif len(effective) != 1:
                flag('ambiguous_effective_offering_history')
            elif effective[0].get('product_offering_id') is None:
                flag('missing_historical_offering')
            elif (promotion.get('product_offering_id') is not None and
                    promotion['product_offering_id'] != effective[0]['product_offering_id']):
                flag('offer_scope_mismatch')
        raw_end = promotion.get('valid_to')
        date_end = isinstance(raw_end, date) and not isinstance(raw_end, datetime) or isinstance(raw_end, str) and len(raw_end) == 10
        if date_end:
            closed += timedelta(days=1)
        if event is None:
            flag('missing_application_time')
        elif opened is None:
            flag('missing_promotion_start')
        elif event < opened:
            flag('promotion_not_yet_available')
        elif closed is not None and (event >= closed if date_end else event > closed):
            flag('promotion_expired')
    return {'passed': not violations, 'promotion_links_checked': checked,
            'violations': violations,
            'window_semantics': 'Unique offering history uses inclusive starts and exclusive timestamp ends at enrollment. Promotion date-only ends include the complete day. A benefit may continue after enrollment closes.'}
