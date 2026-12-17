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
"""Strands Decider on TorchNeuron: BF16 Qwen3.5 torso + FP32 pointer head, torch.compile(backend="neuron").

Static shapes only: input_ids are right-padded to a bucket length. Right padding needs no
attention mask because every layer is causal (full attention, causal conv1d, GDN recurrence),
so hidden states at valid positions never see padding. Option indices are padded to MAX_OPTIONS.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

import torch
import torch.nn.functional as F
from torch import nn
from safetensors.torch import load_file
from transformers import AutoConfig
from transformers.models.qwen3_5 import modeling_qwen3_5 as q35
from transformers.models.qwen3_5.modeling_qwen3_5 import Qwen3_5TextModel
from strands_decider.modeling import PointerHead

from .bench_items import BUCKETS  # noqa: F401  (single definition, stdlib-only module)

MAX_OPTIONS = 24
BLOCK_SIZE = 4  # decoder layers per compiled block (block/fast scopes); 24 layers -> 6 blocks


def _l2norm(x, dim=-1, eps=1e-6):
    return x * torch.rsqrt((x * x).sum(dim=dim, keepdim=True) + eps)


def _unit_lower_inverse_doubling(ut: torch.Tensor) -> torch.Tensor:
    """Inverse of (I + strict_lower(ut)) via prod_k (I + N^(2^k)), N = -strict_lower(ut). Matmul-only."""
    c = ut.shape[-1]
    strict = torch.ones(c, c, dtype=torch.bool, device=ut.device).tril(-1)
    n = torch.where(strict, -ut, torch.zeros((), dtype=ut.dtype, device=ut.device))
    eye = torch.eye(c, dtype=ut.dtype, device=ut.device)
    p = eye + n
    nk = n
    for _ in range(int(math.log2(c)) - 1):
        nk = nk @ nk
        p = p + p @ nk
    return p


def _unit_lower_inverse_rowupdate(ut: torch.Tensor) -> torch.Tensor:
    """Upstream export-path forward substitution (63 sequential row updates for c=64)."""
    c = ut.shape[-1]
    a = -ut.tril(-1)
    for i in range(1, c):
        row = a[..., i, :i].clone()
        sub = a[..., :i, :i].clone()
        a[..., i, :i] = row + (row.unsqueeze(-1) * sub).sum(-2)
    return a + torch.eye(c, dtype=ut.dtype, device=ut.device)


def _solve_unit_lower_recursive(a: torch.Tensor, b: torch.Tensor) -> torch.Tensor:
    """Solve (I + strict_lower(a)) x = b by recursive 2x2 block forward substitution (no explicit inverse)."""
    n = a.shape[-1]
    if n == 1:
        return b
    s = n // 2
    x0 = _solve_unit_lower_recursive(a[..., :s, :s], b[..., :s, :])
    x1 = _solve_unit_lower_recursive(a[..., s:, s:], b[..., s:, :] - a[..., s:, :s] @ x0)
    return torch.cat((x0, x1), dim=-2)


def _solve_unit_lower_blocked(a: torch.Tensor, b: torch.Tensor, block: int = 16) -> torch.Tensor:
    """Block forward substitution over `block`-sized diagonal blocks; each diagonal block is solved recursively."""
    n = a.shape[-1]
    xs = []
    for j in range(0, n, block):
        r = b[..., j:j + block, :]
        if xs:
            r = r - a[..., j:j + block, :j] @ torch.cat(xs, dim=-2)
        xs.append(_solve_unit_lower_recursive(a[..., j:j + block, j:j + block], r))
    return torch.cat(xs, dim=-2)


def chunk_recurrence(new_values, k_cumdecay, query, key, intra, chunk_decay):
    """Sequential inter-chunk recurrence of the chunked gated delta rule, from a zero state.

    Inputs are per chunk, [B, H, n_chunks, chunk, D] (chunk_decay [B, H, n_chunks, 1, 1]).
    Returns (outputs [B, H, n_chunks, chunk, Dv], final state [B, H, Dk, Dv]).
    """
    batch, heads, num_chunks, _, value_dim = new_values.shape
    state = torch.zeros(batch, heads, key.shape[-1], value_dim, dtype=torch.float32, device=query.device)
    outs = []
    for i in range(num_chunks):
        v_new = new_values[:, :, i] - k_cumdecay[:, :, i] @ state
        outs.append(query[:, :, i] @ state + intra[:, :, i] @ v_new)
        state = state * chunk_decay[:, :, i] + key[:, :, i].transpose(-1, -2) @ v_new
    return torch.stack(outs, dim=2), state


def make_chunk_gated_delta_rule(solve: str = "doubling", chunk_size: int = 64):
    """Same math as transformers' torch_chunk_gated_delta_rule (prefill, no initial state)."""

    def chunk_gated_delta_rule(query, key, value, g, beta, chunk_size_arg=None, initial_state=None,
                               output_final_state=False, use_qk_l2norm_in_kernel=False, **kwargs):
        cs = chunk_size
        initial_dtype = query.dtype
        b, t = key.shape[:2]
        hv, dv = value.shape[-2:]
        query, key, value, beta, decay = [x.transpose(1, 2).to(torch.float32).contiguous()
                                          for x in (query, key, value, beta, g)]
        if use_qk_l2norm_in_kernel:
            query, key = _l2norm(query), _l2norm(key)
        query = query * (query.shape[-1] ** -0.5)
        pad = (cs - t % cs) % cs
        if pad:
            query, key, value = (F.pad(x, (0, 0, 0, pad)) for x in (query, key, value))
            beta, decay = (F.pad(x, (0, pad)) for x in (beta, decay))
        nc = (t + pad) // cs
        v_beta = value * beta.unsqueeze(-1)
        k_beta = key * beta.unsqueeze(-1)
        query, key, k_beta, v_beta = [x.reshape(b, hv, nc, cs, x.shape[-1]) for x in (query, key, k_beta, v_beta)]
        decay = decay.reshape(b, hv, nc, cs)
        cum = decay.cumsum(-1)
        lower = torch.ones(cs, cs, dtype=torch.bool, device=query.device).tril()
        pair = torch.where(lower, (cum.unsqueeze(-1) - cum.unsqueeze(-2)),
                           torch.full((), float("-inf"), device=query.device)).exp()
        ut = (k_beta @ key.transpose(-1, -2)) * pair
        intra = (query @ key.transpose(-1, -2)) * pair
        decayed_k_beta = k_beta * cum.exp().unsqueeze(-1)
        if solve == "linalg":
            new_values = torch.linalg.solve_triangular(ut, v_beta, upper=False, unitriangular=True)
            k_cumdecay = torch.linalg.solve_triangular(ut, decayed_k_beta, upper=False, unitriangular=True)
        elif solve in ("recursive", "blocked"):
            rhs = torch.cat((v_beta, decayed_k_beta), dim=-1)  # one solve for both right-hand sides
            x = _solve_unit_lower_recursive(ut, rhs) if solve == "recursive" else _solve_unit_lower_blocked(ut, rhs)
            new_values, k_cumdecay = x[..., :dv], x[..., dv:]
        else:
            inv = _unit_lower_inverse_doubling(ut) if solve == "doubling" else _unit_lower_inverse_rowupdate(ut)
            new_values, k_cumdecay = inv @ v_beta, inv @ decayed_k_beta
        query = query * cum.exp().unsqueeze(-1)
        key = key * (cum[..., -1:] - cum).exp().unsqueeze(-1)
        chunk_decay = cum[..., -1].exp()[..., None, None]
        out, state = chunk_recurrence(new_values, k_cumdecay, query, key, intra, chunk_decay)
        out = out.reshape(b, hv, nc * cs, dv)[:, :, :t]
        return out.transpose(1, 2).to(initial_dtype).contiguous(), (state if output_final_state else None)

    return chunk_gated_delta_rule


