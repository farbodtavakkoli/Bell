import asyncio

import pytest

from cray_infra.one_server.neuron_adapter import load_neuron_adapter


class _Response:
    def __init__(self, status, body=""):
        self.status = status
        self._body = body

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def text(self):
        return self._body


class _Session:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def post(self, url, json=None, timeout=None):
        self.calls.append({"url": url, "json": json, "timeout": timeout})
        return self.response


def test_load_neuron_adapter_posts_contract_and_returns_on_200():
    session = _Session(_Response(200, "ok"))
    asyncio.run(
        load_neuron_adapter(
            session,
            "http://127.0.0.1:8001/v1/neuron/load_adapter",
            "job-hash-1",
            "/app/cray/jobs/job-hash-1",
            timeout_s=12.5,
        )
    )
    assert session.calls == [
        {
            "url": "http://127.0.0.1:8001/v1/neuron/load_adapter",
            "json": {
                "lora_name": "job-hash-1",
                "lora_path": "/app/cray/jobs/job-hash-1",
            },
            "timeout": session.calls[0]["timeout"],
        }
    ]
    assert session.calls[0]["timeout"].total == pytest.approx(12.5)


def test_load_neuron_adapter_raises_on_non_200():
    session = _Session(_Response(503, "worker busy"))
    with pytest.raises(RuntimeError, match="HTTP 503: worker busy"):
        asyncio.run(
            load_neuron_adapter(
                session,
                "http://127.0.0.1:8001/v1/neuron/load_adapter",
                "job-hash-2",
                "/app/cray/jobs/job-hash-2",
            )
        )
