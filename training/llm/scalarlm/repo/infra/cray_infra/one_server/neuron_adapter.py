import logging

import aiohttp

logger = logging.getLogger(__name__)


async def load_neuron_adapter(session, load_url, lora_name, lora_path, timeout_s=600.0):
    """Ask a Neuron serving plugin to load a trained adapter.

    The plugin endpoint is expected to accept JSON
    ``{"lora_name": ..., "lora_path": ...}`` and return HTTP 200 only after
    requests for ``model=<lora_name>`` use the updated weights.
    """
    timeout = aiohttp.ClientTimeout(total=float(timeout_s))
    async with session.post(
        load_url,
        json={"lora_name": lora_name, "lora_path": lora_path},
        timeout=timeout,
    ) as response:
        body = await response.text()
        if response.status != 200:
            raise RuntimeError(
                f"Neuron adapter load failed for {lora_name}: "
                f"HTTP {response.status}: {body[:500]}"
            )
    logger.info("Loaded Neuron adapter %s from %s", lora_name, lora_path)
