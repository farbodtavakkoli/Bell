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
"""Retrieval quality on the frozen OTel-Embedding validation sample (64 queries, 1381 documents,
binary qrels; IDs in config/retrieval-ids.json, texts in data/retrieval-set.json from setup/build_retrieval_set.py).

Step 1 (CPU, once): FP32 and BF16 upstream-HF embeddings of every query/document -> results/refs/quality_ref.pt
Step 2 (service): the same texts through the HTTP endpoint (/embed with prompt_name), then
  per-vector cosine vs FP32, nDCG@10 / Recall@10 / MRR@10 for FP32 CPU, BF16 CPU and the service,
  and Matryoshka 512/256/128 nDCG@10 for the service. Gate (config/thresholds.json): nDCG@10 drop vs FP32
  <= retrieval_ndcg10_max_drop and min cos >= retrieval_min_cos_vs_fp32."""
import argparse
import json
import math
import sys
from pathlib import Path

import torch
import torch.nn.functional as F

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import eg2_neuron as eg  # noqa: E402

THRESHOLDS = json.loads((ROOT / "config/thresholds.json").read_text())
# Texts per /embed request. The server spreads one request's texts across all of its cores, so a batch of
# 32 keeps every core busy while each response stays small.
REQUEST_BATCH = 32
MATRYOSHKA_DIMS = (512, 256, 128)  # truncated widths evaluated besides the full embedding


def load_set(p):
    d = json.loads(Path(p).read_text())
    qids, dids = sorted(d["queries"]), sorted(d["documents"])
    return d, qids, dids


def metrics(Q, D, qids, dids, rel, k=10):
    S = Q @ D.T
    top = S.topk(k, dim=1).indices
    nd, rc, mrr = [], [], []
    for i, q in enumerate(qids):
        r = set(rel[q])
        hits = [dids[j] in r for j in top[i].tolist()]
        dcg = sum(1 / math.log2(p + 2) for p, h in enumerate(hits) if h)
        idcg = sum(1 / math.log2(p + 2) for p in range(min(len(r), k)))
        nd.append(dcg / idcg)
        rc.append(sum(hits) / min(len(r), k))
        mrr.append(next((1 / (p + 1) for p, h in enumerate(hits) if h), 0.0))
    n = len(qids)
    return {"ndcg@10": sum(nd) / n, "recall@10": sum(rc) / n, "mrr@10": sum(mrr) / n}


def cpu_ref(d, qids, dids, out):
    from transformers import AutoTokenizer
    torch.set_num_threads(eg.CPU_THREADS)
    tok = AutoTokenizer.from_pretrained(eg.snapshot_dir(), local_files_only=True)  # nosec B615 - local snapshot only (local_files_only=True); no Hub download or revision lookup
    texts = ([eg.PROMPTS["query"] + d["queries"][q] for q in qids]
             + [eg.PROMPTS["document"] + d["documents"][doc] for doc in dids])
    ids = [tok(text)["input_ids"][:eg.BUCKETS[-1]] for text in texts]
    res = {"n_queries": len(qids), "lengths": [len(i) for i in ids]}
    for dtype, label in [(torch.float32, "fp32"), (torch.bfloat16, "bf16")]:
        model = eg.build_upstream(eg.snapshot_dir(), dtype)
        res[label] = torch.stack([eg.upstream_embed(model, x) for x in ids])
        print(label, "done", flush=True)
    torch.save(res, out)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default=str(ROOT / "data/retrieval-set.json"))
    ap.add_argument("--ref", type=Path, default=ROOT / "results/refs/quality_ref.pt")
    ap.add_argument("--url", default="")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    d, qids, dids = load_set(args.set)
    ref = torch.load(args.ref, weights_only=True) if args.ref.exists() else cpu_ref(d, qids, dids, args.ref)
    nq = len(qids)
    rel = d["relevant_docs"]
    rep = {"set": args.set, "queries": nq, "documents": len(dids),
           "max_tokens": max(ref["lengths"]), "mean_tokens": sum(ref["lengths"]) / len(ref["lengths"])}
    for label in ("fp32", "bf16"):
        E = ref[label]
        rep[f"{label}_cpu"] = metrics(E[:nq], E[nq:], qids, dids, rel)
    rep["bf16_cpu_min_cos_vs_fp32"] = float((ref["bf16"] * ref["fp32"]).sum(1).min())
    if args.url:
        import httpx
        texts_q = [d["queries"][q] for q in qids]
        texts_d = [d["documents"][doc] for doc in dids]
        out = []
        with httpx.Client(base_url=args.url, timeout=300) as client:
            for prompt, texts in (("query", texts_q), ("document", texts_d)):
                for i in range(0, len(texts), REQUEST_BATCH):
                    r = client.post("/embed", json={"texts": texts[i:i + REQUEST_BATCH], "prompt_name": prompt})
                    r.raise_for_status()
                    out += r.json()["embeddings"]
        E = torch.tensor(out, dtype=torch.float32)
        cos = (E * ref["fp32"]).sum(1)
        rep["service"] = metrics(E[:nq], E[nq:], qids, dids, rel)
        rep["service_min_cos_vs_fp32"] = float(cos.min())
        rep["service_mean_cos_vs_fp32"] = float(cos.mean())
        for dim in MATRYOSHKA_DIMS:
            Ed, Rd = F.normalize(E[:, :dim], dim=-1), F.normalize(ref["fp32"][:, :dim], dim=-1)
            rep[f"service_dim{dim}"] = metrics(Ed[:nq], Ed[nq:], qids, dids, rel)
            rep[f"fp32_dim{dim}"] = metrics(Rd[:nq], Rd[nq:], qids, dids, rel)
        drop = rep["fp32_cpu"]["ndcg@10"] - rep["service"]["ndcg@10"]
        rep["gate"] = {"ndcg10_drop": drop,
                       "pass": drop <= THRESHOLDS["retrieval_ndcg10_max_drop"]
                       and rep["service_min_cos_vs_fp32"] >= THRESHOLDS["retrieval_min_cos_vs_fp32"]}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(rep, indent=1))
    print(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
