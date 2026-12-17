# Strands Decider full-parameter training on Trainium

Full-parameter fine-tuning of `StrandsAgents/strands-decider-2B-qwen3.5-v1-2610` on
one AWS Trainium2 host. The released LoRA adapter is first merged into the decoder
weights; then all 1,884,976,448 parameters (decoder, embeddings and pointer head) are
trained. The architecture is unchanged: 24 decoder layers (18 Gated DeltaNet,
6 attention) and the pointer head that scores answer options.

## Files

| File | Purpose |
|---|---|
| `setup_trainium_environment.py` | Creates the application venv and checks out the pinned upstream source |
| `requirements_decider_training.txt`, `constraints_neuron.txt` | Pinned dependencies; constraints keep pip from replacing the Neuron framework |
| `run_decider_training.sh` | Runs `preflight`, `prepare`, `train` or `verify` with the right environment |
| `prepare_decider_dataset.py` | Generates the synthetic training fixture and audits JSONL files |
| `prepare_decider_model.py` | Downloads the pinned release and merges LoRA into the decoder |
| `train_decider_full.py` + `decider_*.py` | Four-rank FSDP2 trainer: optimizer step, Gated DeltaNet rule, checkpoints, model I/O, input checks |
| `verify_decider_training.py` | Reloads the trained model and compares baseline and trained metrics |
| `probe_trainium_compilation.py` | Small compiled Neuron update used by `preflight` |

## Hardware

Validated on `trn2.3xlarge`: one Trainium2 device exposed as **four logical NeuronCores
at LNC=2** (96 GiB accelerator memory, 24 GiB per logical core). Training uses four
FSDP2 ranks. Trn1 is not supported.

Software: AWS Deep Learning AMI for Neuron, Ubuntu 24.04, SDK 2.33 native profile —
Python 3.12, torch 2.14.0, torch-neuronx 2.14.3.0.1+b1b6c66, neuronx-cc
2.28.7631.0+8f7b0cf5, NKI 0.7.0+37713544100.gfede04bb, driver 2.31.7.0, runtime
2.35.30.0-d2725ccb8. Another SDK version needs revalidation.

