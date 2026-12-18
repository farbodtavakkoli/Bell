"""The reference model preserves source structure and customer stories."""
from collections import defaultdict
from datetime import date, datetime
import hashlib
import json
from pathlib import Path
import sqlite3

import pytest

from telco_synthetic_data_framework.controls import compile_checks
from telco_synthetic_data_framework.generate import World, generate, public_rows
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import validate_spec


ROOT = Path(__file__).resolve().parents[1] / 'examples' / 'tmf_oda_multidomain_v13'


def read(name):
    return json.loads((ROOT / name).read_text())


def test_spec_preserves_every_source_column_key_and_relationship():
    spec, mapping = read('schema_spec.json'), read('table_map.json')
    assert not validate_spec(spec)
    source = spec_from_ddl((ROOT / 'schema.postgres.sql').read_text(), name='source', dialect='postgres')
    tables = {t['name']: t for t in spec['tables']}
    assert len(tables) == len(source['tables']) == 1336
    assert sum(len(t['columns']) for t in tables.values()) == 5978
    assert sum(len(t.get('foreign_keys', [])) for t in tables.values()) == 2130
    assert sum(len(t.get('unique_keys', [])) for t in tables.values()) == 260
    assert len([r for r in spec['rules'] if r['rule_id'].startswith('source_check.')]) == 144
    for original in source['tables']:
        actual = tables[mapping[original['name']]]
        fields = lambda t: [(c['name'], c['type'], c.get('nullable', True)) for c in t['columns']]
        assert fields(actual) == fields(original)
        assert actual.get('primary_key', []) == original.get('primary_key', [])
        assert actual.get('unique_keys', []) == original.get('unique_keys', [])
        keys = lambda t: {(tuple(f['columns']), f['references_table'], tuple(f['references_columns']))
                          for f in t.get('foreign_keys', [])}
        expected = {(cols, mapping[target], refs) for cols, target, refs in keys(original)}
        assert keys(actual) == expected


def test_supplied_source_files_are_preserved_byte_for_byte():
    for name, expected in read('source_manifest.json')['source_files'].items():
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == expected


def test_every_source_check_retains_its_exact_predicate_and_hard_severity():
    import sqlglot
    from sqlglot import exp

    mapping = read('table_map.json')
    expected = {}
    for statement in sqlglot.parse((ROOT / 'schema.postgres.sql').read_text(), read='postgres'):
        if not isinstance(statement, exp.Create) or not isinstance(statement.this, exp.Schema):
            continue
        name = statement.this.this.name
        for index, check in enumerate(statement.find_all(exp.CheckColumnConstraint)):
            expected[f'source_check.{name}.{index}'] = (
                f'SELECT * FROM {{table:{mapping[name]}}} WHERE NOT ({check.this.sql(dialect="spark")})',
                True, 'hard')
    actual = {rule['rule_id']: (rule['sql'], rule.get('approved'), rule.get('severity'))
              for rule in read('schema_spec.json')['rules']
              if rule['rule_id'].startswith('source_check.')}
    assert len(expected) == 144
    assert actual == expected


def test_generic_intake_preserves_every_source_check_without_example_specific_code():
    source = spec_from_ddl((ROOT / 'schema.postgres.sql').read_text(), name='source',
                           dialect='postgres', preserve_checks=True)
    mapping = read('table_map.json')
    expected = {rule['rule_id']: rule['sql'] for rule in read('schema_spec.json')['rules']
                if rule['rule_id'].startswith('source_check.')}
    actual = {}
    for rule in source['rules']:
        sql = rule['sql']
        for original, generated in mapping.items():
            sql = sql.replace(f'{{table:{original}}}', f'{{table:{generated}}}')
        actual[rule['rule_id']] = sql
        assert rule['approved'] is True and rule['severity'] == 'hard'
    assert len(actual) == 144
    assert actual == expected


def test_credit_profiles_follow_actual_customer_party_and_its_subtype(scenario):
    _, _, data = scenario
    customers = {r['engaged_party_id'] for r in data['oda13_inventory.customer']}
    profiles = {r['id']: r for r in data['oda13_party.party_credit_profile']}
    ratings = data['oda13_party.party_credit_rating']
    party_profiles = {r['party_id']: r['credit_rating_id'] for r in ratings}
    assert len(profiles) == len(customers)
    assert len(party_profiles) == len(ratings)
    assert .9 < len(ratings) / len(customers) < .99
    assert set(party_profiles) < customers
    assert len(set(party_profiles.values())) == len(ratings)
    assert all(300 <= profiles[profile]['rating_score'] <= 850 for profile in party_profiles.values())
    for kind, identity in [('individual', 'individual_id'), ('organization', 'organization_id')]:
        actual = {r[identity]: r['credit_rating_id'] for r in data[f'oda13_party.{kind}_credit_rating']}
        subtype = {r['id'] for r in data[f'oda13_inventory.{kind}']}
        assert actual == {party: profile for party, profile in party_profiles.items() if party in subtype}
    related = {r['id']: r['party_id'] for r in data['oda13_inventory.related_party']}
    bill_parties = {related[r['related_party_id']]
                    for r in data['oda13_account_billing.customer_bill_related_party']}
    assert bill_parties <= customers
    assert len(bill_parties & set(party_profiles)) / len(bill_parties) >= .9


