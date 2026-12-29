"""One pass of the Intelligence Radar (job newsdesk.radar, every 5 minutes, only with RADAR_MODE=shadow): remember, embed (PC), thread,
check for contradictions, build narratives, name them (PC), compare with the benchmark desks; prune once a day. Each step on its own: one
failing never stops the others. Nothing here publishes, and nothing here writes the AI editor's tables."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.radar import RdThread
from app.radar import briefing, catalysts, claims, contradictions, early, graph, memory, narratives, research, viral


def tick(db: Session, now: datetime, settings: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}

    timing: dict[str, float] = {}

    def step(name: str, fn: Any) -> None:
        t0 = time.perf_counter()
        try:
            out[name] = fn()
        except Exception as e:  # noqa: BLE001 - one step failing never blanks the others
            db.rollback()
            out[name] = f"failed: {type(e).__name__}: {str(e)[:120]}"
        timing[name] = round(time.perf_counter() - t0, 3)

    step("ingest", lambda: memory.ingest(db, now))
    step("embed", lambda: memory.embed(db, now, settings))
    step("thread", lambda: memory.thread(db, now))
    recent = [t for t in db.scalars(select(RdThread.id).where(RdThread.last_at >= now - timedelta(hours=6)))]
    step("contradictions", lambda: contradictions.scan(db, recent, now))
    step("judge", lambda: contradictions.judge(db, now, settings))
    step("narratives", lambda: narratives.build(db, now, settings))
    step("names", lambda: narratives.name(db, now, settings))
    step("competitors", lambda: narratives.track_competitors(db, now))
    step("claims", lambda: claims.extract(db, now, settings))
    step("outcomes", lambda: claims.resolve(db, now, settings))
    step("claim_findings", lambda: claims.findings(db, now, settings))
    step("early", lambda: early.detect(db, now, settings))
    step("early_track", lambda: early.track(db, now, settings))
    step("viral_collect", lambda: viral.collect(db, now))
    step("viral_rank", lambda: viral.rank(db, now))
    step("viral_pc", lambda: viral.think(db, now, settings))
    step("viral_finish", lambda: viral.finish(db, now))
    step("graph", lambda: graph.build(db, now))
    step("catalysts", lambda: catalysts.tick(db, now))
    step("research", lambda: research.tick(db, now, settings))
    step("briefing", lambda: briefing.snapshot(db, now, settings))
    st, s = memory._state(db, now)
    if s.get("pruned") != now.strftime("%Y-%m-%d"):
        step("prune", lambda: {**memory.prune(db, now), "claims": claims.prune(db, now, settings), "early": early.prune(db, now), "viral": viral.prune(db, now), "catalysts": catalysts.prune(db, now), "edges": graph.prune(db, now), "research": research.prune(db, now)})
        st, s = memory._state(db, now)
        s["pruned"] = now.strftime("%Y-%m-%d")
        memory._save(st, s, now)
        db.commit()
    out["_seconds"] = timing
    total = sum(timing.values())
    if total > 120:  # the job runs every 300 s with a 240 s timeout: say which step is slow long before it matters
        logging.getLogger(__name__).warning("radar pass took %.0f s; slowest: %s", total, max(timing, key=timing.__getitem__))
    return out