Disk: at least 80 GiB free on the disk that holds `DECIDER_WORK` (it need not be the
home disk). The [Run](#run) steps use about 70 GiB; the resume example adds about
28 GiB, and each extra checkpoint about 22 GiB.

## Results

Fresh run of the [Run](#run) steps on trn2.3xlarge (2026-11-23) with the 10-row
synthetic fixture, batch 4, prompts padded to 128 or 192 tokens. These are pipeline
checks on training rows, not a quality evaluation; timings are observations, not
guarantees.

| Check | Result |
|---|---|
| Baseline loss / accuracy (untrained model, deterministic) | 0.8731 / 70% |
| After 9 updates (step 7): loss / accuracy | 0.0 / 100% |
| Parameter tensors changed by an update | 326 of 326 |
| Update time after compilation (median of 6) | 0.78 s: forward/backward 0.68 s, optimizer 0.08 s, clipping 0.02 s |
| Same, with `--param-dtype bf16 --activation-checkpointing off` | 0.59 s: forward/backward 0.50 s (same final loss / accuracy) |
| First update, including compilation | about 140 s cold; 13 s with the compile cache from step 4 |
| Peak device memory per rank | 10.5 GB after one update; 17.4 GB in step 7 (13.9 GB with the two opt-in flags) |
| Setup / preflight / prepare / train / verify (steps 1–6) | 26 s / 23 s / 67 s / 255 s / 53 s |
| Step 7 train / verify; resume example | 139 s / 64 s; 131 s |

One update (step 4) is a smoke test: its `trained` metrics vary between runs
(loss 0.80–1.07 across equivalent settings), so step 7 is the accuracy check.

## Setup

Copy this folder to the host (`git clone`, `scp -r` or `rsync -a`). Work as an ordinary
user, not root. Check the host first:

```bash
neuron-ls                       # expect 4 logical Neuron devices (LNC=2)
df -h "$HOME"                   # at least 80 GiB free here, or on the disk you use for DECIDER_WORK
ls /opt/aws_neuronx_venv_torch_neuronx_2_14_0/bin/python   # base Neuron venv exists
ls /usr/bin/git                 # git is installed
```

Create the application environment in a new work directory outside this folder
(about 25 s; prints `Application environment ready: <work dir>`):

```bash
cd /path/to/this/recipe/folder   # the folder that contains this README
PACKAGE="$PWD"
export DECIDER_WORK="$HOME/decider-work"   # any new directory on a disk with 80 GiB free
python3 setup_trainium_environment.py \
  --base-python /opt/aws_neuronx_venv_torch_neuronx_2_14_0/bin/python \
  --work "$DECIDER_WORK"
```

`PACKAGE` and `DECIDER_WORK` exist only in the current shell; set both again after
reconnecting. No Hugging Face token is needed: the model and its Qwen3.5-2B base are
public. (The Hugging Face cache lives in `$DECIDER_WORK/cache`, so a saved
`hf auth login` token is not used; `export HF_TOKEN=...` if you ever need one.)

## Data

Training data is UTF-8 JSONL, one choice example per line:

```json
{"kind":"choice","state":"Text to classify","instructions":"Choose a category","options":[["a","Description of category a"],["b","Description of category b"]],"label":0,"task":"my_task"}
```

`label` is the index of the correct option. Supported: text-only choice examples,
2–32 distinct options, up to 64 MiB per file. Rows with missing fields, duplicate
states or prompts longer than `--pad-to` tokens are rejected; nothing is truncated.
Rows are used in file order, so shuffle your file before training.

The [Run](#run) steps train on a **synthetic** 10-row fixture: hand-written examples
built into `prepare_decider_dataset.py`, already in the choice format above, with known
expected results. It checks the pipeline, not model quality.

Check any JSONL file with
`python3 "$PACKAGE/prepare_decider_dataset.py" audit --source <file>`.

## Run

Run the steps in order from the same shell as [Setup](#setup). Each step must end with
the output shown; any other ending or a nonzero exit is a failure. Steps 2 and 4
compile Neuron graphs on first use, so allow several minutes.

**1. Create the synthetic training data** (prints `{"rows": 10, "source": "synthetic", ...}`):

```bash
python3 "$PACKAGE/prepare_decider_dataset.py" synthetic --output "$DECIDER_WORK/data/train.jsonl"
```

**2. Check the Neuron device** (a small synthetic compiled update, about 20 s; prints
JSON with `"status": "passed"`):

```bash
bash "$PACKAGE/run_decider_training.sh" preflight
```

**3. Prepare the model** — downloads the release (about 5 GB on first run), merges
LoRA and checks the merge on CPU; about 70 s including the download. Prints
`Prepared and verified full-weight initialization: <path>`:

```bash
bash "$PACKAGE/run_decider_training.sh" prepare \
  --data "$DECIDER_WORK/data/train.jsonl" \
  --output "$DECIDER_WORK/results/prepare" --pad-to 768
```

**4. Train** — one update on four Neuron ranks, then checkpoint and export; about
4 minutes, most of it first-time compilation. Ends with a JSON log line with event
`full_export_saved` and exit code 0:

```bash
bash "$PACKAGE/run_decider_training.sh" train \
  --merged "$DECIDER_WORK/results/prepare/merged" \
  --data "$DECIDER_WORK/data/train.jsonl" \
  --output "$DECIDER_WORK/results/smoke" \
  --steps 1 --epochs 1 --checkpoint-every 1
```

**5. Verify** — reloads the trained model on CPU, checks it against the checkpoint
and compares metrics; about 55 s. Prints `Verification passed: <path>`:

```bash
bash "$PACKAGE/run_decider_training.sh" verify \
  --final "$DECIDER_WORK/results/smoke/final" \
  --checkpoint "$DECIDER_WORK/results/smoke/step-1" \
  --merged "$DECIDER_WORK/results/prepare/merged" \
  --architecture "$DECIDER_WORK/results/prepare/architecture.json" \
  --data "$DECIDER_WORK/data/train.jsonl" \
  --training-data "$DECIDER_WORK/data/train.jsonl" \
  --split training --output "$DECIDER_WORK/results/smoke-verification.json"
```

**6. Check the baseline.** In `results/smoke-verification.json`, `baseline` must be
loss 0.8731 and accuracy 0.7 (deterministic CPU evaluation of the untrained model; any
other value means the data, model or upstream source differs). After a single update,
`trained` is not a stable reference; step 7 checks that training works.

**7. Check that the model learns** — 9 updates (3 epochs) on the same rows, one final
checkpoint, then verify; about 3.5 minutes with the compile cache from step 4 and
29 GiB more disk. `trained` in `results/fit-verification.json` should reach loss about 0 and
accuracy 1.0:

```bash
bash "$PACKAGE/run_decider_training.sh" train \
  --merged "$DECIDER_WORK/results/prepare/merged" \
  --data "$DECIDER_WORK/data/train.jsonl" \
  --output "$DECIDER_WORK/results/fit" \
  --steps 9 --epochs 3 --checkpoint-every 1000
bash "$PACKAGE/run_decider_training.sh" verify \
  --final "$DECIDER_WORK/results/fit/final" \
  --checkpoint "$DECIDER_WORK/results/fit/step-9" \
  --merged "$DECIDER_WORK/results/prepare/merged" \
  --architecture "$DECIDER_WORK/results/prepare/architecture.json" \
  --data "$DECIDER_WORK/data/train.jsonl" \
  --training-data "$DECIDER_WORK/data/train.jsonl" \
  --split training --output "$DECIDER_WORK/results/fit-verification.json"
```

Per-update timings are in `results/fit/rank-0.jsonl` (`optimizer_step` events). The
first update of each new padded length compiles; later ones show the steady-state time.

**Longer runs and resume.** Raise `--steps`, `--epochs` and `--batch-size` (see
[Arguments](#arguments)). To continue from a checkpoint, train into a new output
directory with the same data and settings:

```bash
bash "$PACKAGE/run_decider_training.sh" train \
  --merged "$DECIDER_WORK/results/prepare/merged" \
  --data "$DECIDER_WORK/data/train.jsonl" \
  --resume "$DECIDER_WORK/results/smoke/step-1" \
  --output "$DECIDER_WORK/results/continued" --steps 2 --epochs 1
```

For a real evaluation, run `verify` on a separate validation file with
`--split validation`.

## Arguments

`setup_trainium_environment.py`

| Argument | Default | Meaning |
|---|---|---|
| `--base-python` | required | Python of the preinstalled Neuron venv |
| `--work` | required | New, private work directory outside this folder |

`prepare_decider_dataset.py {synthetic,audit}`

| Argument | Meaning |
|---|---|
| `--output` | JSONL to write (`synthetic`) |
| `--source` | JSONL to check (`audit`) |

`run_decider_training.sh prepare` (`prepare_decider_model.py`)

| Argument | Default | Meaning |
|---|---|---|
| `--data` | required | Training JSONL, checked for prompt length |
| `--output` | required | New directory for the merged model and reports |
| `--pad-to` | 768 | Maximum prompt tokens; longer prompts are rejected |

`run_decider_training.sh train` (`train_decider_full.py`)

| Argument | Default | Meaning |
|---|---|---|
| `--merged`, `--data`, `--output` | required | Merged model, training JSONL, new output directory |
| `--resume` | none | Checkpoint directory (`step-N`) to continue from |
| `--steps` | 2 | Maximum total optimizer updates, including resumed ones |
| `--epochs` | 1 | Passes over the data |
| `--batch-size` | 4 | Global examples per update; use a multiple of 4 ranks |
| `--learning-rate` | 5e-6 | AdamW learning rate |
| `--pad-to` | 768 | Maximum prompt tokens; must match `prepare` |
| `--length-bucket` | 64 | Pad each prompt to the next multiple (0 = always `--pad-to`) |
| `--gdn-kernel` | `block-inverse` | Gated DeltaNet rule on Neuron, or `reference` |
| `--seed` | 42 | Random seed |
| `--foreach` | `on` | Batched AdamW update and gradient clipping; `off` uses per-tensor loops (about 0.2 s slower per update) |
| `--param-dtype` | `fp32` | `bf16` gathers torso parameters in BF16 (gradients stay FP32); about 0.13 s faster per update, slightly different numerics |
| `--activation-checkpointing` | `on` | `off` skips the forward recompute; uses more device memory with long prompts |
| `--checkpoint-every` | 1 | Save a checkpoint every N updates (and at the end) |

`run_decider_training.sh verify` (`verify_decider_training.py`)

| Argument | Default | Meaning |
|---|---|---|
| `--final`, `--merged`, `--architecture` | required | Exported model, the model it was trained from, and `architecture.json` |
| `--checkpoint` | required* | Final `step-N` checkpoint, compared with the export (*or pass `--skip-checkpoint-parity`) |
| `--data` | required | JSONL to evaluate |
| `--training-data` | required | Training JSONL; overlap with `--data` is rejected unless `--split training` |
| `--split` | required | `training`, `validation` or `test` |
| `--output` | required | Verification JSON to write |
| `--pad-to` | 768 | Must match training |

## Output

Everything is written below `$DECIDER_WORK`; existing outputs are never overwritten.

- `results/prepare/merged/` — merged full-weight model; `architecture.json` and
  `preparation.json` record the architecture, parity checks and prompt lengths.
- `results/<run>/rank-N.jsonl` — per-rank logs. Each `optimizer_step` event has
  `seconds` (forward/backward, clip, optimizer, total), `grad_norm` and
  `peak_device_bytes`; `parameter_summary` counts changed tensors.
- `results/<run>/step-N/` — resumable checkpoint (`rank-N.pt` per rank and
  `complete.json`), about 23 GB.
- `results/<run>/final/` — exported model (`backbone/`, `head.safetensors`, tokenizer,
  `strands_decider_config.json`, `manifest.json`) and `results/<run>/run.json`.
- Verification JSON — `baseline` and `trained` loss and accuracy, plus check results.
- `compiled/`, `cache/` — Neuron compile cache and Hugging Face cache.

Load an exported model with `decider_model_io.load_full(Path(".../final"))`. Do not use
the upstream default loader: this full-weight format differs from the adapter release.

## Notes

- Training settings: AdamW betas (0.9, 0.95), weight decay 0, no scheduler, global
  gradient-norm clipping at 1, FP32 parameters and optimizer state, BF16 torso
  computation, FP32 pointer head, activation checkpointing and per-layer
  `torch.compile`. Calibration temperatures are reset to 1.
- For faster updates, add `--param-dtype bf16 --activation-checkpointing off` to
  `train` (about 0.78 s → 0.59 s per update).
- Each distinct padded length compiles its own graphs once; different option counts
  can add graphs too.
- One example per rank per microbatch; with `--batch-size` not a multiple of 4, padding
  slots cost a full forward/backward and the trainer logs a warning.
- The export is the last completed step, not the best validation step. Choose
  settings on a validation split, then run a held-out test once. The overlap check
  only catches identical states, so group near-duplicate documents before splitting.
  Recalibrate on a separate split before relying on confidence scores.
- Checkpoints are tied to this source, the data, the topology and the numerical
  settings (including `--length-bucket`, `--gdn-kernel`, `--foreach`, `--param-dtype` and
  `--activation-checkpointing`); changing any of them
  rejects resume.
- The reference-PyTorch Gated DeltaNet warning is expected; do not install the
  CUDA-only flash-linear-attention to silence it.
- On failure, check the rank logs in the run directory. Do not publish private data
  from logs.

## References

- https://github.com/strands-labs/strands-decider/tree/13faf5214f7cbea07d005278f1aeaf3973611eba/training
- https://huggingface.co/StrandsAgents/strands-decider-2B-qwen3.5-v1-2610/tree/216d1ccb46a9e9b036eb9187b248db98480f77d4
- https://github.com/aws-neuron/torch-neuronx/tree/d9d8423807874b11c8d59242b09378e68bc9a504
- https://huggingface.co/blog/hf-torchneuron
- https://aws.amazon.com/blogs/machine-learning/train-qwen3-on-aws-trainium-with-torchtitan/
