"""Derived publication reports persisted rows without evaluating its source again."""
import pytest

from telco_synthetic_data_framework.writers import derive_spark


@pytest.mark.parametrize("external", [False, True])
def test_derived_count_reads_the_published_result(external):
    published = {}
    reads = []

    class Writer:
        def format(self, value):
            return self

        def mode(self, value):
            return self

        def option(self, *args):
            return self

        def saveAsTable(self, name):
            published[name] = 7

        def save(self, path):
            published[path] = 7

    class Source:
        columns = ["id"]
        write = Writer()

        def selectExpr(self, *args):
            return self

        def count(self):
            raise AssertionError("The source projection was executed again")

    class Stored:
        def __init__(self, name):
            self.name = name

        def count(self):
            return published[self.name]

    class Reader:
        def format(self, value):
            assert value == "delta"
            return self

        def load(self, path):
            reads.append(path)
            return Stored(path)

    class Session:
        read = Reader()

        def sql(self, query):
            return Source()

        def table(self, name):
            reads.append(name)
            return Stored(name)

    spec = {"tables": [{"name": "summary.events", "columns": [{"name": "id", "type": "int"}]}]}
    location = (lambda name: "/warehouse/" + name) if external else None
    counts = derive_spark(Session(), spec, {"summary.events": "SELECT 1 AS id"}, lambda name: name,
                         {}, location=location)
    assert counts == {"summary.events": 7}
    assert reads == ["/warehouse/summary.events" if external else "summary.events"]


def test_persisted_counts_match_dependent_and_empty_delta_projections(new_engine):
    engine = new_engine()
    columns = [{"name": "id", "type": "int"}]
    spec = {"tables": [{"name": name, "columns": columns}
                       for name in ("source.events", "summary.positive", "summary.empty")]}
    engine.write(spec, {"source.events": [{"id": n} for n in range(9)],
                        "summary.positive": [], "summary.empty": []})
    counts = engine.derive(spec, {
        "summary.empty": "SELECT id FROM {summary.positive} WHERE id < 0",
        "summary.positive": "SELECT id FROM {source.events} WHERE id > 3",
    }, {})
    assert counts == {"summary.positive": 5, "summary.empty": 0}
    assert engine.rows("SELECT id FROM summary.positive ORDER BY id") == [{"id": n} for n in range(4, 9)]
    assert engine.rows("SELECT * FROM summary.empty") == []
