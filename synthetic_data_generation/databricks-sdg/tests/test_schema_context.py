from telco_synthetic_data_framework.evaluate.schema_context import select_tables


def test_large_schema_context_keeps_business_tables_and_join_bridges():
    def table(name, columns, fks=()):
        return {'name': name, 'columns': [{'name': c, 'type': 'string'} for c in columns],
                'foreign_keys': [{'columns': [column], 'references_table': parent,
                                  'references_columns': ['id']} for column, parent in fks]}
    tables = [table(f'other.unrelated_{i}', ['id', 'name']) for i in range(200)]
    tables += [table('crm.customer', ['id', 'segment']), table('inventory.product', ['id', 'plan']),
               table('links.holding', ['customer_id', 'product_id'],
                     [('customer_id', 'crm.customer'), ('product_id', 'inventory.product')])]
    spec = {'tables': tables}
    question = {'question': 'Which plans have the most customers by segment?', 'domains': ['crm', 'inventory']}
    selected = select_tables(spec, question, 20)
    assert {'crm.customer', 'inventory.product', 'links.holding'} <= set(selected)
    assert len(selected) <= 20
    assert selected == select_tables(spec, question, 20)


def test_small_schema_retains_every_table_in_source_order():
    spec = {'tables': [{'name': 'z'}, {'name': 'a'}]}
    assert select_tables(spec, {'question': 'anything'}, 120) == ['z', 'a']
