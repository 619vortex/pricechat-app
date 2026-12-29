"""Production resources after the 2026-12-01 release (audit: intel_jobs grew ~330 MB overnight while the community backlog drained, and
Railway tried a local Ollama that isn't there about 70 times an hour)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.intel import IntelJob

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def _job(key: str, status: str = "done", age_days: float = 0, kind: str = "intel.embed") -> IntelJob:
    return IntelJob(kind=kind, priority="bulk", route="pc", key=key, status=status, payload={"text": "x"}, attempts=1, max_attempts=2,
                    result={"output": [0.1] * 8} if status == "done" else None, result_by="pc" if status == "done" else None,
                    created_at=NOW - timedelta(days=age_days))


def test_a_processed_batch_forgets_its_embedding_jobs_and_nothing_else(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.community import pc_embedder
    from app.config.settings import get_settings

    s = get_settings()
    monkeypatch.setattr(s, "intel_embed_dim", 8)
    texts = ["when airdrop?", "is hyperliquid down?"]
    for t in texts:
        db.add(_job(pc_embedder.key_of(t, "document")))
    db.add(_job("edvec:1"))  # the AI editor's own embedding: never touched
    db.add(_job(pc_embedder.key_of("still waiting", "document"), status="queued"))
    db.commit()
    emb = pc_embedder.PcQueueEmbedder(db, s)
    assert len(asyncio.run(emb.embed(texts))) == 2
    assert emb.answered == {pc_embedder.key_of(t, "document") for t in texts}
    assert pc_embedder.forget(db, emb.answered | {"edvec:1"}) == 2  # only "cm:" keys, whatever else is passed
    db.commit()
    left = sorted(j.key or "" for j in db.scalars(select(IntelJob)))
    assert left == sorted(["edvec:1", pc_embedder.key_of("still waiting", "document")])


def test_pending_embeddings_are_not_marked_answered(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.community import pc_embedder
    from app.config.settings import get_settings
    from app.intel import channel

    s = get_settings()
    monkeypatch.setattr(s, "intel_enabled", True)
    monkeypatch.setattr(channel, "pc_online", lambda db, now, settings=None: True)
    emb = pc_embedder.PcQueueEmbedder(db, s)
    with pytest.raises(pc_embedder.PcEmbeddingsPending):
        asyncio.run(emb.embed(["gm"]))
    assert emb.answered == set()


def test_retention_drops_old_embedding_jobs_but_never_the_editors(db: Session) -> None:
    from app import retention

    db.add_all([_job("cm:old", age_days=4), _job("cm:new", age_days=1), _job("cm:oldq", status="expired", age_days=5),
                _job("rd:v:1", age_days=3), _job("rd:v:2", status="leased", age_days=3), _job("rd:v:3", age_days=1),
                _job("edvec:9", age_days=40), _job("ed:1", kind="editor.decide", age_days=40)])
    db.commit()
    out = retention.run(db, NOW)
    assert out["intel_jobs_cm"] == 2 and out["intel_jobs_rd"] == 1
    assert sorted(j.key or "" for j in db.scalars(select(IntelJob))) == ["cm:new", "ed:1", "edvec:9", "rd:v:2", "rd:v:3"]


def test_the_community_job_deletes_the_batchs_jobs_after_saving(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """jobs.community_process wiring: forget() runs only after process_pending succeeded, with the embedder's answered keys."""
    import inspect

    from app import jobs

    src = inspect.getsource(jobs)
    i = src.index("embedder = PcQueueEmbedder(db, s)")
    block = src[i:i + 900]
    assert block.index("process_pending") < block.index("forget(db, embedder.answered)") and "raise JobSkipped" in block[:block.index("forget(")]


def test_an_unreachable_local_model_is_not_retried_for_a_while(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    from app.providers import ollama
    from app.providers.errors import ProviderUnavailableError

    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        raise httpx.ConnectError("refused", request=request)

    ollama.reset_backoff()
    clock = [1000.0]
    monkeypatch.setattr(ollama, "_monotonic", lambda: clock[0])
    http = ollama._OllamaHttp("http://127.0.0.1:11434", 5.0, httpx.MockTransport(handler))
    for _ in range(5):
        with pytest.raises(ProviderUnavailableError):
            asyncio.run(http.request("POST", "/api/chat", json={}))
    assert len(calls) == 1  # the first call found nothing there; the next four failed at once without a connection attempt
    with pytest.raises(ProviderUnavailableError):
        asyncio.run(http.request("GET", "/api/tags"))  # a health check still looks
    assert len(calls) == 2
    clock[0] += ollama.BACKOFF_SECONDS + 1
    with pytest.raises(ProviderUnavailableError):
        asyncio.run(http.request("POST", "/api/chat", json={}))
    assert len(calls) == 3
    ollama.reset_backoff()
