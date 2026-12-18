"""Generate the project's world into Unity Catalog tables (Delta)."""

import json
import sys
from pathlib import Path

from pyspark.sql import SparkSession

from telco_synthetic_data_framework.generate import World, generate
from telco_synthetic_data_framework.naming import databricks_ref, schemas_to_create
from telco_synthetic_data_framework.spec import load_spec
from telco_synthetic_data_framework.writers import write_spark

catalog, table_schema, project_dir = sys.argv[1], sys.argv[2], Path(sys.argv[3])
spark = SparkSession.builder.getOrCreate()
spark.conf.set("spark.sql.session.timeZone", "UTC")
spec = load_spec(project_dir / "schema_spec.json")
world = World.from_dict(json.loads((project_dir / "world.json").read_text()))
binding_path = project_dir / "binding.json"
binding = json.loads(binding_path.read_text()) if binding_path.exists() else None

generation_diagnostics = {}
data = generate(spec, world, binding, diagnostics=generation_diagnostics)
if generation_diagnostics:
    print('generation diagnostics: ' + json.dumps(generation_diagnostics, sort_keys=True, default=str))
for schema in schemas_to_create(spec, catalog, table_schema):
    spark.sql(f"CREATE SCHEMA IF NOT EXISTS {schema}")
if (binding or {}).get('parameters', {}).get('credit_posting') is not None:
    from telco_synthetic_data_framework.staged_publication import publish_staged
    result = publish_staged(spark, spec, data, binding, databricks_ref(catalog, table_schema), world)
    print('validated publication: ' + json.dumps(result, sort_keys=True))
else:
    write_spark(spark, spec, data, databricks_ref(catalog, table_schema))
print(f"generated {sum(len(rows) for rows in data.values()):,} rows in {len(data)} tables")
