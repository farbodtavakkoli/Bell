"""Native entry points report generation diagnostics without starting Spark."""
from datetime import date, datetime
import json
from pathlib import Path
import runpy
import sys
from types import ModuleType, SimpleNamespace

import pytest

from telco_synthetic_data_framework.generate import World
from test_campaign_eligibility import campaign_case


@pytest.mark.parametrize('entrypoint', ['cli', 'databricks_template'])
@pytest.mark.parametrize('enabled', [False, True])
def test_generation_entrypoints_report_structured_diagnostics(tmp_path, monkeypatch, capsys, entrypoint, enabled):
    spec, binding, volumes = campaign_case()
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 3, 31), customers=8, volumes=volumes)
    for name, value in [('schema_spec', spec), ('binding', binding), ('world', world.to_dict())]:
        (tmp_path / (name + '.json')).write_text(json.dumps(value))
    diagnostic = {'reference_eligibility': {'commercial.campaign_response': {
        'suppressed_rows': 3, 'sample_date': date(2026, 3, 31),
        'sample_timestamp': datetime(2026, 3, 31, 12, 34, 56)}}}
    written = []

    def generate(spec, world, binding, *, diagnostics):
        assert diagnostics == {}
        if enabled:
            diagnostics.update(diagnostic)
        return {table['name']: [] for table in spec['tables']}

    if entrypoint == 'cli':
        from telco_synthetic_data_framework import cli
        monkeypatch.setattr(cli, 'generate', generate)
        monkeypatch.setattr(cli, '_engine', lambda args: SimpleNamespace(
            warehouse='memory', write=lambda spec, data: written.append(data)))
        assert cli.main(['generate', str(tmp_path / 'schema_spec.json'), str(tmp_path / 'world.json'),
                         '--binding', str(tmp_path / 'binding.json'), '--engine', 'oss']) == 0
    else:
        import telco_synthetic_data_framework.generate as generation
        import telco_synthetic_data_framework.writers as writers
        monkeypatch.setattr(generation, 'generate', generate)
        monkeypatch.setattr(writers, 'write_spark', lambda spark, spec, data, ref: written.append(data))
        spark = SimpleNamespace(conf=SimpleNamespace(set=lambda *args: None), sql=lambda query: None)
        fake_sql = ModuleType('pyspark.sql')
        fake_sql.SparkSession = SimpleNamespace(builder=SimpleNamespace(getOrCreate=lambda: spark))
        monkeypatch.setitem(sys.modules, 'pyspark.sql', fake_sql)
        monkeypatch.setattr(sys, 'argv', ['generate.py', 'test_catalog', '', str(tmp_path)])
        runpy.run_path(str(Path(__file__).resolve().parents[1] /
                          'src/telco_synthetic_data_framework/templates/databricks/jobs/generate.py'))
    assert len(written) == 1
    output = capsys.readouterr().out.splitlines()
    reports = [line.removeprefix('generation diagnostics: ') for line in output
               if line.startswith('generation diagnostics: ')]
    expected = {'reference_eligibility': {'commercial.campaign_response': {
        'suppressed_rows': 3, 'sample_date': '2026-03-31',
        'sample_timestamp': '2026-03-31 12:34:56'}}}
    assert [json.loads(line) for line in reports] == ([expected] if enabled else [])
