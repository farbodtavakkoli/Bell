# `training/embedding/embeddinggemma-2` — EmbeddingGemma 2 fine-tuner on AWS Trainium

`train_embedding_standalone.py` fine-tunes `google/embeddinggemma-2` (revision `914f7f89142e33e77833254d9c9b90c3cef7303b`) as a dense retrieval bi-encoder on AWS Trainium with native TorchNeuron (`torch.compile(backend="neuron")`). It trains on query, positive-passage and hard-negative rows with `MultipleNegativesRankingLoss` (dot product, scale 20) wrapped in `MatryoshkaLoss`, so one model produces embeddings at 768, 512, 256 and 128 dimensions.

It uses the same data format and sample as [`../sentence_transformers`](../sentence_transformers/), which covers NVIDIA and AMD GPUs.

## Hardware

Validated on a `trn2.3xlarge` (one Trainium2 device, LNC=2) running an AWS Deep Learning AMI Neuron (Ubuntu 24.04) image: Neuron runtime 2.35 and the native environment `/opt/aws_neuronx_venv_torch_neuronx_2_14_0` with Python 3.12, PyTorch 2.14.0, `torch-neuronx` 2.14.3.0.1+b1b6c66, `neuronx-cc` 2.28.7631.0+8f7b0cf5 and NKI 0.7.0+37713544100.gfede04bb. Setup refuses other versions of these four packages; other profiles need separate validation.

## Results

One epoch on the bundled sample (93 training rows, batch 3, one hard negative, 512-token training, 1024-token evaluation) on a `trn2.3xlarge`:

| Metric | Value |
|---|---|
| Optimizer steps | 31 |
| Total time, first run (empty compile cache) | 713 s |
| Total time, repeated run (compile cache kept) | 200 s |
| First step, including graph compilation | 474 s first run, 71 s repeated |
| Later steps | 0.30–0.31 s |
| Model tensors changed | 389 of 413 |

| Dimension | Baseline NDCG@10 | Fine-tuned NDCG@10 |
|---|---:|---:|
| 768 | 1.000000 | 0.876977 |
| 512 | 1.000000 | 1.000000 |
| 256 | 1.000000 | 0.876977 |
| 128 | 1.000000 | 0.876977 |

The sample's validation split has three queries, so these scores show that the pipeline runs end to end, not a quality change. Use your own data to measure quality.

## Files

- `train_embedding_standalone.py` — CLI entry point.
- `prepare_embedding_data.py` — JSONL parsing, grouping, splits, negative filtering, evaluation corpus and qrels.
- `embedding_model.py` — model loading, static-shape padding, loss, metrics and the CPU self-test.
- `train_embedding_on_trainium.py` — trainer, evaluation, checkpoint selection, export and reload checks.
- `embedding_run_artifacts.py` — argument checks, run directory, environment checks and hashes.
- `embedding_training_config.py` — pinned model, split and cache constants.
- `setup_embedding_environment.py` — creates `.venv` on top of the native Neuron environment.
- `run_embedding_training.sh` — runs training with a lock so two runs cannot share the device.
- `requirements_embedding.txt` — pinned application dependencies.
- `constraints_neuron_2_14.txt` — validated native package versions.
- `OTel_embedding_sample_100.jsonl` — 100-row sample and default `--train_file`.

## Setup

On the Trainium instance you need `python3.12`, `git`, `flock` (util-linux) and outbound access to PyPI, GitHub and Hugging Face. The model is public, so no Hugging Face token is needed. Check the native versions:

```bash
/opt/aws_neuronx_venv_torch_neuronx_2_14_0/bin/pip list 2>/dev/null \
  | grep -E '^(torch|torch-neuronx|neuronx-cc|nki) '
```

Get the recipe and create the environment:

```bash
git clone https://github.com/farbodtavakkoli/OTel.git
cd OTel/training/embedding/embeddinggemma-2
python3.12 setup_embedding_environment.py \
  --base-env /opt/aws_neuronx_venv_torch_neuronx_2_14_0
```

