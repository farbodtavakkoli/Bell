"""Assemble the connected commercial, operational and autonomous reference model."""
from copy import deepcopy
from importlib import import_module
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
NAMESPACE = json.loads((HERE / 'namespace.json').read_text())
PATTERN = re.compile(r'(?<![A-Za-z_])(?:' + '|'.join(
    re.escape(name) for name in sorted(NAMESPACE, key=len, reverse=True)) + r')(?![A-Za-z_])')
MODULES = ('network_inventory', 'business_projections', 'autonomous_operations', 'source_observations', 'sla_lineage', 'sla_contracts', 'mobile_quality', 'commercial_integrity', 'campaign_eligibility', 'customer_identity', 'fixed_catalog', 'partner_identity', 'number_portability', 'number_inventory', 'bundle_catalog', 'subscriber_resource_model', 'workload_calibration', 'care_credit', 'agreement_terms', 'proposed_deals', 'credit_posting', 'benefit_order')
SCHEMAS = {
    'commercial': ('SID commercial foundation', 'Parties, customers, accounts, products, agreements, sales and suppliers.'),
    'service': ('SID service inventory and fulfillment', 'Customer-facing and resource-facing services, dependencies, activation and quality.'),
    'network': ('Physical and logical network inventory', 'Mobile, fixed access, transport, premises equipment and cloud infrastructure.'),
    'operations': ('Assurance, care and field operations', 'Alarms, incidents, problems, customer contacts, risk and field execution.'),
    'usage': ('Canonical usage and source records', 'Traceable data sessions, calls, messages, broadband demand and roaming.'),
    'charging': ('Rating and prepaid ledger', 'Effective tariffs, rated usage, balances and balance transactions.'),
    'billing': ('Customer billing and payments', 'Bills, bill items, payment allocations, adjustments and financing.'),
    'revenue_assurance': ('Usage and charge reconciliation', 'Rating-to-bill allocations, reconciliation results and leakage cases.'),
    'analytics': ('Derived operational reporting', 'Customer, network, revenue and care summaries calculated from source records.'),
    'intent': ('Network intent management', 'Targets, goals, constraints, executions and measured outcomes.'),
    'policy': ('Operational decision policy', 'Rules, recorded policy decisions and exceptions.'),
    'automation': ('Simulated closed-loop execution', 'Workflows, authorized actions, decisions and closed-loop evidence.'),
    'ai': ('Model and inference evidence', 'Models, versions, features, inferences, predictions and recommendations.'),
    'agentic': ('Recorded agent operations', 'Agent roles, tasks, interactions, memory, decisions and handovers.'),
    'knowledge': ('Operational knowledge evidence', 'Sources, knowledge objects, relationships and supporting evidence.'),
    'reference': ('Shared reference data', 'Geography, sites, addresses, calendar dates and tax jurisdictions.'),
}
PAGE_COLUMNS = [
    ['commercial'], ['service', 'intent'], ['network'], ['operations'],
    ['usage', 'charging', 'revenue_assurance'], ['billing', 'analytics'],
    ['policy', 'automation', 'ai'], ['agentic', 'knowledge', 'reference'],
]
PAGE_TITLES = {name: name.replace('_', ' ').capitalize() for name in SCHEMAS}
PAGE_TITLES.update(ai='AI', agentic='Agents', revenue_assurance='Revenue assurance')
PAGE_HUES = {'commercial': 1, 'service': 3, 'network': 3, 'operations': 5,
             'usage': 4, 'charging': 4, 'billing': 4, 'revenue_assurance': 4,
             'analytics': 8, 'intent': 2, 'policy': 2, 'automation': 2,
             'ai': 6, 'agentic': 6, 'knowledge': 6, 'reference': 7}


def migrate(value):
    """Apply explicit table renames to definitions, mapped paths and SQL together."""
    if isinstance(value, str):
        return PATTERN.sub(lambda match: NAMESPACE[match.group()], value)
    if isinstance(value, dict):
        return {migrate(key): migrate(item) for key, item in value.items()}
    if isinstance(value, list):
        return [migrate(item) for item in value]
    if isinstance(value, tuple):
        return tuple(migrate(item) for item in value)
    return value


def contributions():
    return [import_module(name) for name in MODULES]