@pytest.mark.parametrize('dialect,unique_count', [('postgres', 260), ('sqlite', 260), ('databricks', 0)])
def test_supplied_dialects_preserve_columns_and_foreign_keys(dialect, unique_count):
    source = spec_from_ddl((ROOT / f'schema.{dialect}.sql').read_text(), name='source', dialect=dialect)
    mapping = read('table_map.json')
    target = {t['name']: t for t in read('schema_spec.json')['tables']}
    assert len(source['tables']) == len(mapping)
    assert sum(len(t.get('unique_keys', [])) for t in source['tables']) == unique_count
    for table in source['tables']:
        actual = target[mapping[table['name']]]
        assert {c['name'] for c in table['columns']} == {c['name'] for c in actual['columns']}
        assert table.get('primary_key') == actual.get('primary_key')
        expected = {(tuple(f['columns']), mapping[f['references_table']], tuple(f['references_columns']))
                    for f in table.get('foreign_keys', [])}
        assert expected == {(tuple(f['columns']), f['references_table'], tuple(f['references_columns']))
                            for f in actual.get('foreign_keys', [])}


def test_semantic_datasets_and_relationships_match_physical_model():
    yaml = pytest.importorskip('yaml')
    semantic = yaml.safe_load((ROOT / 'ossie/ontology.yaml.semantic_model.yaml').read_text())
    binding = yaml.safe_load((ROOT / 'ossie/ontology.yaml.mapping.yaml').read_text())
    mapping = read('table_map.json')
    tables = {t['name']: t for t in read('schema_spec.json')['tables']}
    datasets = {d['name']: d for d in semantic['datasets']}
    assert set(datasets) == set(mapping)
    for name, dataset in datasets.items():
        table = tables[mapping[name]]
        assert dataset['source'] == name
        assert {f['name'] for f in dataset['fields']} == {c['name'] for c in table['columns']}
        assert dataset.get('primary_key', []) == table.get('primary_key', [])
    expected = {(t['name'], tuple(f['columns']), f['references_table'], tuple(f['references_columns']))
                for t in tables.values() for f in t.get('foreign_keys', [])}
    actual = {(mapping[r['from']], tuple(r['from_columns']), mapping[r['to']], tuple(r['to_columns']))
              for r in semantic['relationships']}
    assert actual == expected
    assert len(binding['concept_mappings']) == 555
    for field in ('ontology_ref', 'semantic_model_ref'):
        assert (ROOT / 'ossie' / binding[field]['iri']).is_file()


@pytest.fixture(scope='module')
def scenario():
    spec, world, binding = [read(name) for name in ('schema_spec.json', 'world.json', 'binding.json')]
    data = generate(spec, World.from_dict(world), binding)
    from _association_projection_probe import expected_projections
    data.update(expected_projections(spec, data, binding, world))
    return spec, binding, {name: public_rows(rows) for name, rows in data.items()}


def test_all_compiled_checks_pass_on_complete_generated_model(scenario):
    spec, _, data = scenario
    quote = lambda name: '"' + name.replace('"', '""') + '"'
    with sqlite3.connect(':memory:') as db:
        for index, table in enumerate(spec['tables']):
            name = table['name']
            columns = [c['name'] for c in table['columns']]
            db.execute('CREATE TABLE ' + quote(name) + '(' + ','.join(map(quote, columns)) + ')')
            scalar = lambda v: str(v) if isinstance(v, (date, datetime)) else v
            db.executemany('INSERT INTO ' + quote(name) + ' VALUES (' + ','.join('?' for _ in columns) + ')',
                           [[scalar(row.get(c)) for c in columns] for row in data[name]])
            groups = [table.get('primary_key', [])] + table.get('unique_keys', [])
            groups += [f['columns'] for f in table.get('foreign_keys', [])]
            for key, group in enumerate(dict.fromkeys(tuple(g) for g in groups if g)):
                db.execute('CREATE INDEX ' + quote(f'idx_{index}_{key}') + ' ON ' + quote(name)
                           + '(' + ','.join(map(quote, group)) + ')')
        checks = compile_checks(spec, quote)
        assert len(checks) == 6584
        failures = [(c['check_id'], db.execute(c['sql']).fetchone()[0]) for c in checks]
        assert not [(name, count) for name, count in failures if count]


def test_orders_use_products_owned_by_the_same_party(scenario):
    _, _, data = scenario
    related = {r['id']: r['party_id'] for r in data['oda13_inventory.related_party']}
    billing, inventory = defaultdict(set), defaultdict(set)
    for row in data['oda13_account_billing.billing_account_related_party']:
        billing[row['billing_account_id']].add(related[row['related_party_id']])
    for row in data['oda13_account_billing.account_related_party']:
        inventory[row['account_id']].add(related[row['related_party_id']])
    orders = {r['id']: r for r in data['oda13_product_order.product_order']}
    products = {r['id']: r for r in data['oda13_inventory.product']}
    items = data['oda13_product_order.product_order_item']
    assert items
    acquisitions = {r['product_order_id'] for r in items if r['action'] == 'add'}
    assert acquisitions
    eligible_orders = set()
    for order in orders.values():
        for product in products.values():
            if (inventory[product['billing_account_id']] == billing[order['billing_account_id']]
                    and product['start_date'] <= order['creation_date']
                    and (product['termination_date'] is None or order['creation_date'] < product['termination_date'])):
                eligible_orders.add(order['id'])
    assert {r['product_order_id'] for r in items} == eligible_orders | acquisitions
    for item in items:
        order, product = orders[item['product_order_id']], products[item['product_id']]
        assert billing[order['billing_account_id']] == inventory[product['billing_account_id']]
        assert len(billing[order['billing_account_id']]) == 1
        assert item['product_offering_id'] == product['product_offering_id']
        assert item['state'] == order['state']
        if item['action'] == 'add':
            assert order['creation_date'] < product['start_date'] == order['completion_date']
            assert order['state'] == 'completed'
        else:
            assert item['action'] == 'modify'
            assert product['start_date'] <= order['creation_date']
            assert product['termination_date'] is None or order['creation_date'] < product['termination_date']


