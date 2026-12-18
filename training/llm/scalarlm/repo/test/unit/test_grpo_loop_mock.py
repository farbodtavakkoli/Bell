"""End-to-end smoke test of train_llm_grpo_scalarlm.py against a local mock server.

This runs the real launcher, ScalarLM SDK, GRPO dataset builder and shared
grpo_judge_local over HTTP without a GPU or container. It proves the outer loop
wires rollout -> judge -> advantages -> training submit/poll -> adapter sync
correctly; it is not a model-quality benchmark.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest


SCALARLM_DIR = Path(__file__).resolve().parents[3]
if not (SCALARLM_DIR / "train_llm_grpo_scalarlm.py").is_file():
    pytest.skip("outer GRPO client is not shipped in the server image", allow_module_level=True)
for _module in ("aiohttp", "aiofiles", "jsonlines", "jinja2", "transformers", "tokenizers"):
    if importlib.util.find_spec(_module) is None:
        pytest.skip(f"missing client test dependency: {_module}", allow_module_level=True)


class _State:
    def __init__(self):
        self.completion_calls = 0
        self.judge_calls = 0
        self.training_calls = 0
        self.sync_calls = 0
        self.completion_models = []
        self.sync_models = []
        self.training_payloads = []
        self.jobs = {}

    def snapshot(self):
        return {
            "completion_calls": self.completion_calls,
            "judge_calls": self.judge_calls,
            "training_calls": self.training_calls,
            "sync_calls": self.sync_calls,
        }


def _json(body):
    return json.dumps(body).encode()


class _Handler(BaseHTTPRequestHandler):
    state: _State

    def log_message(self, format, *args):  # noqa: A002 - silence test server logs
        return

    def _read_body(self):
        length = int(self.headers.get("Content-Length", "0"))
        return self.rfile.read(length) if length else b""

    def _send(self, body, status=200):
        payload = _json(body)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path == "/v1/health":
            self._send({"api": "up", "vllm": "up", "all": "up"})
            return
        if self.path.startswith("/v1/megatron/train/"):
            name = self.path.rsplit("/", 1)[-1]
            self._send({
                "job_status": {
                    "model_name": name,
                    "status": "COMPLETED",
                    "history": [{"loss": 0.25}],
                }
            })
            return
        self._send({"error": f"unhandled GET {self.path}"}, status=404)

    def do_POST(self):
        raw = self._read_body()
        if self.path == "/v1/completions":
            self.state.completion_calls += 1
            payload = json.loads(raw or b"{}")
            self.state.completion_models.append(payload.get("model"))
            seed = int(payload.get("seed", 0))
            answer = "A" if seed % 2 == 0 else "B"
            self._send({
                "choices": [{
                    "text": f"ANSWER: {answer}",
                    "finish_reason": "stop",
                    "prompt_token_ids": [1, 2],
                    "token_ids": [10 if answer == "A" else 20, 11],
                    "logprobs": {"token_logprobs": [-0.1, -0.2]},
                }],
                "usage": {"completion_tokens": 2, "prompt_tokens": 2},
            })
            return
        if self.path == "/v1/chat/completions":
            self.state.judge_calls += 1
            payload = json.loads(raw or b"{}")
            content = payload["messages"][-1]["content"]
            candidate = content.split("[CANDIDATE ANSWER]", 1)[-1]
            score = 10 if "ANSWER: A" in candidate else 2
            self._send({
                "choices": [
                    {"message": {"content": json.dumps({"score": score})}}
                ]
            })
            return
        if self.path == "/v1/megatron/train":
            self.state.training_calls += 1
            name = f"mock-job-{self.state.training_calls}"
            self.state.jobs[name] = {"params": None}
            self.state.training_payloads.append(raw)
            self._send({"job_status": {"model_name": name, "status": "PENDING"}})
            return
        if self.path == "/v1/generate":
            self.state.sync_calls += 1
            payload = json.loads(raw or b"{}")
            model = payload.get("model")
            self.state.sync_models.append(model)
            self._send({"results": [{"response": f"synced:{model}", "error": None}]})
            return
        self._send({"error": f"unhandled POST {self.path}"}, status=404)


@pytest.fixture
def mock_server():
    state = _State()

    class Handler(_Handler):
        pass

    Handler.state = state
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _write_tokenizer(model_dir: Path):
    tokenizers = pytest.importorskip("tokenizers")
    transformers = pytest.importorskip("transformers")
    from tokenizers.models import WordLevel
    from tokenizers.pre_tokenizers import Whitespace

    vocab = {
        "[UNK]": 0, "[PAD]": 1, "What": 2, "is": 3, "2+2?": 4,
        "ANSWER:": 5, "A": 6, "B": 7, "ASSISTANT_TURN_MARKER": 8,
    }
    tokenizer = tokenizers.Tokenizer(WordLevel(vocab, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = Whitespace()
    fast = transformers.PreTrainedTokenizerFast(
        tokenizer_object=tokenizer,
        unk_token="[UNK]",
        pad_token="[PAD]",
        eos_token="[PAD]",
    )
    fast.chat_template = (
        "{% for m in messages %}{{ m['content'] }}{% endfor %}"
    )
    fast.save_pretrained(model_dir)


@pytest.mark.parametrize("platform", ["rocm", "cuda", "neuron"])
def test_grpo_loop_runs_one_cycle_against_mock_scalarlm(mock_server, tmp_path, platform):
    api_url, state = mock_server
    model_dir = tmp_path / "models" / "mock--model"
    model_dir.mkdir(parents=True)
    (model_dir / "config.json").write_text(json.dumps({
        "architectures": ["ExampleForCausalLM"],
        "model_type": "example",
    }))
    _write_tokenizer(model_dir)

    data_path = tmp_path / "grpo_prompts.jsonl"
    rows = [
        {
            "messages": [{"role": "user", "content": f"What is {i}+{i}?"}],
            "ground_truth": json.dumps({
                "question": f"What is {i}+{i}?",
                "reference": str(2 * i),
                "source": "unit-test",
                "id": f"q{i}",
            }),
        }
        for i in (1, 2)
    ]
    data_path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    output_dir = tmp_path / "run"

    env = dict(os.environ)
    env.update({
        "GRPO_PLATFORM": platform,
        "PYTHONPATH": os.pathsep.join([
            str(SCALARLM_DIR / "repo" / "sdk"),
            str(SCALARLM_DIR),
            env.get("PYTHONPATH", ""),
        ]),
        "GRPO_JUDGE_MODULE": "grpo_judge_local",
        "GRPO_JUDGE_URL": api_url + "/v1",
        "GRPO_JUDGE_MODEL": "mock-judge",
        "GRPO_COMMON_DIR": str(SCALARLM_DIR.parent / "grpo_common"),
    })
    cmd = [
        sys.executable, str(SCALARLM_DIR / "train_llm_grpo_scalarlm.py"),
        "--model", str(model_dir),
        "--data", str(data_path),
        "--output-dir", str(output_dir),
        "--api-url", api_url,
        "--steps", "2",
        "--warmup-steps", "0",
        "--prompt-batch-size", "1",
        "--group-size", "2",
        "--max-tokens", "8",
        "--concurrency", "2",
        "--keep-zero-spread",
    ]
    proc = subprocess.run(
        cmd, cwd=SCALARLM_DIR, env=env, capture_output=True, text=True, timeout=120
    )
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    summary = json.loads((output_dir / "summary.json").read_text())
    assert summary["n_cycles"] == 2
    assert summary["n_measured"] == 2
    assert summary["old_logprobs_available"] is True
    assert summary["models"] == ["mock-job-1", "mock-job-2"]
    assert summary["final_adapter"] == "mock-job-2"
    assert summary["reward_first"] == pytest.approx(0.6)
    assert summary["reward_last"] == pytest.approx(0.6)
    cycles = [
        json.loads(line)
        for line in (output_dir / "cycles.jsonl").read_text().splitlines()
    ]
    assert len(cycles) == 2
    for cycle in cycles:
        assert cycle["rollout_errors"] == 0
        assert cycle["completions_with_old_logprobs"] == 2
        assert cycle["train_rows"] == 2
        assert cycle["judge_failed"] == 0
    for cycle_index in (1, 2):
        rollout_rows = [
            json.loads(line)
            for line in (output_dir / "rollouts" / f"cycle_{cycle_index:02d}.jsonl")
            .read_text()
            .splitlines()
        ]
        assert len(rollout_rows) == 2
        assert sorted(r["reward"] for r in rollout_rows) == pytest.approx([0.2, 1.0])
    assert state.snapshot() == {
        "completion_calls": 5,  # 1 logprob probe + 2 rollouts x 2 cycles
        "judge_calls": 4,
        "training_calls": 2,
        "sync_calls": 2,
    }
    # Cycle 1 rolls out the base model, cycle 2 rolls out the adapter synced after job 1.
    assert state.completion_models.count("mock/model") == 3  # probe + cycle 1
    assert state.completion_models.count("mock-job-1") == 2  # cycle 2
    assert state.sync_models == ["mock-job-1", "mock-job-2"]
    assert re.search(rb'"init_adapter_from"\s*:\s*"mock-job-1"', state.training_payloads[1])