Setup takes about a minute. It creates `.venv`, installs the pinned dependencies, adds the native Neuron packages from the base environment without changing it, then runs `pip check` and a CPU self-test of the loss and gradients. It ends with `Environment ready: ...`. It refuses to overwrite an existing `.venv`; if a step fails, read `.venv/setup.log`, fix the cause, delete `.venv` and run it again. If it fails with `ensurepip is not available`, install `python3.12-venv` first.

## Data

`--train_file` takes JSONL with one retrieval example per line:

```json
{"anchor": "query text", "positive": "relevant passage", "negative_1": "hard negative passage", "negative_2": "optional"}
```

`negative_1` to `negative_5` are supported; `--num_negatives` sets how many are used. Rows without an anchor, a positive or enough valid negatives are counted in the data audit and skipped.

Preparation normalizes and hashes queries and documents, keeps related queries and positives in the same split, assigns about 90% train, 5% validation and 5% test by seed, removes known and held-out positives from training negatives, and builds a fixed retrieval corpus for evaluation. With seed 42 the sample gives 93 train, 3 validation and 4 test rows and a 599-document corpus.

## Run

Run these from the recipe folder, in order. Each writes a `result.json` in its output directory:

| Step | Command | Time | Success status |
|---|---|---|---|
| 1. Data check | `bash run_embedding_training.sh --prepare_only --output_dir outputs/data-check-01` | seconds | `prepared` |
| 2. Preflight | `bash run_embedding_training.sh --preflight --output_dir outputs/preflight-01` | under a minute; the first run downloads the model | `preflight_passed` |
| 3. Train | `bash run_embedding_training.sh --output_dir outputs/train-01` | about 12 minutes the first time, 3.5 minutes repeated | `completed` |

Before step 2, stop other workloads on the Trainium device (`neuron-ls` should list no processes); the runner's lock only blocks other runs of this recipe.

Check a step's result, for example:

```bash
grep -E '"(status|error)"' outputs/preflight-01/result.json
```

If a step fails, `error` says why; fix the cause and rerun with a new output directory (for example `outputs/preflight-02`), because existing directories are refused. The full log is `run.log` in the same directory. Errors that stop a step before its directory is created (an invalid argument, an existing directory, the lock held by another run) are printed in the terminal only.

**1. Data check** parses and splits the data without using the device.

**2. Preflight** runs `pip check`, checks that `neuronx-cc` and `torch.neuron` are available, loads the model and runs a small compiled forward, backward and update on Neuron. It does not train the full model. The model is downloaded to `~/.cache/huggingface/hub`.

**3. Train** fine-tunes with the defaults, which reproduce the results above. Training stops if your SSH session closes, so run it inside `tmux`:

```bash
tmux new -s train                     # reattach later with: tmux attach -t train
bash run_embedding_training.sh --output_dir outputs/train-01
```

Follow progress with `tail -f outputs/train-01/run.log`. `completed` means training, export, reload and hash checks all passed; the model is in `outputs/train-01/final_model/`. To train on your own data, add `--train_file /path/to/data.jsonl` to steps 1–3.

## Arguments