def test_contained_channels_are_neither_shared_nor_orphaned(scenario):
    _, _, data = scenario
    for prefix, owner, column, role in [
            ('oda13_product_order', 'product_order', 'product_order_id', 'sales'),
            ('oda13_engagement', 'party_interaction', 'party_interaction_id', 'support')]:
        links = data[f'{prefix}.{owner}_related_channel']
        wrappers = {r['id']: r for r in data['oda13_product_order.related_channel']}
        assert {r[column] for r in links} == {r['id'] for r in data[f'{prefix}.{owner}']}
        assert len({r['related_channel_id'] for r in links}) == len(links)
        assert all(wrappers[r['related_channel_id']]['role'] == role for r in links)


def test_quote_outcomes_have_their_matching_actual_dates(scenario):
    _, _, data = scenario
    quotes = data['oda13_product_order.quote']
    assert any(r['state'] == 'accepted' for r in quotes)
    for row in quotes:
        assert (row['effective_quote_completion_date'] is not None) == (row['state'] == 'accepted')


def test_product_order_completion_and_cancellation_dates_are_exclusive(scenario):
    _, _, data = scenario
    for row in data['oda13_product_order.product_order']:
        assert (row['completion_date'] is not None) == (row['state'] == 'completed')
        assert (row['cancellation_date'] is not None) == (row['state'] in {'cancelled', 'failed', 'rejected'})


def test_service_flags_follow_service_lifecycle(scenario):
    _, _, data = scenario
    for row in data['oda13_inventory.service']:
        assert type(row['has_started']) is bool
        assert type(row['is_service_enabled']) is bool
        if row['state'] in {'active', 'suspended', 'terminated'}:
            assert row['has_started'] is True
        elif row['state'] in {'reserved', 'designed', 'feasibilityChecked'}:
            assert row['has_started'] is False
        assert row['is_service_enabled'] == (row['state'] == 'active')


def test_existing_holding_orders_are_modifications(scenario):
    _, _, data = scenario
    service_items = data['oda13_service_order.service_order_item']
    assert service_items
    assert {row['action'] for row in service_items} == {'add', 'modify'}
    items = data['oda13_product_order.product_order_item']
    assert {row['action'] for row in items} == {'add', 'modify'}
    acquisitions = [row['product_id'] for row in items if row['action'] == 'add']
    assert len(acquisitions) == len(set(acquisitions))


def test_service_order_actual_outcomes_are_exclusive(scenario):
    _, _, data = scenario
    for row in data['oda13_service_order.service_order']:
        assert (row['completion_date'] is not None) == (row['state'] == 'completed')
        assert (row['cancellation_date'] is not None) == (row['state'] in {'cancelled', 'failed', 'rejected'})


def test_customer_associations_retain_the_actual_party_and_cover_every_bill(scenario):
    _, _, data = scenario
    parties = {r['id']: r['party_id'] for r in data['oda13_inventory.related_party']}
    customers = {r['id']: r['engaged_party_id'] for r in data['oda13_inventory.customer']}
    links = data['oda13_inventory.customer_related_party']
    assert {r['customer_id'] for r in links} == set(customers)
    assert all(customers[r['customer_id']] == parties[r['related_party_id']] for r in links)
    owners = defaultdict(set)
    related_customers = defaultdict(set)
    for row in links:
        related_customers[row['related_party_id']].add(row['customer_id'])
    for row in data['oda13_account_billing.customer_bill_related_party']:
        owners[row['customer_bill_id']].update(related_customers[row['related_party_id']])
    assert set(owners) == {r['id'] for r in data['oda13_account_billing.customer_bill']}
    assert all(len(value) == 1 for value in owners.values())


def test_agreement_terms_agree_with_the_master_identity(scenario):
    _, _, data = scenario
    masters = {r['id']: r for r in data['oda13_inventory.agreement']}
    details = {r['id']: r for r in data['oda13_agreement.agreement__agreement']}
    linked = {r['agreement_id'] for r in data['oda13_inventory.customer_agreement']}
    assert linked
    assert {details[key]['agreement_type'] for key in linked} == {'fixedTerm', 'evergreen'}
    for key in linked:
        assert (details[key]['agreement_type'] == 'fixedTerm') == ('Fixed Term' in masters[key]['name'])


def test_fixed_access_traffic_and_small_iot_messages_have_distinct_magnitudes(scenario):
    _, _, data = scenario
    offerings = {r['id']: r['name'] for r in data['oda13_inventory.product_offering']}
    products = {r['id']: offerings[r['product_offering_id']] for r in data['oda13_inventory.product']}
    cdrs = {r['id']: products[r['product_ref_id']] for r in data['oda13_usage.cdr']}
    samples = defaultdict(list)
    for row in data['oda13_usage.cdr_characteristic']:
        if row['name'] == 'volume_mb':
            samples[cdrs[row['cdr_id']]].append(float(row['value_number']))
    mean = lambda name: sum(samples[name]) / len(samples[name])
    assert mean('Fixed Fibre 1000') > 10 * mean('Mobile Plus 5G')
    assert mean('Business Dedicated Access') > mean('Fixed Fibre 1000')
    assert mean('IoT Mobile Connect') < mean('Mobile Plus 5G') / 10


