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
# Step 4 - CPU references (no accelerator use), then compare with the validated build:
#   a) 31 boundary/fixed cases: upstream model FP32 + BF16 logits
#   b) execution-path equivalence: packed path vs upstream FP32 on CPU
#   c) OTel quality set (100 queries x 6 docs): upstream FP32 + BF16 logits
# Measured: 27-29 min for all of step 04 on 12 vCPU.
# Thread counts are fixed (config/thresholds.json) so the results can be bit-identical to the validated host.
# Resumable: finished parts are kept (delete results/refs to redo).
set -eu
NRR_ROOT=$(cd "$(dirname "$0")/.." && pwd); export NRR_ROOT
. "$NRR_ROOT/config/env.sh"
cd "$NRR_ROOT"
mkdir -p results/refs logs
NICE="nice -n 10"   # CPU references run at low priority so a co-located service keeps its latency
thr() {             # thread count of a reference step, from config/thresholds.json
  python3 -c "import json; print(json.load(open('config/thresholds.json'))['ref_threads']['$1'])"
}
python3 - <<'PYEOF'
import hashlib, json
quality_data = json.load(open("config/sources.json"))["quality_data"]
digest = hashlib.sha256(open(quality_data["file"], "rb").read()).hexdigest()
assert digest == quality_data["sha256"], f"quality data sha256 {digest} != {quality_data['sha256']}"
print("  quality data sha256 OK")
PYEOF
echo "[1/4] boundary-case references (FP32 + BF16, upstream model code)"
if [ ! -f results/refs/cpu_ref_cases.json ]; then
  REF_THREADS=$(thr cpu_reference) $NICE $PY -u scripts/cpu_reference.py --out results/refs/cpu_ref_cases.json \
    > logs/cpu_reference.log 2>&1
fi
echo "[2/4] execution-path equivalence on CPU (FP32)"
if [ ! -f results/cpu_check.json ]; then
  REF_THREADS=$(thr cpu_reference) $NICE $PY -u scripts/cpu_check.py --out results/cpu_check.json \
    > logs/cpu_check.log 2>&1
fi
echo "[3/4] OTel quality references (FP32, BF16)"
for dtype in fp32 bf16; do
  if [ ! -f results/refs/otel_$dtype.json ]; then
    REF_THREADS=$(thr otel_$dtype) $NICE $PY -u scripts/quality.py reference --dtype $dtype \
      > logs/otel_$dtype.log 2>&1
  fi
done
echo "[4/4] compare with the validated build"
$PY setup/check_refs.py
