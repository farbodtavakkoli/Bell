import re
import time

import pytest

from telco_synthetic_data_framework.engines import SparkEngine


def test_parallel_scalar_batches_preserve_query_order_and_remainders(monkeypatch):
    class Frame:
        def __init__(self, values):
            self.values = values

        def first(self):
            time.sleep(.02 if self.values[0] == 0 else .001)
            return self.values

    class Session:
        def sql(self, query):
            return Frame([int(v) for v in re.findall(r'\(SELECT (\d+)\)', query)])

    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_SQL_BATCH_SIZE', '2')
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_SQL_PARALLELISM', '3')
    engine = SparkEngine(Session(), lambda name: name)
    assert engine.scalars([f'SELECT {i}' for i in range(9)]) == list(range(9))
    assert engine.scalars([]) == []
    assert engine.scalars(['SELECT 17'], batch=1) == [17]


def test_scalar_batch_settings_reject_nonpositive_values(monkeypatch):
    engine = SparkEngine(None, lambda name: name)
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_SQL_PARALLELISM', '0')
    with pytest.raises(ValueError, match='positive integers'):
        engine.scalars(['SELECT 1'])


def test_parallel_profile_preserves_findings_and_table_order(monkeypatch):
    import importlib
    module = importlib.import_module('telco_synthetic_data_framework.evaluate.profile')
    spec = {'tables': [{'name': f'area.table_{i}', 'columns': []} for i in range(5)]}

    def stats(table, *args, **kwargs):
        time.sleep(.02 if table['name'].endswith('0') else .001)
        return {'object_name': table['name'], 'row_count': 1, 'columns': {}}, {}

    monkeypatch.setattr(module, 'table_stats', stats)
    monkeypatch.setattr(module, 'lifecycle_stats', lambda *args: {})
    monkeypatch.setattr(module, 'column_findings', lambda stats, config: [{'key': stats['object_name']}])
    monkeypatch.setattr(module, 'dependency_findings', lambda *args: [])
    monkeypatch.setattr(module, 'lifecycle_findings', lambda *args: [])
    monkeypatch.setattr(module, 'consolidate', lambda values, config: values)
    monkeypatch.setattr(module, 'apply_triage', lambda values, config: values)
    monkeypatch.setattr(module, 'release_status', lambda values, config: {'count': len(values)})
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_PROFILE_PARALLELISM', '1')
    sequential = module.profile(spec, None, lambda name: name)
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_PROFILE_PARALLELISM', '3')
    assert module.profile(spec, None, lambda name: name) == sequential
    assert [f['key'] for f in sequential['findings']] == [t['name'] for t in spec['tables']]
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_PROFILE_PARALLELISM', '0')
    with pytest.raises(ValueError, match='positive integer'):
        module.profile(spec, None, lambda name: name)


def test_parallel_table_writes_keep_batches_ordered_and_propagate_failures():
    from threading import Barrier, Lock
    from telco_synthetic_data_framework.writers import write_spark
    barrier, lock = Barrier(2), Lock()
    written = {}

    class Writer:
        def __init__(self, rows):
            self.rows = rows
        def format(self, value):return self
        def mode(self, value):
            self.mode_value = value
            return self
        def option(self, *args):return self
        def saveAsTable(self, name):
            if self.mode_value == 'overwrite':barrier.wait(timeout=3)
            with lock:
                if self.mode_value == 'overwrite':
                    assert name not in written
                    written[name] = []
                written[name].extend(self.rows)

    class Frame:
        def __init__(self, rows):self.write = Writer(rows)
        def selectExpr(self, *args):return self
    class Session:
        def createDataFrame(self, rows, schema):return Frame(rows)
    spec={'tables':[{'name':name,'columns':[{'name':'id','type':'int'}]} for name in ['model.a','model.b']]}
    data={name:[{'id':i} for i in range(5)] for name in ['model.a','model.b']}
    write_spark(Session(),spec,data,lambda name:name,batch_rows=2,parallelism=2)
    assert written=={name:[(i,) for i in range(5)] for name in data}
    class BrokenSession:
        def createDataFrame(self, *args):raise RuntimeError('upload failed')
    with pytest.raises(RuntimeError,match='upload failed'):
        write_spark(BrokenSession(),spec,data,lambda name:name,parallelism=2)
    with pytest.raises(ValueError,match='positive integer'):
        write_spark(Session(),spec,data,lambda name:name,parallelism=0)


def test_parallel_delta_readback_matches_sequential_with_empty_tables_and_batches(new_engine):
    from datetime import datetime
    from telco_synthetic_data_framework.writers import write_spark
    engine = new_engine()
    columns = [{'name':'id','type':'int'}, {'name':'amount','type':'decimal(12,2)'},
               {'name':'recorded_at','type':'timestamp'}]
    spec = {'tables':[{'name':name,'columns':columns} for name in ['model.first','model.second','model.empty']]}
    data = {name:[{'id':i,'amount':i+.25,'recorded_at':datetime(2026,1,1,12,i)} for i in range(7)]
            for name in ['model.first','model.second']}
    data['model.empty'] = []
    engine.prepare(spec)
    write_spark(engine.spark,spec,data,engine.table_ref,location=engine.location,batch_rows=2,parallelism=3)
    engine.prepare(spec)
    concurrent = {name:engine.rows(f'SELECT * FROM {engine.table_ref(name)} ORDER BY id') for name in data}
    assert [len(rows) for rows in concurrent.values()]==[7,7,0]
    assert float(concurrent['model.first'][3]['amount'])==3.25
    assert concurrent['model.first'][3]['recorded_at']==datetime(2026,1,1,12,3)
    write_spark(engine.spark,spec,data,engine.table_ref,location=engine.location,batch_rows=2,parallelism=1)
    engine.prepare(spec)
    assert {name:engine.rows(f'SELECT * FROM {engine.table_ref(name)} ORDER BY id') for name in data}==concurrent


def test_scalar_batch_compilation_failure_splits_only_the_failed_group(monkeypatch):
    calls = []
    class Frame:
        def __init__(self, values):self.values=values
        def first(self):
            if len(self.values)>2:raise RuntimeError('combined expression too large')
            if 99 in self.values:raise RuntimeError('invalid individual query')
            return self.values
    class Session:
        def sql(self, query):
            values=[int(v) for v in re.findall(r'\(SELECT (\d+)\)',query)]
            calls.append(values)
            return Frame(values)
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_SQL_PARALLELISM','2')
    engine=SparkEngine(Session(),lambda name:name)
    assert engine.scalars([f'SELECT {i}' for i in range(7)],batch=4)==list(range(7))
    assert calls.count([4,5,6])==1 and [0,1] in calls and [2,3] in calls
    with pytest.raises(RuntimeError,match='invalid individual query'):
        engine.scalars(['SELECT 1','SELECT 99'],batch=2)
