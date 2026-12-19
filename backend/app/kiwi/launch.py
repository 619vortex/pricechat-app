"""Opening Kiwi services to everyone, each only after it has worked end to end in production (job kiwi.launch, owner 2026-12-19: "Test
every service end-to-end before marking it available. Launch verified services without waiting for unfinished ones").

KIWI_LAUNCH lists the AI services the owner has approved for the public ("ai,sec,docs"; empty = this does nothing). For each, on its own:

  waiting  -> the customer worker is online for it with a passing security check
  testing  -> flows.owner_test: a real request as the owner, through the same checks, queue, Spark worker and Telegram delivery as any
              member's, answered in the owner's private chat
  open     -> that answer was delivered: the service is set "available" (registry.set_status, with all its guards)

A failed test is repeated after RETRY, TRIES times at most, then left for a person ("failed"): the service stays Upcoming. Once a service
is open this never touches it again, so closing it in Admin sticks. No test message ever goes to a group.
"""

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.db.base import utcnow
from app.kiwi import flows, jobs, registry
from app.models.kiwi import KiwiJob

logger = logging.getLogger(__name__)

STATE_KEY = "kiwi_launch"
TRIES = 3
RETRY = timedelta(minutes=10)
SAMPLES = {
    "ai": "In two sentences, what is a stablecoin?",
    "sec": "AAPL",
    "stocks": "AAPL",
    "audio": "Hello! This is Kiwi. Your text becomes a voice message, right here in Telegram.",
    "transcribe": "(a short clip)",
    "research": "What does research say about coffee and sleep?",
    "video": "A red fox walking through fresh snow in a pine forest",
    "images": "A kiwi bird surfing at sunset, watercolor",
    "docs": "Minutes of the garden club, 3 March. Twelve members attended. The club voted to plant forty tulips by the north gate and to spend "
            "120 dollars on soil. Maria will order the soil by 10 March. The next meeting is on 7 April at six in the evening.",
}


def wanted() -> list[str]:
    asked = {x.strip() for x in str(getattr(get_settings(), "kiwi_launch", "") or "").split(",")}
    return [k for k in registry.TOOLS if k in asked and k in SAMPLES]


def _row(db: Session) -> Any:
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, STATE_KEY)
    if row is None:
        row = ExSetting(key=STATE_KEY, value={}, updated_at=utcnow())
        db.add(row)
        db.flush()
    return row


def progress(db: Session) -> dict[str, dict[str, Any]]:
    """For Admin: each approved service's stage, when, and why it waits."""
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, STATE_KEY)
    saved = (row.value or {}) if row is not None else {}
    return {k: saved.get(k) or {"stage": "waiting", "detail": "not looked at yet"} for k in wanted()}


async def _step(db: Session, client: Any, key: str, st: dict[str, Any], now: datetime) -> dict[str, Any]:
    stage, tries = st.get("stage") or "waiting", int(st.get("tries") or 0)

    def to(stage: str, detail: str, **more: Any) -> dict[str, Any]:
        return {**st, "stage": stage, "detail": detail[:200], "at": now.isoformat(), **more}

    def missed(why: str) -> dict[str, Any]:
        if tries >= TRIES:
            return to("failed", f"{why}: {TRIES} tests failed, someone has to look", job=None)
        return to("waiting", f"{why}: test again soon", job=None, next=(now + RETRY).isoformat())

    if stage in ("open", "failed"):
        return st
    if stage == "testing":
        job = db.get(KiwiJob, str(st.get("job") or ""))
        if job is None:
            return missed("the test request is gone")
        if job.status in jobs.OPEN:
            return st
        if job.status != "done":
            return missed(f"the test request ended {job.status} ({job.error or 'no reason'})")
        if job.delivered_at is None:
            return missed("the answer never reached Telegram") if job.wiped_at is not None else st  # the sweep is still retrying it
        try:
            registry.set_status(db, key, "available", confirm_public=True)  # KIWI_LAUNCH is the owner's confirmation
        except registry.StatusError as e:  # the worker went away just now: the proof stands, look again next minute
            return to("testing", str(e))
        return to("open", "answered a real request end to end", total_ms=job.total_ms)
    if st.get("next") and now < datetime.fromisoformat(st["next"]):
        return st
    if registry.status(db, key) == "available":
        return to("open", "already opened in Admin")
    if not jobs.kind_online(db, registry.KINDS[key], now):
        return to("waiting", "the Spark worker isn't online for it with a passing security check")
    if registry.status(db, key) == "soon":
        registry.set_status(db, key, "preview")
        db.commit()
    try:
        got = await flows.owner_test(db, client, key, SAMPLES[key])
    except ValueError as e:
        return to("waiting", str(e), next=(now + RETRY).isoformat())
    if not got.get("queued"):
        return to("waiting", str(got.get("detail") or "not queued"), next=(now + RETRY).isoformat())
    return to("testing", "a real request is on its way", job=got["job_id"], tries=tries + 1)


async def run(db: Session, client: Any, now: datetime | None = None) -> dict[str, str]:
    out: dict[str, str] = {}
    for key in wanted():
        before = dict((_row(db).value or {}).get(key) or {})
        st = await _step(db, client, key, before, now or utcnow())
        row = _row(db)
        row.value, row.updated_at = {**(row.value or {}), key: st}, utcnow()
        db.commit()
        out[key] = str(st.get("stage"))
        if (before.get("stage"), before.get("detail")) != (st.get("stage"), st.get("detail")):
            logger.info("Kiwi launch %s: %s (%s)", key, st.get("stage"), st.get("detail"))
    return out