def test_service_order_risk_events_are_linked_to_actual_processing_intervals(scenario):
    _, _, data = scenario
    orders = {r['id']: r for r in data['oda13_service_order.service_order']}
    for table, clock in [('service_order_jeopardy_alert', 'alert_date'),
                         ('service_order_milestone', 'milestone_date')]:
        rows = data['oda13_service_order.' + table]
        assert rows
        for row in rows:
            parent = orders[row['service_order_id']]
            assert parent['order_date'] <= row[clock]
            end = parent['completion_date'] or parent['cancellation_date']
            if end is not None:
                assert row[clock] <= end
        affected = {row['service_order_id'] for row in rows}
        fixed = [o for o in orders.values() if o['category'] == 'fixed']
        mobile = [o for o in orders.values() if o['category'] == 'mobile']
        assert sum(o['id'] in affected for o in fixed) / len(fixed) > sum(o['id'] in affected for o in mobile) / len(mobile)


def test_resource_specifications_have_one_primary_technology_category(scenario):
    _, _, data = scenario
    categories = {r['id']: r['name'] for r in data['oda13_resource.resource_category']}
    grouped = defaultdict(list)
    for row in data['oda13_resource.resource_category_resource_specification']:
        grouped[row['resource_specification_id']].append(categories[row['resource_category_id']])
    assert set(grouped) == {r['id'] for r in data['oda13_inventory.resource_specification']}
    assert all(len(values) == 1 for values in grouped.values())
    assert {values[0] for values in grouped.values()} == {'Mobile', 'Fixed', 'Shared Core'}


def test_care_issues_route_to_a_compatible_product_actually_owned_at_the_time(scenario):
    _, _, data = scenario
    parties = {r['id']: r['party_id'] for r in data['oda13_inventory.related_party']}
    customers = {r['id']: r['engaged_party_id'] for r in data['oda13_inventory.customer']}
    account_customer = {r['account_id']: customers[r['customer_id']]
                        for r in data['oda13_inventory.customer_account']}
    offerings = {r['id']: r['name'] for r in data['oda13_inventory.product_offering']}
    products = {r['id']: r for r in data['oda13_inventory.product']}
    entities = {r['id']: r['product_id'] for r in data['oda13_inventory.related_entity']}
    ticket_party = {r['trouble_ticket_id']: parties[r['related_party_id']]
                    for r in data['oda13_inventory.trouble_ticket_related_party']}
    linked = defaultdict(list)
    for row in data['oda13_inventory.trouble_ticket_related_entity']:
        linked[row['trouble_ticket_id']].append(products[entities[row['related_entity_id']]])
    preferences = {
        'connectivity': 'fixed', 'slow_speed': 'fixed', 'equipment': 'fixed',
        'billing': 'mobile', 'activation': 'mobile', 'roaming': 'mobile'}

    def family(product):
        name = offerings[product['product_offering_id']]
        if name.startswith('Mobile') or name.startswith('Business Mobile'):
            return 'mobile'
        if name.startswith('Fixed') or name.startswith('Business Fixed') or name == 'Business Dedicated Access':
            return 'fixed'
        return 'other'

    preferred_count = 0
    for ticket in data['oda13_inventory.trouble_ticket']:
        at, party = ticket['creation_date'], ticket_party[ticket['id']]
        eligible = [p for p in products.values()
                    if account_customer.get(p['billing_account_id']) == party
                    and p['start_date'] <= at
                    and (p['termination_date'] is None or at < p['termination_date'])]
        selected = linked[ticket['id']]
        assert len(selected) == (1 if eligible else 0)
        if not selected:
            continue
        assert selected[0] in eligible
        preferred = [p for p in eligible if family(p) == preferences[ticket['ticket_type']]]
        if preferred:
            preferred_count += 1
            assert selected[0] in preferred
    assert preferred_count > 0


def test_care_durations_follow_issue_and_severity_settings(scenario):
    spec, _, data = scenario
    table = next(t for t in spec['tables'] if t['name'] == 'oda13_inventory.trouble_ticket')
    settings = table['durations']
    observed = set()
    for row in data[table['name']]:
        if row['resolution_date'] is None:
            continue
        low, high = settings['hours'][row['ticket_type']]
        factor = settings['scale']['factors'][row['severity']]
        hours = (row['resolution_date'] - row['creation_date']).total_seconds() / 3600
        assert low * factor - 1e-6 <= hours <= high * factor + 1e-6
        observed.add(row['ticket_type'])
    assert observed == set(settings['hours'])


def test_alarm_clearance_uses_actual_equipment_class(scenario):
    spec, _, data = scenario
    alarm = next(t for t in spec['tables'] if t['name'] == 'oda13_inventory.alarm')
    names = {r['id']: r['name'] for r in data['oda13_inventory.resource_specification']}
    resources = {r['id']: names[r['resource_specification_id']] for r in data['oda13_inventory.resource']}
    observed = set()
    for row in data[alarm['name']]:
        kind = resources[row['alarmed_object_id']]
        assert kind != 'SIM Card'
        if row['alarm_cleared_time'] is None:
            continue
        low, high = alarm['durations']['hours'][kind]
        hours = (row['alarm_cleared_time'] - row['alarm_raised_time']).total_seconds() / 3600
        assert low - 1e-6 <= hours <= high + 1e-6
        observed.add(kind)
    assert observed == set(alarm['durations']['hours'])


def test_embedded_generation_defaults_match_the_standalone_scenario():
    spec = read('schema_spec.json')
    assert spec['generation']['binding'] == read('binding.json')
    assert spec['generation']['volumes'] == read('world.json')['volumes']


