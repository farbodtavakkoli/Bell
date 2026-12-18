"""Optional phase telemetry preserves evaluation operations and stored evidence."""
from copy import deepcopy
import importlib
from io import StringIO
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec


rounds = importlib.import_module('telco_synthetic_data_framework.evaluate.round')
PHASES = ['schema_checks', 'concept_checks', 'benchmarks', 'profile', 'business_questions']


def pipeline(monkeypatch, failure=None):
    """Real check/benchmark runners with recorded backend work and a question-loop boundary."""
    operations = []

    def checks(kind):
        operations.append(('compile', kind))
        if failure == kind:
            raise ValueError('phase operation failed')
        return [dict(check_id=kind, kind='schema', table='private.table', severity='hard',
                     inferred=False, description='test check', sql='SELECT private_' + kind)]

    def compile_schema(spec, ref, *, dialect):
        return checks('schema_checks')

    def compile_concept(spec, binding, ref, *, dialect):
        return checks('concept_checks')

    def compile_bench(spec, binding, ref, *, dialect):
        operations.append(('compile', 'benchmarks'))
        if failure == 'benchmarks':
            raise ValueError('phase operation failed')
        return [dict(benchmark_id='private_benchmark', description='test rate', low=0, high=1,
                     sql='SELECT private_rate')]

    def scalar(sql):
        operations.append(('scalar', sql))
        return 2 if sql == 'SELECT private_concept_checks' else 1.5

    def many(sqls):
        operations.append(('batch', list(sqls)))
        # Exercise existing failed-batch fallback, which must not be retried by telemetry.
        if sqls == ['SELECT private_concept_checks']:
            raise RuntimeError('batch unavailable')
        return [0 for _ in sqls]

    def rows(sql):
        operations.append(('rows', sql))
        return [{'private_value': 'customer data'}]

    def static(spec, query_rows, ref, *, dialect, config):
        operations.append(('profile', deepcopy(config)))
        if failure == 'profile':
            raise ValueError('phase operation failed')
        query_rows('SELECT private_profile')
        return {'findings': [], 'release': {'passed': True}}

    class Questions:
        store = None

        def round(self, round_id):
            operations.append(('questions', round_id))
            if failure == 'business_questions':
                raise ValueError('phase operation failed')
            # SQL-agent/judge/holdout boundary is called once, with the original round ID.
            operations.extend([('question_sql', 'private_question'), ('judge', 'one'),
                               ('judge', 'two'), ('holdout', 'private_holdout')])
            return dict(questions=2, new_questions=0, status_counts={'plausible': 2},
                        release={'passed': True}, findings=[])

    monkeypatch.setattr(rounds, 'compile_checks', compile_schema)
    monkeypatch.setattr(rounds, 'compile_concept_checks', compile_concept)
    monkeypatch.setattr(rounds, 'compile_benchmarks', compile_bench)
    monkeypatch.setattr(rounds, 'profile', static)
    monkeypatch.setattr(rounds, 'config_for', lambda spec, overrides: overrides)
    options = dict(scalar=scalar, rows=rows, table_ref=lambda name: name, dialect='spark',
                   binding={'concepts': {}}, question_loop=Questions(), run_many=many,
                   inputs={'schema_spec': 'stable-hash'}, profile_overrides={'max_pairs': 2})
    return operations, options


