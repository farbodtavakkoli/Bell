# `strands-decider-2B-qwen3.5-v1-2610` — Strands Decider 2B serving on AWS Trainium

Serves [`StrandsAgents/strands-decider-2B-qwen3.5-v1-2610`](https://huggingface.co/StrandsAgents/strands-decider-2B-qwen3.5-v1-2610), or a checkpoint fine-tuned from it, on AWS Trainium with TorchNeuron: `torch.compile(backend="neuron")`, NKI kernels and manual tensor parallelism over every NeuronCore on the chip, behind a small FastAPI service. The model reads a state and a choice question and returns calibrated probabilities over 2-24 named options in one forward pass (no decoding).

The setup scripts take a fresh Neuron instance to a running service: they download and verify the pinned checkpoint, merge the LoRA adapter in FP32, rebuild the frozen references on CPU, install a systemd unit and smoke-test it against those references.

**Hardware:** AWS `trn2.3xlarge` (1 Trainium2 device, 4 logical NeuronCores at LNC=2, 96 GB HBM), Ubuntu 24.04 Deep Learning AMI Neuron with the TorchNeuron venv `/opt/aws_neuronx_venv_torch_neuronx_2_14_0` — TP=4, validated. Other Trn2/Trn3 sizes: set `DECIDER_TP` to the logical cores of one device (a divisor of the 8 query heads, 16 GDN heads and 6144 MLP width: 1, 2, 4 or 8); not tested elsewhere. 

## Results (trn2.3xlarge, TP=4)

| Bucket (tokens) | 128 | 256 | 512 | 1024 | 2048 | 4096 |
|---|---|---|---|---|---|---|
| HTTP mean / p95 ms (one question per request) | 10.6 / 11.5 | 13.9 / 14.9 | 19.9 / 21.2 | 31.7 / 32.7 | 54.3 / 55.2 | 102.2 / 103.2 |
| Device call, 4 cores (ms) | 8.5 | 11.8 | 17.5 | 29.1 | 51.3 | 99.2 |
| Device call, 1 core (ms) | 20.6 | 29.1 | 43.7 | 85.5 | 185.9 | 292.8 |

Quality on 346 held-out choice items: accuracy 0.8353 (FP32 reference 0.8353), Brier 0.2257 (0.2258), ECE 0.0683 (0.0655); 121 matched JevBench choice tasks: accuracy 0.8017 vs 0.8017 published, 100% prediction agreement. Concurrency 4, mixed lengths: 21.7 req/s. Soak: 2 h, 182,970 requests, 0 errors. Accepted with a vllm-neuron-style three-way gate (FP32 CPU / BF16 CPU / BF16 Neuron) at module, block and full-model level.

A fine-tuned four-class checkpoint deployed the same way (`DECIDER_CHECKPOINT_DIR`, ~465-token requests) matched its GPU deployment on 16/16 regression cases (max probability difference 0.0006) at 19.7 ms mean server latency over 100 requests (GPU: 77 ms median).

## Files

*   `setup/01_check_host.sh` — read-only preflight: devices, DLAMI venv versions vs `config/dlami-base.lock.txt`, `nkilib` GDN kernel, disk, RAM, network, processes holding the Neuron device.
*   `setup/02_create_venv.sh` — overlay `venv/` on the DLAMI TorchNeuron venv (never modified), pinned overlay packages, upstream `strands-decider` at the pinned commit.
*   `setup/03_prepare_weights.py` — download (or stage a local fine-tuned) checkpoint, verify hashes, merge LoRA in FP32, check the merge against the unmerged model, write `weights/prepared/` and `data/refs/reference-cases.json`.
*   `setup/04_prepare_refs.py` — frozen FP32 boundary fixtures per bucket; `--quality` also downloads the pinned public quality sets and builds the 346-item references.
*   `setup/05_install_service.sh` — systemd unit (default `strands-decider-trn`), first start (compiles every bucket), waits for health.
*   `setup/06_smoke_test.sh` — one decision, reference cases vs FP32, short latency run at 128 and 4096 tokens.
*   `src/decider_tn/model.py` — BF16 torso + FP32 pointer head, static buckets, FP32-built rotary tables, NKI GDN (`nkilib` `gdn_cte`), block/whole-graph compile scopes.
*   `src/decider_tn/tp.py`, `tp_runtime.py` — head/column/row sharding, two all-reduces per layer; rank 0 drives workers over a gloo control group.
*   `src/decider_tn/protocol.py` — request validation and tokenization identical to upstream `strands-decider`.
*   `src/decider_tn/bench_items.py`, `service_client.py`, `http.py` — benchmark inputs, stdlib HTTP client (bounded retries), HTTPS-only downloads and loopback-only plain HTTP.
*   `scripts/serve.py`, `scripts/serve.sh` — HTTP service; graceful SIGTERM (exit 0).
*   `scripts/client_eval.py` — quality gates and per-bucket latency benchmark over HTTP.
*   `config/` — `serving.env` (TP, scope, buckets, port, model name), `env.sh`, pinned `sources.json` and `checkpoint-manifest.json`, `fresh-thresholds.json`, lock files.

## Setup

Launch a `trn2.3xlarge` from the Neuron DLAMI (AMI ID per Region: `aws ssm get-parameter --name /aws/service/neuron/dlami/torch-neuronx-2.14.0/ubuntu-24.04/latest/image_id --query Parameter.Value --output text`), with at least 40 GB free disk, outbound HTTPS to Hugging Face, GitHub and PyPI, no inbound rules and an instance role with `AmazonSSMManagedInstanceCore`. trn2.3xlarge capacity is usually bought as an [EC2 Capacity Block for ML](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-capacity-blocks.html). The model files are public (no Hugging Face token needed).

Copy this folder to the instance (any path works, but do not move it after step 05: the systemd unit records the path), log in with `aws ssm start-session --region <region> --target <instance-id>`, run `sudo -i`, `cd` into the folder and run every command below as root from there:

```
sh setup/01_check_host.sh                         # must end with PREFLIGHT OK (WARN lines are advisory)
sh setup/02_create_venv.sh                        # ~30 s
export DECIDER_HOME=$PWD DECIDER_ONLINE=1; . config/env.sh
python setup/03_prepare_weights.py                # CPU, ~20 GB RAM, ~1-2 min plus the ~6 GB download
python setup/04_prepare_refs.py                   # CPU, boundary fixtures, ~3-4 min
unset DECIDER_ONLINE; . config/env.sh             # serving runs offline
```

`. config/env.sh` puts the overlay venv's `python` on `PATH` (Ubuntu 24.04 has no `python` otherwise). In a new shell, run `cd` to this folder and `export DECIDER_HOME=$PWD; . config/env.sh` again before any `python` command.

If the DLAMI ships a different TorchNeuron venv, change the `NEURON_VENV` default in `config/env.sh` (the setup scripts and the service both read it; an `export` in your shell does not reach the service). Stop anything else that uses the NeuronCores first: the service needs the whole device.

## Run

Install and start the service (the first start compiles all six buckets into `compiled/`: 3-4 min; later starts load the cache in 60-90 s; the script prints `/health` when ready), then smoke-test it (ends with exit code 0; it prints the decision, `selections agree=True` and the 128/4096-token latency):

```
sh setup/05_install_service.sh
sh setup/06_smoke_test.sh
```

**Fine-tuned checkpoint:** to serve a local strands-decider checkpoint fine-tuned from the same base (a folder with `head.safetensors`, `lora/`, tokenizer, `strands_decider_config.json`, plus `SHA256SUMS.json` or `provenance.json`), copy it to the instance, rerun step 03 with it, set `DECIDER_MODEL_NAME` (and `DECIDER_PORT` if clients expect another port) in `config/serving.env`, then start or restart the service and smoke-test it. Step 03 overwrites `weights/prepared/` (needs ~8 GB extra free disk while it writes); step 04 does not need to be rerun. The quality gates below apply only to the released checkpoint.

```
export DECIDER_HOME=$PWD DECIDER_ONLINE=1; . config/env.sh
DECIDER_CHECKPOINT_DIR=/path/to/checkpoint python setup/03_prepare_weights.py   # prints the merge check
unset DECIDER_ONLINE; . config/env.sh
systemctl restart strands-decider-trn           # or: sh setup/05_install_service.sh, if not installed yet
until curl -sf -o /dev/null http://127.0.0.1:8020/health; do sleep 5; done   # ~60-90 s
sh setup/06_smoke_test.sh
```

The service listens on `127.0.0.1:8020` only and has no authentication. Reach it from your machine through Session Manager port forwarding (needs the AWS CLI and the [Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html) locally):

```
aws ssm start-session --region <region> --target <instance-id> \
  --document-name AWS-StartPortForwardingSession \
  --parameters '{"portNumber":["8020"],"localPortNumber":["8020"]}'

curl -s http://127.0.0.1:8020/v1/systemone -H 'Content-Type: application/json' -d '{
  "state": "I was charged twice this month.",
  "questions": {"route": {"type": "choice", "instructions": "Route this support request.",
                          "criteria": {"billing": "Payments, refunds, invoices", "access": "Password or login problems"}}}}'
```

Benchmark and quality-check the running service:

```
python scripts/client_eval.py bench   --out results/http-bench.json      # 10 warmup + 100 per bucket
python setup/04_prepare_refs.py --quality                                # once; ~65 min on CPU (4 threads)
python scripts/client_eval.py quality --out results/http-quality.json    # gates vs config/fresh-thresholds.json
```

Operate with `systemctl status strands-decider-trn`, `journalctl -u strands-decider-trn -f` and `curl -s http://127.0.0.1:8020/health` (503 while starting, 200 when ready).

## Arguments

Serving is configured in `config/serving.env` (read by `scripts/serve.sh`; restart the service after a change).

| Variable | Default | Meaning |
|------|---------|---------|
| `DECIDER_TP` | `4` | Tensor-parallel degree = processes = logical NeuronCores used. 1, 2, 4 or 8 |
| `DECIDER_SCOPE` | `block` | Compile scope: `block` (prelude + six shared 4-layer graphs + postlude) or `fast` (one whole-model graph) |
| `DECIDER_GDN_SOLVE` | `nki` | Gated-delta-net prefill: `nki` (nkilib `gdn_cte`, FP32 state) or `rowupdate` (PyTorch, exact, ~20x slower) |
| `DECIDER_ROPE_FP32` | `0` | `1` applies rotary in FP32; tables are always built in FP32 |
| `DECIDER_TP_FP32_REDUCE` | unset | `1` sums all-reduce partials in FP32 (+5-10% latency) |
| `DECIDER_BUCKETS` | `128,256,512,1024,2048,4096` | Static padded lengths; each compiles once |
| `DECIDER_HOST` / `DECIDER_PORT` | `127.0.0.1` / `8020` | Listen address |
| `DECIDER_MODEL_NAME` | `strands-decider-2B-qwen3.5-v1-2610` | Name returned by `/health` and `/v1/systemone` |
| `DECIDER_QUEUE` | `64` | Max queued requests before 503 |
| `DECIDER_CHECKPOINT_DIR` | unset | Setup only: local fine-tuned checkpoint for step 03 |
| `NEURON_VENV` | `/opt/aws_neuronx_venv_torch_neuronx_2_14_0` | DLAMI TorchNeuron venv (in `config/env.sh`) |

## Output

`POST /v1/systemone` is the upstream strands-decider API: `state` plus 1-8 named `choice` questions (`instructions`, `criteria` mapping each option to its description). It returns `model`, `answers.<name>` with `choice`, `probabilities` and `confidence`, `usage` and `latency_ms`; rendering and answers come from the upstream package, so responses match a GPU deployment of the same checkpoint. Score questions and images are rejected with 422.

`POST /v1/decide` takes 1-8 questions, each with `state`, `instructions` and 2-24 named `options`, and returns per question `option_keys`, `probabilities`, `selected`, `selected_index`, `token_length`, `bucket` and `device_seconds`, plus request `timing`. `POST /v1/score_ids` takes pre-tokenized `{"items": [{"ids": [...], "option_indices": [...]}]}` and also returns temperature-scaled `logits`. `GET /health` returns `model`, `checkpoint`, `base_model`, `max_length`, `temperature`, `device` (`neuron`), `prefix_cache`, `vision`, the active `config` and `queued`. Prompts are fitted to the checkpoint's `max_length` (at most 4096 tokens); longer inputs are rejected with 422.

Artifacts written by setup:

```
weights/released/      <- checkpoint snapshot (tokenizer, LoRA, head)
weights/prepared/      <- merged serving checkpoint (FP32 safetensors, 7.5 GB) + config.json
data/refs/             <- frozen FP32 CPU references (reference cases, boundaries, quality)
compiled/{neff,hlo}/   <- persistent compile cache
```

`setup/03_prepare_weights.py` prints `manifest_match: true` when the merged weights are bit-identical to the validated deployment (`config/checkpoint-manifest.json`; not applicable to a local checkpoint).

## Notes

*   **Latency is set by the padded bucket, not the exact token count.** A 465-token request runs as 512 (~20 ms); getting under 256 saves ~6 ms. Keep inputs in the format the checkpoint was trained on: compacting a fine-tuned model's input changed its answers without moving it to a smaller bucket.
*   **Requests run one at a time.** Concurrency adds queueing, not throughput. For throughput, run replicas on separate devices instead of raising TP.
*   **Rotary tables must come from a fresh FP32 module.** Casting the model to BF16 also casts `inv_freq`; tables built from it drift with position.
*   **The start limit is 3 starts per 5 minutes.** After repeated manual restarts run `systemctl reset-failed strands-decider-trn`.
*   **Quality data is downloaded, not shipped.** `04_prepare_refs.py --quality` fetches the pinned public files and checks their SHA-256 values; review their licenses before redistributing results.

## References

*   Model: [`StrandsAgents/strands-decider-2B-qwen3.5-v1-2610`](https://huggingface.co/StrandsAgents/strands-decider-2B-qwen3.5-v1-2610) (revision `216d1ccb`), base [`Qwen/Qwen3.5-2B-Base`](https://huggingface.co/Qwen/Qwen3.5-2B-Base) (revision `b1485b2f`).
*   Upstream package: [`strands-labs/strands-decider`](https://github.com/strands-labs/strands-decider) (commit `87d0fd57`) — modeling, prompting, schema.
*   TorchNeuron and `torch.compile` on Neuron: [Hugging Face blog, "hf-torchneuron"](https://huggingface.co/blog/hf-torchneuron); [AWS Neuron SDK documentation](https://awsdocs-neuron.readthedocs-hosted.com/).
*   Validation methodology: [`vllm-project/vllm-neuron`](https://github.com/vllm-project/vllm-neuron) accuracy-debugging guide (three-way gate, staged module/N-layer/full-model testing).
*   NKI GDN kernel: `nkilib.experimental.gdn.gdn_cte` (bundled with the DLAMI TorchNeuron venv).
*   Quality data: [`fstandhartinger/jevbench`](https://github.com/fstandhartinger/jevbench) (commit `1bcc55eb`) and the strands-decider synthetic eval (commit `1b1d7184`).
*   Remote access: [AWS Systems Manager Session Manager](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager.html) port forwarding.
*   Serving stack: [FastAPI](https://fastapi.tiangolo.com/), [uvicorn](https://www.uvicorn.org/), [Hugging Face Transformers](https://github.com/huggingface/transformers) 5.17.0, [PEFT](https://github.com/huggingface/peft) 0.21.0 (merge only).
