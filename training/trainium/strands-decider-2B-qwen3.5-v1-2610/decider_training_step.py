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
"""One optimizer update: padded microbatches, loss scaling and gradient clipping."""

from dataclasses import dataclass
import time

import torch
import torch.distributed as dist

from decider_checkpoints import local_tensor
from decider_recipe_utils import require

# The Gated DeltaNet chunk rule pads sequences to multiples of 64 internally.
GDN_CHUNK = 64


@dataclass(frozen=True)
class StepConfig:
    rank: int
    world: int
    pad_to: int
    seed: int
    # The CLI always uses Neuron. CPU permits isolated numerical unit tests.
    device: str = "neuron"
    # Pad each prompt to the next multiple of this, capped at pad_to. Each
    # distinct padded length compiles its own static graphs once.
    length_bucket: int = 0
    # Batched (foreach) gradient-norm and clipping kernels instead of a Python loop.
    foreach: bool = False


@dataclass
class DropoutSeed:
    value: int = 42


def padded_length(length, *, pad_to, length_bucket):
    """Static sequence length for a prompt; 0 disables bucketing (always pad_to)."""
    require(
        length <= pad_to,
        f"Prompt length {length} exceeds padding {pad_to}; refusing truncation",
    )
    if not length_bucket:
        return pad_to
    return min(pad_to, -(-length // length_bucket) * length_bucket)


def prepare_batch(batch, *, pad_to, pad_token_id, device, length_bucket=0):
    length = batch["input_ids"].shape[1]
    target = padded_length(length, pad_to=pad_to, length_bucket=length_bucket)
    batch["input_ids"] = torch.nn.functional.pad(
        batch["input_ids"],
        (0, target - length),
        value=pad_token_id,
    )
    batch["attention_mask"] = torch.nn.functional.pad(
        batch["attention_mask"],
        (0, target - length),
    )
    return {key: value.to(device) for key, value in batch.items()}


def validate_and_clip_gradients(model, *, device, foreach=False):
    """Global-norm clip at 1 with one host transfer for the finiteness check.

    Any NaN/Inf gradient element makes the reduced squared norm nonfinite, so a
    single scalar check replaces copying every gradient shard to the host.
    """
    parameters = list(model.named_parameters())
    grads = []
    for name, parameter in parameters:
        require(parameter.requires_grad and parameter.grad is not None, name)
        grad = local_tensor(parameter.grad)
        require(grad.device.type == device, name)
        grads.append(grad)
    if foreach:
        norms = torch._foreach_norm([grad.float() for grad in grads])
        norm_sq = torch.stack(norms).square().sum()
    else:
        norm_sq = torch.zeros((), device=device)
        for grad in grads:
            norm_sq += grad.float().square().sum()
    dist.all_reduce(norm_sq)
    norm = norm_sq.sqrt()
    if not bool(torch.isfinite(norm).cpu()):
        # Name the first offending local shard; rare path, so host copies are fine.
        bad = [
            name
            for name, parameter in parameters
            if not torch.isfinite(local_tensor(parameter.grad).cpu()).all()
        ]
        raise ValueError(
            "Nonfinite gradient norm"
            + (": " + ", ".join(bad[:8]) if bad else " (on another rank)")
        )
    scale = (1.0 / (norm + 1e-6)).clamp(max=1.0)
    if foreach:
        torch._foreach_mul_(grads, scale)
    else:
        for grad in grads:
            grad.mul_(scale)
    return norm


def _synchronize(device):
    if device == "neuron":
        torch.neuron.synchronize()


def train_step(model, optimizer, collator, group, *, step, config, dropout_seed, log):
    require(bool(group), "Training batch is empty")
    started = time.perf_counter()
    optimizer.zero_grad(set_to_none=True)
    losses, lengths = [], []
    # Dummy slots contribute zero loss; world/group_size compensates FSDP's mean.
    for slot in range((len(group) + config.world - 1) // config.world):
        dropout_seed.value = (
            config.seed + step * 1_000_000 + slot * config.world + config.rank
        )
        index = config.rank + slot * config.world
        batch = prepare_batch(
            collator([group[index if index < len(group) else 0]]),
            pad_to=config.pad_to,
            pad_token_id=model.tokenizer.pad_token_id,
            device=config.device,
            length_bucket=config.length_bucket,
        )
        lengths.append(int(batch["input_ids"].shape[1]))
        with torch.autocast(config.device, dtype=torch.bfloat16):
            loss = model(**batch)["loss"] * (
                config.world / len(group) if index < len(group) else 0.0
            )
        loss.backward()
        losses.append((slot, index < len(group), loss.detach()))
    _synchronize(config.device)
    backward_done = time.perf_counter()
    # One host transfer for all microbatch losses instead of one per microbatch.
    values = torch.stack([loss for _, _, loss in losses]).cpu().tolist()
    for (slot, real, _), value, length in zip(losses, values, lengths):
        require(torch.isfinite(torch.tensor(value)), "Nonfinite microbatch loss")
        log(
            "microbatch",
            step=step + 1,
            slot=slot,
            loss=value,
            real=real,
            padded_length=length,
        )
    norm = validate_and_clip_gradients(model, device=config.device, foreach=config.foreach)
    clip_done = time.perf_counter()
    optimizer.step()
    _synchronize(config.device)
    finished = time.perf_counter()
    fields = dict(
        step=step + 1,
        grad_norm=float(norm.cpu()),
        seconds=dict(
            forward_backward=backward_done - started,
            clip=clip_done - backward_done,
            optimizer=finished - clip_done,
            total=finished - started,
        ),
    )
    if config.device == "neuron":
        fields["peak_device_bytes"] = torch.neuron.max_memory_allocated()
    log("optimizer_step", **fields)
