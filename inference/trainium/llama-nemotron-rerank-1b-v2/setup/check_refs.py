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
"""Compare regenerated CPU references with the validated build: bit-identical (hash) or within tolerance.
Exit status 0 = PASS, 1 = FAIL."""
import hashlib
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from quality import metrics  # noqa: E402


def sha256_of_json(value) -> str:
    """Hash of json.dumps(value): Python floats serialize exactly, so equal hashes mean bit-identical values."""
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()


def main() -> int:
    expected = json.loads((ROOT / "config/reference-hashes.json").read_text())
    thresholds = json.loads((ROOT / "config/thresholds.json").read_text())
    failed = False

    cases = json.loads((ROOT / "results/refs/cpu_ref_cases.json").read_text())["cases"]
    token_ids_match = (len(cases) == expected["cpu_ref_cases"]
                       and sha256_of_json([case["ids"] for case in cases]) == expected["cpu_ref_ids_sha256"])
    print(f"  boundary cases: {len(cases)}, token ids {'MATCH' if token_ids_match else 'DIFFER'}")
    if not token_ids_match:
        print("  FAIL: tokenization differs from the validated build (tokenizer/transformers version?)")
        failed = True
    for dtype in ("fp32", "bf16"):
        logits_match = sha256_of_json([case.get(dtype) for case in cases]) == expected[f"cpu_ref_{dtype}_sha256"]
        print(f"  boundary {dtype} logits: " + ("MATCH (bit-identical)" if logits_match else
              "differ (WARN: different CPU/threads/library; tolerance checks below decide)"))

    path_check = json.loads((ROOT / "results/cpu_check.json").read_text())
    print(f"  execution path vs upstream FP32: max abs {path_check['worst']:.2e} "
          f"(gate {thresholds['cpu_path_max_abs_vs_fp32']})")
    if not path_check["pass"]:
        print("  FAIL: execution path differs from upstream FP32")
        failed = True

    for dtype in ("fp32", "bf16"):
        otel_results = json.loads((ROOT / f"results/refs/otel_{dtype}.json").read_text())["results"]
        lengths_match = sha256_of_json([row["lens"] for row in otel_results]) == expected["otel_lens_sha256"]
        scores_hash = sha256_of_json([row["scores"] for row in otel_results])
        scores_match = scores_hash == expected[f"otel_{dtype}_scores_sha256"]
        print(f"  OTel {dtype}: token lengths {'MATCH' if lengths_match else 'DIFFER'}, "
              f"scores {'MATCH' if scores_match else 'differ (WARN)'}")
        if not lengths_match:
            print("  FAIL: OTel tokenization differs")
            failed = True

    fp32_rows = json.loads((ROOT / "results/refs/otel_fp32.json").read_text())["results"]
    ndcg10 = metrics([row["scores"] for row in fp32_rows])["ndcg@10"]
    ndcg_delta = abs(ndcg10 - expected["otel_fp32_ndcg10"])
    print(f"  OTel FP32 NDCG@10 {ndcg10:.6f} (validated {expected['otel_fp32_ndcg10']:.6f})")
    if ndcg_delta > thresholds["fp32_ref_ndcg10_tolerance"]:
        print("  FAIL: FP32 reference quality differs from the validated build")
        failed = True

    print("STEP 04:", "FAIL" if failed else "PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
