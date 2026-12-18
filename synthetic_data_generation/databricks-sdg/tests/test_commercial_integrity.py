"""Native settlement ownership and prospective fixed-service qualification."""
from copy import deepcopy
from datetime import date
import importlib.util
import json
from pathlib import Path
import re

import pytest

from telco_synthetic_data_framework.behaviors import validate
from telco_synthetic_data_framework.effects import validate_effects
from telco_synthetic_data_framework.generate import World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'examples/sid_telco_template/source/commercial_integrity.py'
MODULE = importlib.util.spec_from_file_location('commercial_integrity_contract', SOURCE)
EXT = importlib.util.module_from_spec(MODULE)
import sys
sys.path.insert(0, str(SOURCE.parent))
try:
    MODULE.loader.exec_module(EXT)
finally:
    sys.path.pop(0)

AUDIT_MODULE = importlib.util.spec_from_file_location('public_commercial_integrity', ROOT /
    'examples/sid_telco_template/text2sql/commercial_integrity_audit.py')
PUBLIC_AUDIT = importlib.util.module_from_spec(AUDIT_MODULE)
AUDIT_MODULE.loader.exec_module(PUBLIC_AUDIT)


def canonical_case(before=False):
    spec = json.loads((ROOT / 'examples/sid_telco_template/schema_spec.json').read_text())
    index = {t['name']: t for t in spec['tables']}
    names = {'commercial.partner_settlement', 'service.service_qualification'}
    while True:
        parents = {f['references_table'] for name in names for f in index[name].get('foreign_keys', [])}
        if parents <= names:
            break
        names |= parents
    spec['tables'] = [t for t in spec['tables'] if t['name'] in names]
    binding = {'concepts': {}, 'behaviors': deepcopy(EXT.BEHAVIORS),
               'effects': [deepcopy(effect) for effect in EXT.ADDITIONAL_EFFECTS if effect['table'] in names]}
    offer_builder = {'kind': 'records', 'table': 'commercial.product_offering',
                     'parent': 'commercial.product_specification', 'fields': {},
                     'needs': ['commercial.product_specification'], 'lifetime': 'inherit',
                     'source_paths': {'name': 'name'},
                     'preset': {'offering_type': 'plan', 'payment_type': 'postpaid',
                                'lifecycle_status': 'active', 'is_bundle': False}}
    binding['behaviors'].append(offer_builder)
    bridge_builder = {'kind': 'records', 'table': 'commercial.product_spec_service_spec',
                      'parent': 'commercial.product_specification', 'fields': {},
                      'needs': ['commercial.product_specification', 'service.service_specification'],
                      'lifetime': 'inherit', 'where': {'product_family': EXT.FIXED_FAMILIES},
                      'reference_choices': {'service_specification_id': {
                          'table': 'service.service_specification', 'match': {'service_type': 'product_family'},
                          'where': {'specification_type': ['customer_facing']}, 'required': True}}}
    binding['behaviors'].append(bridge_builder)
    volumes = {name: {'rows': 8, 'age_days': [1800, 1800]} for name in names}
    volumes.update({
        'commercial.partner': {'per': 'commercial.party', 'via': ['party_id'], 'mean': 1},
        'commercial.partner_agreement': {'per': 'commercial.partner', 'via': ['partner_id'], 'mean': 1},
        'commercial.settlement_account': {'per': 'commercial.partner', 'via': ['partner_id'], 'mean': 1.2},
        'commercial.partner_settlement': {'per': 'commercial.partner_agreement', 'via': ['partner_agreement_id'],
                                          'exact': True, 'total': 240, 'in_window': True},
        'reference.geographic_address': {'per': 'reference.geographic_area', 'via': ['geographic_area_id'], 'mean': 1},
        'service.service_qualification': {'per': 'commercial.product_specification', 'via': ['product_specification_id'],
                                         'where': {'product_family': EXT.FIXED_FAMILIES},
                                         'exact': True, 'total': 120, 'in_window': True},
    })
    families = ['mobile', 'fiber_broadband', 'dsl_broadband', 'fixed_wireless', 'dedicated_internet', 'ethernet']
    volumes['commercial.product_specification'] = {'rows': 0, 'age_days': [1800, 1800], 'catalog_entries': [
        {'product_specification_id': f'PS-{i}', 'name': family, 'product_family': family,
         'product_line': 'mobility' if family == 'mobile' else 'home_internet',
         'brand': 'main', 'lifecycle_status': 'active'}
        for i, family in enumerate(families)]}
    volumes['commercial.product_offering'] = {'per': 'commercial.product_specification', 'mean': 0}
    volumes['service.service_specification'] = {'rows': 0, 'age_days': [1800, 1800], 'catalog_entries': [
        {'service_specification_id': f'SS-{i}-{kind}', 'name': family, 'service_type': family,
         'specification_type': kind, 'lifecycle_status': 'active'}
        for i, family in enumerate(families[1:]) for kind in ['customer_facing', 'resource_facing']] + [
        {'service_specification_id': 'SS-MOBILE', 'name': 'Mobile', 'service_type': 'mobile_data',
         'specification_type': 'customer_facing', 'lifecycle_status': 'active'}]}
    if before:
        for table in spec['tables']:
            removed = ({'settlement_account_id'} if table['name'] == 'commercial.partner_agreement' else
                       {'valid_from', 'valid_to'} if table['name'] == 'commercial.settlement_account' else
                       {'product_specification_id', 'product_offering_id', 'product_spec_service_spec_id'}
                       if table['name'] == 'service.service_qualification' else set())
            table['columns'] = [c for c in table['columns'] if c['name'] not in removed]
            table['foreign_keys'] = [f for f in table.get('foreign_keys', []) if not set(f['columns']) & removed]
            if table['name'] == 'service.service_qualification':
                next(c for c in table['columns'] if c['name'] == 'max_download_mbps').pop('null_when', None)
            if table['name'] == 'commercial.settlement_account':
                table.pop('temporal_order', None)
            if table['name'] == 'commercial.partner_settlement':
                table.pop('reporting_intervals', None)
                for column in table['columns']:
                    if column['name'] in {'period_start', 'period_end'}:
                        column['role'] = 'event_date'
                    elif column['name'] == 'settlement_status':
                        column['role'] = 'status'
        binding = {'concepts': {}, 'behaviors': [offer_builder, bridge_builder], 'effects': []}
        volumes['service.service_qualification'] = {'per': 'reference.geographic_address',
            'via': ['geographic_address_id'], 'exact': True, 'total': 120, 'in_window': True}
    spec.pop('generation', None)
    return spec, binding, volumes


