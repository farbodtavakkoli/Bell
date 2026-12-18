"""Generation progress exposes table metadata without changing the synthetic world."""

from datetime import date
import importlib
from io import StringIO
import json
from types import SimpleNamespace

import pytest

from telco_synthetic_data_framework.generate import World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec, dependency_order


def progress_case():
    spec = complete_spec(spec_from_ddl('''
      CREATE TABLE org.customer (id STRING PRIMARY KEY, created_at TIMESTAMP NOT NULL);
      CREATE TABLE service.subscription (id STRING PRIMARY KEY,
        customer STRING NOT NULL REFERENCES org.customer(id), activated_at TIMESTAMP NOT NULL);
      CREATE TABLE reference.empty (id STRING PRIMARY KEY);
    ''', name='generation_progress'))
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 1, 3), customers=4,
                  volumes={'org.customer': {'rows': 4},
                           'service.subscription': {'per': 'org.customer', 'mean': 2},
                           'reference.empty': {'rows': 0}})
    return spec, world, {'concepts': {}}


def test_progress_follows_table_processing_and_preserves_deterministic_data(monkeypatch, capsys):
    from telco_synthetic_data_framework.reference_eligibility import ReferenceEligibility
    generation = importlib.import_module('telco_synthetic_data_framework.generate')
    spec, world, binding = progress_case()
    baseline = generate(spec, world, binding)
    assert capsys.readouterr() == ('', '')
    observed = {}
    apply = ReferenceEligibility.apply

    def completed(self, name, data, rng):
        result = apply(self, name, data, rng)
        observed[name] = len(data[name])
        return result

    monkeypatch.setattr(ReferenceEligibility, 'apply', completed)
    runs = []
    for _ in range(2):
        ticks = iter([10.0, 10.5, 11.0, 11.5, 12.0, 12.5])
        monkeypatch.setattr(generation, 'monotonic', lambda: next(ticks))
        events = []

        def progress(event):
            if event['phase'] == 'table_complete':
                assert set(event) == {'phase', 'table_index', 'table_count', 'table', 'row_count', 'elapsed_seconds'}
                assert event['row_count'] == observed[event['table']]
                assert event['table_index'] == len(events) + 1
            elif event['phase'] == 'finalization_started':
                assert set(event) == {'phase', 'table_count', 'elapsed_seconds'}
            else:
                assert event['phase'] == 'generation_complete'
                assert set(event) == {'phase', 'table_count', 'row_count', 'elapsed_seconds'}
            assert all(isinstance(value, (str, int, float)) for value in event.values())
            events.append(event)

        data = generate(spec, world, binding, progress=progress)
        assert data == baseline
        table_events = [event for event in events if event['phase'] == 'table_complete']
        assert [event['table'] for event in table_events] == dependency_order(spec)
        assert [event['elapsed_seconds'] for event in events] == [0.5, 1.0, 1.5, 2.0, 2.5]
        assert all(event['table_count'] == len(spec['tables']) for event in events)
        assert all(event['row_count'] == len(data[event['table']]) for event in table_events)
        assert next(event for event in table_events if event['table'] == 'reference.empty')['row_count'] == 0
        assert [event['phase'] for event in events[-2:]] == ['finalization_started', 'generation_complete']
        assert events[-1]['row_count'] == sum(len(rows) for rows in data.values())
        assert len({id(event) for event in events}) == len(events)
        runs.append(events)
    assert runs[0] == runs[1]
    assert capsys.readouterr() == ('', '')


def test_default_generation_does_not_read_progress_clock(monkeypatch):
    generation = importlib.import_module('telco_synthetic_data_framework.generate')
    spec, world, binding = progress_case()

    def unexpected():
        raise AssertionError('progress clock was used without a callback')

    monkeypatch.setattr(generation, 'monotonic', unexpected)
    assert generate(spec, world, binding)['org.customer']


def test_callback_failure_stops_generation(monkeypatch):
    from telco_synthetic_data_framework.reference_eligibility import ReferenceEligibility
    spec, world, binding = progress_case()
    completed = []
    original = ReferenceEligibility.apply

    def track(self, name, data, rng):
        original(self, name, data, rng)
        completed.append(name)

    def fail(event):
        raise RuntimeError('progress consumer failed')

    monkeypatch.setattr(ReferenceEligibility, 'apply', track)
    with pytest.raises(RuntimeError, match='progress consumer failed'):
        generate(spec, world, binding, progress=fail)
    assert len(completed) == 1


def test_validation_failure_propagates_without_completion_event(monkeypatch):
    from telco_synthetic_data_framework.subscriber_resources import SubscriberResources
    spec, world, binding = progress_case()
    events = []

    def invalid(self, data):
        raise ValueError('native validation failed')

    monkeypatch.setattr(SubscriberResources, 'validate_readback', invalid)
    with pytest.raises(ValueError, match='native validation failed'):
        generate(spec, world, binding, progress=events.append)
    assert len(events) == len(spec['tables']) + 1
    assert events[-1]['phase'] == 'finalization_started'
    assert not any(event['phase'] == 'generation_complete' for event in events)


def test_cli_progress_preserves_default_stdout_and_written_data(tmp_path, monkeypatch, capsys):
    from telco_synthetic_data_framework import cli
    spec, world, binding = progress_case()
    for name, value in [('schema_spec', spec), ('world', world.to_dict()), ('binding', binding)]:
        (tmp_path / (name + '.json')).write_text(json.dumps(value))
    written = []
    monkeypatch.setattr(cli, '_engine', lambda args: SimpleNamespace(
        warehouse='memory', write=lambda spec, data, **kwargs: written.append(data)))
    args = ['generate', str(tmp_path / 'schema_spec.json'), str(tmp_path / 'world.json'),
            '--binding', str(tmp_path / 'binding.json'), '--engine', 'oss']
    assert cli.main(args) == 0
    default = capsys.readouterr()
    assert default.err == ''
    assert cli.main(args + ['--progress']) == 0
    enabled = capsys.readouterr()
    assert enabled.out == default.out
    assert written[0] == written[1]
    lines = enabled.err.splitlines()
    assert len(lines) == len(spec['tables']) + 2
    for index, (name, line) in enumerate(zip(dependency_order(spec), lines[:-2]), 1):
        assert line.startswith(f'generated table {index}/{len(spec["tables"])}: {name} ')
        assert f'({len(written[1][name]):,} rows; elapsed ' in line
    assert lines[-2].startswith('reconciling and validating generated world (elapsed ')
    total = sum(len(rows) for rows in written[1].values())
    assert lines[-1].startswith(f'finished native generation ({total:,} rows in {len(spec["tables"])} tables; elapsed ')


@pytest.mark.parametrize('phase, expected', [
    ('table_complete', 'generated table 1/2: org.customer (1,234 rows; elapsed 3.2s)\n'),
    ('finalization_started', 'reconciling and validating generated world (elapsed 3.2s)\n'),
    ('generation_complete', 'finished native generation (1,234 rows in 2 tables; elapsed 3.2s)\n'),
])
def test_cli_progress_flushes_stderr(monkeypatch, phase, expected):
    from telco_synthetic_data_framework import cli

    class Stream(StringIO):
        flushed = 0

        def flush(self):
            self.flushed += 1
            super().flush()

    stream = Stream()
    monkeypatch.setattr(cli.sys, 'stderr', stream)
    cli._generation_progress({'phase': phase, 'table_index': 1, 'table_count': 2, 'table': 'org.customer',
                              'row_count': 1234, 'elapsed_seconds': 3.25})
    assert stream.flushed == 1
    assert stream.getvalue() == expected
