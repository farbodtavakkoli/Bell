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
"""HTTP end-to-end latency per input length and under concurrency (run on the instance, keep-alive client).

Scope: POST /embed_ids (pre-tokenized, so lengths are exact) and POST /v1/embeddings (text, includes
tokenization), one text per request unless stated; 768-d output; timing = client send -> JSON parsed.
"""
import argparse
import asyncio
import json
import os
import statistics
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eg2_tokens import synthetic_ids as ids_of_len  # noqa: E402

# Requests per concurrency run: CONC_REQS_PER_SLOT per in-flight slot, at least CONC_MIN_REQS, so every
# level runs long enough for a stable p95 (>= 100 samples) and the high levels cycle each slot 25 times.
CONC_MIN_REQS = 100
CONC_REQS_PER_SLOT = 25
CONC_WARMUP_PER_SLOT = 4  # untimed requests per slot first, so every connection and worker is warm
BATCH_SIZES = (4, 16)  # multi-text requests: one text per core (trn2.3xlarge has 4) and 4x oversubscribed
BATCH_LEN = 128


def stats(xs):
    xs = sorted(xs)
    return {"n": len(xs), "mean": round(statistics.fmean(xs), 3), "p50": round(xs[len(xs) // 2], 3),
            "p95": round(xs[int(0.95 * (len(xs) - 1))], 3), "p99": round(xs[int(0.99 * (len(xs) - 1))], 3),
            "max": round(xs[-1], 3)}


async def serial(client, url, body, warmup, iters):
    out = []
    for i in range(warmup + iters):
        t0 = time.perf_counter()
        r = await client.post(url, json=body)
        r.raise_for_status()
        r.json()
        if i >= warmup:
            out.append((time.perf_counter() - t0) * 1e3)
    return out


async def concurrent(client, url, body, conc, total):
    lat = []
    sem = asyncio.Semaphore(conc)

    async def one():
        async with sem:
            t0 = time.perf_counter()
            r = await client.post(url, json=body)
            r.raise_for_status()
            r.json()
            lat.append((time.perf_counter() - t0) * 1e3)

    await asyncio.gather(*[one() for _ in range(conc * CONC_WARMUP_PER_SLOT)])  # warm
    lat.clear()
    t0 = time.perf_counter()
    await asyncio.gather(*[one() for _ in range(total)])
    wall = time.perf_counter() - t0
    return {"latency": stats(lat), "req_per_s": round(total / wall, 1)}


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=os.environ.get("EG2_URL", "http://127.0.0.1:" + os.environ.get("EG2_PORT", "8030")))
    ap.add_argument("--lengths", default="16,128,256,512,1024,2048,4096,8192")
    ap.add_argument("--warmup", type=int, default=10)
    ap.add_argument("--iters", type=int, default=100)
    ap.add_argument("--conc", default="1,2,4,8,16")
    ap.add_argument("--conc-lengths", default="128,512,2048")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    rep = {"scope": "HTTP end-to-end on the instance, keep-alive, 1 text/request, 768-d",
           "warmup": args.warmup, "iters": args.iters, "serial_ids": {}, "serial_text": {}, "concurrency": {}, "batch": {}}
    limits = httpx.Limits(max_connections=64, max_keepalive_connections=64)
    async with httpx.AsyncClient(base_url=args.url, timeout=120, limits=limits) as client:
        h = (await client.get("/health")).json()
        rep["health"] = h
        for L in [int(x) for x in args.lengths.split(",")]:
            s = stats(await serial(client, "/embed_ids", {"ids": [ids_of_len(L)]}, args.warmup, args.iters))
            rep["serial_ids"][L] = s
            print(f"ids  L={L:5d} mean {s['mean']:8.2f}  p95 {s['p95']:8.2f}  p99 {s['p99']:8.2f} ms", flush=True)
        for name, text in [("short-query", "How do I configure the OpenTelemetry Collector?"),
                           ("paragraph", "Sampling decisions are made at the tail after spans are buffered. " * 20)]:
            s = stats(await serial(client, "/v1/embeddings", {"input": text, "prompt_name": "query"}, args.warmup, args.iters))
            rep["serial_text"][name] = s
            print(f"text {name:12s} mean {s['mean']:8.2f}  p95 {s['p95']:8.2f} ms", flush=True)
        for B in BATCH_SIZES:
            s = stats(await serial(client, "/embed_ids", {"ids": [ids_of_len(BATCH_LEN)] * B}, args.warmup, args.iters // 2))
            rep["batch"][f"{B}x{BATCH_LEN}"] = s
            print(f"batch {B}x{BATCH_LEN} mean {s['mean']:8.2f}  p95 {s['p95']:8.2f} ms", flush=True)
        for L in [int(x) for x in args.conc_lengths.split(",")]:
            for C in [int(x) for x in args.conc.split(",")]:
                r = await concurrent(client, "/embed_ids", {"ids": [ids_of_len(L)]}, C,
                                     max(CONC_MIN_REQS, CONC_REQS_PER_SLOT * C))
                rep["concurrency"][f"L{L}_C{C}"] = r
                print(f"conc L={L} C={C:2d}: {r['req_per_s']:7.1f} req/s  p50 {r['latency']['p50']:.2f}  "
                      f"p95 {r['latency']['p95']:.2f} ms", flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(rep, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