_NKI = {}


def make_nki_chunk_gated_delta_rule(dtype=torch.float32, algorithm: str = "schur", device=None):
    """GDN prefill via nkilib.experimental.gdn.gdn_cte (Apache-2.0), wrapped for torch.compile.

    Stateless fresh prefill only. Q/K are L2-normalized in FP32 before the kernel; the kernel's
    recurrent state accumulates in FP32.
    """
    from nkilib.experimental.gdn import build_mask_pack, gdn_cte
    from torch_neuronx.nki_hop import wrap_nki

    if "kernel" not in _NKI:
        _NKI["kernel"] = wrap_nki(gdn_cte)
    if device is None:
        device = torch.neuron.current_device()
    mask = torch.from_numpy(build_mask_pack()).to(device)  # built eagerly, captured as a constant
    kernel = _NKI["kernel"]

    def chunk_gated_delta_rule(query, key, value, g, beta, chunk_size=None, initial_state=None,
                               output_final_state=False, use_qk_l2norm_in_kernel=False, **kwargs):
        if initial_state is not None:
            raise ValueError("nki GDN path supports stateless prefill only")
        if query.shape[1] % 128 or query.shape[-1] != 128 or value.shape[-1] != 128:
            raise ValueError("unsupported GDN shape for nki path")
        initial_dtype = query.dtype
        q = query.transpose(1, 2).float()
        k = key.transpose(1, 2).float()
        if use_qk_l2norm_in_kernel:
            q, k = _l2norm(q), _l2norm(k)
        q, k = q.to(dtype).contiguous(), k.to(dtype).contiguous()
        v = value.transpose(1, 2).to(dtype).contiguous()
        decay = g.transpose(1, 2).float().contiguous()
        strength = beta.transpose(1, 2).to(dtype).contiguous()
        out, _ = kernel[2](q, k, v, decay, strength, scale=q.shape[-1] ** -0.5, algorithm=algorithm,
                           mask_pack=mask)
        return out.transpose(1, 2).to(initial_dtype).contiguous(), None

    return chunk_gated_delta_rule


