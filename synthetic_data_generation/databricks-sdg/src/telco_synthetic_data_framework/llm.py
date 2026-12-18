"""A small, provider-neutral chat client.

The framework only needs "send messages, get text back". Two adapters cover most setups:
Databricks Model Serving, and any OpenAI-compatible endpoint (OpenAI, Azure OpenAI, vLLM,
Ollama, LiteLLM, and so on). Anything else can be passed in as a plain callable.
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Callable, Protocol
import urllib.request


class ChatModel(Protocol):
    def __call__(self, messages: list[dict[str, str]], *, max_tokens: int = 4000) -> str: ...


def _text(content: Any) -> str:
    if isinstance(content, list):
        return "".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return str(content or "")


def _with_retries(call: Callable[[], str], attempts: int = 3) -> str:
    for attempt in range(attempts):
        try:
            return call()
        except Exception:  # noqa: BLE001 - transient endpoint errors are retried
            if attempt == attempts - 1:
                raise
            time.sleep(3 * (attempt + 1))
    raise RuntimeError("unreachable")


def databricks_chat(endpoint: str, *, profile: str | None = None) -> ChatModel:
    """Databricks Model Serving through the workspace's own authentication."""
    from databricks.sdk import WorkspaceClient
    from databricks.sdk.config import Config

    # Long replies can take minutes; the SDK's default HTTP and retry timeouts are too short.
    client = WorkspaceClient(config=Config(profile=profile, http_timeout_seconds=900, retry_timeout_seconds=1200))

    def chat(messages: list[dict[str, str]], *, max_tokens: int = 4000) -> str:
        return _with_retries(lambda: _text(client.api_client.do(
            "POST", f"/serving-endpoints/{endpoint}/invocations", body={"messages": messages, "max_tokens": max_tokens}
        )["choices"][0]["message"]["content"]))

    return chat


def openai_compatible_chat(model: str, *, base_url: str | None = None, api_key: str | None = None) -> ChatModel:
    """Any endpoint that speaks the OpenAI chat completions protocol."""
    url = (base_url or os.environ.get("TELCO_SYNTHETIC_DATA_LLM_BASE_URL", "https://api.openai.com/v1")).rstrip("/") + "/chat/completions"
    key = api_key or os.environ.get("TELCO_SYNTHETIC_DATA_LLM_API_KEY", "")

    def chat(messages: list[dict[str, str]], *, max_tokens: int = 4000) -> str:
        def call() -> str:
            request = urllib.request.Request(
                url,
                data=json.dumps({"model": model, "messages": messages, "max_tokens": max_tokens}).encode(),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
            )
            with urllib.request.urlopen(request, timeout=300) as response:
                return _text(json.loads(response.read())["choices"][0]["message"]["content"])
        return _with_retries(call)

    return chat


def databricks_embed(endpoint: str, *, profile: str | None = None) -> Callable[[list[str]], list[list[float]]]:
    from databricks.sdk import WorkspaceClient
    from databricks.sdk.config import Config

    client = WorkspaceClient(config=Config(profile=profile, http_timeout_seconds=300))

    def embed(texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), 64):
            reply = client.api_client.do("POST", f"/serving-endpoints/{endpoint}/invocations", body={"input": texts[start:start + 64]})
            vectors += [row["embedding"] for row in sorted(reply["data"], key=lambda r: r["index"])]
        return vectors

    return embed


def openai_compatible_embed(model: str, *, base_url: str | None = None, api_key: str | None = None) -> Callable[[list[str]], list[list[float]]]:
    url = (base_url or os.environ.get("TELCO_SYNTHETIC_DATA_LLM_BASE_URL", "https://api.openai.com/v1")).rstrip("/") + "/embeddings"
    key = api_key or os.environ.get("TELCO_SYNTHETIC_DATA_LLM_API_KEY", "")

    def embed(texts: list[str]) -> list[list[float]]:
        request = urllib.request.Request(url, data=json.dumps({"model": model, "input": texts}).encode(),
                                         headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(request, timeout=300) as response:
            return [row["embedding"] for row in sorted(json.loads(response.read())["data"], key=lambda r: r["index"])]

    return embed


def loop_models(config: dict[str, Any]):
    """Question-loop models from {"provider", "profile"/"base_url", "generator", "sql_agent", "judges": [...], "embedding"}."""
    from .evaluate.loop import Models

    def chat(name: str) -> ChatModel:
        return from_config({**config, "endpoint": name, "model": name})

    embed = None
    if config.get("embedding"):
        embed = (databricks_embed(config["embedding"], profile=config.get("profile")) if config["provider"] == "databricks"
                 else openai_compatible_embed(config["embedding"], base_url=config.get("base_url"), api_key=config.get("api_key")))
    return Models(generator=chat(config["generator"]), sql_agent=chat(config["sql_agent"]),
                  judges=[(name, chat(name)) for name in config["judges"]], embed=embed,
                  names={k: config.get(k) for k in ("generator", "sql_agent", "judges", "embedding")})


def from_config(config: dict[str, Any]) -> ChatModel:
    """Build a client from {"provider": "databricks" | "openai_compatible", ...}."""
    provider = config["provider"]
    if provider == "databricks":
        return databricks_chat(config["endpoint"], profile=config.get("profile"))
    if provider == "openai_compatible":
        return openai_compatible_chat(config["model"], base_url=config.get("base_url"), api_key=config.get("api_key"))
    raise ValueError(f"Unknown LLM provider: {provider}")


def parse_json(text: str) -> Any:
    """First JSON object or array in a reply, tolerating code fences and prose."""
    cleaned = re.sub(r"```(?:json)?", "", text).strip()
    starts = [i for i in (cleaned.find("{"), cleaned.find("[")) if i >= 0]
    if not starts:
        raise ValueError(f"No JSON in reply: {text[:200]!r}")
    start = min(starts)
    end = cleaned.rfind("}" if cleaned[start] == "{" else "]")
    return json.loads(cleaned[start : end + 1])
