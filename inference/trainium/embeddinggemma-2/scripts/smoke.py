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
"""Post-start smoke test of every endpoint (exit 0 = pass). Usage: python scripts/smoke.py [--url URL]"""
import argparse
import math
import os
import sys

import httpx

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from eg2_tokens import FULL_DIM, MAX_TOKENS, wrap_special  # noqa: E402

MATRYOSHKA_DIMS = (512, 256, 128)  # truncated widths the server must also return
UNIT_NORM_TOL = 1e-3  # FP32 vectors serialized as JSON; any real normalization bug is far larger
LONG_TEXT = "word " * 20000  # tokenizes to well over MAX_TOKENS, to exercise truncation


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=os.environ.get("EG2_URL", "http://127.0.0.1:" + os.environ.get("EG2_PORT", "8030")))
    args = ap.parse_args()
    client = httpx.Client(base_url=args.url, timeout=120)
    fails = []

    def check(name, cond):
        print(("PASS " if cond else "FAIL ") + name, flush=True)
        if not cond:
            fails.append(name)

    h = client.get("/health")
    check("health 200 ready", h.status_code == 200 and h.json().get("ready"))
    r = client.post("/v1/embeddings", json={"input": ["hello world", "title: none | text: x"], "prompt_name": "query"})
    ok = r.status_code == 200 and len(r.json()["data"]) == 2 and len(r.json()["data"][0]["embedding"]) == FULL_DIM
    check(f"openai 2 inputs {FULL_DIM}-d", ok)
    if ok:
        v = r.json()["data"][0]["embedding"]
        check("unit norm", abs(math.sqrt(sum(x * x for x in v)) - 1) < UNIT_NORM_TOL)
    for dim in MATRYOSHKA_DIMS:
        r = client.post("/embed", json={"texts": ["matryoshka"], "dimensions": dim})
        check(f"embed dim {dim}", r.status_code == 200 and len(r.json()["embeddings"][0]) == dim)
    r = client.post("/embed_ids", json={"ids": [wrap_special([1000] * (MAX_TOKENS - 2))]})
    check(f"embed_ids {MAX_TOKENS} tokens", r.status_code == 200 and r.json()["meta"][0]["bucket"] == MAX_TOKENS)
    check("400 on bad dim", client.post("/embed", json={"texts": ["x"], "dimensions": 100}).status_code == 400)
    check("400 on unknown prompt", client.post("/embed", json={"texts": ["x"], "prompt_name": "nope"}).status_code == 400)
    check("400 on empty", client.post("/v1/embeddings", json={"input": []}).status_code == 400)
    too_long = [5] * (MAX_TOKENS + 1)
    check(f"400 on {MAX_TOKENS + 1} ids", client.post("/embed_ids", json={"ids": [too_long]}).status_code == 400)
    long = client.post("/embed", json={"texts": [LONG_TEXT]})
    check(f"truncation of >{MAX_TOKENS}-token text",
          long.status_code == 200 and long.json()["meta"][0]["tokens"] == MAX_TOKENS)
    print("SMOKE", "FAIL" if fails else "PASS", fails)
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
