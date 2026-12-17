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
"""Strands Decider HTTP service on TorchNeuron (launch with torchrun; TP = nproc-per-node).

Rank 0: FastAPI on DECIDER_HOST:DECIDER_PORT plus one engine thread that owns the tokenizer and drives
all ranks. Ranks > 0: block in the control-broadcast loop and execute the same compiled calls.

POST /v1/decide     {"questions": [{"state", "instructions", "options": {name: description}}]}
POST /v1/systemone  upstream strands-decider API: {"state", "questions": {name: {"type": "choice", ...}}}
POST /v1/score_ids  {"items": [{"ids": [...], "option_indices": [...]}]}   (evaluation/benchmark use)
GET  /health
"""
import asyncio
import contextlib
import json
import logging
import os
import queue
import signal
import sys
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

ROOT = Path(os.environ.get("DECIDER_HOME", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT / "src"))
LOG = logging.getLogger("decider")
MAX_BODY = 4 * 1024 * 1024
MODEL_NAME = os.environ.get("DECIDER_MODEL_NAME", "strands-decider-2B-qwen3.5-v1-2610")
MAX_SYSTEMONE_QUESTIONS = 8


def main():
    rank_env = os.environ.get("RANK", "0")
    logging.basicConfig(level=logging.INFO, format=f"%(asctime)s %(levelname)s rank{rank_env} %(name)s %(message)s")
    from decider_tn.tp_runtime import Driver

    t0 = time.perf_counter()
    driver = Driver()
    rank = driver.rank
    LOG.info("loaded and compiled wrappers in %.1fs config=%s", time.perf_counter() - t0, driver.config)
    if rank == 0:
        (ROOT / "logs").mkdir(exist_ok=True)
        (ROOT / "logs/rank0.pid").write_text(str(os.getpid()))
    if rank != 0:
        driver.worker_loop()
        LOG.info("worker stopping")
        return
    serve(driver, t0)