def test_metadata_preserves_every_operation_report_and_legacy_message(tmp_path, monkeypatch, capsys):
    operations, options = pipeline(monkeypatch)
    spec = {'name': 'telemetry', 'tables': []}
    messages = []
    plain = rounds.evaluate_round(spec, round_id='1', out_dir=tmp_path/'plain',
                                  progress=messages.append, **options)
    baseline_operations = deepcopy(operations)
    baseline_messages = list(messages)
    operations.clear(); messages.clear()
    ticks = iter(index / 2 for index in range(12))
    monkeypatch.setattr(rounds, 'monotonic', lambda: next(ticks))
    events = []

    def observed(event):
        if event['event'] == 'evaluation_complete':
            assert (tmp_path/'observed/round_1/report.json').exists()
            assert (tmp_path/'observed/round_1/brief.md').exists()
        events.append(event)

    measured = rounds.evaluate_round(spec, round_id='1', out_dir=tmp_path/'observed',
                                     progress=messages.append, phase_progress=observed, **options)
    assert measured == plain
    assert measured["failing_checks"][0]["status"] == "FAIL"
    assert measured["benchmarks"][0]["status"] == "FAIL"
    assert measured["release"]["passed"] is False
    assert operations == baseline_operations
    assert messages == baseline_messages == ['Checking schema consistency',
        'Checking business consistency and rate benchmarks', 'Profiling data realism',
        'Evaluating business questions with the SQL agent and judges', 'Evaluation complete']
    for name in ['report.json', 'brief.md']:
        assert (tmp_path/'plain/round_1'/name).read_bytes() == (tmp_path/'observed/round_1'/name).read_bytes()
    assert [x['phase'] for x in events if x['event']=='phase_started'] == PHASES
    assert [x['phase'] for x in events if x['event']=='phase_complete'] == PHASES
    assert all(x['phase_seconds'] == .5 for x in events if 'phase_seconds' in x)
    assert [x['elapsed_seconds'] for x in events] == [x/2 for x in range(1,12)]
    assert events[-1] == {'event':'evaluation_complete', 'elapsed_seconds':5.5}
    for event in events:
        expected = {'event','elapsed_seconds'} | ({'phase'} if event['event']!='evaluation_complete' else set())
        if event['event']=='phase_complete':
            expected.add('phase_seconds')
        assert set(event) == expected
        assert all(isinstance(value,(str,int,float)) for value in event.values())
        assert 'private' not in json.dumps(event)
    assert ('batch', ['SELECT private_concept_checks']) in operations
    assert operations.count(('scalar','SELECT private_concept_checks')) == 1
    assert capsys.readouterr() == ('','')


def test_default_does_not_read_timing_clock(tmp_path, monkeypatch):
    _, options = pipeline(monkeypatch)

    def unexpected():
        raise AssertionError('timing clock used without metadata callback')

    monkeypatch.setattr(rounds,'monotonic',unexpected)
    rounds.evaluate_round({'name':'telemetry','tables':[]},round_id='1',out_dir=tmp_path,**options)


@pytest.mark.parametrize('binding,questions,expected', [
    (False,False,['schema_checks','profile']),
    (False,True,['schema_checks','profile','business_questions']),
    (True,False,['schema_checks','concept_checks','benchmarks','profile']),
])
def test_skipped_operations_have_no_timing_events(tmp_path, monkeypatch, binding, questions, expected):
    _, options = pipeline(monkeypatch)
    if not binding:
        options['binding'] = None
    if not questions:
        options['question_loop'] = None
    events=[]
    rounds.evaluate_round({'name':'telemetry','tables':[]},round_id='1',out_dir=tmp_path,
                          phase_progress=events.append,**options)
    assert [e['phase'] for e in events if e['event']=='phase_started'] == expected
    assert [e['phase'] for e in events if e['event']=='phase_complete'] == expected


@pytest.mark.parametrize('failure',PHASES)
def test_operation_exception_reports_phase_failure_without_retry_or_completion(tmp_path, monkeypatch, failure):
    operations, options = pipeline(monkeypatch,failure=failure)
    events=[]
    with pytest.raises(ValueError,match='phase operation failed'):
        rounds.evaluate_round({'name':'telemetry','tables':[]},round_id='1',out_dir=tmp_path,
                              phase_progress=events.append,**options)
    started=[e['phase'] for e in events if e['event']=='phase_started']
    assert started == PHASES[:PHASES.index(failure)+1]
    assert events[-1]['event']=='phase_failed' and events[-1]['phase']==failure
    assert not any(e['event']=='evaluation_complete' for e in events)
    assert not (tmp_path/'round_1/report.json').exists()
    assert len([e for e in events if e['event']=='phase_failed'])==1
    assert operations.count(('compile',failure))<=1


