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
"""HTTP end-to-end latency on the instance (keep-alive client; send -> JSON parsed), idle server.

  single : one pair per request at exact token lengths (/score_ids)
  1xN    : one query x N documents per request, documents of fixed token length (/score_ids, all pairs
           in one request; the server packs and spreads them over the cores)
  text   : /rerank with real OTel sample texts (tokenization included), N = 6 and 32
  conc   : throughput (pairs/s) and latency under concurrency for 1x8 @ 256 tokens
"""
import argparse
import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from nrr_constants import BOS_ID  # noqa: E402  (dependency-free constants module)

# Synthetic pairs of an exact token length: BOS + a repeating run of ordinary vocabulary ids. Token ids
# are a runtime input, so the values only need to be valid ids; latency does not depend on them.
FILLER_BASE_ID = 1000    # first filler id
FILLER_WIDTH = 97        # number of distinct filler ids in the repeating pattern
LONG_PAIR_TOKENS = 2048  # single pairs above this length use fewer measured requests (each takes 0.1-0.4 s)
MIN_LONG_ITERS = 30      # ... but at least this many
REQUEST_TIMEOUT_S = 300
MAX_CONNECTIONS = 64
CONC_PAIRS = 8           # concurrency workload: 1 query x 8 documents x 256 tokens
CONC_DOC_TOKENS = 256
CONC_MIN_REQUESTS, CONC_REQUESTS_PER_CLIENT, CONC_WARMUP_PER_CLIENT = 60, 20, 3
RERANK_TEXT_BODIES = 10  # different (query, documents) bodies per N in the real-text sweep
# Body k of the real-text sweep uses query (k * QUERY_STRIDE) and documents starting at (k * DOC_STRIDE).
# Both strides are primes, so consecutive bodies use different, non-overlapping queries and documents.
QUERY_STRIDE = 7
DOC_STRIDE = 61
SALT_VARIANTS = 7        # distinct filler-id offsets so the documents of one 1xN request differ
ONE_X_N_ITERS_FRACTION = 2  # 1xN and text workloads use iters / 2 measured requests (each sends many pairs)
LONG_PAIR_ITERS_FRACTION = 3  # single pairs above LONG_PAIR_TOKENS use iters / 3 (at least MIN_LONG_ITERS)
TEXT_SMALL_DOCS = 6      # text workload 1: one OTel query with the 6 documents of its row
TEXT_LARGE_DOCS = 32     # text workload 2: one OTel query with 32 documents from other rows
DOC_KEYS = ["positive"] + [f"negative_{i}" for i in range(1, 6)]
progress = {"workload": "health"}  # the workload being measured (named in error messages)


