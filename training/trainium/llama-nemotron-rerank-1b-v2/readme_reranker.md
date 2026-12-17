# Standalone Trainium cross-encoder reranker fine-tuner

`train_reranker_standalone.py` fine-tunes `nvidia/llama-nemotron-rerank-1b-v2`
(revision `828765652b05bd439c9789d2a6d093db1caa1443`) on AWS Trainium with native
TorchNeuron. It trains
with binary cross entropy on raw logits, using one positive and five hard negatives
per query, evaluates NDCG@10/MRR@10 before and after training, keeps the best epoch,
and verifies the exported checkpoint by reloading it and comparing its scores. 

## Hardware

Validated on a `trn2.3xlarge` (one Trainium2 device) using one logical NeuronCore
(`NEURON_RT_VISIBLE_CORES=0`, LNC2), Ubuntu 24.04 x86_64, Python 3.12.

## Results

Sample data (594 training pairs, one validation query), defaults, cold compiler cache.
Times are the trainer's own timer (`seconds` in `result.json`): training, evaluation,
checkpoint export and reload. They exclude the model download/load and the baseline
evaluation.

| Run | Optimizer updates | Timer | Step time |
|---|---|---|---|
| Smoke (`--smoke`) | 2 × 4 pairs | 166-190 s | first ~103-121 s (compile), then ~21-25 s |
| Full (2 epochs) | 10 (8 × 128 + 2 × 64 pairs) | 229-238 s | first ~38-41 s (compile), then 21.2-21.6 s per 128 pairs |

Both runs changed 123 model tensors and passed every finite, hash and reload check.
Validation NDCG@10/MRR@10 was 1.0 before and after training on the single held-out
query, so the sample run checks execution, not quality.

## Files

- `train_reranker_standalone.py` — command-line entry point.
- `reranker_data.py` — dataset validation, deterministic split and audit output.
- `reranker_service.py` — model adaptation, metrics, training, export and verification.
- `requirements_reranker.txt` — pinned packages of the tested environment.
- `OTel_reranker_sample_100.jsonl` — 100-row sample (default `--data`).

Environments, caches, weights, logs and checkpoints are created in a separate work
directory; nothing is written into this folder.

## Setup

**Prerequisites**

- A Trn2 host with the Neuron driver/runtime and a native TorchNeuron Python
  environment with exactly: Python 3.12, `torch==2.14.0`,
  `torch-neuronx==2.14.3.0.1+b1b6c66`, `neuronx-cc==2.28.7631.0+8f7b0cf5`,
  `nki==0.7.0+37713544100.gfede04bb` (tested runtime `2.35.30.0-d2725ccb8`). On the AWS
  Neuron Deep Learning AMI this is `/opt/aws_neuronx_venv_torch_neuronx_2_14_0`;
  elsewhere, use the environment where `python -c "import torch_neuronx"` works.
- A non-root user with access to the Neuron devices (the default `ubuntu` user on the
  Neuron AMI).
- A free NeuronCore 0: `/opt/aws/neuron/bin/neuron-ls` must show no process in the PID
  column (the tool is not on `PATH` in every shell).
- About 20 GB free disk for the work directory (a smoke plus a full run used 15 GB:
  weights 2.4 GB, packages 0.4 GB, and 2.5 GB per saved checkpoint). Check with
  `df -h "$HOME"`; if your home disk is smaller, put `RERANKER_WORK_DIR` on a larger
  disk in step 1.
- Git and outbound HTTPS to GitHub, Hugging Face and the package indexes in
  `requirements_reranker.txt`.

**Get the folder onto the host** (`git clone` or copy it), then `cd` into it. Run every
block below **from inside this folder**, in Bash.

**1. Choose the base and work directories** (repeat in every new shell):

```bash
export NEURON_BASE_ENV=/opt/aws_neuronx_venv_torch_neuronx_2_14_0   # your native TorchNeuron env
export RERANKER_WORK_DIR="$HOME/reranker-work"   # new, empty directory on a disk with ~20 GB free
```

**2. Create the application environment** (once). The block runs in a subshell, so an
error stops the block without closing your terminal:

```bash
(
set -euo pipefail
recipe_dir="$(pwd -P)"
base_env="$(cd "${NEURON_BASE_ENV:?Set NEURON_BASE_ENV first}" && pwd -P)"
mkdir -p "${RERANKER_WORK_DIR:?Set RERANKER_WORK_DIR first}"/{tmp,pip-cache,weights,compiled}
work_dir="$(cd "$RERANKER_WORK_DIR" && pwd -P)"
export base_env work_dir
export TMPDIR="$work_dir/tmp" PIP_CACHE_DIR="$work_dir/pip-cache"
export TORCH_DEVICE_BACKEND_AUTOLOAD=0
"$base_env/bin/python" - <<'PYSETUP'
import importlib.metadata as m
import os
from pathlib import Path
import subprocess
import sys
import sysconfig

base = Path(os.environ["base_env"]).resolve()
work = Path(os.environ["work_dir"]).resolve()
expected = {"torch": "2.14.0", "torch-neuronx": "2.14.3.0.1+b1b6c66",
            "neuronx-cc": "2.28.7631.0+8f7b0cf5", "nki": "0.7.0+37713544100.gfede04bb"}
versions = {name: m.version(name) for name in expected}
if sys.version_info[:2] != (3, 12):
    sys.exit(f"Python 3.12 required, found {sys.version}")
if versions != expected:
    sys.exit(f"Base environment versions differ: {versions}")
venv = work / "venv"
if venv.exists():
    sys.exit("Environment already exists; choose a new RERANKER_WORK_DIR")
subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
site = sysconfig.get_paths()["purelib"]
(venv / "lib/python3.12/site-packages/neuron-base.pth").write_text(
    f"import site; site.addsitedir({site!r})\n")
PYSETUP
source "$work_dir/venv/bin/activate"
export PATH="$work_dir/venv/bin:$base_env/bin:$PATH"
python -m pip install -r "$recipe_dir/requirements_reranker.txt"
python -m pip check
python -c 'import torch, torch_neuronx; print(torch.__version__, torch.neuron.is_available())'
)
```

Success ends with `No broken requirements found.` and `2.14.0+cu130 True` (the last
word, `True`, means the Neuron device is available). Lines such as `Not uninstalling
huggingface-hub at /opt/... outside environment` are expected: the application
environment installs its own versions of a few packages without changing the base. The
environment uses the base packages in place, so keep the base at the same path.

**3. Enter the environment** (after step 1, in every new shell):

```bash
recipe_dir="$(pwd -P)"
work_dir="$(cd "$RERANKER_WORK_DIR" && pwd -P)"
base_env="$(cd "$NEURON_BASE_ENV" && pwd -P)"
source "$work_dir/venv/bin/activate"
export PATH="$work_dir/venv/bin:$base_env/bin:$PATH"
export TMPDIR="$work_dir/tmp" TORCH_DEVICE_BACKEND_AUTOLOAD=0
export NEURON_RT_VISIBLE_CORES=0 NEURON_LOGICAL_NC_CONFIG=2 OMP_NUM_THREADS=4
export HF_HOME="$work_dir/weights/hf-home" XDG_CACHE_HOME="$work_dir/xdg-cache"
export NKI_ENABLE_TRACE_CACHE=0
unset PYTHONPATH
```

## Data

Each JSONL row is an object with `anchor`, `positive` and `negative_1` to `negative_5`;
extra columns (such as `answer`) are ignored:

```json
{"anchor":"query","positive":"relevant passage","negative_1":"irrelevant passage","negative_2":"irrelevant passage","negative_3":"irrelevant passage","negative_4":"irrelevant passage","negative_5":"irrelevant passage"}
```

Each query becomes `1 + --n_neg` pairs labeled 1.0 (positive) and 0.0 (negatives), in
NVIDIA's template `question:{query} \n \n passage:{document}`, left-padded and truncated
to `--max_len`. Empty text, a positive repeated as a negative, and query or passage
overlap between the training and validation splits are errors.

## Run

Check the data and split without a device (standard library only; any Python 3.9+):

```bash
python3 train_reranker_standalone.py --prepare_only --out /tmp/reranker-preparation
```

It prints nothing on success and writes `config.json`, `audit.json`
(`"training_pairs": 594` for the sample) and `split.json`.

On the Trainium host, after step 3, run the smoke test (two full-model updates,
evaluation, export and reload; about 3-5 minutes on first run, most of it compiling):

