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
set -eu
EG2_ROOT=$(cd "$(dirname "$0")/.." && pwd); export EG2_ROOT
. "$EG2_ROOT/config/env.sh"
cd "$EG2_ROOT"
mkdir -p results/refs results/unit data logs
NICE="nice -n 10"
echo "[1/4] retrieval set from the pinned dataset"
HF_HUB_OFFLINE=0 $PY setup/build_retrieval_set.py
echo "[2/4] boundary-case references (FP32 + BF16 upstream HF, execution-path equivalence)"
if [ ! -f results/refs/cpu_ref.pt ]; then $NICE $PY -u scripts/cpu_reference.py --out results/refs/cpu_ref.pt | tail -2; fi
echo "[3/4] retrieval-text references (FP32 + BF16, 1445 texts)"
if [ ! -f results/refs/quality_ref.pt ]; then $NICE $PY -u scripts/quality.py --out results/quality/cpu_only.json > logs/quality_ref.log 2>&1; fi
echo "[4/4] compare with the validated build"
$PY setup/check_refs.py