def causal_conv1d_torch(x, weight, bias=None, activation=None, **kwargs):
    """x [B, C, T], weight [C, K]; depthwise causal conv (left pad K-1)."""
    k = weight.shape[-1]
    y = F.conv1d(F.pad(x, (k - 1, 0)), weight.unsqueeze(1), bias, groups=x.shape[1])
    return F.silu(y) if activation in ("silu", "swish") else y


_ROPE = {"orig": q35.apply_rotary_pos_emb, "fp32": False}


def apply_rotary_pos_emb_fp32(q, k, cos, sin, *args, **kwargs):
    """Apply rotary in FP32 and cast q/k back. On Neuron the BF16 elementwise rotary showed 6-48x the BF16-CPU
    error at q/k (growing with position, found by per-stage attention validation); FP32 removes it."""
    dt = q.dtype
    qe, ke = _ROPE["orig"](q.float(), k.float(), cos.float(), sin.float(), *args, **kwargs)
    return qe.to(dt), ke.to(dt)


def patch_qwen35(gdn_solve: str = "doubling", chunk_size: int = 64, conv: str = "torch", rope_fp32=None):
    """rope_fp32: None reads DECIDER_ROPE_FP32 (default "0": upstream BF16 rotary with FP32-built tables).
    CPU reference paths pass False (upstream BF16)."""
    if rope_fp32 is None:
        rope_fp32 = os.environ.get("DECIDER_ROPE_FP32", "0") == "1"
    _ROPE["fp32"] = bool(rope_fp32)
    q35.apply_rotary_pos_emb = apply_rotary_pos_emb_fp32 if rope_fp32 else _ROPE["orig"]
    if gdn_solve in ("nki", "nki_bf16"):
        q35.torch_chunk_gated_delta_rule = make_nki_chunk_gated_delta_rule(
            torch.bfloat16 if gdn_solve == "nki_bf16" else torch.float32)
    elif gdn_solve != "upstream":
        q35.torch_chunk_gated_delta_rule = make_chunk_gated_delta_rule(gdn_solve, chunk_size)
    if conv == "torch":
        q35.causal_conv1d_fn = causal_conv1d_torch


def rotary_tables(torso: nn.Module, max_len: int = BUCKETS[-1], dtype=torch.bfloat16):
    """cos/sin [1, max_len, rot_dim] computed once on CPU in FP32 by a fresh rotary module built from the config.

    A fresh module is required: casting the torso to BF16 also casts its `inv_freq` buffer, and tables built from
    BF16-rounded frequencies drift with position (angle error = position x frequency error), which showed up
    as growing attention error at 2048-4096 tokens.
    Text-only inputs give identical position ids on all mRoPE streams, so the interleaved recomposition is the
    identity and the table depends only on position; removing it from the graph avoids in-place slice writes.
    """
    rot = q35.Qwen3_5TextRotaryEmbedding(config=torso.config).to("cpu", torch.float32)
    pos = torch.arange(max_len).view(1, 1, -1).expand(3, 1, -1)
    x = torch.zeros(1, dtype=torch.float32)
    with torch.no_grad():
        cos, sin = rot(x, pos)
    return cos.to(dtype), sin.to(dtype)


class Block(nn.Module):
    """A run of consecutive decoder layers with a precomputed rotary table (no masks: causal right-padding)."""

    def __init__(self, layers):
        super().__init__()
        self.layers = nn.ModuleList(layers)

    def forward(self, h, cos, sin):
        for layer in self.layers:
            h = layer(h, position_embeddings=(cos, sin), attention_mask=None, position_ids=None,
                      past_key_values=None, use_cache=False)
        return h


