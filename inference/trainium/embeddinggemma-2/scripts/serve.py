# Copyright 2026 Amazon.com, Inc. or its affiliates. All Rights Reserved.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""EmbeddingGemma-2 embedding server on Trainium (torch.compile, backend="neuron").

Topology: one front process (FastAPI/uvicorn, tokenizer, dispatcher) + one worker process per logical
NeuronCore (data parallel; every worker holds the full BF16 model and the compiled graph of every
length bucket). Each text of a request is an independent job; jobs go to the first idle worker, so a
multi-text request runs on several cores in parallel and concurrent requests do not queue behind each other
until all cores are busy.

Endpoints:
  POST /v1/embeddings  OpenAI-compatible: {"input": str | [str], "dimensions": 768|512|256|128,
                       "prompt_name": "query"|"document"|<any sentence-transformers prompt>|null}
  POST /embed          {"texts": [...], "prompt_name": ..., "dimensions": ...} -> {"embeddings": [[...]], ...}
  POST /embed_ids      pre-tokenized: {"ids": [[int,...], ...], "dimensions": ...} (evaluation)
  GET  /health         503 until every worker has compiled and warmed every bucket
Environment: EG2_ATTN (neuron_nki | neuron_band), EG2_CORES (default: all logical cores from neuron-ls), EG2_PORT (8030), EG2_HOST (127.0.0.1), EG2_BUCKETS, EG2_TRUNCATE (1).
"""
from __future__ import annotations

import asyncio
import json
import multiprocessing as mp
import os
import queue
import signal
import sys
import threading
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eg2_tokens import FULL_DIM  # noqa: E402  (the model's embedding width, 768)

MATRYOSHKA = (FULL_DIM, 512, 256, 128)  # supported output widths, largest first
DEFAULT_DIM = FULL_DIM
SHUTDOWN_DRAIN_S = 30  # uvicorn graceful shutdown, then the worker drain in Pool.stop, each at most this long


# ----------------------------------------------------------------------------------------------
# Worker (one per logical core)
# ----------------------------------------------------------------------------------------------
def worker_main(core: int, buckets: tuple, conn, banded: bool, attn: str):
    os.environ["NEURON_RT_VISIBLE_CORES"] = str(core)
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # the front process coordinates shutdown
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    import numpy as np
    import torch
    import torch_neuronx  # noqa: F401
    import eg2_neuron as eg

    torch._dynamo.config.cache_size_limit = eg.DYNAMO_CACHE_SIZE_LIMIT
    dev = "neuron"
    model = eg.build_upstream(eg.snapshot_dir(), torch.bfloat16)
    tables = eg.rope_tables(model.config, max(buckets), torch.bfloat16)
    model.config._attn_implementation = attn
    emb = eg.Embedder(model, banded=banded).eval().to(dev)
    fn = torch.compile(emb, backend="neuron", fullgraph=True, dynamic=False)
    tabs = {T: eg.bucket_tables(tables, T, dev) for T in buckets}
    t0 = time.time()
    with torch.inference_mode():
        for T in buckets:  # compile (or load from the persistent cache) + warm every bucket
            for _ in range(3):
                fn(torch.zeros(1, T, dtype=torch.int32).to(dev), torch.tensor([T], dtype=torch.int32).to(dev),
                   *tabs[T]).cpu()
    lengths = {}
    conn.send(("ready", core, time.time() - t0))
    with torch.inference_mode():
        while True:
            msg = conn.recv()
            if msg[0] == "stop":
                conn.send(("stopped", core))
                return
            _, job_id, ids_bytes = msg
            try:
                ids = np.frombuffer(ids_bytes, dtype=np.int32)
                n = int(ids.shape[0])
                T = eg.bucket_for(n, buckets)
                buf = np.zeros((1, T), dtype=np.int32)
                buf[0, :n] = ids
                ids_dev = torch.from_numpy(buf).to(dev)
                length_dev = lengths.get(n)
                if length_dev is None:  # one tiny device tensor per distinct length: saves a host->device copy per request
                    length_dev = lengths[n] = torch.tensor([n], dtype=torch.int32).to(dev)
                vec = fn(ids_dev, length_dev, *tabs[T]).cpu()[0]
                conn.send(("ok", job_id, vec.numpy().tobytes(), T))
            except Exception as e:  # report, keep serving
                conn.send(("err", job_id, repr(e), 0))


# ----------------------------------------------------------------------------------------------
# Front process
# ----------------------------------------------------------------------------------------------
class Pool:
    def __init__(self, cores, buckets, banded=True, attn="neuron_nki"):
        ctx = mp.get_context("spawn")
        self.buckets = buckets
        self.jobs: queue.Queue = queue.Queue()
        self.workers = []
        self.ready = 0
        self.warm_s = {}
        self.n_workers = len(cores)
        self.ready_cores = set()
        self.stopping = False
        self._first_ready = threading.Event()

        def start(core):
            parent_conn, child_conn = ctx.Pipe()
            process = ctx.Process(target=worker_main, args=(core, buckets, child_conn, banded, attn), daemon=True)
            process.start()
            self.workers.append((core, process, parent_conn))
            threading.Thread(target=self._drive, args=(core, parent_conn), daemon=True).start()

        def staged():
            # Cold cache: the first worker compiles every bucket into the persistent cache and the others
            # then load the cached NEFFs instead of compiling the same graphs concurrently.
            # Warm cache (EG2_STAGED=auto and at least one NEFF per bucket present): start all at once.
            mode = os.environ.get("EG2_STAGED", "auto")
            neff_dir = Path(os.environ.get("TORCH_NEURONX_NEFF_CACHE_DIR", "/nonexistent"))
            warm = mode == "auto" and len(list(neff_dir.glob("**/*.neff"))) >= len(buckets)
            start(cores[0])
            if not warm:
                self._first_ready.wait()
            for core in cores[1:]:
                start(core)

        threading.Thread(target=staged, daemon=True).start()

    def _drive(self, core, conn):
        try:
            kind, _, secs = conn.recv()
            if kind != "ready":
                raise RuntimeError(f"worker on core {core} sent {kind!r} instead of 'ready'")
            self.warm_s[core] = round(secs, 1)
            self.ready += 1
            self.ready_cores.add(core)
            self._first_ready.set()
            while True:
                item = self.jobs.get()
                if item is None:
                    conn.send(("stop",))
                    conn.recv()
                    return
                loop, fut, ids = item
                t0 = time.perf_counter()
                conn.send(("job", 0, np.asarray(ids, dtype=np.int32).tobytes()))
                kind, _, payload, T = conn.recv()
                dt = (time.perf_counter() - t0) * 1e3
                loop.call_soon_threadsafe(_resolve, fut, kind, payload, T, core, dt)
        except (EOFError, OSError, RuntimeError) as e:
            if self.stopping:
                return
            # A worker died: exit non-zero so systemd (Restart=on-failure) restarts the whole service.
            print(f"worker on core {core} failed: {e!r}; exiting for restart", flush=True)
            os._exit(3)

    @property
    def healthy(self):
        return self.ready == self.n_workers

    async def embed(self, ids):
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        self.jobs.put((loop, fut, ids))
        return await fut

    def stop(self):
        self.stopping = True
        for core, process, _ in list(self.workers):
            if core in self.ready_cores:
                self.jobs.put(None)
            else:  # still compiling/warming: nothing to drain
                process.terminate()
        deadline = time.time() + SHUTDOWN_DRAIN_S
        for _, process, _ in list(self.workers):
            process.join(timeout=max(0.1, deadline - time.time()))
            if process.is_alive():
                process.kill()


def _resolve(fut, kind, payload, T, core, dt):
    if fut.done():
        return
    if kind == "ok":
        fut.set_result((np.frombuffer(payload, dtype=np.float32), T, core, dt))
    else:
        fut.set_exception(RuntimeError(payload))


def detect_cores() -> int:
    """Logical NeuronCores visible on this host (neuron-ls), used when EG2_CORES is empty."""
    import subprocess
    out = subprocess.run(["/opt/aws/neuron/bin/neuron-ls", "--json-output"], capture_output=True, text=True, check=True).stdout
    return sum(int(d.get("nc_count", 0)) for d in json.loads(out))


def build_app(pool: Pool, tokenizer, prompts: dict, max_len: int, truncate: bool):
    import orjson
    from fastapi import FastAPI, HTTPException
    from fastapi.responses import JSONResponse, Response

    class ORJSON(Response):  # numpy-aware, ~10x faster than json for 768-float vectors
        media_type = "application/json"

        def render(self, content) -> bytes:
            return orjson.dumps(content, option=orjson.OPT_SERIALIZE_NUMPY)

    app = FastAPI(title="EmbeddingGemma-2 on Trainium", default_response_class=ORJSON)

    def tokenize(texts, prompt_name):
        if prompt_name is not None and prompt_name not in prompts:
            raise HTTPException(400, f"unknown prompt_name {prompt_name!r}; options: {sorted(prompts)}")
        prefix = prompts.get(prompt_name, "") if prompt_name else ""
        out = []
        for t in texts:
            if not isinstance(t, str):
                raise HTTPException(400, "inputs must be strings")
            ids = tokenizer(prefix + t)["input_ids"]
            if len(ids) > max_len:
                if not truncate:
                    raise HTTPException(400, f"input has {len(ids)} tokens; maximum is {max_len}")
                ids = ids[: max_len - 1] + [tokenizer.eos_token_id]
            out.append(ids)
        return out

    async def run(id_lists, dim):
        if dim not in MATRYOSHKA:
            raise HTTPException(400, f"dimensions must be one of {MATRYOSHKA}")
        if not pool.healthy:
            raise HTTPException(503, "warming up")
        res = await asyncio.gather(*[pool.embed(ids) for ids in id_lists])
        vecs = []
        for vec, *_ in res:
            vec = vec[:dim]
            if dim != FULL_DIM:  # Matryoshka truncation, then re-normalize
                vec = vec / max(float(np.linalg.norm(vec)), 1e-12)
            vecs.append(vec)
        meta = [{"tokens": len(ids), "bucket": T, "core": core, "device_ms": round(dt, 3)}
                for ids, (_, T, core, dt) in zip(id_lists, res)]
        return vecs, meta

    @app.get("/health")
    async def health():
        body = {"ready": pool.healthy, "workers_ready": pool.ready, "workers": pool.n_workers,
                "buckets": list(pool.buckets), "warm_s": pool.warm_s, "model": "google/embeddinggemma-2"}
        return JSONResponse(body, status_code=200 if pool.healthy else 503)

    @app.post("/embed")
    async def embed(body: dict):
        texts = body.get("texts")
        if isinstance(texts, str):
            texts = [texts]
        if not texts:
            raise HTTPException(400, "texts must be a non-empty list")
        vecs, meta = await run(tokenize(texts, body.get("prompt_name")), int(body.get("dimensions", DEFAULT_DIM)))
        return ORJSON({"embeddings": vecs, "meta": meta})

    @app.post("/embed_ids")
    async def embed_ids(body: dict):
        ids = body.get("ids") or []
        if not ids or any(not x or len(x) > max_len for x in ids):
            raise HTTPException(400, f"ids must be non-empty lists of at most {max_len} tokens")
        vecs, meta = await run(ids, int(body.get("dimensions", DEFAULT_DIM)))
        return ORJSON({"embeddings": vecs, "meta": meta})

    @app.post("/v1/embeddings")
    async def openai(body: dict):
        inp = body.get("input")
        texts = [inp] if isinstance(inp, str) else inp
        if not texts:
            raise HTTPException(400, "input must be a string or non-empty list of strings")
        id_lists = tokenize(texts, body.get("prompt_name"))
        vecs, meta = await run(id_lists, int(body.get("dimensions") or DEFAULT_DIM))
        n = sum(len(ids) for ids in id_lists)
        return ORJSON({"object": "list", "model": body.get("model", "google/embeddinggemma-2"),
                "data": [{"object": "embedding", "index": i, "embedding": v} for i, v in enumerate(vecs)],
                "usage": {"prompt_tokens": n, "total_tokens": n}})

    return app


def main():
    import uvicorn
    from transformers import AutoTokenizer
    import eg2_neuron as eg

    cores = [int(c) for c in (os.environ.get("EG2_CORES") or ",".join(map(str, range(detect_cores())))).split(",")]
    buckets = tuple(int(b) for b in os.environ.get("EG2_BUCKETS", ",".join(map(str, eg.BUCKETS))).split(","))
    banded = os.environ.get("EG2_BANDED", "1") == "1"
    ckpt = eg.snapshot_dir()
    tok = AutoTokenizer.from_pretrained(ckpt, local_files_only=True)  # nosec B615 - local snapshot only (local_files_only=True); no Hub download or revision lookup
    prompts = json.loads((ckpt / "config_sentence_transformers.json").read_text())["prompts"]
    pool = Pool(cores, buckets, banded, os.environ.get("EG2_ATTN", "neuron_nki"))
    app = build_app(pool, tok, prompts, max(buckets), os.environ.get("EG2_TRUNCATE", "1") == "1")

    class Server(uvicorn.Server):
        # uvicorn re-raises SIGTERM after its own shutdown (exit 1); drain and exit 0 instead.
        def capture_signals(self):
            from contextlib import nullcontext
            for s in (signal.SIGINT, signal.SIGTERM):
                signal.signal(s, self.handle_exit)
            return nullcontext()

    cfg = uvicorn.Config(app, host=os.environ.get("EG2_HOST", "127.0.0.1"), port=int(os.environ.get("EG2_PORT", "8030")),
                         log_level="warning", access_log=False, timeout_graceful_shutdown=SHUTDOWN_DRAIN_S)
    server = Server(cfg)
    server.run()
    pool.stop()
    print("shutdown complete", flush=True)


if __name__ == "__main__":
    main()
