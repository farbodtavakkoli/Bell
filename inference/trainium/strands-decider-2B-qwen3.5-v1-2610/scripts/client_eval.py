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
"""HTTP client: quality gates and latency benchmarks against the running service (stdlib only).

  python scripts/client_eval.py quality --out results/http-quality.json
  python scripts/client_eval.py bench   --out results/http-bench.json

On a failed request the run stops, writes {"passed": false, "error": ..., "partial": ...} to --out and exits 1.
"""
import argparse
import collections
import json
import math
import os
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(os.environ.get("DECIDER_HOME", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT / "src"))
# stdlib-only modules
from decider_tn.bench_items import BUCKETS, padded_item  # noqa: E402
from decider_tn.service_client import URL, ServiceError, concurrency_bench, post, summarize  # noqa: E402

QUALITY_BATCH = 8  # items per /v1/score_ids request in the quality run
PROGRESS = {}  # result being built; written to --out if the run aborts


def softmax(logits):
    peak = max(logits)
    exps = [math.exp(v - peak) for v in logits]
    total = sum(exps)
    return [v / total for v in exps]


def argmax(values):
    return max(range(len(values)), key=values.__getitem__)


def metrics(probs, labels, bins=10):
    """Accuracy, Brier score and equal-width-bin ECE of `probs` against integer `labels`."""
    predictions = [argmax(p) for p in probs]
    accuracy = sum(int(pred == y) for pred, y in zip(predictions, labels)) / len(labels)
    squared_errors = (sum((pi - float(i == y)) ** 2 for i, pi in enumerate(p)) for p, y in zip(probs, labels))
    brier = sum(squared_errors) / len(labels)
    confidence_correct = [(max(p), int(pred == y)) for p, pred, y in zip(probs, predictions, labels)]
    ece = 0.0
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        in_bin = [(conf, correct) for conf, correct in confidence_correct
                  if lo < conf <= hi or (b == 0 and conf == 0)]
        if in_bin:
            bin_accuracy = sum(correct for _, correct in in_bin) / len(in_bin)
            bin_confidence = sum(conf for conf, _ in in_bin) / len(in_bin)
            ece += len(in_bin) / len(confidence_correct) * abs(bin_accuracy - bin_confidence)
    return {"accuracy": accuracy, "brier": brier, "ece": ece}


def bucket_for(n):
    return next(b for b in BUCKETS if n <= b)


