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
"""HTTP client for the running service, shared by scripts/client_eval.py and setup/06_smoke_test.sh.

Stdlib only, so client_eval.py runs without torch: requests with bounded retries, latency summary and the
concurrency benchmark.
"""
from __future__ import annotations

import json
import os
import statistics
import sys
import threading
import time
import urllib.error
import urllib.request

from .bench_items import MIXED_BUCKETS, padded_item
from .http import open_http

URL = os.environ.get("DECIDER_URL", "http://127.0.0.1:8020")

# Retries for idempotent calls outside timed loops. Timed loops (benchmarks, perf, soak) pass retries=0:
# a retry would hide an error or distort latency.
RETRIES = 2
RETRY_BACKOFF_S = 2.0
CONCURRENCY = 4
REQUESTS_PER_THREAD = 25


class ServiceError(RuntimeError):
    """A step against the service failed (connection, timeout, HTTP status, invalid JSON, or a helper run)."""

    def __init__(self, what, reason, status=None):
        super().__init__(f"{what} failed: {reason}")
        self.what, self.reason, self.status = what, reason, status


def _stderr(msg):
    print(msg, file=sys.stderr, flush=True)


def _transient(err):
    return err.status is None or err.status >= 500  # connection/timeout, or 5xx (incl. 503 starting/queue full)


def post(path, payload, timeout=300, retries=RETRIES, log=_stderr):
    """POST JSON; returns (body, milliseconds). Raises ServiceError after `retries` transient failures."""
    data = json.dumps(payload).encode()
    what = f"POST {path}"
    for attempt in range(retries + 1):
        req = urllib.request.Request(URL + path, data=data, method="POST",
                                     headers={"Content-Type": "application/json"})
        t0 = time.perf_counter()
        try:
            with open_http(req, timeout=timeout, allow_loopback_http=True) as r:
                raw = r.read()
            ms = (time.perf_counter() - t0) * 1e3
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:200]
            err = ServiceError(what, f"HTTP {e.code} {detail}", status=e.code)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            err = ServiceError(what, repr(e))
        else:
            try:
                return json.loads(raw), ms
            except json.JSONDecodeError as e:
                raise ServiceError(what, f"invalid JSON response: {e}") from e
        if attempt == retries or not _transient(err):
            raise err
        delay = RETRY_BACKOFF_S * (attempt + 1)
        log(f"{err}; retry {attempt + 1}/{retries} in {delay:.0f}s")
        time.sleep(delay)


def percentile(sorted_values, q):
    return sorted_values[min(len(sorted_values) - 1, int(q * len(sorted_values)))]


def summarize(latencies_ms):
    values = sorted(latencies_ms)
    return {"n": len(values), "mean": statistics.fmean(values), "p50": percentile(values, .5),
            "p95": percentile(values, .95), "p99": percentile(values, .99), "min": values[0], "max": values[-1]}


def concurrency_bench(threads=CONCURRENCY, requests_per_thread=REQUESTS_PER_THREAD):
    """Mixed-length /v1/score_ids load from `threads` clients (requests serialize on the device, so this
    measures queueing + throughput). No retries: any failed request fails the run."""
    items = [{"ids": ids, "option_indices": opt} for ids, opt in map(padded_item, MIXED_BUCKETS)]
    latencies, lock, errors = [], threading.Lock(), []

    def worker(k):
        try:
            for j in range(requests_per_thread):
                _, ms = post("/v1/score_ids", {"items": [items[(k + j) % len(items)]]}, retries=0)
                with lock:
                    latencies.append(ms)
        except ServiceError as e:
            errors.append(e)

    t0 = time.perf_counter()
    workers = [threading.Thread(target=worker, args=(k,)) for k in range(threads)]
    for t in workers:
        t.start()
    for t in workers:
        t.join()
    wall = time.perf_counter() - t0
    if errors:
        raise errors[0]
    return {"threads": threads, "requests": len(latencies), "wall_s": wall, "qps": len(latencies) / wall,
            "http": summarize(latencies)}
