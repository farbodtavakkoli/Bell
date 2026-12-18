# TM Forum ODA v1.3 example

Reference schema and generation settings for 1,336 tables across 21 schemas.
The default scenario assumes 500 customers over August–October 2026.
Volumes and business settings are illustrative and configurable.

## Run

Install the framework using the repository [README](../../README.md).
Copy `schema_spec.json`, `world.json` and `binding.json` into a project directory,
then run:

```sh
telco-synthetic-data-framework validate schema_spec.json

telco-synthetic-data-framework generate schema_spec.json world.json \
  --binding binding.json --engine databricks \
  --catalog YOUR_CATALOG --profile YOUR_PROFILE

telco-synthetic-data-framework evaluate schema_spec.json \
  --world world.json --binding binding.json --round-id 1 --out rounds \
  --engine databricks --catalog YOUR_CATALOG --profile YOUR_PROFILE \
  --questions /PATH/TO/FRAMEWORK/config/questions.databricks.json
```

Configure the question-model endpoints for your workspace.
See the [playbook](../../PLAYBOOK.md) for the generation and evaluation workflow.

## Files

- `schema_spec.json`: schema, relationships and source checks.
- `world.json` and `binding.json`: workload settings and generation mappings.
- `schema.*.sql`: supplied PostgreSQL, SQLite and Databricks DDL.
- `ossie/`: supplied ontology, semantic model and mapping files.
- `table_map.json`: source names mapped to generated `oda13_*` namespaces.
- `source_manifest.json`: source metadata and file hashes.

Keep the Ossie files together and apply the namespace map and your catalog binding
when using them. Source notices are in [NOTICE.md](NOTICE.md) and
[ossie/NOTICE.md](ossie/NOTICE.md).
