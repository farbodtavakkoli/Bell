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
set -u
EG2_ROOT=$(cd "$(dirname "$0")/.." && pwd); export EG2_ROOT
. "$EG2_ROOT/config/env.sh"
cd "$EG2_ROOT"
mkdir -p results/validation results/http results/quality logs
fail=0
echo "[1/3] smoke"; out=$($PY scripts/smoke.py 2>&1); rc=$?; echo "$out" | grep -E "FAIL|SMOKE"; [ $rc = 0 ] || fail=1
echo "[2/3] accuracy vs FP32 CPU references"; $PY scripts/accuracy_check.py | tail -1
$PY -c "import json,sys;sys.exit(0 if json.load(open('results/validation/accuracy.json'))['pass'] else 1)" || fail=1
echo "[3/3] latency"
$PY scripts/http_bench.py --lengths 128,8192 --iters 50 --conc 4 --conc-lengths 128 --out results/http/smoke.json | grep -E "ids|conc"
$PY - <<'PYEOF' || fail=1
import json, sys
r = json.load(open("results/http/smoke.json")); b = json.load(open("config/latency-baseline.json"))
slack = json.load(open("config/thresholds.json"))["smoke_latency_p95_slack"]; ok = True
for L in ("128", "8192"):
    p95, tgt = r["serial_ids"][L]["p95"], b["target_p95_ms"][L]
    good = p95 <= tgt * slack; ok &= good
    print(f"  {L:>5} tokens p95 {p95:.2f} ms  target {tgt} ms (x{slack})  {'OK' if good else 'SLOW'}")
sys.exit(0 if ok else 1)
PYEOF
if [ "${1:-}" = "--full" ]; then
  echo "[full] retrieval quality"; $PY scripts/quality.py --url "$EG2_URL" --out results/quality/service.json > logs/quality_service.log 2>&1
  $PY -c "import json,sys;g=json.load(open('results/quality/service.json'))['gate'];print('  ',g);sys.exit(0 if g['pass'] else 1)" || fail=1
  echo "[full] latency + concurrency"; $PY scripts/http_bench.py --out results/http/full.json
fi
[ $fail = 0 ] && echo "STEP 06: PASS" || echo "STEP 06: FAIL"
exit $fail