def stats(xs):
    xs = sorted(xs)
    return {"n": len(xs), "mean": round(statistics.fmean(xs), 3), "p50": round(xs[len(xs) // 2], 3),
            "p95": round(xs[int(0.95 * (len(xs) - 1))], 3), "p99": round(xs[int(0.99 * (len(xs) - 1))], 3),
            "max": round(xs[-1], 3)}


def ids_of_len(token_length, salt=0):
    pattern = list(range(FILLER_BASE_ID + salt, FILLER_BASE_ID + FILLER_WIDTH + salt))
    return [BOS_ID] + (pattern * (token_length // len(pattern) + 1))[: token_length - 1]


async def serial(client, url, body, warmup, iters):
    out = []
    for i in range(warmup + iters):
        t0 = time.perf_counter()
        response = await client.post(url, json=body)
        response.raise_for_status()
        response.json()
        if i >= warmup:
            out.append((time.perf_counter() - t0) * 1e3)
    return out


async def rotating(client, url, bodies, warmup, iters):
    out = []
    for i in range(warmup + iters):
        t0 = time.perf_counter()
        response = await client.post(url, json=bodies[i % len(bodies)])
        response.raise_for_status()
        response.json()
        if i >= warmup:
            out.append((time.perf_counter() - t0) * 1e3)
    return out


async def concurrent(client, url, body, conc, total, pairs_per_req):
    lat = []
    sem = asyncio.Semaphore(conc)

    async def one():
        async with sem:
            t0 = time.perf_counter()
            response = await client.post(url, json=body)
            response.raise_for_status()
            response.json()
            lat.append((time.perf_counter() - t0) * 1e3)

    await asyncio.gather(*[one() for _ in range(conc * CONC_WARMUP_PER_CLIENT)])  # warm
    lat.clear()
    t0 = time.perf_counter()
    await asyncio.gather(*[one() for _ in range(total)])
    wall = time.perf_counter() - t0
    return {"latency": stats(lat), "req_per_s": round(total / wall, 1),
            "pairs_per_s": round(total * pairs_per_req / wall, 1)}


def otel_docs():
    rows = [json.loads(line) for line in (ROOT / "data/OTel_reranker_sample_100.jsonl").read_text().splitlines()
            if line.strip()]
    docs = [row[key] for row in rows for key in DOC_KEYS]
    return rows, docs


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8002")
    parser.add_argument("--lengths", default="16,128,256,512,1024,1536,2048,3072,4096,6144,8192")
    parser.add_argument("--n-docs", default="1,4,8,16,32")
    parser.add_argument("--doc-lens", default="128,256,512")
    parser.add_argument("--warmup", type=int, default=10)
    parser.add_argument("--iters", type=int, default=100)
    parser.add_argument("--conc", default="1,2,4,8")
    parser.add_argument("--skip", default="")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    skip = set(args.skip.split(","))
    report = {"scope": "HTTP end-to-end on the instance, keep-alive, idle server", "warmup": args.warmup,
              "iters": args.iters, "single": {}, "1xN": {}, "text": {}, "concurrency": {}}
    limits = httpx.Limits(max_connections=MAX_CONNECTIONS, max_keepalive_connections=MAX_CONNECTIONS)

    def save():
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=1))

    async with httpx.AsyncClient(base_url=args.url, timeout=REQUEST_TIMEOUT_S, limits=limits) as client:
        report["health"] = (await client.get("/health")).json()
        if "single" not in skip:
            for token_length in [int(x) for x in args.lengths.split(",")]:
                progress["workload"] = f"single {token_length} tokens"
                measured_iters = (args.iters if token_length <= LONG_PAIR_TOKENS
                                  else max(MIN_LONG_ITERS, args.iters // LONG_PAIR_ITERS_FRACTION))
                latency_stats = stats(await serial(client, "/score_ids", {"ids": [ids_of_len(token_length)]},
                                                   args.warmup, measured_iters))
                report["single"][token_length] = latency_stats
                print(f"single L={token_length:5d} mean {latency_stats['mean']:8.2f}  "
                      f"p95 {latency_stats['p95']:8.2f} ms",
                      flush=True)
                save()
        if "1xN" not in skip:
            for doc_length in [int(x) for x in args.doc_lens.split(",")]:
                for num_docs in [int(x) for x in args.n_docs.split(",")]:
                    progress["workload"] = f"1x{num_docs}x{doc_length}"
                    body = {"ids": [ids_of_len(doc_length, salt=doc % SALT_VARIANTS) for doc in range(num_docs)]}
                    latency_stats = stats(await serial(client, "/score_ids", body, args.warmup,
                                                       args.iters // ONE_X_N_ITERS_FRACTION))
                    report["1xN"][f"{num_docs}x{doc_length}"] = latency_stats
                    print(f"1xN  N={num_docs:3d} doc={doc_length:4d} mean {latency_stats['mean']:8.2f}  "
                          f"p95 {latency_stats['p95']:8.2f} ms", flush=True)
                    save()
        if "text" not in skip:
            rows, docs = otel_docs()
            small_docs = docs[:TEXT_SMALL_DOCS]
            large_docs = docs[TEXT_SMALL_DOCS:TEXT_SMALL_DOCS + TEXT_LARGE_DOCS]
            text_workloads = [
                (f"otel-row0-{TEXT_SMALL_DOCS}docs", {"query": rows[0]["anchor"], "documents": small_docs}),
                (f"otel-{TEXT_LARGE_DOCS}docs", {"query": rows[1]["anchor"], "documents": large_docs})]
            for name, body in text_workloads:
                progress["workload"] = f"text {name}"
                latency_stats = stats(await serial(client, "/rerank", body, args.warmup,
                                                   args.iters // ONE_X_N_ITERS_FRACTION))
                report["text"][name] = latency_stats
                print(f"text {name:16s} mean {latency_stats['mean']:8.2f}  p95 {latency_stats['p95']:8.2f} ms",
                      flush=True)
                save()
        if "rerank-text" not in skip:
            # Real reranking requests: one OTel query string + N real document strings via /rerank
            # (tokenization, packing, 4 cores). 10 different (query, documents) bodies per N, rotated.
            rows, docs = otel_docs()
            report["rerank_text"] = {}
            for num_docs in [int(x) for x in args.n_docs.split(",")]:
                bodies = [{"query": rows[(body_index * QUERY_STRIDE) % len(rows)]["anchor"],
                           "documents": [docs[(body_index * DOC_STRIDE + doc) % len(docs)] for doc in range(num_docs)]}
                          for body_index in range(RERANK_TEXT_BODIES)]
                progress["workload"] = f"rerank-text N={num_docs}"
                pair_lengths = []
                for body in bodies:
                    debug = (await client.post("/rerank", json=dict(body, debug=True))).json()
                    pair_lengths += debug["meta"]["lengths"]
                latency_stats = stats(await rotating(client, "/rerank", bodies, args.warmup,
                                                     args.iters // ONE_X_N_ITERS_FRACTION))
                pair_lengths.sort()
                latency_stats["tokens_per_pair"] = {"median": pair_lengths[len(pair_lengths) // 2],
                                                    "max": pair_lengths[-1],
                                                    "mean": round(sum(pair_lengths) / len(pair_lengths), 1)}
                latency_stats["tokens_per_request_mean"] = round(sum(pair_lengths) / len(bodies), 1)
                report["rerank_text"][num_docs] = latency_stats
                print(f"rerank-text N={num_docs:3d} tok/pair med {latency_stats['tokens_per_pair']['median']:4d} max "
                      f"{latency_stats['tokens_per_pair']['max']:5d}  mean {latency_stats['mean']:8.2f}  "
                      f"p95 {latency_stats['p95']:8.2f} ms", flush=True)
                save()
        if "conc" not in skip:
            body = {"ids": [ids_of_len(CONC_DOC_TOKENS, salt=i) for i in range(CONC_PAIRS)]}
            for concurrency in [int(x) for x in args.conc.split(",")]:
                progress["workload"] = f"concurrency {concurrency}"
                result = await concurrent(client, "/score_ids", body, concurrency,
                                          max(CONC_MIN_REQUESTS, CONC_REQUESTS_PER_CLIENT * concurrency), CONC_PAIRS)
                report["concurrency"][f"1x8x256_C{concurrency}"] = result
                print(f"conc 1x8x256 C={concurrency:2d}: {result['pairs_per_s']:7.1f} pairs/s  "
                      f"p50 {result['latency']['p50']:.2f}  p95 {result['latency']['p95']:.2f} ms", flush=True)
                save()
    save()
    print("DONE", flush=True)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (httpx.HTTPError, ValueError) as e:  # unreachable service / error status / bad JSON
        print(f"BENCH FAIL during {progress['workload']}: service unreachable or bad response: {e!r}", flush=True)
        sys.exit(1)
