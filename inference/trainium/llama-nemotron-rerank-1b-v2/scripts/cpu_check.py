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
"""L0/L1/L3 on CPU in FP32: the Neuron execution path vs the frozen upstream FP32 reference.

Checks (all FP32, CPU):
  * single pair, right-padded to its bucket, dense key-range attention        (padding, RoPE tables, pooling)
  * packed groups of pairs in one call, dense attention                        (segment isolation, position reset)
  * same with nkilib's PyTorch reference of attention_cte in place of the kernel (NKI call path: layouts,
    GQA batch mapping, bound_min/bound_max semantics)
Gate: max |logit - fp32 ref| <= 1e-3 (logits are O(10); FP32 summation-order noise is ~1e-5).
"""
import argparse
import json
import os
import sys
from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import nrr_neuron as nr  # noqa: E402

GROUPS = {
    "all-text-pairs": [f"pair-{i}" for i in range(11)],
    "boundary-127+129+pairs": ["len-127", "len-129", "pair-0", "pair-1", "pair-8"],
    "1023+1025=2048": ["len-1023", "len-1025"],
    "255+257+511+1025": ["len-255", "len-257", "len-511", "len-1025"],
    "4095+4097=8192": ["len-4095", "len-4097"],
}


class RefKernel:
    def __getitem__(self, grid):
        from nkilib.core.attention.attention_cte_torch import attention_cte_torch_ref

        def call(q, k, v, **kw):
            out = attention_cte_torch_ref(q.float(), k.float(), v.float(), **kw)
            if isinstance(out, dict):
                out = out.get("out", next(iter(out.values())))
            return (out[0] if isinstance(out, tuple) else out).to(q.dtype)
        return call


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--refs", type=Path, default=ROOT / "results/refs/cpu_ref_cases.json")
    parser.add_argument("--singles", default="pair-0,pair-5,pair-8,len-127,len-129,len-513,len-2049,len-8192")
    parser.add_argument("--impls", default="nrr_dense,nrr_nki")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    gate = json.loads((ROOT / "config/thresholds.json").read_text())["cpu_path_max_abs_vs_fp32"]
    torch.set_num_threads(int(os.environ.get("REF_THREADS", os.cpu_count())))
    nr._NKI["attn"] = RefKernel()
    refs = {case["name"]: case for case in json.loads(args.refs.read_text())["cases"]}
    impls = args.impls.split(",")
    # the shared served-model recipe, eager on CPU in FP32 (the attention implementation is switched per run)
    model = nr.build_reranker(impls[0], device="cpu", dtype=torch.float32, compile_graph=False)
    rows = []

    def run(label, case_names, impl):
        id_lists = [refs[case_name]["ids"] for case_name in case_names]
        bucket = nr.bucket_for(sum(len(ids) for ids in id_lists))
        model.backbone.config._attn_implementation = impl
        with torch.inference_mode():
            logits = model(torch.from_numpy(nr.pack_ids(id_lists, bucket)))
        got = logits[: len(case_names)].tolist()
        expected = [refs[case_name]["fp32"] for case_name in case_names]
        max_error = max(abs(value - ref) for value, ref in zip(got, expected))
        unused_slots = float(logits[len(case_names):].abs().max()) if len(case_names) < nr.MAX_SEGS else 0.0
        row = {"check": label, "impl": impl, "bucket": bucket, "pairs": case_names, "max_abs_vs_fp32": max_error,
               "unused_slots_max_abs": unused_slots, "got": got, "fp32": expected}
        rows.append(row)
        print(json.dumps({key: value for key, value in row.items() if key not in ("got", "fp32")}), flush=True)

    for impl in impls:
        for case_name in args.singles.split(","):
            run("single", [case_name], impl)
        for group, case_names in GROUPS.items():
            run(f"packed:{group}", case_names, impl)
    worst = max(row["max_abs_vs_fp32"] for row in rows)
    passed = worst <= gate and all(row["unused_slots_max_abs"] == 0.0 for row in rows)
    report = {"gate_max_abs": gate, "worst": worst, "pass": passed, "rows": rows}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=1))
    print("WORST", worst, "PASS" if passed else "FAIL", flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