class Decider(nn.Module):
    def __init__(self, torso: nn.Module, head: nn.Module):
        super().__init__()
        self.torso = torso
        self.head = head
        self.blocks = None

    def build_blocks(self, size: int = BLOCK_SIZE):
        layers = list(self.torso.layers)
        self.blocks = nn.ModuleList(Block(layers[i:i + size]) for i in range(0, len(layers), size))
        dev = self.torso.embed_tokens.weight.device
        tdt = torch.float32 if _ROPE["fp32"] else self.torso.embed_tokens.weight.dtype
        cos, sin = (t.to(dev) for t in rotary_tables(self.torso, dtype=tdt))
        self.register_buffer("rope_cos", cos, persistent=False)
        self.register_buffer("rope_sin", sin, persistent=False)

    def prelude(self, input_ids):
        t = input_ids.shape[1]
        return self.torso.embed_tokens(input_ids), self.rope_cos[:, :t], self.rope_sin[:, :t]

    def postlude(self, h, last_index, option_indices):
        hidden = self.torso.norm(h)[0]
        answer = hidden.index_select(0, last_index).float()  # [1, H]
        options = hidden.index_select(0, option_indices).float().unsqueeze(0)  # [1, K, H]
        return self.head(answer, options)[0]

    def forward(self, input_ids: torch.Tensor, last_index: torch.Tensor, option_indices: torch.Tensor):
        """input_ids [1, T] int; last_index [1] int; option_indices [MAX_OPTIONS] int -> raw logits [MAX_OPTIONS]."""
        if self.blocks is None:  # upstream torso path (in-graph rotary + mask construction)
            hidden = self.torso(input_ids=input_ids, use_cache=False, return_dict=False)[0]
            return self.postlude_hidden(hidden[0], last_index, option_indices)
        h, cos, sin = self.prelude(input_ids)
        for block in self.blocks:
            h = block(h, cos, sin)
        return self.postlude(h, last_index, option_indices)

    def postlude_hidden(self, hidden, last_index, option_indices):
        answer = hidden.index_select(0, last_index).float()
        options = hidden.index_select(0, option_indices).float().unsqueeze(0)
        return self.head(answer, options)[0]


def compile_decider(model: "Decider", scope: str = "layer"):
    """scope='model': one fullgraph for the whole forward. scope='layer': one graph per decoder layer
    (identical layers share a compiled graph because parameters are graph inputs); embedding, rotary and
    the pointer head run as small eager/compiled pieces."""
    kw = dict(backend="neuron", fullgraph=True, dynamic=False)
    if scope == "model":  # upstream torso inside one graph
        return torch.compile(model, **kw)
    if scope in ("fast", "block"):  # precomputed rotary; one graph ('fast') or one graph per block
        model.build_blocks(BLOCK_SIZE)
        if scope == "fast":
            return torch.compile(model, **kw)
        for block in model.blocks:
            block.forward = torch.compile(block.forward, **kw)
        model.prelude = torch.compile(model.prelude, **kw)
        model.postlude = torch.compile(model.postlude, **kw)
        return model
    for layer in model.torso.layers:
        layer.forward = torch.compile(layer.forward, **kw)
    model.torso.norm.forward = torch.compile(model.torso.norm.forward, **kw)
    model.head.forward = torch.compile(model.head.forward, **kw)
    return model


def load_decider(weights_dir: str, torso_dtype=torch.bfloat16, attn: str = "sdpa") -> Decider:
    weights_path = Path(weights_dir)
    if not weights_path.is_dir():
        raise FileNotFoundError(f"local weights directory does not exist: {weights_path}")
    # Local artifacts only; no Hub download or remote revision lookup.
    config = AutoConfig.from_pretrained(weights_path, local_files_only=True)  # nosec B615
    config._attn_implementation = attn
    model = Decider(Qwen3_5TextModel(config), PointerHead(config.hidden_size, config.decider_pointer_dim))
    model.load_state_dict(load_file(str(weights_path / "model.safetensors")), strict=True, assign=True)
    model.requires_grad_(False).eval()
    model.torso.to(torso_dtype)
    model.head.to(torch.float32)
    return model


def choice_temperature(weights_dir: str) -> float:
    cfg = json.loads((Path(weights_dir) / "config.json").read_text())
    return float(cfg["decider_temperature"])


def bucket_for(n: int) -> int:
    for b in BUCKETS:
        if n <= b:
            return b
    raise ValueError(f"length {n} exceeds {BUCKETS[-1]}")


def pack(ids, option_indices, bucket: int):
    """Right-pad ids to bucket, pad option indices to MAX_OPTIONS (pad slots point at index 0)."""
    n, k = len(ids), len(option_indices)
    x = torch.zeros(1, bucket, dtype=torch.int32)
    x[0, :n] = torch.tensor(ids, dtype=torch.int32)
    last = torch.tensor([n - 1], dtype=torch.int32)
    opt = torch.zeros(MAX_OPTIONS, dtype=torch.int32)
    opt[:k] = torch.tensor(option_indices, dtype=torch.int32)
    return x, last, opt