def apply(namespace):
    namespace['SCHEMAS'] = SCHEMAS
    for key in ('TABLES', 'CLUSTER_BY', 'TABLE_CHECKS', 'TABLE_FOREIGN_KEYS', 'COLUMN_ROLES'):
        namespace[key] = migrate(namespace.get(key, {}))
    for module in contributions():
        namespace['TABLES'].extend(deepcopy(module.TABLES))
        for table, columns in getattr(module, 'COLUMNS', {}).items():
            index = next(i for i, entry in enumerate(namespace['TABLES']) if entry[0] == table)
            entry = list(namespace['TABLES'][index])
            entry[2] = [*entry[2], *columns]
            namespace['TABLES'][index] = tuple(entry)
        for table, overrides in getattr(module, 'COLUMN_OVERRIDES', {}).items():
            index = next(i for i, entry in enumerate(namespace['TABLES']) if entry[0] == table)
            entry = list(namespace['TABLES'][index])
            for column, definition in overrides.items():
                matches = [i for i, current in enumerate(entry[2]) if current.split()[0] == column]
                if len(matches) != 1:
                    raise ValueError(f'Cannot override unknown or ambiguous column {table}.{column}')
                entry[2][matches[0]] = definition
            namespace['TABLES'][index] = tuple(entry)
        for table, description in getattr(module, 'TABLE_DESCRIPTIONS', {}).items():
            index = next(i for i, entry in enumerate(namespace['TABLES']) if entry[0] == table)
            entry = list(namespace['TABLES'][index])
            entry[1] = description
            namespace['TABLES'][index] = tuple(entry)
        for key in ('CLUSTER_BY', 'TABLE_CHECKS', 'TABLE_FOREIGN_KEYS', 'COLUMN_ROLES'):
            namespace[key].update(deepcopy(getattr(module, key, {})))
    names = [entry[0] for entry in namespace['TABLES']]
    if len(names) != len(set(names)):
        raise ValueError('Complete schema contains duplicate table definitions')
    inventory = json.loads((HERE / 'schema_inventory.json').read_text())
    missing = [entry['table'] for entry in inventory['tables'] if entry['table'] not in names]
    if missing:
        raise ValueError('Required schema tables are missing: ' + ', '.join(missing))


def settings(saved):
    result = migrate(saved)
    for module in contributions():
        for name, extra in getattr(module, 'SETTINGS', {}).items():
            target = result.setdefault(name, {})
            target.setdefault('table', {}).update(deepcopy(extra.get('table', {})))
            for column, overrides in extra.get('columns', {}).items():
                target.setdefault('columns', {}).setdefault(column, {}).update(deepcopy(overrides))
    return result


def generation(saved):
    result = migrate(saved)
    binding = result['binding']
    modules = contributions()
    for module in modules:
        result['volumes'].update(deepcopy(getattr(module, 'VOLUMES', {})))
        binding.setdefault('behaviors', []).extend(deepcopy(getattr(module, 'BEHAVIORS', [])))
        for table, replacement in getattr(module, 'REPLACE_BEHAVIORS', {}).items():
            matches = [i for i, item in enumerate(binding['behaviors']) if item['table'] == table]
            if len(matches) != 1:
                raise ValueError(f'Cannot replace unknown or ambiguous behavior for {table}')
            binding['behaviors'][matches[0]] = deepcopy(replacement)
        binding.setdefault('effects', []).extend(deepcopy(getattr(module, 'EFFECTS', [])))
        binding.setdefault('snapshot_states', []).extend(deepcopy(getattr(module, 'SNAPSHOT_STATES', [])))
        binding.setdefault('reference_eligibility', []).extend(deepcopy(getattr(module, 'REFERENCE_ELIGIBILITY', [])))
        binding.setdefault('identity_relationships', []).extend(deepcopy(getattr(module, 'IDENTITY_RELATIONSHIPS', [])))
        names = getattr(module, 'IDENTITY_PROFILES', [])
        if names:
            binding.setdefault('identity_profiles', []).extend(deepcopy(names))
        binding.setdefault('derived', {}).update(deepcopy(getattr(module, 'DERIVED', {})))
        if hasattr(module, 'REPAIR_FEEDBACK'):
            binding['repair_feedback'] = deepcopy(module.REPAIR_FEEDBACK)
    # Extensions keep every existing effect's keyed position stable.
    for module in modules:
        binding.setdefault('effects', []).extend(deepcopy(getattr(module, 'ADDITIONAL_EFFECTS', [])))
    return result


def coverage(spec):
    inventory = json.loads((HERE / 'schema_inventory.json').read_text())
    tables = {table['name']: table for table in spec['tables']}
    binding = spec['generation']['binding']
    behaviors = {entry['table']: entry['kind'] for entry in binding.get('behaviors', [])}
    mapped = {entry['table'] for entry in binding.get('concepts', {}).values()}
    return {'required_tables': len(inventory['tables']), 'implemented_tables': len(tables),
            'namespace_migration': NAMESPACE, 'tables': [
                {**entry, 'implemented': entry['table'] in tables,
                 'generation': 'derived' if entry['table'] in binding.get('derived', {}) else
                 behaviors.get(entry['table'], 'mapped_core' if entry['table'] in mapped else 'schema_relationships')}
                for entry in inventory['tables']]}


def annotate_references(spec):
    """Attach declared relationship meanings without replacing reference definitions."""
    tables = {table['name']: table for table in spec['tables']}
    for module in contributions():
        for name, meanings in getattr(module, 'REFERENCE_DESCRIPTIONS', {}).items():
            if name not in tables:
                raise ValueError('Unknown relationship metadata table: ' + name)
            for column, description in meanings.items():
                matches = [fk for fk in tables[name].get('foreign_keys', [])
                           if fk['columns'] == [column]]
                if len(matches) != 1 or not isinstance(description, str) or not description.strip():
                    raise ValueError('Invalid relationship metadata: ' + name + '.' + column)
                matches[0]['description'] = description
    return spec
