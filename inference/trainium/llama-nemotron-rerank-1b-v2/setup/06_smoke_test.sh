#!/bin/bash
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
# Step 6 - verify the running service. Exit code = verdict. ~1 min; --full adds OTel quality through the
# service and the full latency benchmark (~3 min total).
#   1. endpoint smoke test   2. 31 cases + packed groups vs FP32/BF16 CPU references (86 checks; needs step 04)
#   3. latency p95 (single 128 / 8192 tokens; 1 x 4 x 128, 1 x 32 x 128, 1 x 32 x 512) vs config/latency-baseline.json
# Every script's own exit status is checked (pipefail), and result files are removed before each run so a
# failed or crashed run can never be judged against results from an earlier run.
set -u -o pipefail
NRR_ROOT=$(cd "$(dirname "$0")/.." && pwd); export NRR_ROOT
. "$NRR_ROOT/config/env.sh"
cd "$NRR_ROOT"
mkdir -p results logs
rm -f results/service_l3.json results/http_smoke.json results/otel_service.json results/quality.json \
  results/http_bench.json
fail=0
full=0; [ "${1:-}" = "--full" ] && full=1
refs_ready=1
for ref in results/refs/cpu_ref_cases.json results/refs/otel_fp32.json results/refs/otel_bf16.json; do
  [ -f "$ref" ] || refs_ready=0
done
if [ $refs_ready = 0 ]; then
  echo "FAIL: CPU references missing (results/refs/); run step 04 first: bash setup/04_prepare_refs.sh"
  echo "STEP 06: FAIL"; exit 1
fi
echo "[1/3] smoke"
smoke_out=$("$PY" scripts/smoke.py "$NRR_URL" 2>&1); smoke_rc=$?
echo "$smoke_out" | grep -E "SMOKE"
[ $smoke_rc = 0 ] || { echo "$smoke_out" | tail -20; fail=1; }
echo "[2/3] accuracy vs CPU references"
"$PY" scripts/service_l3.py --url "$NRR_URL" --out results/service_l3.json | tail -1 || fail=1
echo "[3/3] latency"
if "$PY" scripts/http_bench.py --url "$NRR_URL" --lengths 128,8192 --n-docs 4,32 --doc-lens 128,512 --iters 50 \
     --skip text,rerank-text,conc --out results/http_smoke.json | grep -E "single|1xN"; then
  "$PY" - <<'PYEOF' || fail=1
import json, sys
bench = json.load(open("results/http_smoke.json")); baseline = json.load(open("config/latency-baseline.json"))
slack = json.load(open("config/thresholds.json"))["smoke_latency_p95_slack"]; all_ok = True
measured = {"single_128": bench["single"]["128"]["p95"], "single_8192": bench["single"]["8192"]["p95"],
            "1x4x128": bench["1xN"]["4x128"]["p95"], "1x32x128": bench["1xN"]["32x128"]["p95"],
            "1x32x512": bench["1xN"]["32x512"]["p95"]}
for workload, p95 in measured.items():
    target = baseline["target_p95_ms"][workload]; within = p95 <= target * slack; all_ok &= within
    print(f"  {workload:12s} p95 {p95:8.2f} ms  target {target} (validated {baseline['validated_p95_ms'][workload]}; "
          f"fail above x{slack})  {'OK' if within else 'SLOW'}")
sys.exit(0 if all_ok else 1)
PYEOF
else
  echo "  FAIL: latency benchmark did not complete"; fail=1
fi
if [ $full = 1 ]; then
  echo "[full] OTel quality through the service"
  { "$PY" scripts/quality.py service --url "$NRR_URL" \
      && "$PY" scripts/quality.py compare > logs/quality_compare.log; } \
    && grep QUALITY logs/quality_compare.log || { echo "  FAIL: quality (see logs/quality_compare.log)"; fail=1; }
  echo "[full] latency benchmark (all workloads)"
  "$PY" scripts/http_bench.py --url "$NRR_URL" --out results/http_bench.json | grep -E "single|1xN|text|conc" \
    || { echo "  FAIL: full benchmark"; fail=1; }
fi
[ $fail = 0 ] && echo "STEP 06: PASS" || echo "STEP 06: FAIL"
exit $fail
