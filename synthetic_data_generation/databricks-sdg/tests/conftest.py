"""Tests run on the open-source path: a local PySpark session with Delta Lake (needs Java 17)."""

from __future__ import annotations

from datetime import date
import json
import os
from pathlib import Path
import shutil

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def spark():
    if not (os.environ.get("JAVA_HOME") or shutil.which("java")):
        pytest.skip("Java 17 is required for the open-source Spark path (set JAVA_HOME)")
    try:
        import databricks.connect  # noqa: F401
        pytest.skip("Databricks Connect replaces local PySpark; run the Spark tests in an '.[oss,dev]' environment")
    except ImportError:
        pass
    from telco_synthetic_data_framework.engines import oss_session

    session = oss_session("telco-synthetic-data-framework-tests", master="local[2]")
    yield session
    session.stop()


@pytest.fixture
def new_engine(spark, tmp_path_factory):
    """A fresh warehouse folder on the shared session."""
    from telco_synthetic_data_framework.engines import oss_engine

    def make():
        return oss_engine(tmp_path_factory.mktemp("warehouse"), spark=spark)
    return make


@pytest.fixture
def build_world(new_engine):
    """Generate an example world and write it as Delta tables: (spec, binding, data, engine)."""
    from telco_synthetic_data_framework.generate import World, draft_volumes, generate
    from telco_synthetic_data_framework.packs import draft_binding

    def build(example, *, customers=150, seed=11, start=date(2026, 1, 1), end=date(2026, 2, 28), packs=True):
        spec = json.loads((ROOT / "examples" / example / "schema_spec.json").read_text())
        binding = draft_binding(spec) if packs else None
        world = World(seed=seed, start=start, end=end, customers=customers, volumes=draft_volumes(spec, customers))
        data = generate(spec, world, binding)
        engine = new_engine()
        engine.write(spec, data)
        if binding and binding.get("derived"):
            engine.derive(spec, binding["derived"], world.to_dict())
        return spec, binding, data, engine
    return build
