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
"""EmbeddingGemma-2 text embedder for Trainium (torch.compile, backend="neuron").

Structure is the upstream Hugging Face model (EmbeddingGemma2TextModel and its layers, imported, not
rewritten). Only *execution* changes, each listed in the README equivalence ledger:

  * attention kernel: an attention function registered in transformers' AttentionInterface. It computes
    the same masked softmax attention as `eager_attention_forward` (FP32 softmax, scaling from the
    module), but builds the bidirectional / sliding-window padding mask from a length scalar inside the
    graph and, for sliding layers on long inputs, only evaluates the 512-token query blocks against the
    keys inside their +-512 window (band-limited; masked-out scores are exactly zero weight upstream too).
  * RoPE tables: built once, eagerly, from a freshly constructed FP32 rotary module, cast to the
    serving dtype exactly like the upstream forward (`cos.to(x.dtype)`), and passed as graph inputs.
  * inputs right-padded to static length buckets; padding keys are masked, outputs pooled over the real
    tokens only (same as sentence-transformers mean pooling).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import torch
import torch.nn.functional as F
from safetensors import safe_open
from transformers import AttentionInterface
from transformers.models.embedding_gemma2.configuration_embedding_gemma2 import EmbeddingGemma2TextConfig
from transformers.models.embedding_gemma2.modeling_embedding_gemma2 import (
    EmbeddingGemma2RotaryEmbedding,
    EmbeddingGemma2TextModel,
    repeat_kv,
)

from eg2_tokens import MAX_TOKENS

MODEL_ID = "google/embeddinggemma-2"
REVISION = "914f7f89142e33e77833254d9c9b90c3cef7303b"
BUCKETS = (128, 256, 512, 1024, 2048, 4096, 8192)
if BUCKETS[-1] != MAX_TOKENS:
    raise RuntimeError(f"largest bucket {BUCKETS[-1]} must equal MAX_TOKENS {MAX_TOKENS}")
SLIDING_WINDOW = 512  # config.text_config.sliding_window of REVISION: |i - j| <= 512 on sliding layers
BLOCK = SLIDING_WINDOW  # query block for band-limited sliding attention
BAND_MIN_T = int(os.environ.get("EG2_BAND_MIN_T", "4096"))
PROMPTS = {
    "query": "task: search result | query: ",
    "document": "title: none | text: ",
}
# Every length bucket is a separate static-shape graph, and each script compiles all of them in one
# process. TorchDynamo's default cache_size_limit (8) is close to that count, and once the limit is
# reached Dynamo stops compiling new shapes for the function, so it is raised with room to spare.
DYNAMO_CACHE_SIZE_LIMIT = 64
# CPU reference jobs run on the serving host (trn2.3xlarge, 12 vCPUs); 10 threads leave two vCPUs for
# the live service. Thread count is part of what makes the CPU references reproduce bit-identically.
CPU_THREADS = 10


def snapshot_dir() -> Path:
    root = Path(os.environ.get("HF_HOME", str(Path.home() / ".cache/huggingface"))) / "hub"
    return root / "models--google--embeddinggemma-2" / "snapshots" / REVISION


def load_text_config(ckpt: Path) -> EmbeddingGemma2TextConfig:
    raw = json.loads((ckpt / "config.json").read_text())
    return EmbeddingGemma2TextConfig(**raw["text_config"])


def load_text_state(ckpt: Path) -> dict[str, torch.Tensor]:
    state = {}
    for f in sorted(ckpt.glob("*.safetensors")):
        with safe_open(str(f), framework="pt", device="cpu") as sf:
            for key in sf.keys():
                if key.startswith("language_model."):
                    state[key[len("language_model."):]] = sf.get_tensor(key)
    return state


def build_upstream(ckpt: Path, dtype: torch.dtype, attn_impl: str = "eager") -> EmbeddingGemma2TextModel:
    """Upstream HF text model, weights loaded strictly. Built in FP32 first so non-persistent buffers
    (rotary inv_freq, embed_scale) keep their FP32 values; only checkpoint tensors take `dtype`."""
    config = load_text_config(ckpt)
    config._attn_implementation = attn_impl
    model = EmbeddingGemma2TextModel(config).eval()
    state = load_text_state(ckpt)
    model.load_state_dict({k: v.to(dtype) if v.is_floating_point() else v for k, v in state.items()},
                          strict=True, assign=True)
    return model


def upstream_embed(model: EmbeddingGemma2TextModel, ids: list[int]) -> torch.Tensor:
    """Frozen reference embedding: upstream HF model on the unpadded sequence, then sentence-transformers
    mean pooling in FP32 and L2 normalization. Returns a [hidden] FP32 vector."""
    t = torch.tensor([ids])
    with torch.inference_mode():
        h = model(t, attention_mask=torch.ones_like(t, dtype=torch.bool)).last_hidden_state
    return F.normalize(h.float().mean(1), p=2, dim=-1)[0]


def rope_tables(config: EmbeddingGemma2TextConfig, max_len: int, dtype: torch.dtype) -> dict:
    """cos/sin per layer type from a fresh FP32 rotary module (never one that was cast)."""
    rot = EmbeddingGemma2RotaryEmbedding(config)
    pos = torch.arange(max_len).unsqueeze(0)
    x = torch.zeros(1, dtype=dtype)
    out = {}
    for lt in sorted(set(config.layer_types)):
        if getattr(rot, f"{lt}_inv_freq").dtype != torch.float32:
            raise RuntimeError(f"{lt}_inv_freq must be float32 for exact RoPE tables")
        cos, sin = rot(x, pos, lt)  # upstream forward: FP32 math, cast to x.dtype
        out[lt] = (cos.contiguous(), sin.contiguous())
    return out


# ----------------------------------------------------------------------------------------------
# Attention kernel (registered in transformers' AttentionInterface; upstream modules call it)
# ----------------------------------------------------------------------------------------------
class MaskSpec:
    """What the attention function needs to build masks in-graph: real length and window."""

    def __init__(self, length: torch.Tensor, seq_len: int, window: int, banded: bool):
        self.length = length  # int32 tensor [1]
        self.seq_len = seq_len
        self.window = window
        self.banded = banded
        self.bounds = None  # set for the NKI path


def _dense(query, key, value, valid_kq, scaling):
    scores = torch.matmul(query, key.transpose(-1, -2)) * scaling
    scores = torch.where(valid_kq, scores, torch.full_like(scores, torch.finfo(scores.dtype).min))
    probs = torch.softmax(scores, dim=-1, dtype=torch.float32).to(query.dtype)
    return torch.matmul(probs, value)


def neuron_attention(module, query, key, value, attention_mask, dropout=0.0, scaling=None,
                     softcap=None, sliding_window=None, **kwargs):
    spec: MaskSpec = attention_mask
    if softcap is not None or dropout != 0.0:
        raise NotImplementedError("softcap and dropout are not supported")
    if scaling is None:
        scaling = module.head_dim ** -0.5
    key = repeat_kv(key, module.num_key_value_groups)
    value = repeat_kv(value, module.num_key_value_groups)
    T = spec.seq_len
    dev = query.device
    kpos = torch.arange(T, device=dev, dtype=torch.int32)
    kvalid = kpos < spec.length  # [T]
    is_sliding = sliding_window is not None
    W = spec.window
    if is_sliding and spec.banded and T > 2 * BLOCK:
        nb = T // BLOCK
        span = BLOCK + 2 * W
        zk = key.new_zeros(*key.shape[:-2], W, key.shape[-1])
        kp = torch.cat([zk, key, zk], dim=-2)
        vp = torch.cat([zk, value, zk], dim=-2)
        kb = torch.stack([kp[..., b * BLOCK: b * BLOCK + span, :] for b in range(nb)], dim=2)  # B,H,nb,S,D
        vb = torch.stack([vp[..., b * BLOCK: b * BLOCK + span, :] for b in range(nb)], dim=2)
        qb = query.reshape(*query.shape[:-2], nb, BLOCK, query.shape[-1])  # B,H,nb,BLOCK,D
        blk = torch.arange(nb, device=dev, dtype=torch.int32)[:, None, None]
        qi = torch.arange(BLOCK, device=dev, dtype=torch.int32)[None, :, None]
        kj = torch.arange(span, device=dev, dtype=torch.int32)[None, None, :]
        qpos = blk * BLOCK + qi
        kposb = blk * BLOCK - W + kj  # nb,1,S
        valid = (kposb >= 0) & (kposb < spec.length) & ((qpos - kposb).abs() <= W)  # nb,BLOCK,S
        out = _dense(qb, kb, vb, valid, scaling)  # B,H,nb,BLOCK,D
        out = out.reshape(*query.shape)
    else:
        valid = kvalid[None, :].expand(T, T)
        if is_sliding:
            qpos = kpos[:, None]
            valid = valid & ((qpos - kpos[None, :]).abs() <= W)
        out = _dense(query, key, value, valid, scaling)
    return out.transpose(1, 2).contiguous(), None


AttentionInterface.register("neuron_band", neuron_attention)


# NKI flash attention (nkilib attention_cte). Per-query KV bounds [bound_min, bound_max) express the
# bidirectional window |i-j| <= W and the padding mask j < length exactly; scores never touch HBM.
_NKI = {}


def _nki_kernel():
    if "attn" not in _NKI:
        from nkilib.core.attention.attention_cte import attention_cte
        from torch_neuronx.nki_hop import wrap_nki
        _NKI["attn"] = wrap_nki(attention_cte)
    return _NKI["attn"]


def kv_bounds(length: torch.Tensor, T: int, window: int, heads: int, device):
    """[heads, T, 1] int32 bounds for sliding and full layers. Padded query rows (i >= length) get a
    non-empty range (the last real token) so they stay finite; they are never pooled."""
    pos = torch.arange(T, device=device, dtype=torch.int32)
    last = length - 1
    s_min = torch.minimum(torch.clamp(pos - window, min=0), last)
    s_max = torch.minimum(pos + window + 1, length)
    s_max = torch.maximum(s_max, s_min + 1)
    f_min = torch.zeros_like(pos)
    f_max = torch.zeros_like(pos) + length
    ex = lambda t: t.view(1, T, 1).expand(heads, T, 1).contiguous()  # noqa: E731
    out = {"sliding": (ex(s_min), ex(s_max)), "full": (ex(f_min), ex(f_max))}
    if T >= BAND_MIN_T:  # measured: band-limited is slower at 2048, faster from 4096
        out["band"] = band_bounds(length, T, window, heads, device)
    return out


def band_bounds(length, T, window, heads, device):
    """Bounds for band-limited sliding attention: query block b (BLOCK rows) sees the key window
    [b*BLOCK - W, b*BLOCK + BLOCK + W) of the zero-padded keys; local key j <-> position b*BLOCK - W + j.
    Real query i (position p) attends local [max(i, W - b*BLOCK), min(i + 2W + 1, length - b*BLOCK + W)),
    i.e. exactly positions max(0, p-W) .. min(length-1, p+W). Shape [nb*heads, BLOCK, 1], block-major."""
    nb = T // BLOCK
    b = torch.arange(nb, device=device, dtype=torch.int32)[:, None]
    i = torch.arange(BLOCK, device=device, dtype=torch.int32)[None, :]
    j_min = torch.maximum(i, window - b * BLOCK)
    j_max = torch.minimum(i + 2 * window + 1, length - b * BLOCK + window)
    j_max = torch.maximum(j_max, j_min + 1)  # rows past the real length: keep the range non-empty
    ex = lambda t: t.view(nb, 1, BLOCK, 1).expand(nb, heads, BLOCK, 1).reshape(nb * heads, BLOCK, 1)  # noqa: E731
    return ex(j_min).contiguous(), ex(j_max).contiguous()


def nki_attention(module, query, key, value, attention_mask, dropout=0.0, scaling=None,
                  softcap=None, sliding_window=None, **kwargs):
    spec: MaskSpec = attention_mask
    if softcap is not None or dropout != 0.0:
        raise NotImplementedError("softcap and dropout are not supported")
    B, H, T, D = query.shape
    Hkv = key.shape[1]
    if scaling is None:
        scaling = module.head_dim ** -0.5
    q = query if scaling == 1.0 else query * scaling
    if B != 1:
        raise NotImplementedError(f"banded attention supports batch size 1 only, got {B}")
    if sliding_window is not None and spec.banded and "band" in spec.bounds:
        W, nb = spec.window, T // BLOCK
        span = BLOCK + 2 * W
        qb = q.reshape(H, nb, BLOCK, D).transpose(0, 1).reshape(nb * H, BLOCK, D)
        z = key.new_zeros(Hkv, W, D)
        kp = torch.cat([z, key.reshape(Hkv, T, D), z], dim=1)
        vp = torch.cat([z, value.reshape(Hkv, T, D), z], dim=1)
        kb = torch.stack([kp[:, b * BLOCK: b * BLOCK + span] for b in range(nb)]).reshape(nb * Hkv, span, D)
        vb = torch.stack([vp[:, b * BLOCK: b * BLOCK + span] for b in range(nb)]).reshape(nb * Hkv, span, D)
        bmin, bmax = spec.bounds["band"]
        out = _nki_kernel()[2](qb, kb.transpose(1, 2).contiguous(), vb, scale=1.0, causal_mask=False,
                               bound_min=bmin, bound_max=bmax)  # (nb*H, BLOCK, D); GQA: i -> i // (H/Hkv)
        out = out.reshape(nb, H, BLOCK, D).transpose(0, 1).reshape(B, H, T, D)
        return out.transpose(1, 2).contiguous(), None
    q = q.reshape(B * H, T, D)
    k = key.reshape(B * Hkv, T, D).transpose(1, 2).contiguous()  # (bs_kv, d, T)
    v = value.reshape(B * Hkv, T, D)
    bmin, bmax = spec.bounds["sliding" if sliding_window is not None else "full"]
    out = _nki_kernel()[2](q, k, v, scale=1.0, causal_mask=False, bound_min=bmin, bound_max=bmax)
    return out.reshape(B, H, T, D).transpose(1, 2).contiguous(), None


AttentionInterface.register("neuron_nki", nki_attention)


# ----------------------------------------------------------------------------------------------
# Embedder: upstream modules, bucketed execution
# ----------------------------------------------------------------------------------------------
class Embedder(torch.nn.Module):
    """forward(ids[1,T] int32, length[1] int32, cos/sin tables) -> L2-normalized FP32 [1, 768]."""

    def __init__(self, model: EmbeddingGemma2TextModel, banded: bool = True):
        super().__init__()
        self.m = model
        self.banded = banded
        self.layer_types = list(model.config.layer_types)
        self.window = model.config.sliding_window

    def forward(self, ids, length, cos_s, sin_s, cos_f, sin_f):
        m = self.m
        T = ids.shape[1]
        spec = MaskSpec(length, T, self.window, self.banded)
        if m.config._attn_implementation == "neuron_nki":
            spec.bounds = kv_bounds(length, T, self.window, m.config.num_attention_heads, ids.device)
        x = m.embed_tokens(ids)
        ple = m.ple(x)
        pos = {"sliding_attention": (cos_s, sin_s), "full_attention": (cos_f, sin_f)}
        for i, layer in enumerate(m.layers):
            x = layer(x, ple[:, :, i, :], attention_mask=spec, position_embeddings=pos[self.layer_types[i]])
        x = m.norm(x)
        h = m.embedding_projection(x).float()  # [1,T,768] per token, as upstream
        tok = torch.arange(T, device=ids.device, dtype=torch.int32) < length
        pooled = torch.where(tok[None, :, None], h, torch.zeros_like(h)).sum(1) / length.to(torch.float32)
        return F.normalize(pooled, p=2, dim=-1)


def bucket_for(n: int, buckets=BUCKETS) -> int:
    for b in buckets:
        if n <= b:
            return b
    raise ValueError(f"input has {n} tokens; maximum supported is {buckets[-1]}")


def pad_ids(ids: list[int], T: int, pad_id: int = 0) -> torch.Tensor:
    return torch.tensor([ids + [pad_id] * (T - len(ids))], dtype=torch.int32)


def bucket_tables(tables: dict, T: int, device=None) -> tuple:
    """RoPE tables from `rope_tables` sliced to bucket T, in Embedder.forward order (cos_s, sin_s, cos_f, sin_f)."""
    cs, ss = tables["sliding_attention"]
    cf, sf = tables["full_attention"]
    out = tuple(table[:, :T].contiguous() for table in (cs, ss, cf, sf))
    return out if device is None else tuple(table.to(device) for table in out)


def embed_bucketed(fn, tables: dict, ids: list[int], T: int | None = None, device=None) -> torch.Tensor:
    """Run token ids through an Embedder (eager or compiled) the way the server does: right-pad to the
    bucket, pass the real length and the bucket's RoPE tables. Returns the [hidden] vector on the CPU."""
    T = T or bucket_for(len(ids))
    padded = pad_ids(ids, T)
    length = torch.tensor([len(ids)], dtype=torch.int32)
    if device is not None:
        padded, length = padded.to(device), length.to(device)
    with torch.inference_mode():
        return fn(padded, length, *bucket_tables(tables, T, device)).cpu()[0]
