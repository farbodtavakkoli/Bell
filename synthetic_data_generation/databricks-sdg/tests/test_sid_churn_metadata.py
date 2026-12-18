"""The SQL writer and published model share the source cancellation semantics."""
import html
import json
from pathlib import Path

from telco_synthetic_data_framework.evaluate.loop import schema_text


EXAMPLE = Path(__file__).resolve().parents[1] / 'examples/sid_telco_template'


def test_churn_grain_and_owner_closure_metadata_survive_schema_build():
    settings = json.loads((EXAMPLE / 'source/spec_settings.json').read_text())
    model = json.loads((EXAMPLE / 'source/model.json').read_text())['tables']
    spec = json.loads((EXAMPLE / 'schema_spec.json').read_text())
    tables = {table['name']: table for table in spec['tables']}
    churn = tables['analytics.churn_event']
    assert churn['description'] == model['analytics.churn_event']['comment']
    assert churn['description'] == settings['business_performance.churn_event']['table']['description']
    assert 'per terminated core commercial product' in churn['description']
    assert 'may retain other services and remain active' in churn['description']
    ddl = (EXAMPLE / 'schema.databricks.sql').read_text()
    page = (EXAMPLE / 'data_model.html').read_text()
    writer_context = schema_text(spec, lambda name: name)
    for name, fields in {
        'analytics.churn_event': ['churn_event_id', 'customer_id', 'customer_facing_service_id', 'churn_date'],
        'commercial.customer': ['closed_at'],
    }.items():
        columns = {column['name']: column for column in tables[name]['columns']}
        source_columns = {column['name']: column for column in model[name]['columns']}
        for field in fields:
            meaning = source_columns[field]['comment']
            assert columns[field]['description'] == meaning
            assert meaning in writer_context
            assert meaning.replace("'", "''") in ddl
            assert html.escape(meaning) in page
    owner = next(column for column in churn['columns'] if column['name'] == 'customer_id')
    assert 'does not imply whole-customer closure' in owner['description']
    representative = next(column for column in churn['columns'] if column['name'] == 'customer_facing_service_id')
    assert 'event grain remains the terminated product' in representative['description']
