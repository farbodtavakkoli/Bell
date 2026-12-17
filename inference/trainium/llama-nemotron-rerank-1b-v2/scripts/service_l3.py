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
"""L3 through the deployed service: every frozen reference case (single pairs incl. n-1/n/n+1 at every
bucket) and packed groups via /score_ids, compared with the upstream FP32 and BF16 CPU logits.

Exit status 0 = PASS, 1 = any check failed or the service was unreachable / returned a bad response.
Gate (vllm-neuron style three-way, thresholds in config/thresholds.json):
  |service - fp32| <= max(l3_abs_floor, l3_bf16_floor_multiplier x |bf16_cpu - fp32|) per pair,
  plus sign agreement where |fp32| > SIGN_CHECK_MIN_ABS. Logits are O(10); the BF16 CPU floor is ~0.05-0.3.
"""
import argparse
import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from cpu_check import GROUPS  # noqa: E402

SIGN_CHECK_MIN_ABS = 1.0      # only logits clearly away from 0 must keep their sign
FALLBACK_BF16_FLOOR = 0.1     # used if a case has no BF16 CPU reference


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8002")
    parser.add_argument("--refs", type=Path, default=ROOT / "results/refs/cpu_ref_cases.json")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    thresholds = json.loads((ROOT / "config/thresholds.json").read_text())
    refs = {case["name"]: case for case in json.loads(args.refs.read_text())["cases"]}
    rows, failed_rows = [], []
    with httpx.Client(base_url=args.url, timeout=300) as client:
        # one request per case, one per packed group, and finally all cases in one request
        requests = [[case_name] for case_name in refs] + list(GROUPS.values()) + [list(refs)]
        for case_names in requests:
            response = client.post("/score_ids", json={"ids": [refs[case_name]["ids"] for case_name in case_names]})
            response.raise_for_status()
            scores = response.json()["scores"]
            for case_name, score in zip(case_names, scores):
                case = refs[case_name]
                fp32, bf16 = case["fp32"], case.get("bf16")
                bf16_floor = abs(bf16 - fp32) if bf16 is not None else FALLBACK_BF16_FLOOR
                tolerance = max(thresholds["l3_abs_floor"], thresholds["l3_bf16_floor_multiplier"] * bf16_floor)
                error = abs(score - fp32)
                passed = error <= tolerance and (abs(fp32) <= SIGN_CHECK_MIN_ABS or (score > 0) == (fp32 > 0))
                row = {"request_pairs": len(case_names), "pair": case_name, "len": len(case["ids"]), "service": score,
                       "fp32": fp32, "bf16_cpu": bf16, "err_vs_fp32": error, "bf16_floor": bf16_floor,
                       "tol": tolerance, "pass": passed}
                rows.append(row)
                if not passed:
                    failed_rows.append(row)
    worst = max(rows, key=lambda row: row["err_vs_fp32"])
    report = {"checks": len(rows), "fails": len(failed_rows), "worst": worst,
              "max_err_single": max(row["err_vs_fp32"] for row in rows if row["request_pairs"] == 1),
              "max_err_packed": max(row["err_vs_fp32"] for row in rows if row["request_pairs"] > 1),
              "max_bf16_floor": max(row["bf16_floor"] for row in rows), "rows": rows}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=1))
    for row in rows[: len(refs)]:
        bf16_text = "None" if row["bf16_cpu"] is None else f"{row['bf16_cpu']:.4f}"
        print(f"{row['pair']:10s} len={row['len']:5d} svc={row['service']: .4f} fp32={row['fp32']: .4f} "
              f"bf16cpu={bf16_text} err={row['err_vs_fp32']:.4f}")
    print(json.dumps({key: value for key, value in report.items() if key != "rows"}))
    print("L3", "PASS" if not failed_rows else f"FAIL {[row['pair'] for row in failed_rows]}")
    return 1 if failed_rows else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (httpx.HTTPError, ValueError) as e:  # unreachable service / bad JSON = failed gate, never a silent pass
        print(f"L3 FAIL service unreachable or bad response: {e!r}")
        sys.exit(1)
