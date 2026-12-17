# EmbeddingGemma-2 on AWS Trainium2 (TorchNeuron)

Serves [`google/embeddinggemma-2`](https://huggingface.co/google/embeddinggemma-2) as a text-embedding
HTTP service on an AWS Trainium2 instance with TorchNeuron (`torch.compile(backend="neuron")`) and an NKI
attention kernel. Six numbered setup steps take a fresh Neuron DLAMI instance to a validated,
systemd-managed service. Weights and the evaluation dataset are downloaded from pinned revisions and
verified by SHA-256; this folder contains code and hashes only.

**Hardware:** trn2.3xlarge (1 Trainium2 device, 4 logical NeuronCores at LNC=2, 96 GB HBM), AMI
*Deep Learning AMI Neuron torch-neuronx 2.14.0 (Ubuntu 24.04) SDK 2.33.0*. Other Trn2 sizes: the service
starts one worker per logical NeuronCore reported by `neuron-ls` (not tested beyond trn2.3xlarge). Trn3 and
other SDK versions: not tested; `setup/01_check_host.sh` warns on version drift.

## Results

HTTP end to end on the instance, one text per request, 768-d output, 10 warmups + 100 measured, idle:

| input tokens | 128 | 256 | 512 | 1024 | 2048 | 4096 | 8192 |
|---|---:|---:|---:|---:|---:|---:|---:|
| p95 ms | 11.0 | 10.9 | 13.7 | 17.3 | 25.5 | 45.0 | 95.0 |

Throughput at 128 tokens: 410 req/s with 4 concurrent clients, 540 req/s with 8. Quality: retrieval
nDCG@10 on a 64-query / 1381-document sample of OTel-Embedding is 0.93104, identical to FP32 on CPU (also
at Matryoshka 512/256/128); all 31 boundary cases have cosine >= 0.9999 vs FP32.

## Files

| path | purpose |
|---|---|
| `setup/01_check_host.sh` | read-only preflight (devices, versions, disk, network, accelerator owner) |
| `setup/02_create_venv.sh` | overlay venv on the DLAMI venv + pinned packages + transformers at a pinned commit |
| `setup/03_prepare_weights.py` | download the pinned checkpoint, verify SHA-256 of every file, strict-load |
| `setup/04_prepare_refs.sh` | CPU references (31 boundary cases, 1445 retrieval texts), compared with pinned hashes |
| `setup/05_install_service.sh` | generate + start the systemd unit, wait for health |
| `setup/06_smoke_test.sh` | endpoint smoke, accuracy vs FP32, latency vs targets (`--full`: + retrieval, concurrency) |
| `setup/uninstall_service.sh` | remove the unit (keeps files) |
| `setup/build_retrieval_set.py`, `check_refs.py` | helpers for step 04 |
| `src/eg2_neuron.py` | execution layer: upstream HF model + NKI attention with KV bounds, buckets, pooling |
| `src/eg2_tokens.py` | special-token ids, max length, embedding width, synthetic inputs (no torch import) |
| `scripts/serve.py`, `serve.sh` | HTTP front + one worker per NeuronCore |
| `scripts/smoke.py`, `accuracy_check.py`, `quality.py`, `http_bench.py`, `cpu_reference.py` | checks used by steps 04 and 06 |
| `config/sources.json` | every pinned source with hashes; validated Neuron versions |
| `config/serving.env` | service settings (see Arguments) |
| `config/*.json`, `venv-overlay.lock.txt` | reference hashes, thresholds, latency baseline, retrieval IDs, pinned packages |

## Setup

Prerequisites: a trn2 instance from the Neuron DLAMI above, outbound HTTPS to huggingface.co, github.com
and pypi.org (setup only; serving is offline), ~12 GB free disk, root for step 05, and no other process
using the NeuronCores. The model and the dataset are public on Hugging Face; no token is needed (steps 03
and 04 print an "unauthenticated requests" rate-limit warning without `HF_TOKEN`; it is harmless).

Clone the repository (use `git clone`, which keeps the scripts executable), then run every step from this
folder: steps 01-04 and 06 as a normal user, step 05 with `sudo`.

```bash
setup/01_check_host.sh                      # 1 s
setup/02_create_venv.sh                     # 20-50 s
venv/bin/python setup/03_prepare_weights.py # 33 s (1.5 GB download)
setup/04_prepare_refs.sh                    # 13.5 min on 12 vCPU (CPU only, resumable)
sudo setup/05_install_service.sh            # 15.5 min first start (compiles 7 buckets), 2.7 min later
setup/06_smoke_test.sh                      # 15 s; --full adds retrieval + concurrency (67 s total)
```

Step 01 ends with `PREFLIGHT: PASS` (warnings are informational), the others with `STEP 0n: PASS` or
FAIL with the reason; every step can be rerun safely. Step 05 does not need step 04, but step 06 always
runs the accuracy check against step 04's references: skip step 04 only if you will not run step 06.

## Run

```bash
curl -s localhost:8030/health
curl -s localhost:8030/v1/embeddings -H 'content-type: application/json' \
  -d '{"input": ["How do I configure the OpenTelemetry Collector?"], "prompt_name": "query"}'
curl -s localhost:8030/embed -H 'content-type: application/json' \
  -d '{"texts": ["Receivers collect telemetry."], "prompt_name": "document", "dimensions": 256}'
sudo systemctl restart embeddinggemma2      # status | stop | enable (boot start is off by default)
journalctl -u embeddinggemma2 -f
```

Remote use: keep the service on 127.0.0.1 and forward the port, for example with SSM:
`aws ssm start-session --target <instance-id> --document-name AWS-StartPortForwardingSession --parameters '{"portNumber":["8030"],"localPortNumber":["8030"]}'`.
The service has no authentication; do not bind to 0.0.0.0 without an authenticated front end.

## Arguments

The service runs under systemd and reads only `config/serving.env`, so put service settings there and
restart (`sudo systemctl restart embeddinggemma2`); variables exported in your shell do not reach it.
`EG2_UNIT` and `EG2_DLAMI_VENV` are read by the setup scripts; pass them after `sudo`
(`sudo EG2_UNIT=my-embed.service setup/05_install_service.sh`), because `sudo` drops your environment.

| name | default | meaning |
|---|---|---|
| `EG2_HOST` | `127.0.0.1` | bind address (no authentication: keep it on localhost) |
| `EG2_PORT` | `8030` | HTTP port |
| `EG2_CORES` | empty = all | comma-separated logical NeuronCores, one worker each |
| `EG2_ATTN` | `neuron_nki` | attention kernel (`neuron_band` = plain masked attention, slower) |
| `EG2_BUCKETS` | `128,...,8192` | padded lengths compiled at start; max = max input tokens |
| `EG2_TRUNCATE` | `1` | longer inputs truncated to max-1 + EOS; `0` = HTTP 400 |
| `EG2_UNIT` | `embeddinggemma2.service` | unit name used by step 05 and uninstall (setup scripts only) |
| `EG2_DLAMI_VENV` | auto (`/opt/aws_neuronx_venv_torch_neuronx_*`) | base PyTorch Neuron venv (setup scripts and service) |
| `EG2_BAND_MIN_T` | `4096` | from this bucket, sliding layers use band-limited blocks (add to `serving.env` to change) |

Request fields: `input` / `texts` (string or list), `prompt_name` (`query`, `document`, or any
sentence-transformers prompt of the model: `Classification`, `Clustering`, `CodeRetrieval`, `STS`, ...;
omit for raw text), `dimensions` (768, 512, 256, 128).

## Output

`/v1/embeddings`: OpenAI format `{"object":"list","data":[{"index":i,"embedding":[...]}],"usage":{...}}`.
`/embed`: `{"embeddings":[[...]],"meta":[{"tokens","bucket","core","device_ms"}]}`. `/embed_ids`: same,
for pre-tokenized input. Vectors are L2-normalized FP32 (re-normalized after Matryoshka truncation).
`/health`: 503 until every worker has warmed every bucket, then 200 with the active config.
Created at setup: `venv/`, `weights/hf` (checkpoint), `cache/neff` (compiled graphs), `data/`, `results/`, `logs/`.

## Notes

- One front process (FastAPI, tokenizer) and one worker per logical NeuronCore, each with the full BF16
  model and all 7 bucket graphs; each text goes to the first idle worker, so multi-text requests run on
  several cores in parallel.
- The model code is the upstream Hugging Face implementation; only attention (nkilib `attention_cte` with
  per-query KV bounds for the bidirectional ±512 window and padding), masks and RoPE tables are replaced by
  numerically equivalent computations, checked against FP32 CPU by steps 04 and 06.
- First start compiles every bucket on worker 0 (15.5 min measured), then the other workers load the cache.
  Keep `cache/`: restarts then take ~2.7 min.
- Graceful stop exits 0 in ~5 s. A crashed worker makes the service exit non-zero and systemd restarts it.
- Short inputs are bound by a fixed ~4.4 ms device time per forward (24 small layers) + ~4 ms host/HTTP.
- `NEURON_COMPILER_OPT_LEVEL` has no effect on these graphs.

## References

- Model: `google/embeddinggemma-2` @ `914f7f89142e33e77833254d9c9b90c3cef7303b` (Hugging Face).
- Code: `huggingface/transformers` @ `4321355eeae7934bba83fce43269345c5f17feda` (`models/embedding_gemma2`).
- Dataset (quality gate only): `farbodtavakkoli/OTel-Embedding` @ `91662cec67f49708f373bde9ab29dab1cb34394c`,
  file `OTel-Embedding-Data.jsonl` (SHA-256 in `config/sources.json`). Check its license before use.
- AWS Neuron SDK 2.33 (torch-neuronx 2.14.3, neuronx-cc 2.28, NKI 0.7, nkilib):
  https://awsdocs-neuron.readthedocs-hosted.com/
- Neuron DLAMI image ID per Region: public SSM parameter
  `/aws/service/neuron/dlami/torch-neuronx-2.14.0/ubuntu-24.04/latest/image_id`.
- TorchNeuron: https://huggingface.co/blog/hf-torchneuron
