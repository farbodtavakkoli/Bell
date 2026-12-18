"""Parallel derived publication preserves rows and dependency boundaries."""

import sqlite3
from threading import Barrier, Lock

import pytest

from telco_synthetic_data_framework.writers import derive_spark, derived_layers, derived_order


class Session:
    """A small SQL-backed writer double, with real concurrent publication."""

    def __init__(self, *, concurrent=False, failure=None):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.lock = Lock()
        self.barrier = Barrier(2) if concurrent else None
        self.failure = failure
        self.queries = []
        self.reads = []
        self.casts = []
        self.read = self

    def sql(self, query):
        # The independent roots must overlap, rather than merely be put in a pool.
        if self.barrier and query in {"SELECT 1 AS id", "SELECT 2 AS id"}:
            self.barrier.wait(timeout=5)
        with self.lock:
            self.queries.append(query)
            if query == self.failure:
                raise RuntimeError("publication failed")
            result = self.db.execute(query).fetchall()
        return Frame(self, result)

    def table(self, name):
        with self.lock:
            self.reads.append(name)
            count = self.db.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
        return Stored(count)

    def format(self, value):
        assert value == "delta"
        return self

    def load(self, name):
        return self.table(name)

    def snapshot(self):
        with self.lock:
            names = [row[0] for row in self.db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
            return {name: self.db.execute(f"SELECT * FROM {name} ORDER BY id").fetchall() for name in names}


class Stored:
    def __init__(self, count):
        self.n = count

    def count(self):
        return self.n


class Frame:
    columns = ["id"]

    def __init__(self, session, data):
        self.session, self.data = session, data
        self.write = self

    def selectExpr(self, *expressions):
        with self.session.lock:
            self.session.casts.append(expressions)
        assert expressions == ("CAST(`id` AS INT) AS `id`",)
        return self

    def format(self, value):
        assert value == "delta"
        return self

    def mode(self, value):
        assert value == "overwrite"
        return self

    def option(self, name, value):
        assert (name, value) == ("overwriteSchema", "true")
        return self

    def saveAsTable(self, name):
        with self.session.lock:
            self.session.db.execute(f"CREATE TABLE {name}(id INTEGER)")
            self.session.db.executemany(f"INSERT INTO {name} VALUES (?)", self.data)

    save = saveAsTable


def model():
    # Deliberately declare descendants before their parents.
    projections = {
        "result.empty": "SELECT id FROM {result.joined} WHERE id < 0",
        "result.joined": "SELECT a.id + b.id AS id FROM {result.a} a CROSS JOIN {result.b} b",
        "result.b": "SELECT 2 AS id",
        "result.a": "SELECT 1 AS id",
    }
    spec = {"tables": [{"name": name, "columns": [{"name": "id", "type": "int"}]} for name in projections]}
    return spec, projections


@pytest.mark.parametrize("external", [False, True])
def test_parallel_publication_matches_serial_rows_counts_casts_and_result_order(external):
    spec, projections = model()
    ref = lambda name: name.replace(".", "_")
    location = ref if external else None
    serial, parallel = Session(), Session(concurrent=True)
    expected = derive_spark(serial, spec, projections, ref, {}, location=location, parallelism=1)
    actual = derive_spark(parallel, spec, projections, ref, {}, location=location, parallelism=2)
    assert actual == expected == {"result.b": 1, "result.a": 1, "result.joined": 1, "result.empty": 0}
    assert list(actual) == list(expected)
    assert parallel.snapshot() == serial.snapshot() == {
        "result_a": [(1,)], "result_b": [(2,)], "result_joined": [(3,)], "result_empty": []}
    assert sorted(parallel.queries) == sorted(serial.queries)
    assert sorted(parallel.reads) == sorted(serial.reads)
    assert parallel.casts == serial.casts


def test_failed_layer_does_not_schedule_any_descendant():
    spec, projections = model()
    session = Session(concurrent=True, failure="SELECT 2 AS id")
    with pytest.raises(RuntimeError, match="publication failed"):
        derive_spark(session, spec, projections, lambda name: name.replace(".", "_"), {}, parallelism=2)
    assert set(session.queries) == {"SELECT 1 AS id", "SELECT 2 AS id"}
    assert all("joined" not in name and "empty" not in name for name in session.snapshot())


@pytest.mark.parametrize("workers", [0, -1, True, False, 1.5, "2"])
def test_invalid_parallelism_fails_before_any_sql(workers):
    spec, projections = model()
    session = Session()
    with pytest.raises(ValueError, match="positive integer"):
        derive_spark(session, spec, projections, lambda name: name, {}, parallelism=workers)
    assert session.queries == []


def test_environment_can_enable_parallelism(monkeypatch):
    spec, projections = model()
    monkeypatch.setenv("TELCO_SYNTHETIC_DATA_DERIVE_PARALLELISM", "2")
    assert derive_spark(Session(concurrent=True), spec, projections, lambda name: name.replace(".", "_"), {})[
        "result.joined"] == 1


def test_explicit_parallelism_overrides_environment(monkeypatch):
    spec, projections = model()
    monkeypatch.setenv("TELCO_SYNTHETIC_DATA_DERIVE_PARALLELISM", "invalid")
    assert derive_spark(Session(), spec, projections, lambda name: name.replace(".", "_"), {}, parallelism=1)[
        "result.joined"] == 1


def test_dependency_layers_keep_stable_order_and_empty_plan():
    _, projections = model()
    assert derived_layers(projections) == [["result.b", "result.a"], ["result.joined"], ["result.empty"]]
    assert derived_order(projections) == ["result.b", "result.a", "result.joined", "result.empty"]
    assert derived_layers({}) == []


def test_cycle_fails_before_any_sql_even_when_parallel():
    spec, _ = model()
    session = Session()
    with pytest.raises(ValueError, match="cyclic"):
        derive_spark(session, spec, {"result.a": "SELECT * FROM {result.b}",
                                   "result.b": "SELECT * FROM {result.a}"}, lambda name: name, {}, parallelism=2)
    assert session.queries == []


def test_parallel_delta_roots_and_descendants_match_serial(new_engine):
    """Exercise the actual Spark/Delta writer with independent roots and a join."""
    engine = new_engine()
    projections = {
        "summary.joined": "SELECT a.id + b.id AS id FROM {summary.a} a CROSS JOIN {summary.b} b",
        "summary.a": "SELECT 3 AS id",
        "summary.b": "SELECT 7 AS id",
        "summary.empty": "SELECT id FROM {summary.joined} WHERE id < 0",
    }
    spec = {"tables": [{"name": name, "columns": [{"name": "id", "type": "int"}]} for name in projections]}
    engine.write(spec, {name: [] for name in projections})
    options = {"location": engine.location} if engine.warehouse else {}
    serial = derive_spark(engine.spark, spec, projections, engine.table_ref, {}, parallelism=1, **options)
    expected = {name: engine.rows(f"SELECT * FROM {name} ORDER BY id") for name in projections}
    parallel = derive_spark(engine.spark, spec, projections, engine.table_ref, {}, parallelism=2, **options)
    assert parallel == serial == {"summary.a": 1, "summary.b": 1, "summary.joined": 1, "summary.empty": 0}
    assert list(parallel) == list(serial)
    assert {name: engine.rows(f"SELECT * FROM {name} ORDER BY id") for name in projections} == expected
