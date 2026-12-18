"""Unit tests for the TorchTitan launcher's Trainium/Neuron wiring."""

import importlib.util
import os
import sys
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent
_LAUNCHER = _HERE.parent / "train_llm_torchtitan.py"


def _load_launcher():
    spec = importlib.util.spec_from_file_location("train_llm_torchtitan_test", _LAUNCHER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def launcher():
    return _load_launcher()


@pytest.fixture
def titan_repo(tmp_path):
    (tmp_path / "torchtitan").mkdir()
    (tmp_path / "torchtitan" / "train.py").write_text("")
    (tmp_path / "torchtitan_neuron").mkdir()
    (tmp_path / "torchtitan_neuron" / "__init__.py").write_text("")
    return tmp_path


def test_detects_torchtitan_neuron_checkout(launcher, titan_repo, tmp_path):
    assert launcher.is_torchtitan_neuron(titan_repo)
    plain = tmp_path / "plain"
    (plain / "torchtitan").mkdir(parents=True)
    (plain / "torchtitan" / "train.py").write_text("")
    assert not launcher.is_torchtitan_neuron(plain)


def test_neuron_env_sets_lnc2_without_overriding_user(launcher, titan_repo, monkeypatch):
    monkeypatch.delenv("NEURON_LOGICAL_NC_CONFIG", raising=False)
    env = launcher.build_env(titan_repo, neuron=True)
    assert env["NEURON_LOGICAL_NC_CONFIG"] == "2"
    monkeypatch.setenv("NEURON_LOGICAL_NC_CONFIG", "1")
    env = launcher.build_env(titan_repo, neuron=True)
    assert env["NEURON_LOGICAL_NC_CONFIG"] == "1"


def test_gpu_env_does_not_set_neuron_lnc(launcher, titan_repo, monkeypatch):
    monkeypatch.delenv("NEURON_LOGICAL_NC_CONFIG", raising=False)
    env = launcher.build_env(titan_repo, neuron=False)
    assert "NEURON_LOGICAL_NC_CONFIG" not in env


def test_trainium_train_command_uses_64_ranks(launcher, titan_repo, monkeypatch):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "train_llm_torchtitan.py",
            "--titan-repo",
            str(titan_repo),
            "--module",
            "torchtitan_neuron.models.qwen3",
            "--config",
            "qwen3_8b_tp4_fsdp16_sac",
            "--ngpu",
            "64",
            "--dry-run",
        ],
    )
    args = launcher.parse_args()
    cmd = launcher.build_train_cmd(args)
    assert "--nproc_per_node=64" in cmd
    assert cmd[cmd.index("--module") + 1] == "torchtitan_neuron.models.qwen3"
    assert cmd[cmd.index("--config") + 1] == "qwen3_8b_tp4_fsdp16_sac"
    assert launcher.is_torchtitan_neuron(Path(args.titan_repo).resolve())
