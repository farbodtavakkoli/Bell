"""TorchTitan Neuron recipes for OTel data on AWS Trainium.

Run through ``train_llm_torchtitan.py`` with a checkout of
``https://github.com/aws-neuron/torchtitan-neuron`` as ``--titan-repo``. The
launcher adds this folder and the checkout to PYTHONPATH, so torchtitan imports
this module by name. The shipped ``recipe_torchtitan.py`` targets upstream
PyTorch nightly CUDA/ROCm and is not used on Trainium.
"""

import os
from pathlib import Path

from datasets import load_dataset

from torchtitan.components.checkpoint import CheckpointManager
from torchtitan.components.loss import ChunkedLossWrapper, CrossEntropyLoss
from torchtitan.components.metrics import MetricsProcessor
from torchtitan.components.optimizer import default_adamw
from torchtitan.hf_datasets import DatasetConfig
from torchtitan.hf_datasets.text_datasets import DATASETS, HuggingFaceTextDataLoader
from torchtitan.models.common.config_utils import decoder_vocab_size
from torchtitan_neuron.models.qwen3 import model_registry

_HERE = Path(__file__).resolve().parent


def _resolve(path: str) -> str:
    return path if os.path.isabs(path) else str(_HERE / path)


HF_ASSETS = _resolve(os.environ.get("TITAN_HF_ASSETS", "assets/hf/Qwen3-8B"))
CPT_JSONL = _resolve(os.environ.get("TITAN_CPT_JSONL", "data/OTel_LLM_sample_10.jsonl"))
OUT_DIR = _resolve(os.environ.get("TITAN_OUT", "outputs"))
STEPS = int(os.environ.get("TITAN_STEPS", "20"))

LOCAL_DATASET = "otel_domain_corpus"


def _load_local_jsonl(dataset_path: str, **kwargs):
    return load_dataset("json", data_files=dataset_path, split="train", streaming=True)


def _text_from_sample(sample) -> str:
    if sample.get("text"):
        return sample["text"]
    messages = sample.get("messages") or []
    return "\n\n".join(
        str(m.get("content"))
        for m in messages
        if isinstance(m, dict) and m.get("content")
    )


DATASETS[LOCAL_DATASET] = DatasetConfig(
    path=CPT_JSONL,
    loader=_load_local_jsonl,
    sample_processor=_text_from_sample,
)


def trainium_debugmodel_smoke():
    """Small random-init FSDP2 smoke using OTel data and the bundled tokenizer."""
    from torchtitan.models.qwen3.config_registry import qwen3_debugmodel

    config = qwen3_debugmodel()
    config.model_spec = model_registry("debugmodel", attn_backend="sdpa")
    config.dataloader = HuggingFaceTextDataLoader.Config(dataset=LOCAL_DATASET)
    config.training.local_batch_size = 2
    config.training.seq_len = 512
    config.training.steps = int(os.environ.get("TITAN_STEPS", "8"))
    config.metrics.log_freq = 1
    config.checkpoint.enable = False
    config.checkpoint.initial_load_in_hf = False
    config.checkpoint.last_save_in_hf = False
    config.dump_folder = OUT_DIR
    # tests/assets/tokenizer is inside the torchtitan-neuron checkout.
    config.hf_assets_path = os.environ.get("TITAN_TOKENIZER", "./tests/assets/tokenizer")
    return config


def trainium_qwen3_8b_smoke():
    """TP=4 x FSDP=16 Qwen3-8B smoke recipe for one trn2.48xlarge (64 ranks)."""
    from torchtitan_neuron.models.qwen3.config_registry import qwen3_8b_tp4_fsdp16_sac

    config = qwen3_8b_tp4_fsdp16_sac()
    config.hf_assets_path = HF_ASSETS
    config.dump_folder = OUT_DIR
    config.dataloader = HuggingFaceTextDataLoader.Config(dataset=LOCAL_DATASET)
    config.training.steps = STEPS
    config.metrics.log_freq = 1
    config.checkpoint = CheckpointManager.Config(
        enable=True,
        interval=STEPS,
        keep_latest_k=1,
        initial_load_path=HF_ASSETS,
        initial_load_in_hf=True,
        initial_load_model_only=True,
        last_save_in_hf=True,
        last_save_model_only=True,
        export_dtype="bfloat16",
    )
    return config
