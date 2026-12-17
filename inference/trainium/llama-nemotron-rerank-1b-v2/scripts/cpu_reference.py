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
"""Phase 2: frozen FP32 CPU reference and BF16 CPU noise floor from the *upstream* model.

Upstream reference = the checkpoint's LlamaBidirectionalForSequenceClassification (eager attention)
run on each unpadded (query, document) pair; output = raw logit (model card semantics).
Cases: fixed text pairs (multilingual, empty, relevant/irrelevant) and synthetic pairs at every bucket
boundary n-1 / n / n+1 (built exactly like tokenizer truncation: keep the trailing special tokens).
Saved content-addressed: sha256 over weights hash + case ids + dtype list. Output: --out (JSON with every
case incl. token ids; read by the checks) and a readable summary without ids next to it (*.summary.json).
"""
import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import nrr_neuron as nr  # noqa: E402

PAIRS = [
    ("What is the capital of France?", "Paris is the capital of France."),
    ("What is the capital of France?", "Bananas contain potassium."),
    ("How do I reset my password?", "Choose Forgot password and follow the emailed reset link."),
    ("How do I reset my password?", "To change the font, open display preferences."),
    ("Qual é a capital do Brasil?", "Brasília é a capital do Brasil."),
    ("日本の首都は？", "日本の首都は東京です。"),
    ("What makes plants grow?", "Plants need water, sunlight, nutrients, and suitable temperatures."),
    ("What makes plants grow?", "The train departed from platform seven."),
    ("", ""),
    ("How does tail sampling work in the OpenTelemetry Collector?",
     "The tail sampling processor buffers all spans of a trace and decides, after the trace is complete, "
     "whether to keep it based on policies such as latency, status code or attributes."),
    ("python function to merge two sorted lists",
     "def merge(a, b):\n    out = []\n    i = j = 0\n    while i < len(a) and j < len(b):\n"
     "        if a[i] <= b[j]: out.append(a[i]); i += 1\n        else: out.append(b[j]); j += 1\n"
     "    return out + a[i:] + b[j:]"),
]
FILLER = ("Collector receivers process traces and export telemetry across services. "
          "Sampling decisions are made at the tail after spans are buffered in memory. ")
LENGTHS = [127, 128, 129, 255, 256, 257, 511, 512, 513, 1023, 1024, 1025, 2047, 2048, 2049,
           4095, 4096, 4097, 8191, 8192]


FILLER_REPEATS = 900  # long enough to truncate to every length in LENGTHS (up to 8192 tokens)


def make_cases(tokenizer):
    cases = [{"name": f"pair-{index}", "query": query, "document": document,
              "ids": tokenizer(nr.prompt(query, document))["input_ids"]}
             for index, (query, document) in enumerate(PAIRS)]
    long_ids = tokenizer(nr.prompt("How is telemetry sampled in a collector?", FILLER * FILLER_REPEATS))["input_ids"]
    probe_ids = tokenizer("x")["input_ids"]
    tail = 1 if probe_ids[-1] in tokenizer.all_special_ids else 0  # trailing special tokens kept by truncation
    for length in LENGTHS:
        ids = long_ids[: length - tail] + (long_ids[-tail:] if tail else [])
        if len(ids) != length:
            raise RuntimeError(f"boundary case len-{length}: built {len(ids)} tokens (filler too short?)")
        cases.append({"name": f"len-{length}", "ids": ids})
    return cases


def upstream_logit(model, ids):
    input_ids = torch.tensor([ids])
    with torch.inference_mode():
        return float(model(input_ids=input_ids, attention_mask=torch.ones_like(input_ids)).logits.float()[0, 0])


HASH_CHUNK_BYTES = 1 << 24  # 16 MiB


def weights_hash(checkpoint_dir):
    digest = hashlib.sha256()
    for weights_file in sorted(checkpoint_dir.glob("*.safetensors")):
        with open(weights_file, "rb") as handle:
            for chunk in iter(lambda: handle.read(HASH_CHUNK_BYTES), b""):
                digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--dtypes", default="fp32,bf16")
    parser.add_argument("--bf16-max-len", type=int, default=8192)
    args = parser.parse_args()
    torch.set_num_threads(int(os.environ.get("REF_THREADS", os.cpu_count())))
    checkpoint_dir = nr.snapshot_dir()
    tokenizer = nr.load_tokenizer(checkpoint_dir)
    cases = make_cases(tokenizer)
    meta = {"model": nr.MODEL_ID, "revision": nr.REVISION, "weights_sha256": weights_hash(checkpoint_dir),
            "torch": str(torch.__version__), "threads": torch.get_num_threads(),
            "bos": tokenizer.bos_token_id, "eos": tokenizer.eos_token_id,
            "special_tail_example": tokenizer("x")["input_ids"]}
    for dtype_name in args.dtypes.split(","):
        dtype = {"fp32": torch.float32, "bf16": torch.bfloat16}[dtype_name]
        model = nr.build_upstream(checkpoint_dir, dtype)
        t0 = time.time()
        for case in cases:
            if dtype_name == "bf16" and len(case["ids"]) > args.bf16_max_len:
                continue
            t1 = time.time()
            case[dtype_name] = upstream_logit(model, case["ids"])
            print(f"{dtype_name} {case['name']:10s} len={len(case['ids']):5d} logit={case[dtype_name]: .6f} "
                  f"{time.time() - t1:.1f}s", flush=True)
        meta[f"{dtype_name}_seconds"] = round(time.time() - t0, 1)
        del model
    content_key = json.dumps([meta["weights_sha256"], [case["ids"] for case in cases], args.dtypes])
    meta["content_sha256"] = hashlib.sha256(content_key.encode()).hexdigest()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"meta": meta, "cases": cases}, ensure_ascii=False))
    args.out.with_suffix(".summary.json").write_text(json.dumps(
        {"meta": meta, "cases": [{key: value for key, value in case.items() if key != "ids"} | {"len": len(case["ids"])}
                                 for case in cases]}, indent=1, ensure_ascii=False))
    print("DONE", meta["content_sha256"], flush=True)


if __name__ == "__main__":
    main()
