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
"""Accuracy through the deployed service: every frozen reference case (31, incl. n-1/n/n+1 at every bucket) via
/embed_ids, cosine vs FP32 CPU, alongside the BF16 CPU floor. Gate: min cos >= service_min_cos_vs_fp32
(config/thresholds.json). Exit 0 = pass, 1 = gate failed, 2 = a request failed.
Usage: python scripts/accuracy_check.py [URL]"""
import json
import os
import sys
import time
from pathlib import Path

import httpx
import torch

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results/validation/accuracy.json"
THRESHOLDS = json.loads((ROOT / "config/thresholds.json").read_text())
REQUEST_TIMEOUT_S = 120  # the 8192-token cases take well under a second; this only bounds a hung server
MAX_ATTEMPTS = 5  # per case, for 503 (workers still warming) and connection errors
BACKOFF_S = 2.0  # wait before retry k is BACKOFF_S * 2**(k-1): 2, 4, 8, 16 s
RETRY_STATUS = {503}


class CaseError(RuntimeError):
    pass


def embed_case(client: httpx.Client, case: dict) -> dict:
    """POST one reference case to /embed_ids; retry transient failures; return the parsed body."""
    last = ""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            r = client.post("/embed_ids", json={"ids": [case["ids"]]})
        except httpx.TransportError as e:  # connect errors, resets and timeouts
            last = f"{type(e).__name__}: {e}"
        else:
            if r.status_code == 200:
                body = r.json()
                if not body.get("embeddings") or not body.get("meta"):
                    raise CaseError(f"case {case['name']}: 200 response without embeddings/meta")
                return body
            last = f"HTTP {r.status_code}: {r.text[:200]}"
            if r.status_code not in RETRY_STATUS:
                raise CaseError(f"case {case['name']} (len {len(case['ids'])}): {last}")
        if attempt < MAX_ATTEMPTS:
            time.sleep(BACKOFF_S * 2 ** (attempt - 1))
    raise CaseError(f"case {case['name']} (len {len(case['ids'])}): gave up after {MAX_ATTEMPTS} attempts; last: {last}")


def main() -> int:
    url = sys.argv[1] if len(sys.argv) > 1 else os.environ.get(
        "EG2_URL", "http://127.0.0.1:" + os.environ.get("EG2_PORT", "8030"))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.unlink(missing_ok=True)  # never leave a previous run's verdict behind if this one fails
    refs = torch.load(ROOT / "results/refs/cpu_ref.pt", weights_only=True)
    rows = []
    try:
        with httpx.Client(base_url=url, timeout=REQUEST_TIMEOUT_S) as client:
            for case in refs["cases"]:
                body = embed_case(client, case)
                vec = torch.tensor(body["embeddings"][0])
                rows.append({"name": case["name"], "len": len(case["ids"]), "bucket": body["meta"][0]["bucket"],
                             "cos_fp32": float(vec @ case["fp32"]),
                             "cos_bf16cpu_fp32": float(case["bf16"] @ case["fp32"])})
    except CaseError as e:
        OUT.write_text(json.dumps({"n": len(rows), "pass": False, "error": str(e), "rows": rows}, indent=1))  # nosec B105 - "pass" is a gate result, not a password
        print(f"ACCURACY ERROR {e}")
        return 2
    gate = THRESHOLDS["service_min_cos_vs_fp32"]
    out = {"n": len(rows), "min_cos_service_vs_fp32": min(x["cos_fp32"] for x in rows),
           "min_cos_bf16cpu_vs_fp32": min(x["cos_bf16cpu_fp32"] for x in rows), "gate_min_cos": gate, "rows": rows}
    out["pass"] = out["min_cos_service_vs_fp32"] >= gate
    OUT.write_text(json.dumps(out, indent=1))
    print("ACCURACY", out["n"], out["min_cos_service_vs_fp32"], out["min_cos_bf16cpu_vs_fp32"], "PASS" if out["pass"] else "FAIL")
    return 0 if out["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
