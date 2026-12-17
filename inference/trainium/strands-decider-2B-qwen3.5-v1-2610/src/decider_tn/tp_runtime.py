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
"""Tensor-parallel runtime: every rank holds a shard; rank 0 drives requests.

Rank 0 calls `Driver.raw(...)`, which broadcasts one fixed-size int32 control tensor over a CPU gloo
group; worker ranks block in `worker_loop()`, receive it, and execute the same compiled call. All ranks
therefore issue identical collectives in identical order. Command codes: 1 = run, 2 = stop.
"""
from __future__ import annotations

import os
import time
from datetime import timedelta
from pathlib import Path

import torch
import torch.distributed as dist

from .model import BUCKETS, MAX_OPTIONS, choice_temperature, compile_decider, load_decider, pack, patch_qwen35
from .tp import shard_decider

ROOT = Path(os.environ.get("DECIDER_HOME", Path(__file__).resolve().parents[2]))
HEADER = 4  # cmd, bucket, n_ids, n_options
MAXLEN = BUCKETS[-1]
CTRL_LEN = HEADER + MAXLEN + 1 + MAX_OPTIONS


class Driver:
    def __init__(self):
        dist.init_process_group(backend="neuron")
        self.rank, self.world = dist.get_rank(), dist.get_world_size()
        self.ctrl = dist.new_group(backend="gloo", timeout=timedelta(days=30))  # idle server must not time out
        solve = os.environ.get("DECIDER_GDN_SOLVE", "nki")
        scope = os.environ.get("DECIDER_SCOPE", "block")
        env = os.environ.get("DECIDER_BUCKETS")
        self.buckets = tuple(sorted(int(b) for b in env.split(","))) if env else BUCKETS
        torch._dynamo.config.cache_size_limit = 64
        patch_qwen35(solve)
        wdir = str(ROOT / "weights/prepared")
        self.temperature = choice_temperature(wdir)
        self.device = torch.neuron.current_device()
        model = load_decider(wdir)
        if self.world > 1:
            shard_decider(model, self.rank, self.world)
        self.model = model.to(self.device)
        self.fn = compile_decider(self.model, scope)
        self.config = {"solve": solve, "scope": scope, "tp": self.world, "buckets": list(self.buckets),
                       "torso_dtype": "bfloat16", "head_dtype": "float32", "attn": "sdpa (NKI flash)",
                       "gdn": "nkilib gdn_cte (fp32)" if solve == "nki" else solve}

    def bucket(self, n: int) -> int:
        for b in self.buckets:
            if n <= b:
                return b
        raise ValueError(f"length {n} exceeds largest bucket {self.buckets[-1]}")

    @torch.inference_mode()
    def _execute(self, ctrl: torch.Tensor):
        bucket, n, k = (int(v) for v in ctrl[1:HEADER])
        ids = ctrl[HEADER:HEADER + n].tolist()
        opts = ctrl[HEADER + MAXLEN + 1:HEADER + MAXLEN + 1 + k].tolist()
        x, last, opt = pack(ids, opts, bucket)
        out = self.fn(x.to(self.device), last.to(self.device), opt.to(self.device))
        return out.cpu()[:k]

    def control(self, ids, option_indices, bucket=None) -> torch.Tensor:
        """Pack one question into the fixed-size control tensor (the only place that knows the layout)."""
        bucket = bucket or self.bucket(len(ids))
        if not 1 <= len(ids) <= bucket or not 2 <= len(option_indices) <= MAX_OPTIONS:
            raise ValueError("invalid lengths")
        opt_start = HEADER + MAXLEN + 1
        ctrl = torch.zeros(CTRL_LEN, dtype=torch.int32)
        ctrl[:HEADER] = torch.tensor([1, bucket, len(ids), len(option_indices)], dtype=torch.int32)
        ctrl[HEADER:HEADER + len(ids)] = torch.tensor(ids, dtype=torch.int32)
        ctrl[opt_start:opt_start + len(option_indices)] = torch.tensor(option_indices, dtype=torch.int32)
        return ctrl

    def raw(self, ids, option_indices, bucket=None):
        """Rank 0 only: run one question on all ranks; returns raw logits for the real options."""
        if self.rank != 0:
            raise RuntimeError("raw() must only be called on rank 0")
        ctrl = self.control(ids, option_indices, bucket)
        if self.world > 1:
            dist.broadcast(ctrl, src=0, group=self.ctrl)
        return self._execute(ctrl)

    def run_local(self, ids, option_indices, bucket=None):
        """Run on this rank only, without the control broadcast. Every rank must make the same call in the
        same order (used by the profiler, which drives all ranks in lockstep itself)."""
        return self._execute(self.control(ids, option_indices, bucket))

    def score(self, ids, option_indices):
        return self.raw(ids, option_indices).double() / self.temperature

    def warm(self, log=print):
        for b in self.buckets:
            t0 = time.perf_counter()
            self.raw([1] * 8, [3, 5], b)
            log(f"warm bucket {b}: {time.perf_counter() - t0:.1f}s")

    def stop_workers(self):
        if self.rank == 0 and self.world > 1:
            ctrl = torch.zeros(CTRL_LEN, dtype=torch.int32)
            ctrl[0] = 2
            dist.broadcast(ctrl, src=0, group=self.ctrl)

    def worker_loop(self):
        if self.rank == 0:
            raise RuntimeError("worker_loop() must not run on rank 0")
        ctrl = torch.zeros(CTRL_LEN, dtype=torch.int32)
        while True:
            dist.broadcast(ctrl, src=0, group=self.ctrl)
            if int(ctrl[0]) == 2:
                return
            self._execute(ctrl)
