"""Owner, 2026-12-03: Telegram's terms ("Telegram additionally prohibits data scraping ...") leave reading t.me/s previews unclear at best, so
every such read is paused (TELEGRAM_PREVIEW_READS=off, the default) and no benchmark-desk data reaches the AI editor's prompts or lessons."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx

from app.config.settings import get_settings
from app.terminal import benchmark as bench


class NoNetwork(httpx.AsyncBaseTransport):
    calls = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        NoNetwork.calls += 1
        raise AssertionError(f"no t.me request may be made while paused: {request.url}")


def test_preview_reads_are_off_by_default_and_make_no_request() -> None:
    assert get_settings().telegram_preview_reads == "off"
    assert not bench.reads_on()

    async def go() -> tuple[str | None, str | None]:
        async with httpx.AsyncClient(transport=NoNetwork()) as client:
            return await bench.fetch(client, "WatcherGuru")

    page, err = asyncio.run(go())
    assert page is None and err == bench.PAUSED and NoNetwork.calls == 0


def test_reads_on_only_when_switched_on() -> None:
    assert bench.reads_on(SimpleNamespace(telegram_preview_reads="on"))
    assert not bench.reads_on(SimpleNamespace(telegram_preview_reads="off"))


def test_ai_editor_gets_no_benchmark_data_while_paused(db) -> None:
    """Desk posts stored before the pause are never used; while paused the editor's hits come only from independent outlets (our own
    feeds: app/terminal/reference, tested in test_coverage_restore_20261203.py), and there are none here."""
    from datetime import datetime, timezone

    from app.models.benchmark import TbPost
    from app.terminal import editor

    now = datetime.now(timezone.utc)
    db.add(TbPost(source="WatcherGuru", message_id=1, text="JUST IN: Bitcoin falls under $60,000", headline="Bitcoin falls under $60,000",
                  posted_at=now, features={}, outcome="pending", match={}))
    db.commit()
    assert editor.benchmark_hits(db, "Bitcoin falls under $60,000", now) == []
    assert editor._bench_on() is False