def test_business_contract_counts_follow_active_service_families(scenario):
    _, _, data = scenario
    snapshot = datetime.combine(date.fromisoformat(read('world.json')['end']), datetime.max.time())
    business_parties = {r['id'] for r in data['oda13_inventory.organization']}
    business = {r['id'] for r in data['oda13_inventory.customer']
                if r['engaged_party_id'] in business_parties}
    accounts = {r['account_id']: r['customer_id'] for r in data['oda13_inventory.customer_account']}
    offerings = {r['id']: r['name'] for r in data['oda13_inventory.product_offering']}
    families = defaultdict(set)
    for product in data['oda13_inventory.product']:
        if (product['status'] != 'active' or product['start_date'] > snapshot
                or product['termination_date'] is not None and product['termination_date'] <= snapshot):
            continue
        name = offerings[product['product_offering_id']]
        family = 'iot' if name.startswith('IoT') else 'mobile' if 'Mobile' in name else 'fixed'
        families[accounts[product['billing_account_id']]].add(family)
    contracts = defaultdict(set)
    owners = defaultdict(set)
    for link in data['oda13_inventory.customer_agreement']:
        contracts[link['customer_id']].add(link['agreement_id'])
        owners[link['agreement_id']].add(link['customer_id'])
    assert owners and all(len(value) == 1 for value in owners.values())
    assert any(len(values) > 1 for customer, values in contracts.items() if customer in business)
    for customer, values in contracts.items():
        assert len(values) == (max(1, len(families[customer])) if customer in business else 1)


def test_base_product_mix_uses_family_shares_instead_of_catalogue_size(scenario):
    _, binding, data = scenario
    config = next(c for c in binding['associated_reference_weights']
                  if c['table'] == 'oda13_inventory.product')
    family = lambda name: 'iot' if name.startswith('IoT') else 'mobile' if 'Mobile' in name else 'fixed'
    expected = {'mobile': 0.64, 'fixed': 0.32, 'iot': 0.04}
    for weights in config['weights'].values():
        assert sum(weights.values()) == pytest.approx(1)
        for kind, share in expected.items():
            assert sum(value for name, value in weights.items() if family(name) == kind) == pytest.approx(share)
        assert weights['Mobile Roaming Add-on'] == weights['Fixed Security Add-on'] == 0
    names = {r['id']: r['name'] for r in data['oda13_inventory.product_offering']}
    base = [names[r['product_offering_id']] for r in data['oda13_inventory.product']
            if not names[r['product_offering_id']].endswith('Add-on')]
    mobile = sum(family(name) == 'mobile' for name in base) / len(base)
    assert 0.55 < mobile < 0.75


def test_service_parties_follow_actual_customer_holdings(scenario):
    _, _, data = scenario
    account_customers = defaultdict(set)
    customer_parties = defaultdict(set)
    for link in data['oda13_inventory.customer_account']:
        account_customers[link['account_id']].add(link['customer_id'])
    for link in data['oda13_inventory.customer_related_party']:
        customer_parties[link['customer_id']].add(link['related_party_id'])
    products = {r['id']: r for r in data['oda13_inventory.product']}
    expected = set()
    for link in data['oda13_inventory.related_entity']:
        product = products[link['product_id']]
        if link['service_id'] is None:
            assert product['start_date'] > datetime(2026,10,31,23,59,59)
            continue
        for customer in account_customers[product['billing_account_id']]:
            expected.update((link['service_id'], party) for party in customer_parties[customer])
    actual = {(r['service_id'], r['related_party_id']) for r in data['oda13_inventory.service_related_party']}
    assert actual == expected
    assert len(actual) > 500


def test_catalog_classifies_every_service_and_ticket_through_its_specification(scenario):
    _, _, data = scenario
    candidates = {r['id']: r['service_specification_id'] for r in data['oda13_service_catalog.service_candidate']}
    assert set(candidates.values()) == {r['id'] for r in data['oda13_inventory.service_specification']}
    assert len(candidates) == len(set(candidates.values()))
    by_spec = defaultdict(set)
    forward = {(r['service_candidate_id'], r['service_category_id'])
               for r in data['oda13_service_catalog.service_candidate_service_category']}
    reverse = {(r['service_candidate_id'], r['service_category_id'])
               for r in data['oda13_service_catalog.service_category_service_candidate']}
    assert forward == reverse
    for candidate, category in forward:
        by_spec[candidates[candidate]].add(category)
    services = {r['id']: by_spec[r['service_specification_id']] for r in data['oda13_inventory.service']}
    assert services and all(len(values) == 1 for values in services.values())
    products = {r['id']:r for r in data['oda13_inventory.product']}
    for entity in data['oda13_inventory.related_entity']:
        if entity['service_id'] is None:
            assert products[entity['product_id']]['start_date'] > datetime(2026,10,31,23,59,59)
        else:
            assert len(services[entity['service_id']]) == 1
    for name in ('service_qualification_item', 'check_service_qualification_item'):
        for item in data['oda13_service_catalog.' + name]:
            if item['service_id'] is not None:
                assert item['service_category_id'] in services[item['service_id']]


def test_service_catalog_hierarchy_retains_explicit_parentage(scenario):
    _, _, data = scenario
    categories = {r['id']: r for r in data['oda13_service_catalog.service_category']}
    links = {(r['service_category_id'], r['child_service_category_id'])
             for r in data['oda13_service_catalog.service_category_child_service_category']}
    expected = {(r['parent_id'], r['id']) for r in categories.values() if r['parent_id'] is not None}
    assert links == expected
    for parent, child in links:
        assert categories[parent]['is_root'] is True
        assert categories[child]['is_root'] is False


