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
"""Endpoint smoke test after every deploy/restart: health, rerank (ordering), score, score_ids, error cases.
Exit status 0 = all checks pass, 1 = any check failed or the service could not be reached."""
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from nrr_constants import BOS_ID, MAX_LEN as MAX_TOKENS  # noqa: E402  (dependency-free constants module)

FRANCE_FP32_LOGIT = 17.41       # upstream FP32 CPU logit of case pair-0 (results/refs/cpu_ref_cases.json)
SCORE_TOLERANCE = 1.0           # smoke-level tolerance; the precise per-case gate is service_l3.py
OVERLONG_DOCUMENT = "word " * 20000  # ~20k tokens, far above MAX_TOKENS
PROBE_IDS = [[BOS_ID, 1000, 1001], [BOS_ID, 2000]]  # two tiny pre-tokenized pairs (ordinary vocabulary ids)


def main(url: str) -> int:
    fails = []
    with httpx.Client(base_url=url, timeout=120) as client:
        health_response = client.get("/health")
        print("health", health_response.status_code, health_response.text[:300])
        if health_response.status_code != 200:
            fails.append("health")

        rerank_response = client.post("/rerank", json={
            "query": "What is the capital of France?",
            "documents": ["Bananas contain potassium.", "Paris is the capital of France.",
                          {"text": "France is a country in Europe."}],
            "return_documents": True, "debug": True})
        print("rerank", rerank_response.status_code, rerank_response.text[:600])
        if rerank_response.status_code != 200 or rerank_response.json()["results"][0]["index"] != 1:
            fails.append("rerank-order")

        top_n_response = client.post("/v1/rerank", json={"query": "q", "documents": ["a", "b"], "top_n": 1})
        if top_n_response.status_code != 200 or len(top_n_response.json()["results"]) != 1:
            fails.append("v1-top_n")

        score_response = client.post("/score", json={
            "pairs": [["What is the capital of France?", "Paris is the capital of France."]]})
        print("score", score_response.status_code, score_response.text)
        if (score_response.status_code != 200
                or abs(score_response.json()["scores"][0] - FRANCE_FP32_LOGIT) > SCORE_TOLERANCE):
            fails.append("score-value")

        score_ids_response = client.post("/score_ids", json={"ids": PROBE_IDS})
        if score_ids_response.status_code != 200 or len(score_ids_response.json()["scores"]) != len(PROBE_IDS):
            fails.append("score_ids")

        for name, body, path in [("empty-docs", {"query": "q", "documents": []}, "/rerank"),
                                 ("bad-type", {"query": "q", "documents": [1]}, "/rerank"),
                                 ("too-long", {"query": "q", "documents": [OVERLONG_DOCUMENT], "truncate": False},
                                  "/rerank"),
                                 ("bad-pairs", {"pairs": [["only-one"]]}, "/score")]:
            error_response = client.post(path, json=body)
            print(name, error_response.status_code)
            if error_response.status_code != 400:
                fails.append(name)

        truncate_response = client.post("/rerank", json={"query": "q", "documents": [OVERLONG_DOCUMENT], "debug": True})
        if truncate_response.status_code != 200 or truncate_response.json()["meta"]["lengths"][0] != MAX_TOKENS:
            fails.append("truncate-8192")
    print("SMOKE", "PASS" if not fails else f"FAIL {fails}")
    return 1 if fails else 0


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8002"
    try:
        sys.exit(main(target))
    except (httpx.HTTPError, ValueError) as e:  # service down / bad JSON is a failed smoke test, not a crash
        print(f"SMOKE FAIL service unreachable or bad response at {target}: {e!r}")
        sys.exit(1)
