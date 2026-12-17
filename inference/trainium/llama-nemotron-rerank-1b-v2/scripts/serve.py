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
"""llama-nemotron-rerank-1b-v2 reranking server on Trainium (torch.compile, backend="neuron").

Topology: one front process (FastAPI/uvicorn, tokenizer, packing planner, dispatcher) + one worker
process per logical NeuronCore (data parallel; each worker holds the full BF16 model and one compiled
graph per length bucket). A request's (query, document) pairs are packed into static-length device
calls (pairs isolated by per-token key ranges, see src/nrr_neuron.py); the planner picks the packing
that minimizes the estimated makespan over all cores, and each call goes to the first idle worker.

Endpoints:
  POST /rerank, /v1/rerank  {"query": str, "documents": [str | {"text": str}], "top_n": int,
                            "return_documents": bool, "truncate": bool (default true)}
                            -> {"model", "usage", "results": [{"index", "relevance_score"}] sorted desc}
                            relevance_score = raw logit (model card semantics; sigmoid -> probability)
  POST /score               {"pairs": [[query, document], ...]} -> {"scores": [...]} (input order)
  POST /score_ids           pre-tokenized pairs {"ids": [[int, ...], ...]} -> {"scores": [...]} (evaluation)
  GET  /health              503 until every worker has compiled and warmed every bucket
Environment: NRR_ATTN (nrr_nki | nrr_dense), NRR_CORES (default: all logical cores from neuron-ls),
NRR_PORT (8002), NRR_HOST (127.0.0.1), NRR_BUCKETS, NRR_PACK_CAP (2048), NRR_COST (latency table json),
NRR_MLP_CHUNK / NRR_MLP_CHUNK_MIN_T (token-chunked MLP for long buckets), NRR_STAGED (auto | cold),
NRR_MAX_PAIRS (pairs per request, default 1024).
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
import uuid
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

# Warm-up: every bucket is run WARMUP_ITERS times with two filler pairs (half and a quarter of the bucket)
# so compilation/NEFF loading happens before /health turns 200. Filler ids are ordinary vocabulary tokens;
# the values do not affect the compiled graph (token ids are a runtime input).
WARMUP_ITERS = 3
WARMUP_FILLER_IDS = (1000, 1001)
SHUTDOWN_JOIN_TIMEOUT_S = 30   # graceful stop: wait this long for workers before kill (< TimeoutStopSec 90)
RESPAWN_WINDOW_S = 600         # worker deaths counted over this window ...
MAX_RESPAWNS = 3               # ... more than this many -> exit so systemd restarts the unit
MAX_WORKER_EVENTS = 20         # worker events kept for /health
NEURON_LS = "/opt/aws/neuron/bin/neuron-ls"  # Neuron tools location on the DLAMI
DEFAULT_MAX_PAIRS = 1024       # pairs (documents) per request; NRR_MAX_PAIRS overrides
COMPILER_PACKAGES = ("torch", "torch-neuronx", "neuronx-cc", "nki")  # versions in the warm-marker key


def _package_versions():
    """Installed versions of the compiler stack: an SDK change must not count as a warm compile cache."""
    import importlib.metadata as metadata
    versions = []
    for package in COMPILER_PACKAGES:
        try:
            versions.append(f"{package}=={metadata.version(package)}")
        except metadata.PackageNotFoundError:
            versions.append(f"{package}==missing")
    return versions


# ----------------------------------------------------------------------------------------------
# Worker (one per logical core)
# ----------------------------------------------------------------------------------------------
def worker_main(core: int, buckets: tuple, conn, attn: str):
    os.environ["NEURON_RT_VISIBLE_CORES"] = str(core)
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # the front process coordinates shutdown
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    import torch
    import torch_neuronx  # noqa: F401
    import nrr_neuron as nr

    device = "neuron"
    compiled_model = nr.build_reranker(attn, device=device)  # the shared served-model recipe (src/nrr_neuron.py)
    t0 = time.time()
    with torch.inference_mode():
        for bucket in buckets:  # compile (or load from the persistent cache) + warm every bucket
            filler = [[WARMUP_FILLER_IDS[0]] * (bucket // 2), [WARMUP_FILLER_IDS[1]] * (bucket // 4)]
            packed_input = torch.from_numpy(nr.pack_ids(filler, bucket)).to(device)
            for _ in range(WARMUP_ITERS):
                compiled_model(packed_input).cpu()
    conn.send(("ready", core, time.time() - t0))
    with torch.inference_mode():
        while True:
            message = conn.recv()
            if message[0] == "stop":
                conn.send(("stopped", core, 0, 0))
                return
            _, job_id, pack_bytes, bucket, num_pairs = message
            try:
                pack = np.frombuffer(pack_bytes, dtype=np.int32).reshape(nr.PACK_ROWS, bucket)
                logits = compiled_model(torch.from_numpy(pack).to(device)).cpu()[:num_pairs]
                conn.send(("ok", job_id, logits.numpy().astype(np.float32).tobytes(), bucket))
            # any per-job failure is reported to the caller; the worker keeps serving
            except Exception as e:  # noqa: BLE001
                conn.send(("err", job_id, repr(e), 0))


# ----------------------------------------------------------------------------------------------
# Front process
# ----------------------------------------------------------------------------------------------
class Pool:
    """Worker processes, one per core, fed from one job queue.

    Fault handling: a watchdog thread per worker joins the process; if a worker dies while serving, its
    in-flight job is re-queued once (another core runs it), the core leaves the ready set (health reports
    degraded, the other cores keep serving) and the worker is respawned on the same core (loads the cached
    NEFFs, ~2 min). More than MAX_RESPAWNS deaths within RESPAWN_WINDOW_S -> exit 3 so systemd restarts the unit.
    """

    def __init__(self, cores, buckets, attn="nrr_nki"):
        self.ctx = mp.get_context("spawn")
        self.attn = attn
        self.buckets = buckets
        self.cores = list(cores)
        self.jobs: queue.Queue = queue.Queue()
        self.procs = {}
        self.warm_s = {}
        self.n_workers = len(cores)
        self.ready_cores = set()
        self.serving = False  # becomes True once every worker has warmed every bucket
        self.stopping = False
        self.respawns = []
        self.events = []  # worker failures/respawns (shown in /health)
        self._lock = threading.Lock()
        self._first_ready = threading.Event()
        import hashlib
        key = json.dumps([list(buckets), attn] + [os.environ.get(variable, "") for variable in
                         ("NRR_MLP_CHUNK", "NRR_MLP_CHUNK_MIN_T", "TORCH_NEURONX_NEFF_CACHE_DIR")]
                         + _package_versions())
        self.marker = Path(os.environ.get("TORCH_NEURONX_NEFF_CACHE_DIR") or ROOT / "cache/neff") / \
            f"warm-{hashlib.sha256(key.encode()).hexdigest()[:16]}.json"

        def staged():
            # Cold cache: the first worker compiles every bucket into the persistent cache, the others then
            # load the cached NEFFs. Warm = a marker written after a previous start warmed every bucket
            # with this exact config: start all workers at once.
            mode = os.environ.get("NRR_STAGED", "auto")
            warm = mode == "auto" and self.marker.exists()
            print(f"cache {'warm' if warm else 'cold'} ({self.marker.name}); starting "
                  f"{'all workers' if warm else 'core %d first' % cores[0]}", flush=True)
            self._start(cores[0])
            if not warm:
                self._first_ready.wait()
            for core in cores[1:]:
                self._start(core)

        threading.Thread(target=staged, daemon=True).start()

    def _start(self, core):
        parent_conn, worker_conn = self.ctx.Pipe()
        worker_process = self.ctx.Process(target=worker_main, args=(core, self.buckets, worker_conn, self.attn),
                                          daemon=True)
        worker_process.start()
        worker_conn.close()  # parent keeps only its end: a dead worker then gives EOF instead of hanging
        dead = threading.Event()
        self.procs[core] = worker_process
        threading.Thread(target=self._drive, args=(core, parent_conn, dead), daemon=True).start()
        threading.Thread(target=self._watch, args=(core, worker_process, dead), daemon=True).start()

    def _watch(self, core, worker_process, dead):
        worker_process.join()
        if self.stopping:
            return
        dead.set()
        with self._lock:
            self.ready_cores.discard(core)
            now = time.time()
            self.respawns = [death_time for death_time in self.respawns if now - death_time < RESPAWN_WINDOW_S] + [now]
            worker_event = {"time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "core": core,
                            "exitcode": worker_process.exitcode, "action": "respawn"}
            if len(self.respawns) > MAX_RESPAWNS:
                worker_event["action"] = "exit"
            self.events = (self.events + [worker_event])[-MAX_WORKER_EVENTS:]
        print(f"worker on core {core} died (exit {worker_process.exitcode}); {worker_event['action']}", flush=True)
        if worker_event["action"] == "exit":
            os._exit(3)  # repeated failures: let systemd (Restart=on-failure) restart the whole service
        self._start(core)

    def _requeue(self, item, why):
        loop, future, pack, bucket, num_pairs, tries = item
        if tries >= 1:
            loop.call_soon_threadsafe(_resolve, future, "err", f"worker failed twice: {why}", 0, -1, 0.0)
        else:
            self.jobs.put((loop, future, pack, bucket, num_pairs, tries + 1))

    def _write_warm_marker(self):
        """Record that every bucket is compiled for this configuration (next start loads all workers at once).
        Best effort: a missing directory is created; any other failure only costs a staged next start."""
        if self.marker.exists():
            return
        try:
            self.marker.parent.mkdir(parents=True, exist_ok=True)
            self.marker.write_text(json.dumps({"buckets": list(self.buckets), "warm_s": self.warm_s}))
        except OSError as e:
            print(f"warning: could not write warm-cache marker {self.marker}: {e!r}", flush=True)

    def _drive(self, core, conn, dead):
        try:
            kind, _, secs = conn.recv()
        except (EOFError, OSError):
            return  # died while warming; the watchdog respawns it
        if kind != "ready":
            print(f"worker on core {core}: unexpected first message {kind!r}", flush=True)
            return
        with self._lock:
            self.warm_s[core] = round(secs, 1)
            self.ready_cores.add(core)
            if len(self.ready_cores) == self.n_workers:
                self.serving = True
                self._write_warm_marker()
        self._first_ready.set()
        while True:
            item = self.jobs.get()
            if dead.is_set():
                # This thread's worker died while it waited: hand the item (a job, or a stop message meant for a
                # live worker) back to the queue so the respawned worker / another core takes it, then exit.
                self.jobs.put(item)
                return
            if item is None:
                try:
                    conn.send(("stop",))
                    conn.recv()
                except (EOFError, OSError) as e:
                    # The worker is already gone; Pool.stop() joins and, if needed, kills it.
                    print(f"warning: stop handshake with worker on core {core} failed: {e!r}", flush=True)
                return
            loop, future, pack, bucket, num_pairs, _ = item
            t0 = time.perf_counter()
            try:
                conn.send(("job", 0, pack.tobytes(), bucket, num_pairs))
                kind, _, payload, bucket = conn.recv()
            except (EOFError, OSError) as e:
                if not self.stopping:
                    self._requeue(item, repr(e))
                return
            worker_ms = (time.perf_counter() - t0) * 1e3
            loop.call_soon_threadsafe(_resolve, future, kind, payload, bucket, core, worker_ms)

    @property
    def ready(self):
        return len(self.ready_cores)

    @property
    def healthy(self):
        """503 until the first full warm-up; afterwards serving while at least one worker is ready."""
        return self.serving and self.ready > 0

    @property
    def degraded(self):
        return self.serving and self.ready < self.n_workers

    def submit(self, loop, pack, bucket, num_pairs):
        future = loop.create_future()
        self.jobs.put((loop, future, pack, bucket, num_pairs, 0))
        return future

    def stop(self):
        self.stopping = True
        for core, worker_process in list(self.procs.items()):
            if core in self.ready_cores:
                self.jobs.put(None)
            else:
                # Still compiling/warming (e.g. a respawn): it holds no requests, and workers ignore SIGTERM by
                # design (the front coordinates shutdown), so terminate() would only wait out the join timeout.
                worker_process.kill()
        deadline = time.time() + SHUTDOWN_JOIN_TIMEOUT_S
        for worker_process in list(self.procs.values()):
            worker_process.join(timeout=max(0.1, deadline - time.time()))
            if worker_process.is_alive():
                worker_process.kill()


def _resolve(future, kind, payload, bucket, core, worker_ms):
    if future.done():
        return
    if kind == "ok":
        future.set_result((np.frombuffer(payload, dtype=np.float32), bucket, core, worker_ms))
    else:
        future.set_exception(RuntimeError(payload))


def detect_cores() -> int:
    """Logical NeuronCores visible on this host (neuron-ls), used when NRR_CORES is empty."""
    import subprocess  # nosec B404 - fixed command below, no user input
    listing = subprocess.run([NEURON_LS, "--json-output"],  # nosec B603 - absolute path, constant arguments
                             capture_output=True, text=True, check=True).stdout
    return sum(int(device.get("nc_count", 0)) for device in json.loads(listing))


class Scorer:
    """Packing planner + dispatch: list of token-id lists -> raw logits (input order)."""

    def __init__(self, pool: Pool, cost: dict, pack_cap: int):
        import nrr_neuron as nr
        self.nr = nr
        self.pool = pool
        self.cost = cost
        self.pack_cap = pack_cap

    async def score(self, id_lists):
        nr = self.nr
        bins = nr.plan_bins([len(ids) for ids in id_lists], self.pool.n_workers, self.cost, self.pool.buckets,
                            nr.MAX_SEGS, self.pack_cap)
        loop = asyncio.get_running_loop()
        futures = [self.pool.submit(loop, nr.pack_ids([id_lists[i] for i in pair_indices], bucket), bucket,
                                    len(pair_indices))
                   for bucket, pair_indices in bins]
        results = await asyncio.gather(*futures)
        scores = np.empty(len(id_lists), dtype=np.float32)
        meta = []
        for (bucket, pair_indices), (logits, _, core, worker_ms) in zip(bins, results):
            scores[pair_indices] = logits
            meta.append({"bucket": bucket, "pairs": len(pair_indices),
                         "tokens": int(sum(len(id_lists[i]) for i in pair_indices)),
                         "core": core, "worker_ms": round(worker_ms, 3)})
        return scores, meta


def build_app(pool: Pool, scorer: Scorer, tokenizer, max_len: int, model_name: str,
              max_pairs: int = DEFAULT_MAX_PAIRS):
    import orjson
    from fastapi import FastAPI, HTTPException
    from fastapi.responses import JSONResponse, Response
    import nrr_neuron as nr

    class ORJSON(Response):  # numpy-aware
        media_type = "application/json"

        def render(self, content) -> bytes:
            return orjson.dumps(content, option=orjson.OPT_SERIALIZE_NUMPY)

    app = FastAPI(title="llama-nemotron-rerank-1b-v2 on Trainium", default_response_class=ORJSON)
    vocab_size = len(tokenizer)  # valid token ids for /score_ids: 0 .. vocab_size - 1

    def check_pair_count(count: int):
        if count > max_pairs:
            raise HTTPException(400, f"{count} pairs; maximum per request is {max_pairs}")

    def valid_ids(ids) -> bool:
        return (isinstance(ids, list) and 0 < len(ids) <= max_len
                and all(type(token) is int and 0 <= token < vocab_size for token in ids))

    def tokenize(pairs, truncate: bool):
        for query, document in pairs:
            if not isinstance(query, str) or not isinstance(document, str):
                raise HTTPException(400, "query and documents must be strings")
        texts = [nr.prompt(query, document) for query, document in pairs]
        if truncate:
            return tokenizer(texts, truncation=True, max_length=max_len)["input_ids"]
        id_lists = tokenizer(texts)["input_ids"]
        for doc_index, ids in enumerate(id_lists):
            if len(ids) > max_len:
                raise HTTPException(400, f"document {doc_index}: {len(ids)} tokens; maximum is {max_len} "
                                         f"(set truncate=true)")
        return id_lists

    async def run(id_lists):
        if not pool.healthy:
            raise HTTPException(503, "warming up")
        return await scorer.score(id_lists)

    @app.get("/health")
    async def health():
        body = {"ready": pool.healthy, "degraded": pool.degraded, "workers_ready": pool.ready,
                "workers": pool.n_workers, "ready_cores": sorted(pool.ready_cores), "worker_events": pool.events,
                "buckets": list(pool.buckets), "pack_cap": scorer.pack_cap, "warm_s": pool.warm_s,
                "model": model_name}
        return JSONResponse(body, status_code=200 if pool.healthy else 503)

    async def rerank(body: dict):
        query = body.get("query")
        documents = body.get("documents")
        if not isinstance(query, str) or not isinstance(documents, list) or not documents:
            raise HTTPException(400, "need 'query' (string) and 'documents' (non-empty list)")
        check_pair_count(len(documents))
        top_n = body.get("top_n")
        if top_n is not None and (type(top_n) is not int or top_n < 0):
            raise HTTPException(400, "top_n must be a non-negative integer")
        texts = [doc.get("text") if isinstance(doc, dict) else doc for doc in documents]
        tokenize_start = time.perf_counter()
        id_lists = tokenize([(query, text) for text in texts], bool(body.get("truncate", True)))
        tokenize_ms = (time.perf_counter() - tokenize_start) * 1e3
        scores, meta = await run(id_lists)
        order = np.argsort(-scores, kind="stable")
        if top_n is not None:
            order = order[:top_n]
        return_documents = bool(body.get("return_documents", False))
        results = []
        for doc_index in order:
            result = {"index": int(doc_index), "relevance_score": float(scores[doc_index])}
            if return_documents:
                result["document"] = {"text": texts[doc_index]}
            results.append(result)
        total_tokens = int(sum(len(ids) for ids in id_lists))
        response = {"id": f"rerank-{uuid.uuid4().hex}", "model": body.get("model", model_name),
                    "usage": {"prompt_tokens": total_tokens, "total_tokens": total_tokens}, "results": results}
        if body.get("debug"):
            response["meta"] = {"tokenize_ms": round(tokenize_ms, 3), "lengths": [len(ids) for ids in id_lists],
                                "calls": meta}
        return ORJSON(response)

    app.post("/rerank")(rerank)
    app.post("/v1/rerank")(rerank)

    @app.post("/score")
    async def score(body: dict):
        pairs = body.get("pairs")
        if (not isinstance(pairs, list) or not pairs
                or any(not isinstance(pair, (list, tuple)) or len(pair) != 2 for pair in pairs)):
            raise HTTPException(400, "pairs must be a non-empty list of [query, document]")
        check_pair_count(len(pairs))
        scores, _ = await run(tokenize(pairs, bool(body.get("truncate", True))))
        return ORJSON({"scores": scores})

    @app.post("/score_ids")
    async def score_ids(body: dict):
        id_lists = body.get("ids")
        if not isinstance(id_lists, list) or not id_lists:
            raise HTTPException(400, "ids must be a non-empty list of token-id lists")
        check_pair_count(len(id_lists))
        if not all(valid_ids(ids) for ids in id_lists):
            raise HTTPException(400, f"ids must be non-empty lists of at most {max_len} integer token ids "
                                     f"in [0, {vocab_size})")
        scores, meta = await run(id_lists)
        return ORJSON({"scores": scores, "meta": meta})

    return app


def main():
    import uvicorn
    import nrr_neuron as nr

    cores = [int(core) for core in
             (os.environ.get("NRR_CORES") or ",".join(map(str, range(detect_cores())))).split(",")]
    buckets = tuple(int(bucket) for bucket in os.environ.get("NRR_BUCKETS", ",".join(map(str, nr.BUCKETS))).split(","))
    cost_path = Path(os.environ.get("NRR_COST", ROOT / "config/latency_table.json"))
    cost = nr.load_cost(cost_path)
    tokenizer = nr.load_tokenizer()
    pool = Pool(cores, buckets, os.environ.get("NRR_ATTN", "nrr_nki"))
    scorer = Scorer(pool, cost, int(os.environ.get("NRR_PACK_CAP", "2048")))
    app = build_app(pool, scorer, tokenizer, max(buckets), nr.MODEL_ID,
                    int(os.environ.get("NRR_MAX_PAIRS") or DEFAULT_MAX_PAIRS))

    class Server(uvicorn.Server):
        # uvicorn re-raises SIGTERM after its own shutdown (exit 1); drain and exit 0 instead.
        def capture_signals(self):
            from contextlib import nullcontext
            for signal_number in (signal.SIGINT, signal.SIGTERM):
                signal.signal(signal_number, self.handle_exit)
            return nullcontext()

    config = uvicorn.Config(app, host=os.environ.get("NRR_HOST", "127.0.0.1"),
                            port=int(os.environ.get("NRR_PORT", "8002")), log_level="warning", access_log=False,
                            timeout_graceful_shutdown=SHUTDOWN_JOIN_TIMEOUT_S)
    server = Server(config)
    server.run()
    pool.stop()
    print("shutdown complete", flush=True)


if __name__ == "__main__":
    main()