def quality(out):
    thresholds = json.loads((ROOT / "config/fresh-thresholds.json").read_text())
    items = [json.loads(line) for line in open(ROOT / "data/refs/quality-inputs.jsonl")]
    references = {r["id"]: r for r in (json.loads(line) for line in open(ROOT / "data/refs/quality-reference.jsonl"))}
    rows, candidate_probs, reference_probs, labels = [], [], [], []
    PROGRESS["rows"] = rows
    t0 = time.perf_counter()
    for i in range(0, len(items), QUALITY_BATCH):
        chunk = items[i:i + QUALITY_BATCH]
        body, _ = post("/v1/score_ids", {"items": [{"ids": item["token_ids"], "option_indices": item["option_indices"]}
                                                   for item in chunk]})
        for item, decision in zip(chunk, body["decisions"], strict=True):
            ref_logits = references[item["id"]]["logits"]
            probs, ref_probs = decision["probabilities"], softmax(ref_logits)
            label = int(item["label_index"])
            rows.append({"id": item["id"], "length": len(item["token_ids"]),
                         "bucket": bucket_for(len(item["token_ids"])),
                         "selection_agrees": decision["selected_index"] == argmax(ref_probs),
                         "correct": decision["selected_index"] == label,
                         "logit_max_abs": max(abs(a - b) for a, b in zip(decision["logits"], ref_logits)),
                         "prob_max_abs": max(abs(a - b) for a, b in zip(probs, ref_probs))})
            candidate_probs.append(probs)
            reference_probs.append(ref_probs)
            labels.append(label)
    wall = time.perf_counter() - t0
    # Frozen synthetic boundary references (all buckets).
    boundary = []
    PROGRESS["boundary"] = boundary
    for name in ["reference-cases.json"] + [f"reference-boundaries-{b}.json" for b in BUCKETS[1:]]:
        for case in json.loads((ROOT / "data/refs" / name).read_text()):
            body, _ = post("/v1/score_ids", {"items": [{"ids": case["ids"], "option_indices": case["option_indices"]}]})
            decision = body["decisions"][0]
            ref_probs = softmax(case["logits"])
            boundary.append({"file": name, "length": len(case["ids"]), "bucket": decision["bucket"],
                             "logit_max_abs": max(abs(a - b) for a, b in zip(decision["logits"], case["logits"])),
                             "prob_max_abs": max(abs(a - b) for a, b in zip(decision["probabilities"], ref_probs)),
                             "selection_agrees": decision["selected_index"] == argmax(ref_probs)})
    bins = thresholds["ece_equal_width_bins"]
    candidate_metrics = metrics(candidate_probs, labels, bins)
    reference_metrics = metrics(reference_probs, labels, bins)
    gates = {"accuracy_loss_ok": (reference_metrics["accuracy"] - candidate_metrics["accuracy"]
                                  <= thresholds["quality_accuracy_loss"] + 1e-12),
             "brier_ok": candidate_metrics["brier"] - reference_metrics["brier"] <= thresholds["brier_increase"],
             "ece_ok": candidate_metrics["ece"] - reference_metrics["ece"] <= thresholds["ece_increase"],
             "boundary_selection_agreement": all(b["selection_agrees"] for b in boundary)}
    by_bucket = collections.defaultdict(lambda: {"n": 0, "agree": 0, "correct": 0, "max_logit_abs": 0.0})
    for row in rows:
        bucket_stats = by_bucket[row["bucket"]]
        bucket_stats["n"] += 1
        bucket_stats["agree"] += row["selection_agrees"]
        bucket_stats["correct"] += row["correct"]
        bucket_stats["max_logit_abs"] = max(bucket_stats["max_logit_abs"], row["logit_max_abs"])
    res = {"n": len(rows), "candidate": candidate_metrics, "reference_fp32": reference_metrics,
           "selection_agreement": sum(row["selection_agrees"] for row in rows) / len(rows),
           "max_logit_abs": max(row["logit_max_abs"] for row in rows),
           "mean_logit_abs": statistics.fmean(row["logit_max_abs"] for row in rows),
           "max_prob_abs": max(row["prob_max_abs"] for row in rows),
           "flips": [row for row in rows if not row["selection_agrees"]],
           "by_bucket": dict(sorted(by_bucket.items())),
           "boundary": {"n": len(boundary), "max_logit_abs": max(b["logit_max_abs"] for b in boundary),
                        "all_agree": all(b["selection_agrees"] for b in boundary), "cases": boundary},
           "gates": gates, "passed": all(gates.values()), "wall_s": wall, "rows": rows}
    Path(out).write_text(json.dumps(res, indent=1))
    print("QUALITY", json.dumps({k: v for k, v in res.items() if k not in ("rows", "boundary", "flips")}))
    print("BOUNDARY", json.dumps({k: v for k, v in res["boundary"].items() if k != "cases"}))
    print("FLIPS", json.dumps(res["flips"]))


def bench(out, warmup, iters):
    """Timed loops never retry: a failed request aborts the run instead of skewing latency."""
    res = PROGRESS["result"] = {"url": URL, "warmup": warmup, "iters": iters, "buckets": {}}
    for b in BUCKETS:
        ids, opt = padded_item(b)
        item = {"ids": ids, "option_indices": opt}
        http_ms, device_ms = [], []
        for i in range(warmup + iters):
            body, ms = post("/v1/score_ids", {"items": [item]}, retries=0)
            if i >= warmup:
                http_ms.append(ms)
                device_ms.append(body["decisions"][0]["device_seconds"] * 1e3)
        res["buckets"][b] = {"tokens": b, "http": summarize(http_ms), "device": summarize(device_ms)}
        print(f"bucket {b}", json.dumps(res["buckets"][b]), flush=True)
    # Text API (tokenization + prompt rendering) on a short realistic question.
    question = {"questions": [{"state": "Customer: I was charged twice for my subscription this month.",
                               "instructions": "Route this support request.",
                               "options": {"billing": "Payments, refunds, invoices",
                                           "access": "Password or login problems", "bug": "Product defect"}}]}
    http_ms = []
    for i in range(warmup + iters):
        body, ms = post("/v1/decide", question, retries=0)
        if i >= warmup:
            http_ms.append(ms)
    last = body["decisions"][0]
    res["decide_text"] = {"selected": last["selected"], "token_length": last["token_length"],
                          "http": summarize(http_ms)}
    print("decide_text", json.dumps(res["decide_text"]), flush=True)
    res["concurrency4_mixed"] = concurrency_bench()
    print("concurrency4_mixed", json.dumps(res["concurrency4_mixed"]), flush=True)
    Path(out).write_text(json.dumps(res, indent=1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["quality", "bench"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--warmup", type=int, default=10)
    ap.add_argument("--iters", type=int, default=100)
    args = ap.parse_args()
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    try:
        if args.mode == "quality":
            quality(args.out)
        else:
            bench(args.out, args.warmup, args.iters)
    except ServiceError as e:
        Path(args.out).write_text(json.dumps({"mode": args.mode, "passed": False, "error": str(e),
                                              "status": e.status, "partial": PROGRESS}, indent=1))
        print(f"{args.mode} aborted: {e}; partial results in {args.out}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
