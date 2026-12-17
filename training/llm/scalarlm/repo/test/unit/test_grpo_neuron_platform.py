"""Unit tests for GRPO_PLATFORM=neuron launcher support."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest


HERE = Path(__file__).resolve().parents[3]
if not (HERE / "utils.py").is_file():
    pytest.skip("outer GRPO launcher is not shipped in the server image", allow_module_level=True)


@pytest.fixture
def modules(monkeypatch):
    def load(name, filename):
        spec = importlib.util.spec_from_file_location(name, HERE / filename)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    utils = load("scalarlm_outer_utils_neuron_test", "utils.py")
    monkeypatch.setitem(sys.modules, "utils", utils)
    driver = load("scalarlm_outer_grpo_neuron_test", "train_llm_grpo_scalarlm.py")
    return utils, driver


def _server_command(utils, nodes=("0", "1"), **overrides):
    kwargs = dict(
        name="scalarlm-grpo",
        image="farbodatdocker/scalarlm:trainium2-v1.0",
        model_name="Muse-Glimmer-30B",
        model_dir="/tmp/models/Muse-Glimmer-30B",
        mount="/models/Muse-Glimmer-30B",
        hf_cache="/tmp/hf-cache",
        jobs_dir="/tmp/jobs",
        render_nodes=list(nodes),
        max_gpus=16,
        train_rocr=None,
        gpu_mem_util=0.85,
        vllm_args="--max-model-len=2048",
        tensor_parallel_size=16,
    )
    kwargs.update(overrides)
    return utils.server_command(**kwargs)


def test_neuron_server_command_uses_neuron_devices_and_image_entrypoint(modules):
    utils, _ = modules
    utils.PLATFORM = "neuron"
    cmd = _server_command(
        utils,
        nodes=("0", "neuron1", "/dev/neuron2"),
        neuron_adapter_load_url="http://127.0.0.1:8001/v1/neuron/load_adapter",
        neuron_adapter_load_timeout_seconds=45.0,
    )
    assert "--device=/dev/neuron0" in cmd
    assert "--device=/dev/neuron1" in cmd
    assert "--device=/dev/neuron2" in cmd
    assert "--gpus" not in cmd
    assert "--device=/dev/kfd" not in cmd
    assert "--group-add" not in cmd
    assert "SCALARLM_TENSOR_PARALLEL_SIZE=16" in cmd
    assert "GRPO_PLATFORM=neuron" in cmd
    assert "SCALARLM_NEURON_ADAPTER_LOAD_URL=http://127.0.0.1:8001/v1/neuron/load_adapter" in cmd
    assert "SCALARLM_NEURON_ADAPTER_LOAD_TIMEOUT_SECONDS=45.0" in cmd
    assert "SCALARLM_ENABLE_LORA=true" not in cmd
    assert "SCALARLM_LOOP_TRAIN_ROCR_DEVICES=None" not in cmd
    assert all("train_job_entrypoint_gpu_pinned.sh" not in arg for arg in cmd)
    assert cmd[-1] == "farbodatdocker/scalarlm:trainium2-v1.0"


def test_neuron_device_normalization_rejects_gpu_paths(modules):
    utils, _ = modules
    utils.PLATFORM = "neuron"
    with pytest.raises(ValueError, match="invalid Neuron device"):
        utils._gpu_args(["/dev/dri/renderD128"])


def test_existing_platform_args_are_unchanged(modules):
    utils, _ = modules
    utils.PLATFORM = "cuda"
    assert utils._gpu_args(["0", "/dev/dri/renderD1"]) == ["--gpus", '"device=0,1"']
    utils.PLATFORM = "rocm"
    assert utils._gpu_args(["/dev/dri/renderD128"]) == [
        "--device=/dev/kfd",
        "--device=/dev/dri/renderD128",
        "--group-add",
        "video",
    ]


def test_neuron_dry_run_prints_neuron_device_command(modules, monkeypatch, tmp_path, capsys):
    utils, driver = modules
    monkeypatch.setattr(utils, "PLATFORM", "neuron")
    model = tmp_path / "model"
    model.mkdir()
    (model / "config.json").write_text(json.dumps({"architectures": ["ExampleForCausalLM"]}))
    data = tmp_path / "data.jsonl"
    data.write_text("")
    monkeypatch.setattr(sys, "argv", [
        "train_llm_grpo_scalarlm.py",
        "--model", str(model),
        "--data", str(data),
        "--output-dir", str(tmp_path / "out"),
        "--dry-run",
        "--start-server",
        "--render-nodes", "0", "1",
        "--max-gpus", "16",
        "--tensor-parallel-size", "16",
    ])
    driver.main()
    output = json.loads(capsys.readouterr().out)
    cmd = output["server_command"]
    assert "--device=/dev/neuron0" in cmd
    assert "--device=/dev/neuron1" in cmd
    assert "--device=/dev/kfd" not in cmd
    assert "SCALARLM_TENSOR_PARALLEL_SIZE=16" in cmd
    assert "SCALARLM_ENABLE_LORA=true" not in cmd
    assert "train_job_entrypoint_gpu_pinned.sh" not in cmd