@pytest.mark.parametrize('fail_on',['phase_started','phase_complete'])
def test_observer_exception_propagates_without_extra_operations(tmp_path, monkeypatch, fail_on):
    operations, options=pipeline(monkeypatch)
    events=[]

    def observer(event):
        events.append(event)
        if event['event']==fail_on:
            raise RuntimeError('observer unavailable')

    with pytest.raises(RuntimeError,match='observer unavailable'):
        rounds.evaluate_round({'name':'telemetry','tables':[]},round_id='1',out_dir=tmp_path,
                              phase_progress=observer,**options)
    assert all(e.get('phase')=='schema_checks' for e in events)
    assert not operations if fail_on=='phase_started' else operations==[
        ('compile','schema_checks'),('batch',['SELECT private_schema_checks'])]


def test_cli_option_keeps_stdout_reports_and_backend_calls_unchanged(tmp_path, monkeypatch, capsys):
    from telco_synthetic_data_framework import cli
    operations, options=pipeline(monkeypatch)
    spec=complete_spec(spec_from_ddl('CREATE TABLE demo.event (id STRING PRIMARY KEY);',name='telemetry'))
    source=tmp_path/'spec.json';source.write_text(json.dumps(spec))
    binding=tmp_path/'binding.json';binding.write_text(json.dumps(options['binding']))
    monkeypatch.setattr(cli,'_engine',lambda args:SimpleNamespace(
        scalar=options['scalar'],rows=options['rows'],scalars=options['run_many'],table_ref=options['table_ref']))
    monkeypatch.chdir(tmp_path)
    args=['evaluate',str(source),'--binding',str(binding),'--round-id','1','--out',str(tmp_path/'rounds'),'--engine','oss']
    assert cli.main(args)==2
    plain=capsys.readouterr();baseline_operations=deepcopy(operations)
    baseline_files={name:(tmp_path/'rounds/round_1'/name).read_bytes()for name in ['report.json','brief.md']}
    operations.clear()
    assert cli.main(args+['--phase-timings'])==2
    observed=capsys.readouterr()
    assert plain.out==observed.out
    assert operations==baseline_operations
    for name,data in baseline_files.items():
        assert (tmp_path/'rounds/round_1'/name).read_bytes()==data
    legacy=plain.err.splitlines()
    assert [line for line in observed.err.splitlines()if line in legacy]==legacy
    assert 'started schema_checks' in observed.err and 'completed benchmarks in ' in observed.err
    assert 'finished evaluation (elapsed ' in observed.err
    assert 'business_questions' not in observed.err


@pytest.mark.parametrize('event,expected',[
    ({'event':'phase_started','phase':'profile'},'started profile (elapsed 12.0s)\n'),
    ({'event':'phase_complete','phase':'profile','phase_seconds':3.25},'completed profile in 3.2s (elapsed 12.0s)\n'),
    ({'event':'phase_failed','phase':'profile','phase_seconds':3.25},'failed profile in 3.2s (elapsed 12.0s)\n'),
    ({'event':'evaluation_complete'},'finished evaluation (elapsed 12.0s)\n'),
])
def test_cli_metadata_messages_flush_stderr(monkeypatch,event,expected):
    from telco_synthetic_data_framework import cli

    class Stream(StringIO):
        flushed=0
        def flush(self):
            self.flushed+=1
            super().flush()

    stream=Stream();monkeypatch.setattr(cli.sys,'stderr',stream)
    cli._evaluation_phase_progress({**event,'elapsed_seconds':12.0})
    assert stream.getvalue()==expected and stream.flushed==1