def test_baseline_risk_assessments_cover_actual_customer_parties_with_distinct_results(scenario):
    _, _, data = scenario
    parties = {r['related_party_id'] for r in data['oda13_inventory.customer_related_party']}
    assessments = data['oda13_privacy_risk.party_role_product_offering_risk_assessment']
    assert len(assessments) == len(parties) == 500
    assert {r['related_party_id'] for r in assessments} == parties
    results = {r['id']: r for r in data['oda13_privacy_risk.risk_assessment_result']}
    selected = [r['risk_assessment_result_id'] for r in assessments]
    assert len(selected) == len(set(selected))
    assert set(selected) <= set(results)
    assert len({results[key]['overall_score'] for key in selected}) > 10


def test_service_acquisitions_retain_actual_activation_and_distinct_modifications(scenario):
    _, _, data = scenario
    services = {r['id']: r for r in data['oda13_inventory.service']}
    orders = {r['id']: r for r in data['oda13_service_order.service_order']}
    grouped = defaultdict(list)
    for item in data['oda13_service_order.service_order_item']:
        grouped[item['service_order_id']].append(item)
        order, service = orders[item['service_order_id']], services[item['service_id']]
        assert order['category'] == service['service_type']
        if item['action'] == 'add':
            assert order['completion_date'] == service['start_date']
            assert order['order_date'] < order['start_date'] < order['completion_date']
            assert order['state'] == item['state'] == 'completed'
        else:
            assert item['action'] == 'modify'
            assert service['start_date'] <= order['order_date']
    additions = [v for v in grouped.values() if any(r['action'] == 'add' for r in v)]
    assert additions and all(len(v) == 1 for v in additions)
    assert len({v[0]['service_id'] for v in additions}) == len(additions)
    in_period = [v[0] for v in additions if orders[v[0]['service_order_id']]['order_date'] >= datetime(2026,8,1)]
    assert {orders[r['service_order_id']]['category'] for r in in_period} >= {'fixed', 'mobile'}


def test_customer_facing_service_instances_belong_to_one_actual_product(scenario):
    _, _, data = scenario
    products = {r['id']:r for r in data['oda13_inventory.product']}
    services = {r['id']:r for r in data['oda13_inventory.service']}
    links = data['oda13_inventory.product_realizing_service']
    active_by_snapshot = {key for key,row in products.items() if row['start_date'] <= datetime(2026,10,31,23,59,59)
                          and (row['termination_date'] is None or row['termination_date'] > row['start_date'])}
    assert {r['product_id'] for r in links} == active_by_snapshot
    assert len(links) == len(services) == len(active_by_snapshot)
    assert len({r['realizing_service_id'] for r in links}) == len(links)
    product_specs = {r['id']:r['name'] for r in data['oda13_inventory.product_offering']}
    service_specs = {r['id']:r['name'] for r in data['oda13_inventory.service_specification']}
    for link in links:
        product,service = products[link['product_id']], services[link['realizing_service_id']]
        assert service['start_date'] == product['start_date']
        assert service['end_date'] == product['termination_date']
        assert service_specs[service['service_specification_id']] == product_specs[product['product_offering_id']]
        assert service['category']=='CustomerFacingService'
    owners = defaultdict(set)
    for link in data['oda13_inventory.service_related_party']:
        owners[link['service_id']].add(link['related_party_id'])
    assert set(owners) == set(services)
    assert all(len(values)==1 for values in owners.values())


def test_outbound_recipients_have_actual_active_holdings_at_send_time(scenario):
    _, _, data = scenario
    messages = {r['id']:r for r in data['oda13_engagement.communication_message']}
    accounts = {r['account_id']:r['customer_id'] for r in data['oda13_inventory.customer_account']}
    customers = {r['id']:r for r in data['oda13_inventory.customer']}
    parties = {r['related_party_id']:r['customer_id'] for r in data['oda13_inventory.customer_related_party']}
    products = defaultdict(list)
    for row in data['oda13_inventory.product']:
        products[accounts[row['billing_account_id']]].append(row)
    recipients = data['oda13_engagement.receiver']
    assert len(recipients) == len({r['communication_message_id'] for r in recipients})
    assert len(recipients) == len(messages)
    contacts = defaultdict(int)
    for row in recipients:
        at = messages[row['communication_message_id']]['send_time']
        customer = parties[row['related_party_id']]
        assert row['name'] == customers[customer]['name']
        assert any(p['start_date'] <= at and (p['termination_date'] is None or at < p['termination_date'])
                   for p in products[customer])
        contacts[customer] += 1
    snapshot = datetime(2026,10,31,23,59,59)
    counts = {key:sum(p['start_date'] <= snapshot and (p['termination_date'] is None or snapshot < p['termination_date'])
                      for p in values) for key,values in products.items()}
    low = [contacts[key] for key,count in counts.items() if count <= 2]
    high = [contacts[key] for key,count in counts.items() if count >= 4]
    assert low and high
    assert sum(high)/len(high) > sum(low)/len(low)


def test_string_date_encodings_retain_actual_public_dates(scenario):
    _, binding, data = scenario
    from telco_synthetic_data_framework.encoded_temporals import EncodedTemporals
    encoder = EncodedTemporals(read('schema_spec.json'), binding)
    encoder.validate_readback(data)
    assert data['oda13_engagement.party_interaction']
    for row in data['oda13_engagement.party_interaction']:
        period = json.loads(row['interaction_date'])
        assert datetime.fromisoformat(period['startDateTime']).replace(tzinfo=None) == row['creation_date']
        assert datetime.fromisoformat(period['endDateTime']).replace(tzinfo=None) == row['last_update']
    for row in data['oda13_privacy_risk.party_privacy_agreement']:
        assert row['completion_date'] is None