| Flag | Default | Meaning |
|---|---|---|
| `--model_name` | `google/embeddinggemma-2` | Only this model is supported |
| `--model_revision` | `914f7f89142e33e77833254d9c9b90c3cef7303b` | Pinned model revision |
| `--train_file` | `OTel_embedding_sample_100.jsonl` | Input JSONL |
| `--output_dir` | `outputs/embeddinggemma2` | New run directory |
| `--model_cache_dir` | `~/.cache/huggingface/hub` | Model download cache |
| `--compile_cache_dir` | `~/.cache/embeddinggemma-2-trainium/neuron-compile` | Neuron compile caches, kept between runs |
| `--batch_size` | `3` | Training batch per device |
| `--retrieval_batch_size` | `2` | Retrieval encoding batch |
| `--epochs` | `1` | Training epochs |
| `--lr` | `1e-5` | AdamW learning rate |
| `--max_steps` | `-1` | Optional step limit |
| `--max_seq_length` | `512` | Fixed training sequence length |
| `--eval_max_seq_length` | `1024` | Fixed retrieval sequence length |
| `--matryoshka_dims` | `768 512 256 128` | Dimensions trained at every step |
| `--num_negatives` | `1` | Hard negatives per row (1–5) |
| `--eval_corpus_size` | `20000` | Extra distractor documents in the evaluation corpus |
| `--query_prompt` | `task: search result \| query: ` | Query prefix |
| `--document_prompt` | `title: none \| text: ` | Passage prefix |
| `--seed` | `42` | Split and training seed |
| `--prepare_only` | off | Prepare and audit data only |
| `--preflight` | off | Check the model and the Neuron path only |
| `--self_test` | off | Run the CPU loss and gradient test only |

`--batch_size` and `--num_negatives` drive device memory use; lower the batch size first if memory runs out.

## Output

A completed run directory contains:

- `config.json`, `environment.json`, `preflight-environment.json` and `source_hashes.json`;
- `data/` with the audited splits, qrels, corpus, `audit.json` and `evaluation-spec.json`;
- `base_tensor_hashes.json` and `baseline.json` (pretrained metrics at every dimension);
- `training_steps.json` and `run.log`;
- `checkpoints/` with at most two epoch checkpoints;
- `final_model/`, the selected model in Sentence Transformers format; and
- `result.json` with `baseline_by_dimension`, `metrics_by_dimension`, `full_width_ndcg_delta`, step timings and verification fields.

The best epoch is chosen by full-width validation NDCG@10; the test split is never used for selection. `completed` requires at least one optimizer step with a nonzero learning rate, changed and finite weights, finite training logs, identical tensor hashes after export and reload, and a successful Neuron evaluation of the reloaded model. It does not mean retrieval quality improved, and nothing is published or deployed.

## Notes

- The model loads on CPU in FP32, moves to `neuron` and compiles its forward pass with `torch.compile(model.forward, backend="neuron", dynamic=False)`. Training and evaluation run under BF16 autocast; weights and AdamW states stay FP32. Retrieval scores use FP32 cosine similarity on CPU.
- Every batch is padded to the fixed sequence length, so each graph compiles once. The first step's compile time is not training throughput.
- No GradCache, gradient checkpointing or cross-device gathering. `dataloader_drop_last=True`, so only complete duplicate-free batches count as steps.
- No checkpoint resume: every run starts from the pinned pretrained model.
- Compiled graphs are cached in `--compile_cache_dir` and reused by later runs; the recipe also sets `TORCH_NEURONX_HLO_COMPILE_CACHE=1` unless it is already set. Delete the directory to force recompilation. Keeping the cache in your home directory also avoids clashes with other users' files in `/tmp`.
- No validation loss is computed: NDCG@10 alone selects the checkpoint, and each evaluation encodes the corpus once and scores every Matryoshka dimension from those embeddings.
- The lock file lives in `$XDG_RUNTIME_DIR`, or `/tmp/trainium-recipe-$UID` if that is unset; the directory must be yours with mode `0700`. `TRAINIUM_RECIPE_RUNTIME_DIR` overrides it. Set `RECIPE_VENV` to use an environment other than `.venv`.
- Torchvision and Pillow are installed because the model processor imports its multimodal path, although this recipe trains on text only.
- `HF_DEACTIVATE_ASYNC_LOAD=1` is set because asynchronous weight loading does not work with this Neuron setup.

## References

- Model: [google/embeddinggemma-2](https://huggingface.co/google/embeddinggemma-2)
- [Sentence Transformers](https://www.sbert.net/) losses: `MultipleNegativesRankingLoss`, `MatryoshkaLoss`
- [AWS Neuron documentation](https://awsdocs-neuron.readthedocs-hosted.com/)
