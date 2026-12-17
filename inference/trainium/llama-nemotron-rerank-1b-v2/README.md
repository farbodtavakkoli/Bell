# llama-nemotron-rerank-1b-v2 on AWS Trainium (TorchNeuron)

Serves [nvidia/llama-nemotron-rerank-1b-v2](https://huggingface.co/nvidia/llama-nemotron-rerank-1b-v2)
(revision `828765652b05bd439c9789d2a6d093db1caa1443`) as a cross-encoder reranking HTTP service on a Trainium
instance with native TorchNeuron (`torch.compile(backend="neuron")`). One command (`deploy.sh`) takes a fresh
Neuron DLAMI instance to a running, checked systemd service. Weights are downloaded from Hugging Face and
verified by SHA-256; CPU references are regenerated on your host and compared with the validated build.

The checkpoint's own model code runs with three execution changes: nkilib `attention_cte` flash attention with
per-token key bounds, sequence packing (several query/document pairs per static-shape device call, each pair
isolated), and a token-chunked MLP for long sequences. One worker per NeuronCore holds the BF16 model; an HTTP
front tokenizes, packs a request's pairs and spreads the device calls over all cores.

## Hardware

- **Validated:** trn2.3xlarge (1 Trainium2 device, 4 logical NeuronCores, 96 GB HBM, 12 vCPU, 124 GB RAM) with
  *Deep Learning AMI Neuron torch-neuronx 2.14.0 (Ubuntu 24.04) SDK 2.33.0 20261020* (torch 2.14.0,
  torch-neuronx 2.14.3, neuronx-cc 2.28, nki 0.7.0). Step 01 warns when installed versions differ.
- **Other sizes:** one worker starts per logical core (`neuron-ls`, or `NRR_CORES`), so larger Trn2 sizes should
  scale throughput; latency per call is per core. Not tested on other instance types or Trn3.
- Disk: ~5 GB in this folder (step 01 requires 8 GB free on a fresh install, 2 GB when re-run).
  RAM: ~3 GB per worker, ~10 GB for CPU references.
- Instance used: 200 GB gp3 root volume, IMDSv2, private subnet with outbound HTTPS (Hugging Face and PyPI,
  setup only), no inbound rules, instance role with `AmazonSSMManagedInstanceCore`. AMI ID per Region:
  `aws ssm get-parameter --name /aws/service/neuron/dlami/torch-neuronx-2.14.0/ubuntu-24.04/latest/image_id`.

## Results

HTTP end-to-end on the instance: keep-alive client, idle server, 10 warmups, 50-100 measured requests, p95 ms.
Target = 1.15 x (max(compute floor on the usable cores, 11.8 ms fixed device cost) + 4 ms host).

| Request | p95 | Target |
|---|---:|---:|
| 1 query x 4 docs, 128 tokens/pair | 17.0 | 18.2 |
| 1 x 16 docs, 256 tokens/pair | 36.0 | 41.3 |
| 1 x 32 docs, 128 / 512 tokens/pair | 35.7 / 134.7 | 41.3 / 151 |
| 1 pair, 128 / 1024 / 4096 / 8192 tokens | 16.2 / 32.4 / 168.5 / 422.0 | 18.2 / 41.3 / 179.6 / 430.4 |
| throughput, 1 x 8 x 256-token requests, concurrency 2-8 | 410-417 pairs/s | - |

1 x 8 x 128 and 1 x 4 x 256 miss by 0.4 ms. Accuracy: 86 per-pair checks vs FP32 CPU, 0 failures. Quality on the
100-query OTel sample (`data/`): NDCG@10 0.9511, equal to BF16 on CPU (FP32 CPU 0.9474).

## Files

| Path | Purpose |
|---|---|
| `deploy.sh` | runs the six setup steps in order, stops at the first failure, resumes there on the next run |
| `setup/01_check_host.sh` .. `06_smoke_test.sh` | preflight, venv, weights, CPU references, systemd service, service checks |
| `setup/check_refs.py`, `setup/uninstall_service.sh` | compare references with the validated build; remove the unit |
| `scripts/serve.py`, `scripts/serve.sh` | HTTP front + one worker per NeuronCore (watchdog, respawn) |
| `src/nrr_neuron.py`, `src/nrr_constants.py` | model build, attention functions, packed reranker, packing planner |
| `scripts/smoke.py`, `service_l3.py`, `cpu_check.py`, `cpu_reference.py`, `quality.py`, `http_bench.py` | checks run by steps 04 and 06 |
| `config/` | `serving.env` (settings), `env.sh`, pins and hashes, thresholds, latency baseline and planner table |
| `data/OTel_reranker_sample_100.jsonl` | 100-query evaluation sample |

## Setup

On the instance (Session Manager: `aws ssm start-session --target <instance-id>`, then `sudo -iu ubuntu`).
Change settings in `config/serving.env` first if needed (see **Arguments**):

```bash
git clone https://github.com/farbodtavakkoli/OTel.git
cd OTel/inference/<ENGINE>/llama-nemotron-rerank-1b-v2
sudo bash deploy.sh        # ~45 min, mostly unattended; ends with "DEPLOY: PASS"
```

| Step | Time | What it does |
|---|---:|---|
| 01 | 10 s | read-only preflight: devices, versions, nkilib kernel, disk, network, accelerator owners |
| 02 | 1 min | overlay venv on the DLAMI venv (transformers 5.23.0, `--no-deps`) |
| 03 | 1 min | download the pinned checkpoint (2.4 GB), verify SHA-256, strict load |
| 04 | 28 min | CPU references (FP32/BF16) and CPU equivalence check; resumable |
| 05 | 11 min first, 3 min later | install and start `nemotron-rerank.service` (root), wait for `/health` 200 |
| 06 | 1 min | smoke test, 86 accuracy checks vs step 04, p95 latency within 15% of the baseline |

Steps run as the calling user; only 05 runs as root. Each step prints `STEP 0N: PASS` or `FAIL`; on a failure
`deploy.sh` shows the end of `logs/deploy-<step>.log`, and running it again resumes at that step. Options:
`--full` (step 06 adds OTel quality and the full benchmark), `--from <step>`, and `--skip-refs` (~15 min),
which skips step 04 **and** step 06, because 06 compares the service with 04's references: the service runs but
is not checked. Each step can also be run by hand in order (`bash setup/0N_...`, `sudo` for 05).

## Run

```bash
curl -s localhost:8002/health        # 503 until all workers warmed every bucket
curl -s localhost:8002/rerank -H 'Content-Type: application/json' -d '{
  "query": "What is the capital of France?",
  "documents": ["Bananas contain potassium.", "Paris is the capital of France."], "top_n": 2}'
sudo systemctl stop nemotron-rerank.service                  # graceful, ~4 s
sudo systemctl start nemotron-rerank.service                 # ~3 min until /health is 200 (cached graphs)
journalctl -u nemotron-rerank.service -f
sudo bash setup/uninstall_service.sh                         # remove the unit, keep the files
```

From a workstation, forward the port instead of opening it:
`aws ssm start-session --target <instance-id> --document-name AWS-StartPortForwardingSession --parameters '{"portNumber":["8002"],"localPortNumber":["8002"]}'`.

Endpoints: `POST /rerank` and `/v1/rerank` (`query`, `documents` as strings or `{"text": ...}`, `top_n`,
`return_documents`, `truncate` default true, `debug`), `POST /score` (`{"pairs": [[q, d], ...]}`),
`POST /score_ids` (token ids), `GET /health`. Pairs use `question:{query} \n \n passage:{document}` and are
truncated at 8192 tokens (`"truncate": false` returns HTTP 400). Invalid input returns HTTP 400.

## Arguments

Set in `config/serving.env`: the service reads only this file, so edit it before `deploy.sh`, or later followed
by `sudo systemctl restart nemotron-rerank.service`. A variable exported in the environment overrides the file
only for scripts run by hand (e.g. `NRR_PORT=8010 bash scripts/serve.sh`), not for the systemd service.

| Variable | Default | Meaning |
|---|---|---|
| `NRR_HOST` / `NRR_PORT` | `127.0.0.1` / `8002` | bind address (no authentication: keep it local) |
| `NRR_CORES` | all logical cores | comma list of cores, one worker each |
| `NRR_ATTN` | `nrr_nki` | `nrr_nki` (nkilib attention_cte) or `nrr_dense` (masked eager attention) |
| `NRR_BUCKETS` | `128,256,512,1024,1536,2048,3072,4096,6144,8192` | static sequence lengths (one compiled graph each) |
| `NRR_PACK_CAP` | `2048` | largest bucket used to pack several short pairs |
| `NRR_MLP_CHUNK` / `NRR_MLP_CHUNK_MIN_T` | `512` / `1536` | token-chunked MLP for buckets >= MIN_T (0 = off) |
| `NRR_MAX_PAIRS` | `1024` | pairs per request; more returns HTTP 400 |
| `NRR_STAGED` | `auto` | `auto`: all workers at once when the cache is warm; `cold`: compile on core 0 first |
| `NRR_UNIT` | `nemotron-rerank.service` | systemd unit name |
| `NRR_DLAMI_VENV` | `/opt/aws_neuronx_venv_torch_neuronx_2_14_0` (or newest) | base venv |

## Output

`/rerank`: `{"id", "model", "usage": {"prompt_tokens", "total_tokens"}, "results": [{"index",
"relevance_score"[, "document"]}][, "meta"]}` sorted by score (`document` with `return_documents`, `meta` with
`debug`); `relevance_score` is the raw logit (sigmoid for 0-1). `/score`: `{"scores": [...]}` in input order;
`/score_ids`: `{"scores": [...], "meta": [...]}` (`meta`: one entry per device call). Files: `weights/hf/`, `venv/`, `cache/neff`,
`cache/hlo` (compiled graphs, keep for fast restarts), `results/refs/` (CPU references), `results/*.json`
(check results), `logs/`.

## Notes

- First start compiles on core 0 (~8 min), then the other cores load the cached graphs; later starts ~3 min.
  Changing `NRR_BUCKETS`, the MLP chunk settings or the Neuron SDK recompiles on the next start.
- A dead worker's in-flight call is re-run on another core, `/health` reports `"degraded": true` and the worker
  respawns (~2.5 min); more than 3 deaths in 10 minutes restart the unit.
- Short calls cost ~12 ms (streaming 2 GB of weights) up to ~512 tokens; packing amortizes it. A request is as
  slow as its longest pair: an 8192-token pair takes ~420 ms on one core.
- CPU references are bit-identical to the validated build only with the same CPU type and thread counts;
  otherwise step 04 warns and tolerance checks decide.
- The model is under NVIDIA's license (downloaded with the weights); check it for your use.

## References

- Model: nvidia/llama-nemotron-rerank-1b-v2 @ 828765652b05bd439c9789d2a6d093db1caa1443; transformers 5.23.0.
- Native TorchNeuron: https://huggingface.co/blog/hf-torchneuron ; AWS Neuron docs:
  https://awsdocs-neuron.readthedocs-hosted.com/en/latest/
