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
"""Compare regenerated CPU references with the validated build: bit-identical (hash) or within tolerance."""
import hashlib
import json
import sys
from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parents[1]
want = json.loads((ROOT / "config/reference-hashes.json").read_text())
thr = json.loads((ROOT / "config/thresholds.json").read_text())
fail = False
r = torch.load(ROOT / "results/refs/cpu_ref.pt", weights_only=True)
rep = json.loads((ROOT / "results/refs/cpu_ref.json").read_text())
match = r["sha256"] == want["cpu_ref_payload_sha256"]
print(f"  boundary refs: {len(r['cases'])} cases, sha256 {'MATCH' if match else 'differs'}; execution path max-abs "
      f"{max(rep['worst_path_dense'], rep['worst_path_band']):.2e}; BF16 floor min cos {rep['min_cos_bf16_vs_fp32']:.6f}")
if max(rep["worst_path_dense"], rep["worst_path_band"]) > thr["cpu_path_max_abs_vs_fp32"]:
    print("  FAIL: execution path differs from upstream FP32"); fail = True
elif not match:
    print("  WARN: not bit-identical to the validated host (different CPU / threads); tolerance check passed")
q = torch.load(ROOT / "results/refs/quality_ref.pt", weights_only=True)
for k in ("fp32", "bf16"):
    h = hashlib.sha256(q[k].numpy().tobytes()).hexdigest()
    print(f"  retrieval {k} refs: {tuple(q[k].shape)}, sha256 {'MATCH' if h == want[f'quality_{k}_sha256'] else 'differs (WARN)'}")
cpu = json.loads((ROOT / "results/quality/cpu_only.json").read_text())
print(f"  FP32 CPU nDCG@10 {cpu['fp32_cpu']['ndcg@10']:.6f} (validated 0.931041), BF16 CPU {cpu['bf16_cpu']['ndcg@10']:.6f}")
if abs(cpu["fp32_cpu"]["ndcg@10"] - 0.9310407580795739) > 1e-6:
    print("  FAIL: FP32 retrieval quality differs from the validated reference"); fail = True
print("STEP 04:", "FAIL" if fail else "PASS")
sys.exit(1 if fail else 0)