def audit(data, names=None):
    n = names or {key: key for key in [
        'commercial.partner_agreement', 'commercial.settlement_account', 'commercial.partner_settlement',
        'commercial.product_offering', 'commercial.product_specification', 'service.service_specification',
        'service.service_qualification']}
    agreements = {r['partner_agreement_id']: r for r in data[n['commercial.partner_agreement']]}
    accounts = {r['settlement_account_id']: r for r in data[n['commercial.settlement_account']]}
    goods = {r['product_specification_id']: r for r in data[n['commercial.product_specification']]}
    offers = {r['product_offering_id']: r for r in data[n['commercial.product_offering']]}
    specs = {r['service_specification_id']: r for r in data[n['service.service_specification']]}
    bridges = {r['product_spec_service_spec_id']: r
               for r in data.get(n.get('commercial.product_spec_service_spec', 'commercial.product_spec_service_spec'), [])}
    settlements = data[n['commercial.partner_settlement']]
    checks = data[n['service.service_qualification']]
    return {
        'settlements': len(settlements),
        'wrong_partner': sum(accounts[r['settlement_account_id']]['partner_id'] !=
                             agreements[r['partner_agreement_id']]['partner_id'] for r in settlements),
        'wrong_currency': sum(accounts[r['settlement_account_id']]['settlement_currency'] !=
                              agreements[r['partner_agreement_id']]['settlement_currency'] for r in settlements),
        'checks': len(checks),
        'wrong_spec_kind': sum(specs[r['service_specification_id']]['specification_type'] != 'customer_facing'
                               for r in checks),
        'nonfixed_spec': sum(specs[r['service_specification_id']]['service_type'] not in EXT.FIXED_FAMILIES
                             for r in checks),
        'wrong_offer_family': sum('product_offering_id' in r and
                                  goods[offers[r['product_offering_id']]['product_specification_id']]['product_family'] !=
                                  specs[r['service_specification_id']]['service_type'] for r in checks),
        'wrong_catalog_bridge': sum('product_spec_service_spec_id' in r and (
            bridges[r['product_spec_service_spec_id']]['service_specification_id'] != r['service_specification_id'] or
            bridges[r['product_spec_service_spec_id']]['product_specification_id'] !=
            offers[r['product_offering_id']]['product_specification_id']) for r in checks),
    }


