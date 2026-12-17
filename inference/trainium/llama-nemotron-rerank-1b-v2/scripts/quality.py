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
"""L4 task quality on the OTel reranker sample (100 queries x [1 positive + 5 hard negatives]).

  reference : upstream model on CPU (FP32, optionally BF16), every pair unpadded -> results/refs/otel_<dt>.json
  service   : the deployed /rerank endpoint, one request per query (6 documents); exit 1 if the service is
              unreachable or returns a bad response
  compare   : NDCG@10, MRR@10, accuracy@1 (positive ranked first) per source, logit error vs FP32,
              per-query ranking agreement with FP32; exit 1 if the service misses the quality gate.
Token ids are produced exactly like the server (template, truncation at 8192).
"""
import argparse
import json
import math
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
DOC_KEYS = ["positive"] + [f"negative_{i}" for i in range(1, 6)]  # positive is always document 0
NDCG_CUTOFF = 10
PROGRESS_EVERY = 10  # queries between progress lines in reference mode


def rows():
    text = (ROOT / "data/OTel_reranker_sample_100.jsonl").read_text()
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def metrics(scores_per_query):
    ndcg, mrr, acc = [], [], []
    for scores in scores_per_query:
        rank = 1 + sum(score > scores[0] for score in scores[1:])  # optimistic ties, like the trainer
        ndcg.append(1 / math.log2(rank + 1) if rank <= NDCG_CUTOFF else 0.0)
        mrr.append(1 / rank if rank <= NDCG_CUTOFF else 0.0)
        acc.append(1.0 if rank == 1 else 0.0)
    num_queries = len(scores_per_query)
    return {"ndcg@10": sum(ndcg) / num_queries, "mrr@10": sum(mrr) / num_queries,
            "acc@1": sum(acc) / num_queries, "queries": num_queries}


def reference(dtype_name, out):
    import torch
    import nrr_neuron as nr
    torch.set_num_threads(int(os.environ.get("REF_THREADS", os.cpu_count())))
    tokenizer = nr.load_tokenizer()
    model = nr.build_upstream(nr.snapshot_dir(), {"fp32": torch.float32, "bf16": torch.bfloat16}[dtype_name])
    results, t0 = [], time.time()
    for query_index, row in enumerate(rows()):
        id_lists = tokenizer([nr.prompt(row["anchor"], row[key]) for key in DOC_KEYS],
                             truncation=True, max_length=nr.MAX_LEN)["input_ids"]
        scores = []
        for ids in id_lists:
            input_ids = torch.tensor([ids])
            with torch.inference_mode():
                logits = model(input_ids=input_ids, attention_mask=torch.ones_like(input_ids)).logits
            scores.append(float(logits.float()[0, 0]))
        results.append({"q": query_index, "lens": [len(ids) for ids in id_lists], "scores": scores})
        if query_index % PROGRESS_EVERY == 0:
            print(f"{dtype_name} q{query_index} {time.time() - t0:.0f}s", flush=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"dtype": dtype_name, "results": results}))


def service(url, out) -> int:
    import httpx
    results = []
    with httpx.Client(base_url=url, timeout=300) as client:
        for query_index, row in enumerate(rows()):
            try:
                response = client.post("/rerank", json={"query": row["anchor"],
                                                        "documents": [row[key] for key in DOC_KEYS], "debug": True})
                response.raise_for_status()
                body = response.json()
            except (httpx.HTTPError, ValueError) as e:  # ValueError covers JSON decoding errors
                print(f"QUALITY FAIL service unreachable or bad response at query {query_index}: {e!r}", flush=True)
                return 1
            scores = [0.0] * len(DOC_KEYS)
            for result in body["results"]:
                scores[result["index"]] = result["relevance_score"]
            results.append({"q": query_index, "lens": body["meta"]["lengths"], "scores": scores})
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"dtype": "service", "results": results}))
    return 0


def full_order(scores):
    return sorted(range(len(scores)), key=lambda doc: -scores[doc])


def compare(paths, out) -> int:
    sources = {path.stem: json.loads(path.read_text())["results"] for path in paths if path.exists()}
    fp32_results = sources["otel_fp32"]
    report = {}
    for source_name, source_results in sources.items():
        metrics_for_source = metrics([row["scores"] for row in source_results])
        errors = [abs(score - ref_score) for row, ref_row in zip(source_results, fp32_results)
                  for score, ref_score in zip(row["scores"], ref_row["scores"])]
        same_order = sum(full_order(row["scores"]) == full_order(ref_row["scores"])
                         for row, ref_row in zip(source_results, fp32_results))
        lengths_match = all(row["lens"] == ref_row["lens"] for row, ref_row in zip(source_results, fp32_results))
        metrics_for_source.update({"max_abs_err_vs_fp32": max(errors),
                                   "mean_abs_err_vs_fp32": sum(errors) / len(errors),
                                   "queries_same_full_order_as_fp32": same_order,
                                   "token_ids_lengths_match_fp32": lengths_match})
        report[source_name] = metrics_for_source
        print(source_name, json.dumps(metrics_for_source), flush=True)
    out.write_text(json.dumps(report, indent=1))
    if "otel_service" not in report:
        return 0
    thresholds = json.loads((ROOT / "config/thresholds.json").read_text())
    service_metrics, fp32_metrics = report["otel_service"], report["otel_fp32"]
    passed = (service_metrics["ndcg@10"] >= fp32_metrics["ndcg@10"] - thresholds["quality_max_ndcg10_drop_vs_fp32"]
              and service_metrics["mean_abs_err_vs_fp32"] <= thresholds["quality_max_mean_abs_logit_err_vs_fp32"]
              and service_metrics["token_ids_lengths_match_fp32"])
    print(f"QUALITY {'PASS' if passed else 'FAIL'}: NDCG@10 service {service_metrics['ndcg@10']:.4f} / "
          f"FP32 {fp32_metrics['ndcg@10']:.4f}; mean |logit err| {service_metrics['mean_abs_err_vs_fp32']:.3f}",
          flush=True)
    return 0 if passed else 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["reference", "service", "compare"])
    parser.add_argument("--dtype", default="fp32")
    parser.add_argument("--url", default="http://127.0.0.1:8002")
    args = parser.parse_args()
    refs_dir = ROOT / "results/refs"
    if args.mode == "reference":
        reference(args.dtype, refs_dir / f"otel_{args.dtype}.json")
    elif args.mode == "service":
        sys.exit(service(args.url, ROOT / "results/otel_service.json"))
    else:  # exit 1 when the service result misses the quality gate (config/thresholds.json)
        sys.exit(compare([refs_dir / "otel_fp32.json", refs_dir / "otel_bf16.json", ROOT / "results/otel_service.json"],
                         ROOT / "results/quality.json"))


if __name__ == "__main__":
    main()
