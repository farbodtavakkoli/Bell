#!/bin/sh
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
# Smoke test against the running service: one text decision, the four frozen reference cases (logits vs FP32
# CPU), and a short latency run at 128 and 4096 tokens. Exits non-zero if any check fails or a request fails.
# Usage: sh setup/06_smoke_test.sh
DECIDER_HOME=$(cd "$(dirname "$0")/.." && pwd); export DECIDER_HOME
. "$DECIDER_HOME/config/env.sh"; . "$DECIDER_HOME/config/serving.env"
URL=http://$DECIDER_HOST:$DECIDER_PORT
DECIDER_URL=$URL python - <<'EOF'
import json, os, sys
sys.path.insert(0, os.path.join(os.environ["DECIDER_HOME"], "src"))
from decider_tn.bench_items import REFS, padded_item
from decider_tn.service_client import ServiceError, post, summarize

WARMUP, ITERS = 5, 30
LOGIT_TOLERANCE = 0.1  # max |logit - FP32 CPU|; BF16 noise is ~0.01-0.03


def argmax(values):
    return max(range(len(values)), key=values.__getitem__)


DECISION = {"questions": [{"state": "I was charged twice this month.", "instructions": "Route this support request.",
                           "options": {"billing": "Payments, refunds, invoices",
                                       "access": "Password or login problems"}}]}

try:
    # 1. One text decision through the public API: a valid, normalized answer.
    body, _ = post("/v1/decide", DECISION)
    decision = body["decisions"][0]
    print(json.dumps(body))
    decision_ok = (decision["selected"] in DECISION["questions"][0]["options"]
                   and abs(sum(decision["probabilities"]) - 1) < 1e-5)
    print(f"decision: selected={decision['selected']!r}, valid={decision_ok}")
    # 2. Frozen reference cases vs FP32 CPU logits.
    cases = json.loads((REFS / "reference-cases.json").read_text())
    items = [{"ids": c["ids"], "option_indices": c["option_indices"]} for c in cases]
    body, _ = post("/v1/score_ids", {"items": items})
    worst, ok = 0.0, True
    for case, decision in zip(cases, body["decisions"], strict=True):
        got = decision["logits"]  # temperature-scaled by the service, same scale as the FP32 references
        worst = max(worst, max(abs(a - b) for a, b in zip(got, case["logits"])))
        ok &= argmax(got) == argmax(case["logits"])
    print(f"reference cases: selections agree={ok}, max |logit - FP32 CPU| = {worst:.4f} (BF16 floor is ~0.01-0.03)")
    for bucket in (128, 4096):
        ids, opt = padded_item(bucket)
        item = {"items": [{"ids": ids, "option_indices": opt}]}
        for _ in range(WARMUP):
            post("/v1/score_ids", item)
        stats = summarize([post("/v1/score_ids", item, retries=0)[1] for _ in range(ITERS)])
        print(f"bucket {bucket}: HTTP mean {stats['mean']:.1f} ms, p95 {stats['p95']:.1f} ms "
              f"({ITERS} requests after {WARMUP} warmups)")
except ServiceError as e:
    sys.exit(f"smoke test failed: {e}")
sys.exit(0 if decision_ok and ok and worst < LOGIT_TOLERANCE else 1)
EOF