def test_code_formats_and_domain_labels_are_coherent(scenario):
    spec, _, data = scenario
    tables = {t['name']:t for t in spec['tables']}
    for table, code, name in [('oda13_party.skill','skill_code','skill_name'),
                              ('oda13_party.disability','disability_code','disability_name')]:
        setting = next(c for c in tables[table]['columns'] if c['name']==name)['weights_by']['values']
        for row in data[table]:
            assert row[name] in setting[row[code]]
    for table in ('payment_method','payment','refund'):
        for row in data['oda13_account_billing.'+table]:
            assert row['authorization_code'].isdigit() and len(row['authorization_code'])==6
    for row in data['oda13_logistics.shipment_tracking']:
        assert row['tracking_code'].isdigit() and len(row['tracking_code'])==12


def test_every_order_item_has_owned_catalog_price_and_sales_channel(scenario):
    _, _, data = scenario
    items = {r['id']:r for r in data['oda13_product_order.product_order_item']}
    orders = {r['id']:r for r in data['oda13_product_order.product_order']}
    prices = {r['id']:r for r in data['oda13_product_catalog.price']}
    offerings = {r['id']:r['name'] for r in data['oda13_inventory.product_offering']}
    catalog = {r['id']:r for r in data['oda13_product_catalog.product_offering_price']}
    charges = {r['id']:r for r in data['oda13_product_order.order_price']}
    links = data['oda13_product_order.product_order_item_item_total_price']
    assert len(links) == len(items) == len(charges)
    assert {r['product_order_item_id'] for r in links} == set(items)
    for link in links:
        item = items[link['product_order_item_id']]
        charge = charges[link['item_total_price_id']]
        amount = prices[charge['price_id']]
        entry = catalog[charge['product_offering_price_id']]
        assert charge['billing_account_id'] == item['billing_account_id']
        assert charge['name'] == entry['name'] == offerings[item['product_offering_id']]
        assert amount['duty_free_amount_value'] == entry['price_value']
        assert amount['tax_included_amount_value'] == round(entry['price_value'] * 1.075, 2)
    order_totals = {(r['product_order_id'],r['order_total_price_id']) for r in data['oda13_product_order.product_order_order_total_price']}
    assert order_totals == {(items[r['product_order_item_id']]['product_order_id'],r['item_total_price_id']) for r in links}
    current = [items[r['product_order_item_id']] for r in links
               if datetime(2026,8,1) <= orders[items[r['product_order_item_id']]['product_order_id']]['creation_date'] < datetime(2026,11,1)]
    assert len(current)>50 and len({r['product_offering_id'] for r in current})>5


def test_shipping_recipients_retain_actual_customer_and_unique_contained_keys(scenario):
    _,_,data=scenario
    parties={r['id']:r['party_id'] for r in data['oda13_inventory.related_party']}
    accounts={r['billing_account_id']:parties[r['related_party_id']] for r in data['oda13_account_billing.billing_account_related_party']}
    orders={r['id']:r for r in data['oda13_product_order.product_order']}
    shipments={r['id']:r for r in data['oda13_logistics.shipping_order']}
    links=data['oda13_logistics.shipping_order_related_party']
    assert len(links)==len(shipments)
    assert {r['shipping_order_id'] for r in links}==set(shipments)
    assert len({r['related_party_id'] for r in links})==len(links)
    customers={r['engaged_party_id'] for r in data['oda13_inventory.customer']}
    for row in links:
        order=orders[shipments[row['shipping_order_id']]['product_order_id']]
        assert parties[row['related_party_id']]==accounts[order['billing_account_id']]
        assert parties[row['related_party_id']] in customers


def test_shipping_backlog_comes_only_from_unfinished_processing_at_snapshot(scenario):
    _,_,data=scenario
    orders={r['id']:r for r in data['oda13_logistics.shipping_order']}
    assert {r['status'] for r in orders.values()}=={'completed','inProgress'}
    snapshot=datetime(2026,10,31,23,59,59)
    pending=[r for r in orders.values() if r['status']=='inProgress']
    assert all(0 <= (snapshot-r['creation_date']).total_seconds() < 120*3600 for r in pending)
    for row in orders.values():
        if row['status']=='completed':
            hours=(row['last_update_date']-row['creation_date']).total_seconds()/3600
            assert 24<=hours<=120
        else:
            assert row['last_update_date']==row['creation_date']
    items=data['oda13_logistics.shipping_order_item']
    assert len(items)==len(orders)
    commercial={r['id']:r for r in data['oda13_product_order.product_order_item']}
    for item in items:
        order=orders[item['shipping_order_id']]
        assert item['status']==order['status']
        assert item['place_from_id']==order['place_from_id']
        assert item['place_to_id']==order['place_to_id']
        assert commercial[item['product_order_item_id']]['product_order_id']==order['product_order_id']


def test_product_parties_use_customer_references_not_other_contained_contexts(scenario):
    _,_,data=scenario
    customers={r['account_id']:r['customer_id'] for r in data['oda13_inventory.customer_account']}
    references={r['customer_id']:r['related_party_id'] for r in data['oda13_inventory.customer_related_party']}
    expected={(r['id'],references[customers[r['billing_account_id']]]) for r in data['oda13_inventory.product']}
    actual={(r['product_id'],r['related_party_id']) for r in data['oda13_inventory.product_related_party']}
    assert actual==expected


