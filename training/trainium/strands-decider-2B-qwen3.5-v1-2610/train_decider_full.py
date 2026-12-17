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
"""Architecture-preserving, four-rank full-weight Decider training orchestration."""

import argparse
from functools import partial
import gc
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import traceback

import torch
import torch.distributed as dist
from torch.distributed.device_mesh import init_device_mesh
from torch.distributed.fsdp import MixedPrecisionPolicy, fully_shard

from decider_checkpoints import local_tensor, restore_checkpoint, save_checkpoint
from decider_recipe_utils import load_rows, require, StrictTokenizer, training_signature
from decider_gdn import GDN_KERNELS, install as install_gdn_kernel
from decider_training_step import GDN_CHUNK, DropoutSeed, StepConfig, train_step


def initialize_distributed(seed):
    import torch_neuronx  # Registers the native backend before group initialization.

    dist.init_process_group("neuron")
    torch.neuron.set_device(int(os.environ["LOCAL_RANK"]))
    torch.set_num_threads(2)
    torch.manual_seed(seed)
    torch._dynamo.config.recompile_limit = 64
    return dist.get_rank(), dist.get_world_size()


def log_event(output, rank, event, **fields):
    record = dict(time=time.time(), rank=rank, event=event, **fields)
    with (output / f"rank-{rank}.jsonl").open("a") as stream:
        stream.write(json.dumps(record) + "\n")
    print(json.dumps(record), flush=True)


def load_training_data(path):
    from training.data.format import Example

    rows = [Example.from_dict(row) for row in load_rows(path)]
    return rows, hashlib.sha256(path.read_bytes()).hexdigest()


def configure_fsdp_model(
    model, world, dropout_seed, *, param_dtype="fp32", activation_checkpointing=True
):
    mesh = init_device_mesh("neuron", (world,))
    if activation_checkpointing:
        model.torso.gradient_checkpointing_enable(
            gradient_checkpointing_kwargs={"use_reentrant": False}
        )
    # Optional: gather torso parameters in BF16 (halves FSDP traffic); gradients are
    # reduced and stored in FP32. The pointer head always keeps FP32 parameters.
    torso_kw = {}
    if param_dtype == "bf16":
        torso_kw["mp_policy"] = MixedPrecisionPolicy(
            param_dtype=torch.bfloat16, reduce_dtype=torch.float32
        )
    for layer in model.torso.layers:
        # Compile the layer body; FSDP hooks remain outside the compiled body.
        layer.forward = torch.compile(layer.forward, backend="neuron", dynamic=False)
        fully_shard(layer, mesh=mesh, reshard_after_forward=True, **torso_kw)
    fully_shard(model.torso.embed_tokens, mesh=mesh, reshard_after_forward=True, **torso_kw)
    fully_shard(model.head, mesh=mesh, reshard_after_forward=True)
    fully_shard(model, mesh=mesh, reshard_after_forward=True, **torso_kw)
    original_head = model.head.forward

    def head_fp32(*inputs):
        # This head is not activation-checkpointed. Seed by training position.
        if model.training:
            torch.neuron.manual_seed(dropout_seed.value)
        with torch.autocast("neuron", enabled=False):
            return original_head(*inputs)

    model.head.forward = head_fp32
    return model


def create_training_components(args, rank, world):
    from decider_model_io import load_full
    from training.data.collate import CollatorConfig, SystemOneCollator

    install_gdn_kernel(args.gdn_kernel)
    model = load_full(args.merged)
    model.config.temperature = 1.0
    model.config.temperature_by_kind = {}
    model.requires_grad_(True)
    model.to("neuron")
    collator = SystemOneCollator(
        StrictTokenizer(model.tokenizer, args.pad_to),
        CollatorConfig(max_length=args.pad_to, seed=args.seed + rank),
    )
    dropout_seed = DropoutSeed()
    configure_fsdp_model(
        model,
        world,
        dropout_seed,
        param_dtype=args.param_dtype,
        activation_checkpointing=args.activation_checkpointing == "on",
    )
    optimizer = torch.optim.AdamW(
        model.parameters(),
        lr=args.learning_rate,
        betas=(0.9, 0.95),
        weight_decay=0,
        foreach=args.foreach == "on",
    )
    return model, optimizer, collator, dropout_seed


