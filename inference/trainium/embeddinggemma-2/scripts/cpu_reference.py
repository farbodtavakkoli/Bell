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
"""Frozen FP32 CPU reference, BF16 CPU noise floor, and CPU equivalence of the
Neuron execution path (bucketed padding, in-graph masks, banded sliding attention, precomputed RoPE).

Upstream reference = HF EmbeddingGemma2TextModel (eager attention) on the unpadded sequence, then
sentence-transformers mean pooling + L2 normalize.
"""
import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import eg2_neuron as eg  # noqa: E402
from transformers import AutoTokenizer  # noqa: E402

TEXTS = [
    "task: search result | query: How do I configure the OpenTelemetry Collector?",
    "title: none | text: Configure Collector receivers, processors, exporters, and service pipelines.",
    "task: search result | query: トレースが欠落する理由は？",
    "task: search result | query: ¿Cómo configurar el colector?",
    "",
    "task: code retrieval | query: python function to merge two sorted lists",
    "title: merge.py | text: def merge(a, b):\n    out = []\n    i = j = 0\n    while i < len(a) and j < len(b):\n"
    "        if a[i] <= b[j]: out.append(a[i]); i += 1\n        else: out.append(b[j]); j += 1\n    return out + a[i:] + b[j:]",
    "task: sentence similarity | query: The cat sat on the mat.",
]
FILLER = ("Collector receivers process traces and export telemetry across services. "
          "Sampling decisions are made at the tail after spans are buffered in memory. ")


def make_cases(tok, lengths):
    cases = [{"name": f"text-{i}", "ids": tok(t)["input_ids"]} for i, t in enumerate(TEXTS)]
    pattern = tok("title: none | text: " + FILLER * 4, add_special_tokens=False)["input_ids"]
    for L in lengths:
        body = (pattern * (L // len(pattern) + 1))[: L - 2]
        cases.append({"name": f"len-{L}", "ids": [tok.bos_token_id] + body + [tok.eos_token_id]})
    return cases


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--lengths", default="2,127,128,129,255,256,511,512,513,1023,1024,1025,1500,2047,2048,"
                                         "2049,3000,4095,4096,4097,6000,8191,8192")
    ap.add_argument("--threads", type=int, default=eg.CPU_THREADS)
    args = ap.parse_args()
    torch.set_num_threads(args.threads)
    ckpt = eg.snapshot_dir()
    tok = AutoTokenizer.from_pretrained(ckpt, local_files_only=True)  # nosec B615 - local snapshot only (local_files_only=True); no Hub download or revision lookup
    cases = make_cases(tok, [int(x) for x in args.lengths.split(",")])
    report = {"cases": []}
    refs = {}
    for dtype, label in [(torch.float32, "fp32"), (torch.bfloat16, "bf16")]:
        model = eg.build_upstream(ckpt, dtype)
        t0 = time.time()
        for case in cases:
            refs.setdefault(case["name"], {})[label] = eg.upstream_embed(model, case["ids"]).clone()
        print(f"upstream {label}: {time.time() - t0:.1f}s", flush=True)
        if label == "fp32":
            # The Neuron execution path, run on CPU in FP32, must match upstream FP32
            tables = eg.rope_tables(model.config, eg.BUCKETS[-1], torch.float32)
            model.config._attn_implementation = "neuron_band"
            emb = eg.Embedder(model).eval()
            for case in cases:
                for banded in (False, True):
                    emb.banded = banded
                    vec = eg.embed_bucketed(emb, tables, case["ids"])
                    refs[case["name"]][f"path_fp32_{'band' if banded else 'dense'}"] = vec.clone()
            print(f"neuron path fp32 done: {time.time() - t0:.1f}s", flush=True)
        del model
    for case in cases:
        r = refs[case["name"]]
        row = {"name": case["name"], "len": len(case["ids"]), "bucket": eg.bucket_for(len(case["ids"])),
               "cos_bf16_vs_fp32": float(torch.dot(r["bf16"], r["fp32"])),
               "maxabs_path_dense": float((r["path_fp32_dense"] - r["fp32"]).abs().max()),
               "maxabs_path_band": float((r["path_fp32_band"] - r["fp32"]).abs().max())}
        report["cases"].append(row)
        print(json.dumps(row), flush=True)
    payload = {"model": eg.MODEL_ID, "revision": eg.REVISION,
               "cases": [{"name": case["name"], "ids": case["ids"],
                          "fp32": refs[case["name"]]["fp32"], "bf16": refs[case["name"]]["bf16"]} for case in cases]}
    h = hashlib.sha256()
    for case in payload["cases"]:
        h.update(json.dumps(case["ids"]).encode())
        h.update(case["fp32"].numpy().tobytes())
    payload["sha256"] = h.hexdigest()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    torch.save(payload, args.out)
    report["sha256"] = payload["sha256"]
    report["worst_path_dense"] = max(r["maxabs_path_dense"] for r in report["cases"])
    report["worst_path_band"] = max(r["maxabs_path_band"] for r in report["cases"])
    report["min_cos_bf16_vs_fp32"] = min(r["cos_bf16_vs_fp32"] for r in report["cases"])
    args.out.with_suffix(".json").write_text(json.dumps(report, indent=1))
    print("SUMMARY", json.dumps({k: v for k, v in report.items() if k != "cases"}))


if __name__ == "__main__":
    main()