def run_case(before=False, seed=7):
    spec, binding, volumes = canonical_case(before)
    assert validate(spec, binding) == []
    assert validate_effects(spec, binding) == []
    world = World(seed=seed, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=8, volumes=volumes)
    return generate(spec, world, binding)


def test_native_regression_exposes_original_ownership_currency_and_qualification_defects():
    result = audit(run_case(before=True))
    assert result['settlements'] == 240 and result['checks'] == 120
    assert result['wrong_partner'] > 0 and result['wrong_currency'] > 0
    assert result['wrong_spec_kind'] > 0 and result['nonfixed_spec'] > 0


@pytest.mark.parametrize('seed', [7, 11, 29])
def test_native_contract_account_and_offered_service_compatibility(seed):
    data = run_case(seed=seed)
    assert audit(data) == {'settlements': 240, 'wrong_partner': 0, 'wrong_currency': 0,
                           'checks': 120, 'wrong_spec_kind': 0, 'nonfixed_spec': 0, 'wrong_offer_family': 0,
                           'wrong_catalog_bridge': 0}
    agreements = {r['partner_agreement_id']: r for r in data['commercial.partner_agreement']}
    accounts = {r['settlement_account_id']: r for r in data['commercial.settlement_account']}
    for settlement in data['commercial.partner_settlement']:
        agreement = agreements[settlement['partner_agreement_id']]
        account = accounts[settlement['settlement_account_id']]
        assert settlement['settlement_account_id'] == agreement['settlement_account_id']
        assert account['__start'] <= settlement['__start']
        assert account['__end'] is None or settlement['__start'] <= account['__end']
    checks = data['service.service_qualification']
    assert {r['qualification_result'] for r in checks} == {'qualified', 'alternate', 'unqualified'}
    assert all(r['max_download_mbps'] is None for r in checks if r['qualification_result'] == 'unqualified')


def test_qualification_remains_an_address_request_and_does_not_require_installed_service():
    data = run_case()
    assert 'service.customer_facing_service' not in data and 'commercial.customer' not in data
    assert data['service.service_qualification']
    assert {r['product_offering_id'] for r in data['service.service_qualification']} <= {
        r['product_offering_id'] for r in data['commercial.product_offering'] if r['offering_type'] == 'plan'}


def test_renamed_tables_and_columns_retain_contract_and_qualification_meaning():
    spec, binding, volumes = canonical_case()
    table_map = {table['name']: f'custom.entity_{i}' for i, table in enumerate(spec['tables'])}
    columns = ['partner_id', 'settlement_account_id', 'partner_agreement_id', 'settlement_currency',
               'service_specification_id', 'product_specification_id', 'product_offering_id',
               'qualification_result', 'geographic_address_id', 'max_download_mbps',
               'specification_type', 'service_type', 'product_family', 'offering_type', 'partner_status',
               'product_spec_service_spec_id']
    column_map = {column: f'field_{i}' for i, column in enumerate(columns)}
    replacements = {**table_map, **column_map}
    pattern = re.compile(r'(?<![A-Za-z0-9_])(?:' + '|'.join(
        re.escape(key) for key in sorted(replacements, key=len, reverse=True)) + r')(?![A-Za-z0-9_])')

    def rename(value):
        if isinstance(value, str):
            return pattern.sub(lambda match: replacements[match.group()], value)
        if isinstance(value, dict):
            return {rename(key): rename(item) for key, item in value.items()}
        if isinstance(value, list):
            return [rename(item) for item in value]
        return value

    spec, binding, volumes = rename(spec), rename(binding), rename(volumes)
    assert validate(spec, binding) == [] and validate_effects(spec, binding) == []
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=8, volumes=volumes)
    data = generate(spec, world, binding)
    inverse_tables = {value: key for key, value in table_map.items()}
    inverse_columns = {value: key for key, value in column_map.items()}
    normalized = {inverse_tables[name]: [{inverse_columns.get(key, key): value for key, value in row.items()}
                                        for row in rows] for name, rows in data.items()}
    assert audit(normalized) == {'settlements': 240, 'wrong_partner': 0, 'wrong_currency': 0,
                                 'checks': 120, 'wrong_spec_kind': 0, 'nonfixed_spec': 0, 'wrong_offer_family': 0,
                                 'wrong_catalog_bridge': 0}