def snapshot_parameters(model):
    return {
        name: local_tensor(parameter).detach().cpu().clone()
        for name, parameter in model.named_parameters()
    }


def validate_parameter_changes(model, before, log, *, device="neuron"):
    changed = [
        name
        for name, parameter in model.named_parameters()
        if not torch.equal(before[name], local_tensor(parameter).detach().cpu())
    ]
    # Vocabulary shards with no used tokens may remain unchanged locally.
    names = list(before)
    flags = torch.tensor([float(name in changed) for name in names], device=device)
    dist.all_reduce(flags)
    global_changed = [
        name for name, flag in zip(names, flags.cpu().tolist()) if flag > 0
    ]
    for prefix in ("head.", "torso.layers.", "torso.embed_tokens."):
        require(
            any(name.startswith(prefix) for name in global_changed),
            "No distributed parameter changed under " + prefix,
        )
    log("weights_changed", names=changed)
    log(
        "parameter_summary",
        tensors=len(before),
        changed_tensors=len(changed),
        global_changed_tensors=len(global_changed),
    )
    return global_changed


def copy_full_parameters(model, target, rank):
    """Gather each parameter and copy it straight into rank zero's export model.

    Every rank must take part in every gather. Copying one tensor at a time keeps
    rank zero at one full CPU model instead of a gathered state plus a model.
    """
    destination = dict(target.named_parameters()) if rank == 0 else None
    names = [name for name, _ in model.named_parameters()]
    if rank == 0:
        require(set(names) == set(destination), "Export parameter names differ")
    for name, parameter in model.named_parameters():
        value = parameter.full_tensor().detach().cpu()
        if rank == 0:
            with torch.no_grad():
                require(
                    destination[name].shape == value.shape,
                    "Export parameter shape differs: " + name,
                )
                destination[name].copy_(value)
        del value


def export_final_model(
    model, args, *, rank, world, signature, total_steps, row_count, log
):
    from decider_model_io import load_full, save_full

    exported = load_full(args.merged) if rank == 0 else None
    copy_full_parameters(model, exported, rank)
    if rank == 0:
        exported.config.temperature = 1.0
        exported.config.temperature_by_kind = {}
        save_full(exported, args.output / "final")
        log("full_export_saved", reload_pending=True)
        (args.output / "run.json").write_text(
            json.dumps(
                dict(
                    signature=signature,
                    steps=total_steps,
                    rows=row_count,
                    epochs=args.epochs,
                    world=world,
                    selection="last_step",
                    independent_quality_evaluation=False,
                ),
                indent=2,
            )
        )
    dist.barrier()


