"""Shared test setup for the Price Chat worker."""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _no_host_gpu_broker(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """The GPU gate switches on when the host's broker socket exists, and on the DGX Spark it does: a test would then lean on (or be
    refused by) the real broker of the machine it runs on. Every test gets a broker path that doesn't exist and a fresh process-wide
    gate; a test of the gate itself still passes its own socket."""
    from pricechat_worker import gpu_lease_client, spark_gate

    monkeypatch.setenv(gpu_lease_client.ENV_SOCKET, str(tmp_path / "no-broker.sock"))
    monkeypatch.setattr(spark_gate, "_GATE", None)
