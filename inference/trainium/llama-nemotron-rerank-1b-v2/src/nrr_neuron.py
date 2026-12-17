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
"""nvidia/llama-nemotron-rerank-1b-v2 cross-encoder for Trainium (torch.compile, backend="neuron").

Structure is the upstream checkpoint code (`llama_bidirectional_model.py` shipped with the model:
LlamaBidirectionalForSequenceClassification = transformers LlamaModel with bidirectional attention,
masked mean pooling, bias-free score head, / temperature). Its modules are imported and executed
unchanged; only *execution* changes, each listed in the README equivalence ledger:

  * attention kernel: an attention function registered in transformers' AttentionInterface, called by
    the upstream LlamaAttention modules. Same masked softmax attention as `eager_attention_forward`
    (FP32 softmax), with the key range of every query given as [bound_min, bound_max). The NKI path
    runs nkilib `attention_cte(causal_mask=False, bound_min, bound_max)`.
  * sequence packing: several (query, document) pairs share one static-length device call. Each pair
    is a contiguous segment; its tokens attend only to their own segment (exactly the upstream
    per-pair bidirectional attention) and its RoPE positions restart at 0 (upstream position_ids of an
    unpadded pair). Padding tokens attend only to themselves and are never pooled.
  * RoPE tables: built once, eagerly, from a fresh FP32 LlamaRotaryEmbedding (llama3 scaling), cast
    to the serving dtype exactly like the upstream forward, gathered per token in the graph.
  * pooling + score: segment mean of the final normed hidden states and the score projection are
    computed in FP32 (upstream: serving dtype). score is linear, so per-token score then segment mean
    == segment mean then score.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import numpy as np
import torch
from safetensors.torch import load_file
from transformers import AttentionInterface
from transformers.models.llama.modeling_llama import LlamaRotaryEmbedding, repeat_kv

from nrr_constants import MAX_LEN, MODEL_ID, PACK_ROWS, PAD_ID, REVISION  # noqa: F401  (MODEL_ID re-exported)

BUCKETS = (128, 256, 512, 1024, 1536, 2048, 3072, 4096, 6144, 8192)
MAX_SEGS = 64           # pairs per packed device call (static output size)
DYNAMO_CACHE_LIMIT = 64  # torch._dynamo cache entries: one compiled graph per bucket (10) with headroom
MLP_CHUNK_MIN_T = 1536   # default NRR_MLP_CHUNK_MIN_T (config/serving.env sets the same value)


def prompt(query: str, document: str) -> str:
    """NVIDIA's template (model card / upstream training data)."""
    return f"question:{query} \n \n passage:{document}"


def snapshot_dir() -> Path:
    root = Path(os.environ.get("HF_HOME", "/root/.cache/huggingface")) / "hub"
    return root / "models--nvidia--llama-nemotron-rerank-1b-v2" / "snapshots" / REVISION


def load_tokenizer(ckpt: Path | None = None):
    """Model card usage: AutoTokenizer with trust_remote_code (the config class lives in the checkpoint's
    own llama_bidirectional_model.py, the same file imported below)."""
    from transformers import AutoTokenizer
    return AutoTokenizer.from_pretrained(str(ckpt or snapshot_dir()), revision=REVISION, local_files_only=True,
                                         trust_remote_code=True)