def test_included_consumption_is_zero_rated_and_metered_consumption_is_positive(scenario):
    _,_,data=scenario
    products={r['id']:r for r in data['oda13_inventory.product']}
    owners={r['account_id']:r['customer_id'] for r in data['oda13_inventory.customer_account']}
    positive=set()
    seen=set()
    kinds=set()
    for row in data['oda13_usage.cdr']:
        kinds.add(row['offer_tariff_type'])
        owner=owners[products[row['product_ref_id']]['billing_account_id']]
        seen.add(owner)
        if row['offer_tariff_type']=='included':
            assert row['amount_value']==row['tax_excluded_rating_amount_value']==row['tax_included_rating_amount_value']==0
            assert row['rating_amount_type']=='includedUsage'
        else:
            assert row['amount_value']>0
            assert row['rating_amount_type']=='usageCharge'
            positive.add(owner)
    assert kinds=={'included','metered'}
    assert positive and seen-positive
    assert len(seen)>100


def test_change_batches_cover_distinct_services_effective_at_request_time(scenario):
    _,_,data=scenario
    requests={r['id']:r for r in data['oda13_change.change_request']}
    targets={r['id']:r for r in data['oda13_change.target_entity']}
    services={r['id']:r for r in data['oda13_inventory.service']}
    batches=defaultdict(set)
    links=data['oda13_change.change_request_target_entity']
    for row in links:
        service=services[targets[row['target_entity_id']]['service_id']]
        at=requests[row['change_request_id']]['request_date']
        assert service['start_date']<=at
        assert service['end_date'] is None or at<service['end_date']
        batches[row['change_request_id']].add(service['id'])
    assert set(batches)==set(requests)
    assert len({len(v) for v in batches.values()})>1
    assert all(3<=len(v)<=8 for v in batches.values())
    assert len({r['target_entity_id'] for r in links})==len(links)


def test_snapshot_service_support_uses_compatible_physical_equipment(scenario):
    _, _, data = scenario
    snapshot = datetime(2026, 10, 31, 23, 59, 59)
    services = {r['id']: r for r in data['oda13_inventory.service']
                if r['start_date'] <= snapshot and (r['end_date'] is None or snapshot < r['end_date'])}
    resources = {r['id']: r for r in data['oda13_inventory.resource']}
    physical = {r['id'] for r in data['oda13_inventory.physical_resource']}
    support = defaultdict(set)
    for row in data['oda13_inventory.service_supporting_resource']:
        service, resource = services[row['service_id']], resources[row['supporting_resource_id']]
        assert resource['id'] in physical
        assert resource['start_operating_date'] <= snapshot
        assert resource['end_operating_date'] is None or snapshot < resource['end_operating_date']
        kind = resource['resource_specification_id']
        allowed = {'RESO-01','RESO-04','RESO-05'} if service['service_type']=='fixed' else {'RESO-00'}
        assert kind in allowed | {'RESO-02','RESO-03'}
        support[service['id']].add(kind)
    assert set(support) == set(services)
    assert all(len(kinds)==2 and kinds & {'RESO-02','RESO-03'} for kinds in support.values())


def test_appointments_and_service_orders_retain_actual_service_customer(scenario):
    _, _, data = scenario
    owners = defaultdict(set)
    for row in data['oda13_inventory.service_related_party']:
        owners[row['service_id']].add(row['related_party_id'])
    order_owners, appointment_owners = defaultdict(set), defaultdict(set)
    booked = []
    for item in data['oda13_service_order.service_order_item']:
        order_owners[item['service_order_id']] |= owners[item['service_id']]
        if item['appointment_id'] is not None:
            booked.append(item['appointment_id'])
            appointment_owners[item['appointment_id']] |= owners[item['service_id']]
    assert booked and len(booked)==len(set(booked))
    assert all(len(v)==1 for v in appointment_owners.values())
    assert {(r['service_order_id'],r['related_party_id']) for r in data['oda13_service_order.service_order_related_party']} == {
        (key,party) for key,parties in order_owners.items() for party in parties}
    actual_appointments = {r['appointment_id']:r['related_party_id'] for r in data['oda13_engagement.appointment_related_party']}
    assert len(actual_appointments)==len(data['oda13_engagement.appointment'])
    assert all(actual_appointments[key] in parties for key,parties in appointment_owners.items())
    customer_parties = {r['related_party_id'] for r in data['oda13_inventory.customer_related_party']}
    assert set(actual_appointments.values()) <= customer_parties


def test_balance_adjustments_retain_product_owner_and_request_sequence(scenario):
    _, _, data = scenario
    accounts = {r['account_id']:r['related_party_id'] for r in data['oda13_account_billing.account_related_party']}
    products = {r['id']:r for r in data['oda13_inventory.product']}
    rows = data['oda13_usage.adjust_balance']
    assert 0 < len(rows) <= read('world.json')['volumes']['oda13_usage.adjust_balance']['total']
    for row in rows:
        product = products[row['product_id']]
        assert row['requestor_id'] == accounts[product['billing_account_id']]
        assert datetime(2026,8,1) <= row['requested_date'] <= datetime(2026,10,31,23,59,59)
        assert (row['status']=='completed') == (row['confirmation_date'] is not None)
        if row['confirmation_date'] is not None:
            assert row['requested_date'] < row['confirmation_date'] <= datetime(2026,10,31,23,59,59)
        assert product['start_date'] <= row['requested_date']
        assert product['termination_date'] is None or (row['confirmation_date'] or row['requested_date']) < product['termination_date']
        assert all(row[column] is None for column in ('bucket_id','logical_resource_id','party_account_id','channel_id'))
