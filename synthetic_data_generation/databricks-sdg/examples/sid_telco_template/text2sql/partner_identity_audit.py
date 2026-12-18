"""Independent public-row audit of partner eligibility and settlement contexts."""
from collections import Counter


ORGANIZATION_TYPES = frozenset({
    'device_manufacturer', 'network_vendor', 'roaming_operator', 'interconnect_carrier', 'mvno',
})
SOLE_PROPRIETOR_TYPES = frozenset({'authorized_dealer', 'field_contractor'})


def audit_partner_identity(data, *, expected=None, require_valid=True):
    violations = Counter()

    def index(name, key):
        result = {}
        for row in data[name]:
            identity = row.get(key)
            if identity is None or identity in result:
                violations['invalid_or_duplicate_' + key] += 1
            result[identity] = row
        return result

    parties = index('commercial.party', 'party_id')
    partners = index('commercial.partner', 'partner_id')
    accounts = index('commercial.settlement_account', 'settlement_account_id')
    agreements = index('commercial.partner_agreement', 'partner_agreement_id')
    settlements = index('commercial.partner_settlement', 'partner_settlement_id')
    cross, context, reuse = Counter(), Counter(), Counter()
    observed_organization_types = set()

    for partner in partners.values():
        party = parties.get(partner.get('party_id'))
        if party is None:
            violations['missing_partner_party'] += 1
            continue
        kind, party_kind = partner.get('partner_type'), party.get('party_type')
        cross[(kind, party_kind)] += 1
        reuse[partner['party_id']] += 1
        if kind not in ORGANIZATION_TYPES | SOLE_PROPRIETOR_TYPES:
            violations['unknown_partner_type'] += 1
        if party_kind not in {'individual', 'organization'}:
            violations['unknown_party_type'] += 1
        if kind in ORGANIZATION_TYPES and party_kind != 'organization':
            violations['organization_partner_type_on_individual'] += 1
        if kind in ORGANIZATION_TYPES and party_kind == 'organization':
            observed_organization_types.add(kind)

    def record_context(label, partner_id):
        partner = partners.get(partner_id)
        if partner is None:
            violations['missing_' + label + '_partner'] += 1
            return
        party = parties.get(partner.get('party_id'), {})
        context[(label, partner.get('partner_type'), party.get('party_type'))] += 1

    for account in accounts.values():
        record_context('account', account.get('partner_id'))
    for agreement in agreements.values():
        record_context('agreement', agreement.get('partner_id'))
        account = accounts.get(agreement.get('settlement_account_id'))
        if account is None or account.get('partner_id') != agreement.get('partner_id'):
            violations['agreement_account_partner_mismatch'] += 1
    for settlement in settlements.values():
        agreement = agreements.get(settlement.get('partner_agreement_id'))
        if agreement is None:
            violations['missing_settlement_agreement'] += 1
            continue
        record_context('settlement', agreement.get('partner_id'))
        if settlement.get('settlement_account_id') != agreement.get('settlement_account_id'):
            violations['settlement_account_differs_from_agreement'] += 1

    if expected is not None:
        for name in ['commercial.party', 'commercial.party_role', 'commercial.customer']:
            if expected[name] != data[name]:
                violations['changed_' + name.replace('.', '_')] += 1
        expected_partners = {}
        for row in expected['commercial.partner']:
            identity = row.get('partner_id')
            if identity is None or identity in expected_partners:
                violations['invalid_or_duplicate_expected_partner_id'] += 1
            expected_partners[identity] = {k: v for k, v in row.items() if k != 'partner_type'}
        actual_partners = {identity: {k: v for k, v in row.items() if k != 'partner_type'}
                           for identity, row in partners.items()}
        if expected_partners != actual_partners:
            violations['changed_partner_identity_or_business_dates'] += 1

    organizations = {key for key, row in parties.items() if row.get('party_type') == 'organization'}
    missing_types = sorted(ORGANIZATION_TYPES - observed_organization_types)
    warnings = []
    if not organizations:
        warnings.append('No organization parties exist; organization-only partner types cannot be generated.')
    if missing_types:
        warnings.append('This sample does not establish coverage of every organization-only partner type.')
    result = {
        'passed': not violations, 'violations': dict(sorted(violations.items())),
        'partners': len(partners), 'organization_parties_available': len(organizations),
        'organization_parties_referenced': len(set(reuse) & organizations),
        'distinct_partner_parties': len(reuse), 'largest_party_reuse': max(reuse.values(), default=0),
        'partner_type_by_party_kind': [dict(partner_type=k[0], party_type=k[1], rows=v)
                                     for k, v in sorted(cross.items(), key=repr)],
        'settlement_contexts': [dict(context=k[0], partner_type=k[1], party_type=k[2], rows=v)
                                for k, v in sorted(context.items(), key=repr)],
        'unrepresented_organization_partner_types': missing_types, 'warnings': warnings,
        'identity_uniqueness_required': False,
    }
    if require_valid and violations:
        raise AssertionError(result)
    return result