```bash
cd "$work_dir"
python -I -u "$recipe_dir/train_reranker_standalone.py" \
  --weights "$work_dir/weights" --cache "$work_dir/compiled" \
  --out "$work_dir/smoke-01" --smoke > "$work_dir/smoke-01.log" 2>&1
python -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["status"])' "$work_dir/smoke-01/result.json"
```

It prints `completed`. Follow progress from another shell with `tail -f
"$work_dir/smoke-01.log"` (one JSON line per optimizer update). On an error, the log and
`smoke-01/failure.json` contain it. Warnings in the log that `use_return_dict` is
deprecated, and a `UserWarning` from `torch/fx/experimental/proxy_tensor.py`, are
harmless.

Full two-epoch training (about 4-6 minutes), checked the same way:

```bash
python -I -u "$recipe_dir/train_reranker_standalone.py" \
  --weights "$work_dir/weights" --cache "$work_dir/compiled" \
  --out "$work_dir/full-01" > "$work_dir/full-01.log" 2>&1
python -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["status"])' "$work_dir/full-01/result.json"
```

Use a new `--out` for every run (existing directories are refused). The trained model
is `$work_dir/full-01/final/`, loadable with
`AutoModelForSequenceClassification.from_pretrained(path, trust_remote_code=True)`.

### Batch geometry

`--batch` (64) is the logical batch and `--microbatch` (4) the physical batch; two
logical batches accumulate per update (128 pairs). With the sample, 594 pairs give 9
logical batches per epoch (18 pairs dropped), so 5 updates per epoch, the last with 64
pairs. Microbatch losses are weighted by their share of the update. The full run uses
AdamW (betas 0.9/0.999, eps 1e-8, no weight decay), gradient clipping at 1.0, BF16
weights, gradient checkpointing and a linear schedule with 10% warmup (rounded up), so
the first of the 10 updates has learning rate 0. Smoke uses no warmup.

## Arguments

| Flag | Default | Meaning |
|---|---|---|
| `--data` | sample JSONL beside the script | Input rows |
| `--out` | `output` | New output directory (relative to the working directory) |
| `--weights` | `./weights` | Model download cache |
| `--cache` | `./compiled` | Neuron compiler cache and debug-artifact root |
| `--max_len` | `1024` | Padded/truncated sequence length |
| `--batch` | `64` | Logical training batch |
| `--microbatch` | `4` | Physical batch; must divide `--batch` |
| `--gradient_accumulation` | `2` | Logical batches per update |
| `--epochs` | `2` | Full-run epochs |
| `--lr` | `1e-5` | Peak learning rate |
| `--n_neg` | `5` | Negative columns per query |
| `--eval_frac` | `0.003` | Held-out fraction of queries |
| `--seed` | `42` | Split and shuffle seed |
| `--prepare_only` | off | Validate and split only; no model download or device |
| `--smoke` | off | Two optimizer updates plus all verification |

The model and revision are fixed in `reranker_service.py` because the compatibility
adaptations are model-specific. A full run that would plan only one update is rejected
(its only update would have learning rate 0).

## Output

Under `--out`:

- `config.json`, `audit.json`, `split.json` — settings, data audit, split membership as
  SHA-256 row IDs (no dataset text).
- `environment.json`, `placement.json`, `lengths.json`, `mask-parity.json` — package
  versions, device placement, token lengths, attention-mask check.
- `baseline.json`, `steps.json`, `epoch-<n>.json` — metrics before training, per-update
  loss/gradient norm/learning rate/seconds, per-epoch metrics.
- `checkpoint-<n>/` — weights, tokenizer and model code per epoch (no optimizer state;
  resuming is not supported).
- `final/` — the selected checkpoint (highest validation NDCG@10; ties keep the earlier
  epoch).
- `result.json` — `status: completed` after all checks pass, with update count, changed
  tensors, baseline/trained metrics and `seconds`; `failure.json` if an exception occurs.

## Notes

- Compiled graphs are cached in `--cache`; later runs with the same shapes skip most of
  the compile time.

## References

- Model: https://huggingface.co/nvidia/llama-nemotron-rerank-1b-v2
- Native TorchNeuron: https://huggingface.co/blog/hf-torchneuron
- AWS Neuron documentation: https://awsdocs-neuron.readthedocs-hosted.com/en/latest/torch/index.html
