"""Core SID relationship fixtures for tests of individual generation primitives.

Complete-schema integration tests retain all extensions and the reference recipe.
These fixtures isolate generic effects from separately generated inventory and
projection recipes, while retaining the canonical table namespaces.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def primitive_spec():
    source = ROOT / 'examples/sid_telco_template'
    spec = json.loads((source / 'schema_spec.json').read_text())
    original = set(json.loads((source / 'source/namespace.json').read_text()).values())
    subscriber = spec.get('generation', {}).get('binding', {}).get('parameters', {}).get('subscriber_resources', {})
    ownership = {subscriber[name]['table']: {subscriber[name][field]}
                 for name, field in [('resource', 'owner'), ('realization', 'component')] if name in subscriber}
    spec.pop('generation', None)
    spec['tables'] = [table for table in spec['tables'] if table['name'] in original]
    for table in spec['tables']:
        extension_fks = [fk for fk in table.get('foreign_keys', []) if fk['references_table'] not in original]
        extension_columns = {column for fk in extension_fks for column in fk['columns']} | ownership.get(table['name'], set())
        table['columns'] = [column for column in table['columns'] if column['name'] not in extension_columns]
        table['foreign_keys'] = [fk for fk in table.get('foreign_keys', []) if fk['references_table'] in original and not set(fk['columns']) & extension_columns]
    return spec
