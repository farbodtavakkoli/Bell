"""Database intake excludes session state while preserving persistent-source errors."""
from types import SimpleNamespace

import pytest

from telco_synthetic_data_framework.intake.catalog import spec_from_spark_catalog


def test_database_intake_skips_temporary_views_and_keeps_persistent_views():
    inspected = []

    class Catalog:
        def listTables(self, database):
            return [SimpleNamespace(name='account', isTemporary=False, tableType='MANAGED'),
                    SimpleNamespace(name='account_view', isTemporary=False, tableType='VIEW'),
                    SimpleNamespace(name='business_projections_charging_balance', isTemporary=True, tableType='TEMPORARY'),
                    SimpleNamespace(name='account', isTemporary=True, tableType='TEMPORARY')]

        def listColumns(self, name):
            inspected.append(name)
            assert name in {'crm.account', 'crm.account_view', 'billing.account', 'billing.account_view'}
            return [SimpleNamespace(name='account_id', dataType='string', nullable=False)]

    spec = spec_from_spark_catalog(SimpleNamespace(catalog=Catalog()), lambda sql: [],
                                  databases=['crm', 'billing'], name='persistent-sources', infer_keys_from_data=False)
    expected = {'crm.account', 'crm.account_view', 'billing.account', 'billing.account_view'}
    assert {table['name'] for table in spec['tables']} == expected
    assert set(inspected) == expected
    assert len(inspected) == len(expected)


@pytest.mark.parametrize('operation', ['listTables', 'listColumns'])
def test_persistent_catalog_errors_are_not_suppressed(operation):
    failure = RuntimeError('persistent table metadata unavailable')

    class Catalog:
        def listTables(self, database):
            if operation == 'listTables':
                raise failure
            return [SimpleNamespace(name='account', isTemporary=False)]

        def listColumns(self, name):
            raise failure

    with pytest.raises(RuntimeError) as caught:
        spec_from_spark_catalog(SimpleNamespace(catalog=Catalog()), lambda sql: [],
                                databases=['crm'], name='metadata-error', infer_keys_from_data=False)
    assert caught.value is failure


def test_spark_database_intake_ignores_session_views_including_shadowed_table(spark, tmp_path):
    database = 'catalog_intake_temporaries'
    unrelated = 'catalog_intake_unrelated_temporary'
    spark.sql(f"CREATE DATABASE {database} LOCATION '{tmp_path.as_uri()}'")
    try:
        spark.range(2).selectExpr("concat('A', id) AS account_id").write.format('delta').saveAsTable(f'{database}.account')
        spark.sql(f'CREATE VIEW {database}.account_view AS SELECT account_id FROM {database}.account')
        spark.range(1).selectExpr('id AS temporary_only').createOrReplaceTempView('account')
        spark.range(1).createOrReplaceTempView(unrelated)
        listing = spark.catalog.listTables(database)
        assert any(table.isTemporary and table.name == unrelated for table in listing)
        assert any(table.isTemporary and table.name == 'account' for table in listing)
        spec = spec_from_spark_catalog(spark, lambda sql: [row.asDict() for row in spark.sql(sql).collect()],
                                      databases=[database], name='spark-persistent-sources')
        tables = {table['name']: table for table in spec['tables']}
        assert set(tables) == {f'{database}.account', f'{database}.account_view'}
        assert tables[f'{database}.account']['primary_key'] == ['account_id']
        assert [column['name'] for column in tables[f'{database}.account']['columns']] == ['account_id']
        assert [column['name'] for column in tables[f'{database}.account_view']['columns']] == ['account_id']
    finally:
        spark.catalog.dropTempView('account')
        spark.catalog.dropTempView(unrelated)
        spark.sql(f'DROP DATABASE {database} CASCADE')
