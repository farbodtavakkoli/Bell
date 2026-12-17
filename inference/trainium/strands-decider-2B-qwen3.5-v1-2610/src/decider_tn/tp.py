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
"""Manual tensor parallelism for the Qwen3.5 torso (head-sharded attention/GDN, column/row-sharded MLP).

Per layer: one all-reduce after the mixer output projection and one after the MLP down projection.
Embedding, norms and the pointer head are replicated. Works with world sizes 2 and 4.
"""
from __future__ import annotations

import os

import torch
import torch.distributed as dist
import torch.distributed._functional_collectives as funcol
from torch import nn


FP32_REDUCE = os.environ.get("DECIDER_TP_FP32_REDUCE", "0") == "1"


class AllReduceLinear(nn.Module):
    """Row-parallel linear: local partial product followed by a sum all-reduce."""

    def __init__(self, linear: nn.Linear, group):
        super().__init__()
        self.linear = linear
        self.group = group

    def forward(self, x):
        y = self.linear(x)
        if FP32_REDUCE:  # sum the rank partials in FP32 (one BF16 rounding instead of one per reduction step)
            return funcol.all_reduce(y.float(), "sum", self.group).to(y.dtype)
        return funcol.all_reduce(y, "sum", self.group)


def _rows(lin: nn.Linear, idx: torch.Tensor) -> nn.Linear:
    out = nn.Linear(lin.in_features, idx.numel(), bias=lin.bias is not None, dtype=lin.weight.dtype)
    out.weight = nn.Parameter(lin.weight.data[idx].clone(), requires_grad=False)
    if lin.bias is not None:
        out.bias = nn.Parameter(lin.bias.data[idx].clone(), requires_grad=False)
    return out


def _cols(lin: nn.Linear, idx: torch.Tensor) -> nn.Linear:
    out = nn.Linear(idx.numel(), lin.out_features, bias=False, dtype=lin.weight.dtype)
    out.weight = nn.Parameter(lin.weight.data[:, idx].clone(), requires_grad=False)
    if lin.bias is not None:
        raise ValueError("row-parallel sharding expects a bias-free Linear")
    return out


def _span(start, n):
    return torch.arange(start, start + n)


def shard_attention(attn, rank, world, group):
    cfg = attn.config
    hd, nq, nkv = attn.head_dim, cfg.num_attention_heads, cfg.num_key_value_heads
    if nq % world:
        raise ValueError(f"num_attention_heads={nq} is not divisible by world size {world}")
    q_local = nq // world
    q_heads = range(rank * q_local, (rank + 1) * q_local)
    group_size = nq // nkv
    kv_heads = sorted({h // group_size for h in q_heads})
    if len(kv_heads) != 1:
        raise ValueError("each rank's query heads must map to one KV head")
    kv = kv_heads[0]
    # q_proj rows are laid out per head as [query(hd) | gate(hd)].
    q_idx = torch.cat([_span(h * 2 * hd, 2 * hd) for h in q_heads])
    attn.q_proj = _rows(attn.q_proj, q_idx)
    attn.k_proj = _rows(attn.k_proj, _span(kv * hd, hd))
    attn.v_proj = _rows(attn.v_proj, _span(kv * hd, hd))
    o_idx = torch.cat([_span(h * hd, hd) for h in q_heads])
    attn.o_proj = AllReduceLinear(_cols(attn.o_proj, o_idx), group)
    attn.num_key_value_groups = q_local  # local q heads per local kv head


def shard_gdn(gdn, rank, world, group):
    nk, nv, dk, dv = gdn.num_k_heads, gdn.num_v_heads, gdn.head_k_dim, gdn.head_v_dim
    if not (nk == nv and nk % world == 0):
        raise ValueError(f"GDN needs num_k_heads == num_v_heads divisible by world size {world}, got {nk}/{nv}")
    h = nk // world
    kd = gdn.key_dim
    q_idx = _span(rank * h * dk, h * dk)
    k_idx = kd + q_idx
    v_idx = 2 * kd + _span(rank * h * dv, h * dv)
    qkv_idx = torch.cat([q_idx, k_idx, v_idx])
    gdn.in_proj_qkv = _rows(gdn.in_proj_qkv, qkv_idx)
    conv = nn.Conv1d(qkv_idx.numel(), qkv_idx.numel(), gdn.conv_kernel_size, groups=qkv_idx.numel(),
                     padding=gdn.conv_kernel_size - 1, bias=gdn.conv1d.bias is not None,
                     dtype=gdn.conv1d.weight.dtype)
    conv.weight = nn.Parameter(gdn.conv1d.weight.data[qkv_idx].clone(), requires_grad=False)
    if gdn.conv1d.bias is not None:
        conv.bias = nn.Parameter(gdn.conv1d.bias.data[qkv_idx].clone(), requires_grad=False)
    gdn.conv1d = conv
    z_idx = _span(rank * h * dv, h * dv)
    gdn.in_proj_z = _rows(gdn.in_proj_z, z_idx)
    head_idx = _span(rank * h, h)
    gdn.in_proj_b = _rows(gdn.in_proj_b, head_idx)
    gdn.in_proj_a = _rows(gdn.in_proj_a, head_idx)
    gdn.dt_bias = nn.Parameter(gdn.dt_bias.data[head_idx].clone(), requires_grad=False)
    gdn.A_log = nn.Parameter(gdn.A_log.data[head_idx].clone(), requires_grad=False)
    gdn.out_proj = AllReduceLinear(_cols(gdn.out_proj, z_idx), group)
    gdn.num_k_heads = gdn.num_v_heads = h
    gdn.key_dim, gdn.value_dim = h * dk, h * dv
    gdn.conv_dim = qkv_idx.numel()


def shard_mlp(mlp, rank, world, group):
    i = mlp.intermediate_size
    if i % world:
        raise ValueError(f"intermediate_size={i} is not divisible by world size {world}")
    idx = _span(rank * (i // world), i // world)
    mlp.gate_proj = _rows(mlp.gate_proj, idx)
    mlp.up_proj = _rows(mlp.up_proj, idx)
    mlp.down_proj = AllReduceLinear(_cols(mlp.down_proj, idx), group)
    mlp.intermediate_size = i // world


def shard_decider(model, rank: int, world: int, group=None):
    group = group or dist.group.WORLD
    for layer in model.torso.layers:
        if hasattr(layer, "self_attn"):
            shard_attention(layer.self_attn, rank, world, group)
        if hasattr(layer, "linear_attn"):
            shard_gdn(layer.linear_attn, rank, world, group)
        shard_mlp(layer.mlp, rank, world, group)
    return model
