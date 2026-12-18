"""Independent public-row audit of customer roles, party kinds and business dates."""
from collections import Counter
from datetime import date, datetime, time, timezone


ELIGIBLE = {
    'individual': {'consumer', 'small_business'},
    'organization': {'small_business', 'enterprise', 'government', 'wholesale'},
}


def timestamp(value):
    assert isinstance(value, datetime), 'A public timestamp is missing or invalid'
    return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value


def audit_customer_identity(data, *, expected=None, require_valid=True):
    """Inspect public records. Optional expected rows capture a reservation-free generation."""
    failures = Counter()
    parties = data['commercial.party']
    roles = data['commercial.party_role']
    customers = data['commercial.customer']
    party = {r['party_id']: r for r in parties}
    role = {r['party_role_id']: r for r in roles}
    failures['duplicate_party_keys'] = len(parties) - len(party)
    failures['duplicate_role_keys'] = len(roles) - len(role)
    failures['duplicate_customer_keys'] = len(customers) - len({r['customer_id'] for r in customers})
    failures['shared_customer_roles'] = len(customers) - len({r['party_role_id'] for r in customers})
    uncertain = 0
    cross = Counter()
    for r in roles:
        owner = party.get(r['party_id'])
        if owner is None:
            failures['role_owner_missing'] += 1
            continue
        opened, closed = timestamp(r['valid_from']), r['valid_to']
        closed = timestamp(closed) if closed is not None else None
        failures['role_before_party_creation'] += opened < timestamp(owner['created_at'])
        failures['reversed_role_interval'] += closed is not None and closed < opened
    for customer in customers:
        r = role.get(customer['party_role_id'])
        if r is None or r['party_id'] not in party:
            failures['customer_identity_missing'] += 1
            continue
        owner = party[r['party_id']]
        start = customer['customer_since']
        assert type(start) is date, 'Customer start must retain public DATE precision'
        end = timestamp(customer['closed_at']) if customer['closed_at'] is not None else None
        opened = timestamp(r['valid_from'])
        closed = timestamp(r['valid_to']) if r['valid_to'] is not None else None
        created = timestamp(owner['created_at'])
        failures['non_customer_role'] += r['role_type'] != 'customer'
        failures['role_starts_after_customer_day'] += opened.date() > start
        failures['party_starts_after_customer_day'] += created.date() > start
        failures['role_end_insufficient'] += closed is not None and (end is None or closed < end)
        failures['customer_end_before_role_start'] += end is not None and end < opened
        failures['customer_end_before_party_creation'] += end is not None and end < created
        failures['customer_interval_reversed'] += end is not None and end < datetime.combine(start, time())
        failures['ineligible_segment'] += customer['customer_segment'] not in ELIGIBLE.get(owner['party_type'], set())
        cross[(owner['party_type'], customer['customer_segment'])] += 1
        midnight = datetime.combine(start, time())
        uncertain += (opened.date() == start and opened > midnight) or (created.date() == start and created > midnight)
    if expected is not None:
        before_roles = {r['party_role_id']: r for r in expected['commercial.party_role']}
        before_customers = {r['customer_id']: r for r in expected['commercial.customer']}
        failures['changed_source_party_rows'] = parties != expected['commercial.party']
        failures['changed_source_role_rows'] = sum(role.get(key) != value for key, value in before_roles.items())
        failures['changed_customer_population'] = set(before_customers) != {r['customer_id'] for r in customers}
        for customer in customers:
            old = before_customers.get(customer['customer_id'])
            if old is None:
                continue
            failures['changed_customer_business_dates'] += (
                customer['customer_since'], customer['closed_at']) != (old['customer_since'], old['closed_at'])
            current_role = role.get(customer['party_role_id'])
            previous_role = before_roles.get(old['party_role_id'])
            failures['changed_customer_party'] += current_role is None or previous_role is None or (
                current_role['party_id'] != previous_role['party_id'])
    failures = {key: int(value) for key, value in sorted(failures.items()) if value}
    if require_valid:
        assert not failures, failures
    return {
        'passed': not failures, 'parties': len(parties), 'roles': len(roles), 'customers': len(customers),
        'party_kind_counts': dict(sorted(Counter(r['party_type'] for r in parties).items())),
        'customer_segment_counts': dict(sorted(Counter(r['customer_segment'] for r in customers).items())),
        'customer_party_kind_counts': dict(sorted(Counter(
            party[role[r['party_role_id']]['party_id']]['party_type'] for r in customers
            if r['party_role_id'] in role and role[r['party_role_id']]['party_id'] in party).items())),
        'customer_segments_by_party_kind': [dict(party_kind=kind, segment=segment, rows=count)
            for (kind, segment), count in sorted(cross.items())],
        'same_day_creation_uncertain': int(uncertain), 'exact_subday_coverage_claimed': False,
        'violations': failures,
    }