def test_account_coverage_is_complete_and_missing_owner_accounts_do_not_cross_link():
    data = run_case()
    partners = {row['partner_id']: row for row in data['commercial.partner']}
    accounts = data['commercial.settlement_account']
    assert len(accounts) == len(partners)
    assert {row['partner_id'] for row in accounts} == set(partners)
    assert all(row['__start'] <= partners[row['partner_id']]['__start'] and
               (row['__end'] is None or partners[row['partner_id']]['__end'] is not None and
                row['__end'] >= partners[row['partner_id']]['__end']) for row in accounts)
    spec, binding, volumes = canonical_case()
    binding['behaviors'][0]['where'] = {'partner_status': ['active']}
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=8, volumes=volumes)
    reduced = generate(spec, world, binding)
    supported = {row['partner_id'] for row in reduced['commercial.settlement_account']}
    assert supported < {row['partner_id'] for row in reduced['commercial.partner']}
    assert all(row['partner_id'] in supported for row in reduced['commercial.partner_agreement'])
    assert audit(reduced)['wrong_partner'] == audit(reduced)['wrong_currency'] == 0


@pytest.mark.parametrize('seed', [7, 11, 29])
def test_canonical_catalog_supports_every_requested_fixed_technology(seed):
    from telco_synthetic_data_framework.generate import draft_volumes
    from telco_synthetic_data_framework.packs import draft_binding

    spec, binding, _ = canonical_case()
    full = json.loads((ROOT / 'examples/sid_telco_template/schema_spec.json').read_text())
    names = {table['name'] for table in spec['tables']}
    spec['generation'] = {'volumes': {key: value for key, value in full['generation']['volumes'].items()
                                     if key in names}}
    volumes = draft_volumes(spec, 8)
    assert volumes['service.service_qualification']['total'] == round(8 * 2.4)
    assert volumes['service.service_qualification']['per'] == 'commercial.product_specification'
    volumes['commercial.partner_settlement'].update(exact=True, total=240, in_window=True)
    volumes['commercial.partner_settlement'].pop('per_customer', None)
    volumes['service.service_qualification'].update(exact=True, total=120, in_window=True)
    binding['behaviors'] = deepcopy(EXT.BEHAVIORS)
    binding['effects'] = deepcopy([effect for effect in full['generation']['binding']['effects']
                                   if effect.get('table') == 'commercial.product_spec_service_spec']) + binding['effects']
    defaults = draft_binding(spec)
    binding['concepts'] = {key: value for key, value in defaults.get('concepts', {}).items() if key == 'offering'}
    world = World(seed=seed, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=8, volumes=volumes)
    data = generate(spec, world, binding)
    assert audit(data) == {'settlements': 240, 'wrong_partner': 0, 'wrong_currency': 0,
                           'checks': 120, 'wrong_spec_kind': 0, 'nonfixed_spec': 0, 'wrong_offer_family': 0,
                           'wrong_catalog_bridge': 0}
    specs = data['service.service_specification']
    explicit = [row for row in specs if row['service_specification_id'].startswith('SS-CFS-')]
    assert len(explicit) == 5
    assert {row['service_type'] for row in explicit} == set(EXT.FIXED_FAMILIES)
    public = {table: [{key: value for key, value in row.items() if not key.startswith('__')}
                      for row in rows] for table, rows in data.items()}
    assert PUBLIC_AUDIT.audit_commercial_integrity(public)['passed'] is True
