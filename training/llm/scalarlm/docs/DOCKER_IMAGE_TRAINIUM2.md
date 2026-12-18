# ScalarLM server image: AWS Trainium2

Status: **build, environment and base-serving runtime validated on 2026-12-18** from public
SDK 2.34 Neuron DLC images (see [Build validation](#build-validation-2026-12-18) and
[Runtime validation](#runtime-validation-2026-12-18)); real LoRA training smoke,
checkpoint/export and GRPO gates remain pending. The earlier README's Gemma4 test claim is
not acceptance evidence.
Client setup and GPU workflows remain in [the client README](../readme_scalarlm.md).
See the [canonical hardware image table](../readme_scalarlm.md#server-image).

## Recipe

| Component | Source contract |
|---|---|
| Serving base | `NEURON_BASE`: `public.ecr.aws/neuron/pytorch-inference-vllm-neuronx:0.32.0.1.3.0-neuronx-py314-sdk2.34.0-ubuntu26.04` (validated build + serving runtime; manifest digest `sha256:5e6ce20def3edaef4001a3c682e7d3544aa3c533dd9ed60a9ccd35d51c0f8170`) |
| Training base | `NEURON_TRAIN_BASE`: `public.ecr.aws/neuron/torch-neuronx:2.14.3.1-neuronx-py314-sdk2.34.0-ubuntu26.04` (validated build; Python 3.14 + torch 2.14 + torch-neuronx; manifest digest `sha256:b348b5ff5df62eba946f671e7ffd298fd0fd5ae34862529208854aeb4b5a12a8`) |
| Build | `../repo/Dockerfile.trainium`, selected by `TARGET=trainium` |
| Output target | `farbodatdocker/scalarlm:trainium2-v1.0`, not a verified release |
| Server | API, SDK, Slurm and canonical `ml/` copied into `/app/cray`; serving Python remains `/opt/conda/bin/python` |
| Training | Train-base `/usr/local` (Python + torch-neuronx + `/workspace` source checkouts) copied to the runtime image, exposed as `/opt/venv -> /usr/local`; generated `train_job_entrypoint_neuron.sh` sources `neuron_train_env.sh` |
| Defaults | `VLLM_TARGET_DEVICE=neuron`, `SCALARLM_DTYPE=bfloat16`, `NEURON_RT_VIRTUAL_CORE_SIZE=2` |
| Startup | Recipe clears `ENTRYPOINT`; build wrapper adds `CMD ["/app/cray/scripts/start_one_server.sh"]` |

The public SDK 2.34 serving base provides Neuron runtime libraries, Ubuntu 26.04 packages
including `libarchive13t64`, `slurm-wlm`, `libslurm-dev`; it does **not** provide
`/opt/venv`, `/opt/neuron-beta` or `libpython3.12t64`. The training base provides Python
3.14 with torch/torch-neuronx under `/usr/local` and source checkouts under `/workspace`
(`torch_neuronx`, `torchao_neuron`, `torchtitan_neuron`); it does not provide `/opt/venv`
or `/opt/neuron-beta` either. `Dockerfile.trainium` installs `transformers==5.17.0` and
`huggingface_hub<2.0` in the training stage (the training base pins huggingface_hub 2.x,
which conflicts with transformers 5.17), copies `/usr/local` and the `/workspace` checkouts
into the runtime image, and runs `ldconfig`; `neuron_train_env.sh` prepends `/usr/local/lib`
to `LD_LIBRARY_PATH` before `/opt/aws/neuron/lib`.
Ubuntu 26.04 ships Slurm 25.11: `infra/slurm_src/cgroup_docker.c` provides the extra
25.11 cgroup-plugin symbols needed by `libslurmfull`, and the image removes
`/usr/lib/x86_64-linux-gnu/slurm-wlm/gpu_nrt.so`, whose unresolved
`gpu_common_underscorify_tolower` symbol prevents `slurmd` from starting. ScalarLM maps
Neuron devices into Slurm GRES explicitly via `gres.conf` core links, so the auto-detect
plugin is not needed.

## Build candidate

Run from `training/llm/scalarlm`. Substitute immutable base image references supplied by
the Trainium agent. The helper synchronizes `ml/` into `repo/ml/` before building.

```bash
cd docs
TARGET=trainium IMAGE_TAG=trainium2-v1.0 \
  NEURON_BASE='public.ecr.aws/neuron/pytorch-inference-vllm-neuronx:0.32.0.1.3.0-neuronx-py314-sdk2.34.0-ubuntu26.04' \
  NEURON_TRAIN_BASE='public.ecr.aws/neuron/torch-neuronx:2.14.3.1-neuronx-py314-sdk2.34.0-ubuntu26.04' \
  ./build_image.sh

docker image inspect farbodatdocker/scalarlm:trainium2-v1.0 \
  --format '{{.Id}} {{.Size}} {{json .Config.Labels}} {{json .Config.Cmd}}'
```

The image has no `Entrypoint` key (the recipe clears it); inspecting `.Config.Entrypoint`
fails with `map has no entry for key "Entrypoint"`.

Release labels must identify the real committed code hash and
`Farbod Tavakkoli <farbodtavakoli@gmail.com>` as both maintainer and author.
The current helper can append a dirty suffix to the revision, including when `REVISION`
is supplied. Such output fails the release provenance gate; resolve that before release.
The helper's final generic GPU acceptance message is not Trainium validation.

## Candidate launch

This preserves the earlier eight device example, not a proven allocation. Replace model,
cache and plugin arguments only after confirming them on the target host.

```bash
docker run -d --name scalarlm \
  --device=/dev/neuron0 --device=/dev/neuron1 --device=/dev/neuron2 --device=/dev/neuron3 \
  --device=/dev/neuron4 --device=/dev/neuron5 --device=/dev/neuron6 --device=/dev/neuron7 \
  --shm-size=64g --ulimit memlock=-1 -p 8000:8000 -p 8001:8001 \
  -e SCALARLM_MODEL=/root/models/<serving-model> \
  -e SCALARLM_TENSOR_PARALLEL_SIZE=16 -e SCALARLM_MAX_GPUS_PER_NODE=16 \
  -e SCALARLM_VLLM_ARGS='<vLLM Neuron flags matching the compiled graphs>' \
  -v /path/to/models:/root/models:ro -v /path/to/hf-cache:/root/.cache/huggingface \
  farbodatdocker/scalarlm:trainium2-v1.0

docker logs scalarlm
curl http://localhost:8000/v1/health
```

Device discovery counts four logical cores per visible device. The training environment
selects the last `SLURM_NTASKS_PER_NODE` cores, based on original device numbers.
Preserve host device names. This does not establish that serving uses the first devices
or that concurrent training jobs are isolated; verify both before allowing overlap.

Neuron serving removes GPU-specific options such as memory utilization, max model length,
dtype and tool-parser flags; native multi-LoRA wiring preserves `--enable-lora` separately.
Use `--optimization-level=2` with `=` if required by the selected plugin. Compilation
duration, cache paths and cache reuse must be measured, not assumed.

## Candidate client workflow

Run from `training/llm/scalarlm` after client setup. This preserves the earlier Gemma4
example; it does not certify model support or memory fit. Use the small step count for
initial validation before increasing it.

```bash
export SCALARLM_API_URL=http://<trainium-host>:8000
python train.py --training_mode language_model --model_type gemma4 \
  --data_path data/llm_training_sample.json --adapter_type lora --r 32 --lora_alpha 32 \
  --target_modules all-linear --distribution_strategy pytorch_fsdp --reshard_after_forward \
  --llm_name google/gemma-4-31B-it --gpus 16 --nodes 1 --max_steps 2
python inference.py --test_data_path data/llm_training_sample.json \
  --model_name /root/models/<serving-model> --model_type gemma4 --inference_mode language_model
```

`--llm_name` selects the training checkpoint when serving uses a different model.
The inference example addresses the served base, not the training job's adapter.
The earlier `hsdp_shard_size: 16`, sequence 1024 and batch 1 settings are candidates,
not verified requirements. Confirm decoder targets, FSDP behavior and memory use on hardware.

The base Neuron branch does not enable live adapter serving by itself; native multi-LoRA
(`--enable-lora` plus `/v1/load_lora_adapter`) is wired separately. Do not claim job hash
inference or GRPO support. The proposed offline merge workflow remains to be validated:

```bash
cd ml
python -m adapters.merge_lora_and_push --job-dir <job> --repo-id <id> \
  --dry-run --output-dir <dir>
```

After validating export, relaunch a container with `SCALARLM_MODEL` pointing at the merged
model. Confirm any required weight conversion separately. Ask before stopping a container
that this workflow did not start.

## Build validation (2026-12-18)

Built on a `trn2.48xlarge` Spot host (Ubuntu 26.04, SDK 2.34.0) from the exact public bases
above with the adapted `Dockerfile.trainium` (commit `8fe14248428d63ecf60571e0c535581e0ebdde22`):

- `docker build` completed (`local/scalarlm:trainium2-test`, **19.3 GB** / 19,312,126,376
  bytes / image ID `sha256:b1f25e804c966e97f44205927fd1d8b951d5c888d8a22c86c957a52e09d3790f`);
  final image copies train `/usr/local` and
  `/workspace/{torch_neuronx,torchao_neuron,torchtitan_neuron}`, links
  `/opt/venv -> /usr/local`, and runs `ldconfig`. Labels carry
  `org.opencontainers.image.revision=8fe14248428d63ecf60571e0c535581e0ebdde22`, author
  `Farbod Tavakkoli <farbodtavakoli@gmail.com>`, and
  `Config.Cmd=["/app/cray/scripts/start_one_server.sh"]`.
- Slurm 25.11 fixes validated on hardware: `slurmd` starts with the Docker cgroup plugin
  loaded, and a submitted training job transitions to `RUNNING` and `COMPLETED`.
- On the 45 GB root AMI, Docker 29's containerd snapshotter stores image layers under
  `/var/lib/containerd` (about 27 GB), not under the Docker data-root; move or symlink that
  directory onto the NVMe alongside the data-root or image export fails with
  `no space left on device`.
- Serving Python (`/opt/conda/bin/python`, 3.14.6): `vllm 0.32.0`, `vllm-neuron
  0.32.0.1.3.0`, `transformers 5.17.0`, `fastapi 0.136.3`, `torch 2.13.0+cpu`; `import vllm`
  succeeds.
- Training Python (`/opt/venv/bin/python`, 3.14.6, checked with `--device=/dev/neuron0` and
  after `source neuron_train_env.sh`): `torch 2.14.0+cpu`, `torch-neuronx
  2.14.3.1.4+c2c6277`, `transformers 5.17.0`, `peft 0.22.0`, `accelerate 1.16.0`,
  `huggingface-hub 1.33.0`, `tokenizers 0.23.3`, `datasets 5.2.0`; imports of `torch`,
  `torch_neuronx`, `transformers`, `peft`, `accelerate` and `cray_infra` succeed.
  `cray_megatron.megatron.grpo_loss` imports with `/app/cray/ml` on `PYTHONPATH` (training
  jobs copy `ml/` into the job directory and the entrypoint prepends it). Importing
  `torch_neuronx` requires a visible Neuron device; without one, torch backend autoload
  fails at import time.
- Generated `/app/cray/scripts/train_job_entrypoint_neuron.sh` (sources
  `neuron_train_env.sh`) and `/app/cray/ml` are present.

Container launch, API/vLLM health and generation are validated below; still pending: a real
LoRA training smoke, checkpoint/export and GRPO loop validation. A first 2-step
`Qwen/Qwen3-0.6B` LoRA attempt (2026-12-18) exercised model load, LoRA injection, Slurm job
launch and checkpoint writing, but logged a `torch-neuronx` compile-only host-read warning
at `torch.embedding` and produced non-finite/placeholder loss and checkpoint weights. It is
**not** training validation; numerical correctness on Neuron must be resolved before
enabling the training gate.

## Runtime validation (2026-12-18)

Base-serving smoke on `trn2.48xlarge` Spot with one visible device (`--device=/dev/neuron0`)
and model `Qwen/Qwen3-0.6B` (1.5 GB, local cached path):

```bash
NEURON_DEVICES=0 \
SCALARLM_MODEL_CACHE=/path/to/model-cache \
SCALARLM_VLLM_ARGS="--max-model-len=2048 --max-num-seqs=8 --max-num-batched-tokens=2048 --no-enable-prefix-caching" \
  test/live/run_live_server_tests.sh \
  --tag local/scalarlm:trainium2-test \
  --model /root/.cache/huggingface/hub/models--Qwen--Qwen3-0.6B/snapshots/<snapshot> \
  --target neuron --timeout 1800
```

Result:
- server ready after **328 s**; `/v1/health` reported `api: up`, `vllm: up` (megatron down
  without a training worker; `all: mixed`)
- all 5 live smoke tests passed: health, model listing, synchronous completion, queued SDK
  generation and streaming completion
- practical notes: pass `SCALARLM_MODEL` as a local path (or set a valid `HF_TOKEN`) because
  the baked default encrypted HF token can return `401 Unauthorized`; vLLM Neuron rejects
  automatic prefix caching when `max_num_batched_tokens >= max_model_len` unless
  `--no-enable-prefix-caching` is set (or chunked prefill is configured)
- still pending: real LoRA training smoke, checkpoint/export, GRPO loop

## Acceptance gates

| Gate | Evidence required from Trainium agent |
|---|---|
| Build and provenance | Exact base digests, successful build log, output digest and committed revision labels |
| Environment | Serving plugin imports, training Python imports and Neuron driver compatibility |
| Allocation | Actual core visibility, Slurm rank mapping and serving versus training isolation |
| API and serving | Startup logs, health response and a completed generation |
| Training | Small LoRA job with finite loss, intended ranks and a readable checkpoint |
| Resume and export | Checkpoint continuation, merged weights and generation from the merged model |
| Model and compilation | Model revision, dtype, sequence and batch settings, peak memory and cache reuse |

Build, environment and base-serving gates are validated (2026-12-18); training,
resume/export and end-to-end GRPO gates remain pending. Do not publish a verified support
claim until those results are recorded here.