def run_training(args, rank, world, log):
    sys.path.insert(0, str(args.upstream))
    rows, data_sha = load_training_data(args.data)
    signature = training_signature(args, world)
    model, optimizer, collator, dropout_seed = create_training_components(
        args, rank, world
    )
    start_step = 0
    if args.resume:
        start_step = restore_checkpoint(
            args.resume,
            model,
            optimizer,
            collator,
            rank=rank,
            world=world,
            data_sha=data_sha,
            signature=signature,
        )
        log("resumed", step=start_step)
    before = snapshot_parameters(model)
    model.train()
    log(
        "training_start",
        parameters=sum(p.numel() for p in model.parameters()),
        world=world,
    )
    steps_per_epoch = (len(rows) + args.batch_size - 1) // args.batch_size
    total_steps = min(args.steps, args.epochs * steps_per_epoch)
    require(
        start_step < total_steps,
        "No remaining optimizer updates under the requested step limit",
    )
    if args.batch_size % world:
        log(
            "warning",
            message=f"batch size {args.batch_size} is not a multiple of {world} ranks; "
            "dummy microbatch slots spend compute on zero-loss passes",
        )
    config = StepConfig(
        rank=rank,
        world=world,
        pad_to=args.pad_to,
        seed=args.seed,
        length_bucket=args.length_bucket,
        foreach=args.foreach == "on",
    )
    for step in range(start_step, total_steps):
        offset = (step % steps_per_epoch) * args.batch_size
        group = rows[offset : offset + args.batch_size]
        train_step(
            model,
            optimizer,
            collator,
            group,
            step=step,
            config=config,
            dropout_seed=dropout_seed,
            log=log,
        )
        if (step + 1) % args.checkpoint_every == 0 or step + 1 == total_steps:
            save_checkpoint(
                args.output / f"step-{step+1}",
                model,
                optimizer,
                collator,
                step=step + 1,
                rank=rank,
                world=world,
                data_sha=data_sha,
                signature=signature,
            )
    validate_parameter_changes(model, before, log)
    del before
    gc.collect()
    export_final_model(
        model,
        args,
        rank=rank,
        world=world,
        signature=signature,
        total_steps=total_steps,
        row_count=len(rows),
        log=log,
    )


def main(args):
    log = None
    try:
        rank, world = initialize_distributed(args.seed)
        if rank == 0:
            args.output.mkdir(parents=True, exist_ok=False)
        dist.barrier()
        log = partial(log_event, args.output, rank)
        run_training(args, rank, world, log)
    except Exception:
        if log is not None:
            log("error", traceback=traceback.format_exc())
        raise
    finally:
        if dist.is_initialized():
            dist.destroy_process_group()


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("upstream", "merged", "data", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--pad-to", type=int, default=768)
    parser.add_argument(
        "--steps",
        type=int,
        default=2,
        help="Maximum total updates, including restored updates",
    )
    parser.add_argument("--epochs", type=int, default=1)
    parser.add_argument(
        "--batch-size",
        type=int,
        default=4,
        help="Global real examples per optimizer update; use a multiple of 4 ranks",
    )
    parser.add_argument(
        "--length-bucket",
        type=int,
        default=GDN_CHUNK,
        help="Pad prompts to the next multiple of this (capped at --pad-to); "
        "0 always pads to --pad-to",
    )
    parser.add_argument("--gdn-kernel", choices=GDN_KERNELS, default="block-inverse")
    parser.add_argument(
        "--param-dtype",
        choices=("fp32", "bf16"),
        default="fp32",
        help="dtype of FSDP-gathered torso parameters (bf16 halves gather traffic)",
    )
    parser.add_argument(
        "--activation-checkpointing",
        choices=("on", "off"),
        default="on",
        help="off saves the forward recompute but uses more device memory",
    )
    parser.add_argument(
        "--foreach",
        choices=("on", "off"),
        default="on",
        help="batched (foreach) AdamW update and gradient clipping; off uses per-tensor loops",
    )
    parser.add_argument("--learning-rate", type=float, default=5e-6)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--checkpoint-every", type=int, default=1)
    args = parser.parse_args(argv)
    for name in ("pad_to", "steps", "epochs", "batch_size", "checkpoint_every"):
        require(getattr(args, name) > 0, name + " must be positive")
    require(
        args.length_bucket >= 0 and args.length_bucket % GDN_CHUNK == 0,
        f"length-bucket must be 0 or a multiple of {GDN_CHUNK}",
    )
    require(0 < args.learning_rate < 1, "learning-rate must be between zero and one")
    require(
        0 <= args.seed < 2**31 and args.batch_size < 1_000_000,
        "seed/batch size exceeds supported range",
    )
    return args


if __name__ == "__main__":
    os.umask(0o077)
    main(parse_args())
