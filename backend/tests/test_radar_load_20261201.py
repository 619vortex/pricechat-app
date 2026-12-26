"""Intelligence Radar under load (2026-12-01): a backlog of market headlines is remembered and threaded within a job's 240 s budget, and no
thread swallows a large share of unrelated headlines about the same few assets."""

from __future__ import annotations

import random
import time
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.models.newsdesk import NdStory
from app.models.radar import RdItem, RdThread
from app.radar import engine
from tests.test_radar_memory_20261201 import NOW

SUBJ = ["Bitcoin", "Ether", "Solana", "Gold", "Oil", "Nvidia", "Tesla", "the Fed", "China", "Iran", "Binance", "Coinbase"]
VERB = ["jumps", "falls", "slides", "surges", "steadies", "extends losses", "hits record", "faces probe", "eyes deal", "beats estimates", "cuts outlook"]
TAIL = ["as ETF flows turn", "on tariff fears", "after Fed remarks", "as traders hedge", "amid China tensions", "on earnings", "after hack", ""]


def test_a_backlog_is_threaded_quickly_without_giant_threads(db: Session) -> None:
    random.seed(7)
    for n in range(700):
        db.add(NdStory(link=f"https://load.test/{n}", title=f"{random.choice(SUBJ)} {random.choice(VERB)} {random.choice(TAIL)}".strip(), summary="",
                       source=random.choice(["Reuters", "Bloomberg", "CNBC", "CoinDesk", "FT"]), tier=1, category="crypto",
                       published_at=NOW - timedelta(minutes=5 * (700 - n))))
    db.commit()
    for _ in range(3):
        t = time.perf_counter()
        out = engine.tick(db, NOW, get_settings())
        assert time.perf_counter() - t < 60, out
        assert "failed" not in str(out), out
    items = db.scalar(select(func.count(RdItem.id)))
    biggest = db.scalar(select(func.max(RdThread.items_n)))
    threads = db.scalar(select(func.count(RdThread.id)))
    # random headlines repeat their endings ("... on tariff fears"), so some joining is expected; before names were taken out of the word
    # match, the same data gave a few dozen giant "everything Bitcoin" threads
    assert items == 700 and biggest < 0.15 * items and threads >= 40