def serve(driver, t0):
    import uvicorn
    from fastapi import FastAPI, HTTPException, Request
    from fastapi.responses import JSONResponse
    from transformers import AutoTokenizer
    from pydantic import ValidationError
    from strands_decider.prompting import fit_window, option_token_index, render_question, render_state, to_answer
    from strands_decider.schema import SystemOneRequest, SystemOneResponse, Usage
    from decider_tn.protocol import RequestError, encode_question, validate_payload

    jobs: queue.Queue = queue.Queue(maxsize=int(os.environ.get("DECIDER_QUEUE", "64")))
    state = {"ready": False}
    # The served checkpoint's own settings (any strands-decider checkpoint ships strands_decider_config.json).
    def read_json(path):
        return json.loads(path.read_text()) if path.exists() else {}

    ckpt_cfg = read_json(ROOT / "weights/released/strands_decider_config.json")
    prepared_cfg = read_json(ROOT / "weights/prepared/config.json")
    # Fit prompts to the checkpoint's training window (upstream: config.max_length), capped by the largest bucket.
    context = min(int(ckpt_cfg.get("max_length", driver.buckets[-1])), driver.buckets[-1])
    # Upstream /health fields (strands_decider.server), then this deployment's extras.
    health_info = {"model": MODEL_NAME, "checkpoint": prepared_cfg.get("decider_checkpoint_revision"),
                   "base_model": ckpt_cfg.get("base_model"), "max_length": context,
                   "temperature": ckpt_cfg.get("temperature"), "device": "neuron", "prefix_cache": False,
                   "vision": False}

    def engine(loop):
        driver.warm(log=LOG.info)
        # Local artifacts only; no Hub download or remote revision lookup.
        tokenizer = AutoTokenizer.from_pretrained(ROOT / "weights/released", local_files_only=True)  # nosec B615
        state["ready"] = True
        LOG.info("ready in %.1fs", time.perf_counter() - t0)
        while True:
            job = jobs.get()
            if job is None:
                driver.stop_workers()
                return
            kind, payload, queued_at, fut = job
            start = time.perf_counter()
            try:
                if kind == "systemone":
                    value = systemone(tokenizer, payload)
                    value["timing"] = {"queue_seconds": start - queued_at,
                                       "engine_seconds": time.perf_counter() - start}
                    loop.call_soon_threadsafe(lambda f=fut, v=value: f.done() or f.set_result(v))
                    continue
                if kind == "decide":
                    encoded = [encode_question(tokenizer, q, context=context) for q in payload]
                    items = [{"ids": i, "option_indices": o, "keys": list(q["options"])}
                             for (i, o), q in zip(encoded, payload, strict=True)]
                else:
                    items = payload
                pre = time.perf_counter() - start
                results = []
                for it in items:
                    t = time.perf_counter()
                    logits = driver.score(it["ids"], it["option_indices"])
                    if not bool(logits.isfinite().all()):
                        raise RuntimeError("nonfinite scores")
                    probs = logits.softmax(-1).tolist()
                    best = max(range(len(probs)), key=probs.__getitem__)
                    r = {"probabilities": probs, "selected_index": best, "token_length": len(it["ids"]),
                         "bucket": driver.bucket(len(it["ids"])), "device_seconds": time.perf_counter() - t}
                    if "keys" in it:
                        r = {"option_keys": it["keys"], "selected": it["keys"][best], **r}
                    else:
                        r["logits"] = logits.tolist()
                    results.append(r)
                value = {"request_id": uuid.uuid4().hex, "decisions": results,
                         "timing": {"queue_seconds": start - queued_at, "preprocessing_seconds": pre,
                                    "engine_seconds": time.perf_counter() - start}}
                loop.call_soon_threadsafe(lambda f=fut, v=value: f.done() or f.set_result(v))
            except RequestError as e:  # curated protocol message (decider_tn.protocol)
                err = HTTPException(422, str(e))
                loop.call_soon_threadsafe(lambda f=fut, x=err: f.done() or f.set_exception(x))
            except ValueError:  # from deeper in the runtime: log it, do not echo its text
                LOG.exception("request rejected")
                err = HTTPException(422, "invalid request")
                loop.call_soon_threadsafe(lambda f=fut, x=err: f.done() or f.set_exception(x))
            except Exception:  # noqa: BLE001
                LOG.exception("inference failed")
                err = HTTPException(500, "inference failed")
                loop.call_soon_threadsafe(lambda f=fut, x=err: f.done() or f.set_exception(x))

    def systemone(tokenizer, request):
        """Upstream /v1/systemone semantics (strands_decider.infer.SystemOneEngine.evaluate): one fitted
        state shared by all questions, row i = state + question i, softmax over the option slots,
        upstream to_answer. Only choice questions (validated in the handler)."""
        names = list(request.questions)
        rendered = [render_question(request.questions[n]) for n in names]
        try:
            state_ids, question_ids, offsets = fit_window(tokenizer.backend_tokenizer, render_state(request.state),
                                                          [rq.text for rq in rendered], context)
        except ValueError as e:
            raise RequestError(f"Request cannot be formatted within the {context}-token context") from e
        answers, total = {}, 0
        for name, rq, q_ids, offs in zip(names, rendered, question_ids, offsets, strict=True):
            ids = state_ids + q_ids
            idx = [len(state_ids) + i for i in option_token_index(offs, rq.option_spans, 0)]
            if not 1 <= len(ids) <= context or len(idx) != len(rq.slot_labels):
                raise RequestError("Formatted question exceeds supported context")
            logits = driver.score(ids, idx)
            if not bool(logits.isfinite().all()):
                raise RuntimeError("nonfinite scores")
            answers[name] = to_answer(rq, logits.softmax(-1).tolist())
            total += len(ids)
        response = SystemOneResponse(model=MODEL_NAME, answers=answers,
                                     usage=Usage(input_tokens=total, output_tokens=len(names)))
        return response.model_dump()

    @asynccontextmanager
    async def lifespan(app):
        th = threading.Thread(target=engine, args=(asyncio.get_running_loop(),), name="engine", daemon=True)
        th.start()
        yield
        jobs.put(None)
        th.join(timeout=20)

    app = FastAPI(lifespan=lifespan)

    async def submit(kind, payload):
        if not state["ready"]:
            raise HTTPException(503, "starting")
        fut = asyncio.get_running_loop().create_future()
        try:
            jobs.put_nowait((kind, payload, time.perf_counter(), fut))
        except queue.Full:
            raise HTTPException(503, "queue full")
        return await fut

    async def body_json(request):
        body = await request.body()
        if len(body) > MAX_BODY:
            raise HTTPException(413, "body too large")
        try:
            return json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise HTTPException(422, "invalid JSON")

    @app.get("/health")
    async def health():
        if not state["ready"]:
            return JSONResponse({"status": "starting"}, status_code=503)
        return {"status": "ok", **health_info, "config": driver.config, "queued": jobs.qsize()}

    @app.post("/v1/decide")
    async def decide(request: Request):
        payload = await body_json(request)
        try:
            questions = validate_payload(payload)
        except RequestError as e:  # curated protocol message
            raise HTTPException(422, str(e))
        return await submit("decide", questions)

    @app.post("/v1/systemone")
    async def systemone_endpoint(request: Request):
        t0 = time.perf_counter()
        payload = await body_json(request)
        try:
            req = SystemOneRequest.model_validate(payload)
        except ValidationError as e:  # field locations and messages only; never the submitted values
            detail = [{"loc": list(err["loc"]), "msg": err["msg"]} for err in e.errors(include_input=False)]
            raise HTTPException(422, detail)
        if req.images:
            raise HTTPException(422, "this deployment is text-only; images are not supported")
        if len(req.questions) > MAX_SYSTEMONE_QUESTIONS:
            raise HTTPException(422, f"at most {MAX_SYSTEMONE_QUESTIONS} questions per request")
        if any(q.type != "choice" for q in req.questions.values()):
            raise HTTPException(422, "only choice questions are supported on this deployment")
        result = await submit("systemone", req)
        result.pop("timing", None)
        result["latency_ms"] = round((time.perf_counter() - t0) * 1e3, 2)
        return result

    @app.post("/v1/score_ids")
    async def score_ids(request: Request):
        payload = await body_json(request)
        items = payload.get("items") if isinstance(payload, dict) else None
        if not isinstance(items, list) or not 1 <= len(items) <= 64:
            raise HTTPException(422, "expected items: 1-64 objects with ids and option_indices")
        for it in items:
            ids, opt = it.get("ids"), it.get("option_indices")
            if (not isinstance(ids, list) or not isinstance(opt, list) or not ids
                    or not all(isinstance(v, int) for v in ids + opt)
                    or not 2 <= len(opt) <= 24 or not all(0 <= o < len(ids) for o in opt)):
                raise HTTPException(422, "invalid item")
            if len(ids) > driver.buckets[-1]:
                raise HTTPException(422, f"ids longer than the largest bucket ({driver.buckets[-1]} tokens)")
        return await submit("ids", [{"ids": it["ids"], "option_indices": it["option_indices"]} for it in items])

    config = uvicorn.Config(app, host=os.environ.get("DECIDER_HOST", "127.0.0.1"),
                            port=int(os.environ.get("DECIDER_PORT", "8020")), log_level="info", workers=1)
    class GracefulServer(uvicorn.Server):
        """uvicorn re-raises a captured SIGTERM after shutdown (server.py capture_signals), which makes rank 0
        exit by signal and torchrun report failure. Request a graceful exit without re-raising."""

        @contextlib.contextmanager
        def capture_signals(self):
            prev = {sig: signal.signal(sig, lambda *_: setattr(self, "should_exit", True))
                    for sig in (signal.SIGTERM, signal.SIGINT)}
            try:
                yield
            finally:
                for sig, handler in prev.items():
                    signal.signal(sig, handler)

    GracefulServer(config).run()  # SIGTERM -> drain HTTP -> lifespan shutdown stops workers -> exit 0
    LOG.info("http stopped")


if __name__ == "__main__":
    main()