def upstream_module(checkpoint_dir: Path):
    """The model's own code file, imported as a module (same code trust_remote_code would run)."""
    module_name = "llama_bidirectional_model"
    if module_name in sys.modules:
        return sys.modules[module_name]
    spec = importlib.util.spec_from_file_location(module_name, checkpoint_dir / f"{module_name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def build_upstream(checkpoint_dir: Path, dtype: torch.dtype, attn_impl: str = "eager"):
    """Upstream LlamaBidirectionalForSequenceClassification, weights loaded strictly. Built in FP32 so
    non-persistent buffers (rotary inv_freq) keep FP32 values; only checkpoint tensors take `dtype`."""
    upstream_code = upstream_module(checkpoint_dir)
    config = upstream_code.LlamaBidirectionalConfig.from_pretrained(str(checkpoint_dir))
    config._attn_implementation = attn_impl
    config.use_cache = False
    model = upstream_code.LlamaBidirectionalForSequenceClassification(config).eval()
    state = {}
    for weights_file in sorted(checkpoint_dir.glob("*.safetensors")):
        state.update(load_file(str(weights_file)))
    model.load_state_dict({name: tensor.to(dtype) if tensor.is_floating_point() else tensor
                           for name, tensor in state.items()}, strict=True, assign=True)
    if model.model.rotary_emb.inv_freq.dtype != torch.float32:
        raise RuntimeError("rotary inv_freq must stay FP32")
    return model


def rope_tables(config, max_len: int, dtype: torch.dtype):
    """cos/sin [max_len, head_dim] from a fresh FP32 rotary module, upstream forward (FP32 math, cast)."""
    rotary = LlamaRotaryEmbedding(config)
    if rotary.inv_freq.dtype != torch.float32:
        raise RuntimeError("rotary inv_freq must be FP32")
    positions = torch.arange(max_len).unsqueeze(0)
    cos, sin = rotary(torch.zeros(1, dtype=dtype), positions)
    return cos[0].contiguous(), sin[0].contiguous()


# ----------------------------------------------------------------------------------------------
# Attention (registered in transformers' AttentionInterface; the upstream modules call it)
# ----------------------------------------------------------------------------------------------
class PackSpec:
    """Passed through the upstream layers in place of the 4-D mask: per-query key ranges."""

    def __init__(self, bmin: torch.Tensor, bmax: torch.Tensor, heads: int):
        self.bmin = bmin  # int32 [T]: first key position each query attends to
        self.bmax = bmax  # int32 [T]: one past the last key position
        seq_len = bmin.shape[0]
        self.bounds = (bmin.view(1, seq_len, 1).expand(heads, seq_len, 1).contiguous(),
                       bmax.view(1, seq_len, 1).expand(heads, seq_len, 1).contiguous())


def dense_attention(module, query, key, value, attention_mask, dropout=0.0, scaling=None, **kwargs):
    """Reference execution: eager attention with the packed key-range mask (CPU checks, fallback)."""
    spec: PackSpec = attention_mask
    if dropout != 0.0:
        raise ValueError("attention dropout is not supported (inference only)")
    scaling = module.scaling if scaling is None else scaling
    key = repeat_kv(key, module.num_key_value_groups)
    value = repeat_kv(value, module.num_key_value_groups)
    seq_len = query.shape[-2]
    key_pos = torch.arange(seq_len, device=query.device, dtype=torch.int32)[None, :]
    valid = (key_pos >= spec.bmin[:, None]) & (key_pos < spec.bmax[:, None])  # [T, T]
    scores = torch.matmul(query, key.transpose(-1, -2)) * scaling
    scores = torch.where(valid, scores, torch.full_like(scores, torch.finfo(scores.dtype).min))
    probs = torch.softmax(scores, dim=-1, dtype=torch.float32).to(query.dtype)
    return torch.matmul(probs, value).transpose(1, 2).contiguous(), None


_NKI = {}


def _nki_kernel():
    if "attn" not in _NKI:
        from nkilib.core.attention.attention_cte import attention_cte
        from torch_neuronx.nki_hop import wrap_nki
        _NKI["attn"] = wrap_nki(attention_cte)
    return _NKI["attn"]


def nki_attention(module, query, key, value, attention_mask, dropout=0.0, scaling=None, **kwargs):
    """nkilib attention_cte flash attention; [bound_min, bound_max) per query = exact packed mask."""
    spec: PackSpec = attention_mask
    if dropout != 0.0:
        raise ValueError("attention dropout is not supported (inference only)")
    B, H, T, D = query.shape
    Hkv = key.shape[1]
    if B != 1:
        raise ValueError(f"packed attention expects batch 1, got {B}")
    scaling = module.scaling if scaling is None else scaling
    q = (query * scaling).reshape(H, T, D)
    k = key.reshape(Hkv, T, D).transpose(1, 2).contiguous()  # (bs_kv, d, T)
    v = value.reshape(Hkv, T, D)
    bmin, bmax = spec.bounds
    # GQA: q batch i uses kv batch i // (H / Hkv) == repeat_kv's mapping.
    out = _nki_kernel()[2](q, k, v, scale=1.0, causal_mask=False, bound_min=bmin, bound_max=bmax)
    return out.reshape(B, H, T, D).transpose(1, 2).contiguous(), None


AttentionInterface.register("nrr_dense", dense_attention)
AttentionInterface.register("nrr_nki", nki_attention)


# ----------------------------------------------------------------------------------------------
# Packed reranker: upstream modules, static-shape execution
# ----------------------------------------------------------------------------------------------
class ChunkedMLP(torch.nn.Module):
    """Upstream LlamaMLP applied to token chunks. The MLP is per-token, so this is exact; it bounds the
    live [chunk, intermediate] activation so long buckets do not spill on-chip memory (profile: 2048
    tokens spilled 7.4 GB/call unchunked)."""

    def __init__(self, mlp, chunk: int, min_t: int):
        super().__init__()
        self.inner = mlp
        self.chunk = chunk
        self.min_t = min_t  # measured (chunk 512): -16% at 1536, -11% at 2048, -13% at 4096; +13% at 1024

    def forward(self, hidden):
        seq_len = hidden.shape[1]
        if seq_len <= self.chunk or seq_len < self.min_t:
            return self.inner(hidden)
        return torch.cat([self.inner(hidden[:, start:start + self.chunk]) for start in range(0, seq_len, self.chunk)],
                         dim=1)


class PackedReranker(torch.nn.Module):
    """forward(pack int32 [PACK_ROWS, T]) -> FP32 raw logits [MAX_SEGS] (segment k = pair k; unused slots = 0).

    pack rows: 0 token ids, 1 RoPE position (restarts per pair), 2 segment id (-1 = padding),
               3 bound_min, 4 bound_max (key range of each query token).
    """

    def __init__(self, upstream, cos: torch.Tensor, sin: torch.Tensor, max_segs: int = MAX_SEGS,
                 mlp_chunk: int | None = None):
        super().__init__()
        self.backbone = upstream.model  # upstream LlamaBidirectionalModel (embeddings, decoder layers, norm)
        mlp_chunk = int(os.environ.get("NRR_MLP_CHUNK") or 0) if mlp_chunk is None else mlp_chunk
        self.mlp_chunk = mlp_chunk
        if mlp_chunk:
            for layer in self.backbone.layers:
                if not isinstance(layer.mlp, ChunkedMLP):
                    min_t = int(os.environ.get("NRR_MLP_CHUNK_MIN_T") or MLP_CHUNK_MIN_T)
                    layer.mlp = ChunkedMLP(layer.mlp, mlp_chunk, min_t)
        self.score = upstream.score
        self.temperature = float(upstream.config.temperature)
        self.heads = upstream.config.num_attention_heads
        self.max_segs = max_segs
        self.register_buffer("cos", cos, persistent=False)
        self.register_buffer("sin", sin, persistent=False)

    def forward(self, pack: torch.Tensor) -> torch.Tensor:
        backbone = self.backbone
        token_ids, positions, segment_ids = pack[0:1], pack[1], pack[2]
        spec = PackSpec(pack[3], pack[4], self.heads)
        hidden = backbone.embed_tokens(token_ids)
        cos = torch.nn.functional.embedding(positions, self.cos)[None]  # [1, T, D]
        sin = torch.nn.functional.embedding(positions, self.sin)[None]
        for layer in backbone.layers[: backbone.config.num_hidden_layers]:
            hidden = layer(hidden, attention_mask=spec, position_embeddings=(cos, sin))
        hidden = backbone.norm(hidden)
        token_scores = torch.matmul(hidden[0].float(), self.score.weight.float().t())[:, 0]  # [T]
        segment_index = torch.arange(self.max_segs, device=pack.device, dtype=torch.int32)[:, None]
        membership = (segment_ids[None, :] == segment_index).to(torch.float32)  # [S, T]
        tokens_per_segment = membership.sum(1)
        segment_totals = torch.matmul(membership, token_scores[:, None])[:, 0]
        return segment_totals / torch.clamp(tokens_per_segment, min=1.0) / self.temperature


def build_reranker(attn: str = "nrr_nki", device: str = "neuron", dtype: torch.dtype = torch.bfloat16,
                   compile_graph: bool = True):
    """The served model recipe, shared by serve.py and cpu_check.py so the served model and the one checked on
    CPU are always the same: upstream weights in `dtype`, RoPE tables from a
    fresh FP32 rotary module, attention implementation `attn`, packed wrapper, then torch.compile with the
    neuron backend and static shapes (one graph per bucket). compile_graph=False returns the eager module
    (CPU checks)."""
    upstream_model = build_upstream(snapshot_dir(), dtype)
    cos, sin = rope_tables(upstream_model.config, MAX_LEN, dtype)
    upstream_model.config._attn_implementation = attn
    model = PackedReranker(upstream_model, cos, sin).eval().to(device)
    if not compile_graph:
        return model
    torch._dynamo.config.cache_size_limit = DYNAMO_CACHE_LIMIT
    return torch.compile(model, backend="neuron", fullgraph=True, dynamic=False)


# ----------------------------------------------------------------------------------------------
# Host-side packing (numpy) and bucket planning
# ----------------------------------------------------------------------------------------------
def bucket_for(num_tokens: int, buckets=BUCKETS) -> int:
    for bucket in buckets:
        if num_tokens <= bucket:
            return bucket
    raise ValueError(f"{num_tokens} tokens; maximum supported is {buckets[-1]}")


def pack_ids(id_lists, bucket: int, max_segs: int = MAX_SEGS) -> np.ndarray:
    """[PACK_ROWS, bucket] int32 pack for pairs (each a list/array of token ids). Raises if they do not fit."""
    if not 0 < len(id_lists) <= max_segs:
        raise ValueError(f"{len(id_lists)} pairs; a pack holds 1..{max_segs}")
    pack = np.zeros((PACK_ROWS, bucket), dtype=np.int32)
    positions = np.arange(bucket, dtype=np.int32)
    pack[0] = PAD_ID
    pack[2] = -1
    pack[3] = positions          # padding: attend to self only (finite, never pooled)
    pack[4] = positions + 1
    offset = 0
    for segment, ids in enumerate(id_lists):
        length = len(ids)
        if length == 0 or offset + length > bucket:
            raise ValueError(f"pairs do not fit bucket {bucket}")
        pack[0, offset:offset + length] = ids
        pack[1, offset:offset + length] = positions[:length]
        pack[2, offset:offset + length] = segment
        pack[3, offset:offset + length] = offset
        pack[4, offset:offset + length] = offset + length
        offset += length
    return pack


# Device ms per call by bucket on one logical core (back-to-back, NKI attention, measured 2026-11-17;
# config/latency_table.json overrides). Only relative values matter for planning.
DEFAULT_COST = {128: 11.8, 256: 13.2, 512: 15.9, 1024: 27.4, 1536: 52.0, 2048: 71.8, 3072: 116.5,
                4096: 161.6, 6144: 276.0, 8192: 417.0}  # 3072/6144/8192: HTTP mean - 4 ms


def load_cost(path: Path | None):
    if path and path.exists():
        return {int(bucket): float(ms) for bucket, ms in json.loads(path.read_text()).items()}
    return dict(DEFAULT_COST)


def _lpt(costs, workers):
    """Makespan of scheduling the calls longest-first onto the least-loaded worker."""
    worker_loads = [0.0] * workers
    for call_cost in sorted(costs, reverse=True):
        least_loaded = worker_loads.index(min(worker_loads))
        worker_loads[least_loaded] += call_cost
    return max(worker_loads)


def plan_bins(lengths, workers: int, cost: dict, buckets=BUCKETS, max_segs: int = MAX_SEGS,
              pack_cap: int = 2048):
    """Group pairs into packed device calls minimizing estimated makespan on `workers` cores.

    For each candidate bin capacity (a bucket >= the longest pair, <= max(pack_cap, that bucket)),
    first-fit-decreasing packs the pairs, each bin then uses the smallest bucket that holds it, and the
    bins are scheduled longest-first on the workers. Returns [(bucket, [pair indices])], longest first.
    """
    if not lengths:
        return []
    order = sorted(range(len(lengths)), key=lambda pair: -lengths[pair])
    longest_bucket = bucket_for(lengths[order[0]], buckets)
    best = None
    for bin_capacity in buckets:
        if bin_capacity < longest_bucket or bin_capacity > max(pack_cap, longest_bucket):
            continue
        bins = []  # each bin: [used_tokens, [pair indices]]
        for pair in order:
            pair_tokens = lengths[pair]
            for open_bin in bins:
                if open_bin[0] + pair_tokens <= bin_capacity and len(open_bin[1]) < max_segs:
                    open_bin[0] += pair_tokens
                    open_bin[1].append(pair)
                    break
            else:
                bins.append([pair_tokens, [pair]])
        calls = [(bucket_for(used_tokens, buckets), pair_indices) for used_tokens, pair_indices in bins]
        call_costs = [cost[bucket] for bucket, _ in calls]
        key = (_lpt(call_costs, workers), sum(call_costs))
        if best is None or key < best[0]:
            best = (key, calls)
    return sorted(best[1], key=lambda call: -cost[call[0]])
