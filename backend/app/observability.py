"""Production observability: what the owner learns when something breaks, and what the logs say about it.

- Request log (RequestObserver, the outermost middleware): one compact line per request - method, ROUTE TEMPLATE (never
  the raw path or query string), status, duration, request id. INFO when slow (> SLOW_REQUEST_MS) or 5xx, DEBUG
  otherwise. No bodies, cookies, auth headers or IPs. Every response carries X-Request-ID (a sane incoming one is kept).
- Error-rate alert (ErrorWindow + Watchdog): 5xx responses in the last 5 minutes. >= ERRORS_MIN, or >= ERROR_RATIO of
  >= RATIO_MIN_REQUESTS -> ONE owner alert with the top routes / error types, then one "recovered" message.
- Jobs (Watchdog): a job whose runs are > 3x its recent median several times in a row (the scheduler keeps the
  numbers), or an enabled job that hasn't run for > 3x its interval (stalled scheduler) -> one alert each, then one
  "recovered".
- Deep health (deep_checks): the owner-only /api/health's per-subsystem ok / warn / fail (off = not used here).
- Startup self-check (startup_self_check): one log line naming configuration problems (warns, never stops the app).

Alerts reuse app/alerts.py (owner_alerts rows: open until fixed, so a restart doesn't re-send and nothing spams).
"""

import asyncio
import logging
import os
import re
import time
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker
from starlette.datastructures import MutableHeaders

from app.db.base import utcnow

logger = logging.getLogger("pricechat.ops")
http_logger = logging.getLogger("pricechat.http")

SLOW_REQUEST_MS = 1000.0
# answers that wait on purpose (long-polls): never "slow"
# routes that wait on purpose (long polls): never "SLOW". The desktop Invite Manager's /pc/next holds ~25 s by design; it was 520 of the
# 582 SLOW lines in 90 minutes of production logs (audit 2026-12-01), burying the real ones
LONG_POLL_ROUTES = frozenset({"/api/vortex/claim", "/api/invite-manager/pc/next"})
# not counted towards the error rate: the public uptime check answers 503 on purpose when something else is down
UNCOUNTED_ROUTES = frozenset({"/api/health/public", "/api/health/live"})
_RID = re.compile(r"^[A-Za-z0-9._:-]{8,64}$")

WINDOW_SECONDS, BUCKET_SECONDS = 300, 10
ERRORS_MIN, ERROR_RATIO, RATIO_MIN_REQUESTS = 20, 0.10, 50

WATCH_EVERY = 60.0  # seconds between watchdog passes
STALL_FACTOR = 3
# one long job holds the others (jobs run one at a time, each up to its timeout, 15 min by default): never call a job
# stalled before this
STALL_FLOOR = timedelta(minutes=20)
RETRY_AFTER = 900.0  # an alert that couldn't be sent (no owner chat / Telegram down) is retried after 15 min, not every pass

KEY_HTTP, KEY_SLOW, KEY_STALLED = "ops:http_errors", "ops:slow_jobs", "ops:stalled_jobs"
DPAPI = os.name == "nt"  # Windows protects stored secrets without APP_ENCRYPTION_KEY; elsewhere the key is needed


# --- request ids + request log --------------------------------------------------------------------------------------


def request_id(scope: dict[str, Any]) -> str:
    for k, v in scope.get("headers") or ():
        if k == b"x-request-id":
            try:
                rid = v.decode("ascii").strip()
            except UnicodeDecodeError:
                break
            if _RID.match(rid):
                return rid
            break
    return uuid.uuid4().hex[:16]


def route_of(scope: dict[str, Any]) -> str:
    """The matched route's template (/api/members/predictions/{question_id}/vote); never the raw path (ids, tokens, names)."""
    route = scope.get("route")
    path = getattr(route, "path", None)
    return path if isinstance(path, str) and path else "unmatched"


class ErrorWindow:
    """Requests and 5xx in 10-second buckets over the last 5 minutes (in memory, one process)."""

    def __init__(self, window: int = WINDOW_SECONDS, bucket: int = BUCKET_SECONDS) -> None:
        self.window, self.bucket = window, bucket
        self._b: dict[int, list[Any]] = {}  # bucket -> [requests, errors, Counter(route), Counter(type)]

    def _slot(self, now: float) -> list[Any]:
        i = int(now // self.bucket)
        slot = self._b.get(i)
        if slot is None:
            slot = self._b[i] = [0, 0, Counter(), Counter()]
            old = i - self.window // self.bucket
            for k in [k for k in self._b if k <= old]:
                del self._b[k]
        return slot

    def record(self, route: str, status: int, error_type: str | None = None, now: float | None = None) -> None:
        if route in UNCOUNTED_ROUTES:
            return
        slot = self._slot(time.monotonic() if now is None else now)
        slot[0] += 1
        if status >= 500:
            slot[1] += 1
            slot[2][route] += 1
            slot[3][error_type or f"HTTP {status}"] += 1

    def snapshot(self, now: float | None = None) -> dict[str, Any]:
        now = time.monotonic() if now is None else now
        first = int(now // self.bucket) - self.window // self.bucket
        total = errors = 0
        routes: Counter[str] = Counter()
        types: Counter[str] = Counter()
        for i, (n, e, r, t) in list(self._b.items()):
            if i > first:
                total, errors = total + n, errors + e
                routes.update(r)
                types.update(t)
        return {"requests": total, "errors": errors, "routes": routes.most_common(3), "types": types.most_common(3)}

    @staticmethod
    def tripped(snap: dict[str, Any]) -> bool:
        return snap["errors"] >= ERRORS_MIN or (snap["requests"] >= RATIO_MIN_REQUESTS and snap["errors"] >= ERROR_RATIO * snap["requests"])

    @staticmethod
    def healthy(snap: dict[str, Any]) -> bool:
        """Clearly back to normal (half the alert levels: no flapping around the line)."""
        return snap["errors"] < ERRORS_MIN / 2 and (snap["requests"] < RATIO_MIN_REQUESTS or snap["errors"] < ERROR_RATIO / 2 * snap["requests"])


class RequestObserver:
    """Pure ASGI middleware (add it last so it wraps everything but Starlette's own error page)."""

    def __init__(self, app: Any, window: ErrorWindow) -> None:
        self.app, self.window = app, window

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        rid = request_id(scope)
        scope.setdefault("state", {})["request_id"] = rid  # request.state.request_id (the 500 handler logs it)
        started = time.perf_counter()
        first_byte: list[float] = []
        status = [500]

        async def send_with_id(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                status[0] = message["status"]
                first_byte.append(time.perf_counter())
                MutableHeaders(scope=message)["X-Request-ID"] = rid
            await send(message)

        error_type: str | None = None
        try:
            await self.app(scope, receive, send_with_id)
        except Exception as exc:
            if not first_byte:
                status[0] = 500
            error_type = type(exc).__name__
            raise
        finally:
            route = route_of(scope)
            # time to the answer's first byte: a streamed download / live feed isn't "slow" for staying open
            ms = ((first_byte[0] if first_byte else time.perf_counter()) - started) * 1000
            self.window.record(route, status[0], error_type)
            slow = ms > SLOW_REQUEST_MS and route not in LONG_POLL_ROUTES
            level = logging.INFO if (status[0] >= 500 or slow) else logging.DEBUG
            if http_logger.isEnabledFor(level):
                http_logger.log(level, "%s %s %d %.0fms rid=%s%s%s", scope.get("method", "?"), route, status[0], ms, rid,
                                " SLOW" if slow else "", f" error={error_type}" if error_type else "")


# --- watchdog: error-rate, slow and stalled jobs -> owner alerts ---------------------------------------------------------


def _aware(dt: datetime | None) -> datetime | None:
    return None if dt is None else dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _when(now: datetime) -> str:
    return now.strftime("%Y-%m-%d %H:%M UTC")


def _secs(s: float) -> str:
    return f"{s:.1f}s" if s < 120 else f"{s / 60:.0f} min"


def stalled_jobs(db: Session, scheduler: Any, now: datetime | None = None) -> list[str]:
    """Enabled jobs (running on this server) that haven't started for > 3x their interval (or their failure back-off)."""
    from app.models.routing import ScheduledJob

    now = now or utcnow()
    if scheduler is None or getattr(scheduler, "_loop_task", None) is None:
        return []
    up_since = _aware(scheduler.started_at) or now
    out = []
    for row in db.scalars(select(ScheduledJob).where(ScheduledJob.enabled.is_(True))):
        spec = scheduler.specs.get(row.name)
        if spec is None or row.name in scheduler.disabled or scheduler.is_running(row.name):
            continue
        every = row.interval_seconds or spec.interval_seconds
        if row.consecutive_failures:
            every = max(every, min(every * 2 ** (row.consecutive_failures - 1), spec.max_backoff_seconds))
        limit = max(timedelta(seconds=STALL_FACTOR * every), STALL_FLOOR)
        last = max([d for d in (_aware(row.last_run_at), _aware(row.last_finished_at)) if d is not None], default=None)
        since = max(last, up_since) if last is not None else up_since  # a fresh process gets one full limit to start it
        if now - since > limit:
            out.append(f"{spec.label} ({row.name}): last ran {_ago(now, last)}, runs every {_secs(every)}")
    return out


def _ago(now: datetime, then: datetime | None) -> str:
    if then is None:
        return "never"
    s = (now - then).total_seconds()
    return f"{s / 60:.0f} min ago" if s < 7200 else f"{s / 3600:.1f} h ago"


# --- silence monitors (ND-2): things that stop without an error -------------------------------------------------------
# Each answers ok | alert | off (not used / not running on this server) | hold (outside the hours it's judged: keep the
# last state) | warn (couldn't be read). The watchdog sends one owner alert per incident and one "recovered"; the owner's
# /api/health, the Admin "Background jobs" card (GET /api/jobs/monitors) and the startup log show the same states, so they
# are useful even before the owner alert chat is set.
STORIES_QUIET = timedelta(hours=3)  # the News Desk stored no new story
# the News Desk's Telegram lane delivered nothing to the channel for this long, counted within the UTC day hours only (2026-12-04, owner:
# 12 h was far too slow; a quiet night never pages at 06:00, the first possible alert is 11:00 UTC). Held while publishing is off,
# paused or under the emergency stop.
TG_QUIET = timedelta(hours=5)
TG_HOURS = range(6, 22)  # UTC hours the Telegram silence is judged in
BACKUP_MAX_AGE = timedelta(hours=26)  # the nightly backup runs every 24 h
FAILING_RUNS = 3  # an enabled job failing this many runs in a row (its own alert comes from app/alerts.job_outcome)
KEY_SILENCE = "ops:silence:"
KEY_FEEDS = "ops:newsdesk_feeds"
DEAD_FEED_AFTER = timedelta(hours=6)  # was 24 h (2026-11-24): a dead feed costs a day of stories before the owner hears


def dead_feeds(db: Session, now: datetime) -> list[str]:
    """The News Desk feeds that have failed every read for DEAD_FEED_AFTER (the desk records each feed's last good read: engine.collect)."""
    from app.models.newsdesk import NdSettings

    s = db.get(NdSettings, 1)
    if s is None or not s.automation:
        return []
    health = ((s.state or {}).get("feed_health") or {})
    feeds = health.get("feeds") or {}
    out = []
    for url, h in feeds.items():
        if not h.get("problem"):
            continue
        last = h.get("last_ok") or h.get("failing_since")  # never read well (a new feed): since its first failure (resting feeds fail slowly)
        since = datetime.fromisoformat(last) if last else None
        if since is not None and since.tzinfo is None:
            since = since.replace(tzinfo=timezone.utc)
        if (since is None and int(h.get("fails") or 0) >= 288) or (since is not None and now - since >= DEAD_FEED_AFTER):
            tier = " (official source)" if h.get("tier") == 0 else ""
            out.append(f"{h.get('name') or url}{tier}: {str(h.get('problem'))[:80]}" + (f", last good read {since:%d %b %H:%M} UTC" if h.get("last_ok") else f", failing since {since:%d %b %H:%M} UTC" if since else ""))
    return sorted(out)


async def newsdesk_delivery_alerts(db: Session, now: datetime, settings: Any = None, transport: Any = None) -> int:
    """events.alert_slots from the watchdog, whatever state the Telegram lane is in. Never raises."""
    try:
        from app.models.newsdesk import NdSettings
        from app.newsdesk import events

        s = db.get(NdSettings, 1)
        if s is None:
            return 0
        return await events.alert_slots(db, now)
    except Exception as e:  # noqa: BLE001 - a monitor never breaks the watchdog
        db.rollback()
        logger.warning("watchdog: News Desk delivery alerts failed (%s)", type(e).__name__)
        return 0


def _runs_here(db: Session, sched: Any, name: str) -> bool:
    from app.models.routing import ScheduledJob

    if sched is None or getattr(sched, "_loop_task", None) is None or name not in sched.specs or name in sched.disabled:
        return False
    row = db.get(ScheduledJob, name)
    return row is None or bool(row.enabled)


def _m(key: str, label: str, status: str, detail: str, alert: str | None = None, notify: bool = True) -> dict[str, Any]:
    return {"key": key, "label": label, "status": status, "detail": detail, "alert": alert, "notify": notify}


def silence_monitors(db: Session, sched: Any, now: datetime | None = None) -> list[dict[str, Any]]:
    """The silence monitors' states (read-only; never raises: a monitor that can't be read says so)."""
    from sqlalchemy import func

    from app.models.routing import ScheduledJob

    now = now or utcnow()
    up_since = _aware(getattr(sched, "started_at", None)) or now
    out: list[dict[str, Any]] = []
    try:  # 1) the News Desk reads its feeds every tick: no new story for 3 h means it has stopped (a crashed tick, ND-1)
        from app.models.newsdesk import NdSettings, NdStory

        s = db.get(NdSettings, 1)
        if not _runs_here(db, sched, "newsdesk.tick"):
            out.append(_m("newsdesk_stories", "News Desk: new stories", "off", "the News Desk job doesn't run on this server"))
        elif s is not None and (s.kill_switch or not s.automation):
            out.append(_m("newsdesk_stories", "News Desk: new stories", "off", "News Desk automation is off"))
        else:
            last = _aware(db.scalar(select(func.max(NdStory.created_at))))
            quiet = now - (last or up_since) > STORIES_QUIET
            out.append(_m("newsdesk_stories", "News Desk: new stories", "alert" if quiet else "ok", f"last new story {_ago(now, last)}",
                          f"Price Chat alert: the News Desk has stored no new story for over {STORIES_QUIET.total_seconds() / 3600:.0f} h "
                          f"(last: {_ago(now, last)}).\nCheck the News Desk job in Admin > Background jobs.\nTime: {_when(now)}"))
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        out.append(_m("newsdesk_stories", "News Desk: new stories", "warn", f"couldn't read ({type(exc).__name__})", notify=False))
    try:  # 2) the Telegram lane: nothing delivered to the channel for TG_QUIET of daytime (TG_HOURS UTC) while publishing is on
        from app.members.telegram_missions import channel_handle
        from app.models.newsdesk import NdTelegramPost, NdTelegramSettings
        from app.newsdesk import engine as nd_engine

        t = db.get(NdTelegramSettings, 1)
        if not _runs_here(db, sched, "newsdesk.telegram"):
            out.append(_m("newsdesk_telegram", "News Desk: Telegram posts", "off", "the Telegram lane doesn't run on this server"))
        elif (t is not None and not t.enabled) or not channel_handle(db):
            out.append(_m("newsdesk_telegram", "News Desk: Telegram posts", "off", "the Telegram lane is off or has no channel"))
        elif stop := nd_engine.emergency_stop(db):
            out.append(_m("newsdesk_telegram", "News Desk: Telegram posts", "off", f"publishing is held ({stop})"))
        else:
            last = _aware(db.scalar(select(func.max(NdTelegramPost.delivered_at)).where(NdTelegramPost.status == "delivered")))
            until = _iso((t.state or {}).get("paused_until")) if t is not None else None
            day = now.replace(hour=TG_HOURS.start, minute=0, second=0, microsecond=0)
            quiet = now - max(last or up_since, day) > TG_QUIET  # daytime silence only: a quiet night doesn't count
            if now.hour not in TG_HOURS or (until is not None and until > now):
                status = "hold"  # night, or the lane paused itself after a send problem (its own state says why)
            else:
                status = "alert" if quiet else "ok"
            out.append(_m("newsdesk_telegram", "News Desk: Telegram posts", status, f"last post delivered {_ago(now, last)}",
                          f"Price Chat alert: the News Desk has posted nothing to the Telegram channel for over "
                          f"{TG_QUIET.total_seconds() / 3600:.0f} h of daytime (last: {_ago(now, last)}; judged "
                          f"{TG_HOURS.start:02d}:00-{TG_HOURS.stop:02d}:00 UTC).\nCheck Admin > X > News Desk > Telegram.\n"
                          f"Time: {_when(now)}"))
        db.rollback()  # channel_handle may have added a settings row: a monitor writes nothing
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        out.append(_m("newsdesk_telegram", "News Desk: Telegram posts", "warn", f"couldn't read ({type(exc).__name__})", notify=False))
    try:  # 3) the nightly backup: the last success (the job's row, else its activity line) older than 26 h
        from app.models.activity import ActivityLog

        if not _runs_here(db, sched, "system.backup"):
            out.append(_m("backup", "Nightly database backup", "off", "the backup job doesn't run on this server"))
        else:
            row = db.get(ScheduledJob, "system.backup")
            last = _aware(row.last_finished_at) if row is not None and row.last_status == "success" else None
            if last is None:
                last = _aware(db.scalar(select(func.max(ActivityLog.created_at)).where(ActivityLog.event == "database_backed_up")))
            if last is None and (row is None or not row.run_count):
                out.append(_m("backup", "Nightly database backup", "ok", "not run yet"))
            else:
                old = last is None or now - last > BACKUP_MAX_AGE
                why = (f" Last run: {row.last_status}" + (f": {_first(row.last_error)}" if row.last_error else "") + ".") if row is not None else ""
                out.append(_m("backup", "Nightly database backup", "alert" if old else "ok", f"last successful backup {_ago(now, last)}",
                              f"Price Chat alert: no successful database backup for over {BACKUP_MAX_AGE.total_seconds() / 3600:.0f} h "
                              f"(last: {_ago(now, last)}).{why}\nTime: {_when(now)}"))
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        out.append(_m("backup", "Nightly database backup", "warn", f"couldn't read ({type(exc).__name__})", notify=False))
    try:  # 4) jobs failing N runs in a row (each already alerts on its own, app/alerts.job_outcome: shown here, not sent twice)
        if sched is None or getattr(sched, "_loop_task", None) is None:
            out.append(_m("failing_jobs", "Background jobs failing", "off", "background jobs don't run on this server", notify=False))
        else:
            failing = failing_jobs(db, sched)
            out.append(_m("failing_jobs", "Background jobs failing", "alert" if failing else "ok",
                          ", ".join(failing[:8]) + (f" (+{len(failing) - 8} more)" if len(failing) > 8 else "") if failing
                          else f"no job has failed {FAILING_RUNS} runs in a row", notify=False))
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        out.append(_m("failing_jobs", "Background jobs failing", "warn", f"couldn't read ({type(exc).__name__})", notify=False))
    out += pc_monitors(db, now)
    return out


# --- the owner's PC (2026-11-22): the World Monitor bridge pushed "signals: 0" for hours (an orphaned sidecar answered every feed
# with 401) and nobody was told, because the pushes themselves stayed fresh. The PC is off at night: report silence is judged in
# Dubai daytime only, counted from the start of the day, so a PC switched on in the morning never pages the owner.
DUBAI = timezone(timedelta(hours=4))  # no daylight saving
PC_DAY_HOURS = range(8, 23)  # Dubai local hours the PC is expected on
WM_QUIET = timedelta(minutes=30)  # no World Monitor push for this long (it pushes every 5 min)
WM_BROKEN = timedelta(minutes=30)  # every feed failing / zero signals for this long
GPU_OFFLINE = timedelta(hours=2)  # the News Desk GPU worker hasn't checked in for this long


def _pc_day_start(now: datetime) -> datetime | None:
    """The start of today's Dubai daytime (UTC), or None outside it."""
    local = now.astimezone(DUBAI)
    if local.hour not in PC_DAY_HOURS:
        return None
    return local.replace(hour=PC_DAY_HOURS.start, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def _iso(v: Any) -> datetime | None:
    try:
        return _aware(datetime.fromisoformat(str(v)))
    except (TypeError, ValueError):
        return None


def pc_monitors(db: Session, now: datetime) -> list[dict[str, Any]]:
    """World Monitor reports / World Monitor feeds / News Desk GPU worker (never raises)."""
    out: list[dict[str, Any]] = []
    day = _pc_day_start(now)
    hours = f"{PC_DAY_HOURS.start:02d}:00-{PC_DAY_HOURS.stop:02d}:00 Dubai"
    try:
        from app.models.exchange import ExSetting
        from app.newsdesk import wm_app

        row = db.get(ExSetting, wm_app.KEY)
        v = dict(row.value or {}) if row is not None else {}
        if not v:
            out.append(_m("wm_reports", "World Monitor bridge: reports", "off", "the PC bridge has never reported"))
            out.append(_m("wm_feeds", "World Monitor bridge: feeds", "off", "the PC bridge has never reported"))
        else:
            last = _iso(v.get("received_at"))
            quiet_for = now - max(last, day) if last is not None and day is not None else now - last if last is not None else None
            if last is not None and now - last <= WM_QUIET:
                st = "ok"
            elif day is None:
                st = "hold"  # the PC is allowed to be off at night
            else:
                st = "alert" if quiet_for is None or quiet_for > WM_QUIET else "hold"
            out.append(_m("wm_reports", "World Monitor bridge: reports", st, f"last report {_ago(now, last)}",
                          f"Price Chat alert: the World Monitor bridge on the PC has sent no report for over "
                          f"{WM_QUIET.total_seconds() / 60:.0f} min (last: {_ago(now, last)}).\nThe PC is off, or the 'Price Chat World Monitor' "
                          f"task stopped: restart it on the PC.\nJudged {hours} only.\nTime: {_when(now)}"))
            fresh = last is not None and now - last <= timedelta(seconds=wm_app.STALE_S)
            since = _iso(v.get("bad_since"))
            counts = f"{v.get('feeds_ok', '?')} feeds answering, {v.get('feeds_failed', '?')} failing, {len(v.get('signals') or [])} signals"
            if not fresh:
                st = "hold"  # no recent snapshot to judge (the reports monitor covers it)
            elif not v.get("bad"):
                st = "ok"
            else:
                st = "alert" if since is None or now - since > WM_BROKEN else "hold"
            note = f"\nFirst problem: {v['bad_note']}" if v.get("bad_note") else ""
            out.append(_m("wm_feeds", "World Monitor bridge: feeds", st, counts + (f", broken since {_ago(now, since)}" if v.get("bad") else ""),
                          f"Price Chat alert: the World Monitor bridge has reported no working feed / zero signals for over "
                          f"{WM_BROKEN.total_seconds() / 60:.0f} min (since {_ago(now, since)}; {counts}).{note}\n"
                          f"On the PC: restart the 'Price Chat World Monitor' task (worldmonitor.out.log says why).\nTime: {_when(now)}"))
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        out.append(_m("wm_reports", "World Monitor bridge: reports", "warn", f"couldn't read ({type(exc).__name__})", notify=False))
        out.append(_m("wm_feeds", "World Monitor bridge: feeds", "warn", f"couldn't read ({type(exc).__name__})", notify=False))
    try:
        from app.models.newsdesk import NdSettings
        from app.newsdesk import render_queue

        # judged on the News Desk worker's own check-ins (render_queue.SEEN_KEY): the shared token's other workers used to wipe it
        workers = render_queue.newsdesk_workers(db)
        s = db.get(NdSettings, 1)
        label = "News Desk GPU worker (PC)"
        if not workers:
            out.append(_m("gpu_worker", label, "off", "no News Desk GPU worker has checked in"))
        elif s is not None and not render_queue.enabled(s.state or {}):
            out.append(_m("gpu_worker", label, "off", "GPU pictures are switched off"))
        else:
            last = max((t for w in workers if (t := render_queue.seen_at(w)) is not None), default=None)
            if render_queue.online(db, now):
                st = "ok"
            elif day is None:
                st = "hold"
            else:
                st = "alert" if last is None or now - max(last, day) > GPU_OFFLINE else "hold"
            out.append(_m("gpu_worker", label, st, f"last seen {_ago(now, last)}",
                          f"Price Chat alert: the News Desk GPU worker on the PC has been offline for over "
                          f"{GPU_OFFLINE.total_seconds() / 3600:.0f} h (last seen: {_ago(now, last)}).\nNews Desk posts go out without painted "
                          f"pictures until it is back. Check the PC is on and the 'Price Chat News Desk GPU' task is running.\n"
                          f"Judged {hours} only.\nTime: {_when(now)}"))
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        out.append(_m("gpu_worker", "News Desk GPU worker (PC)", "warn", f"couldn't read ({type(exc).__name__})", notify=False))
    return out


def _first(text: str | None, limit: int = 200) -> str:
    line = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    return line[:limit]


def failing_jobs(db: Session, sched: Any) -> list[str]:
    """Enabled jobs running on this server that failed FAILING_RUNS or more runs in a row: 'name (N in a row)'."""
    from app.models.routing import ScheduledJob

    names = [n for n in sched.specs if n not in sched.disabled]
    return [f"{r.name} ({r.consecutive_failures} in a row)" for r in db.scalars(
        select(ScheduledJob).where(ScheduledJob.enabled.is_(True), ScheduledJob.name.in_(names),
                                   ScheduledJob.consecutive_failures >= FAILING_RUNS).order_by(ScheduledJob.name))]


def log_monitors(monitors: list[dict[str, Any]]) -> None:
    """One log line with every monitor's state (WARNING when one is alerting)."""
    bad = [m for m in monitors if m["status"] == "alert"]
    line = "; ".join(f"{m['label']}: {m['status']} ({m['detail']})" for m in monitors)
    (logger.warning if bad else logger.info)("Silence monitors: %s", line)


class Watchdog:
    """Checks every WATCH_EVERY seconds; each problem is one owner_alerts key (open until fixed)."""

    def __init__(self, session_factory: sessionmaker[Session], window: ErrorWindow, *, settings: Any = None,
                 transport: Any = None, scheduler: Any = None) -> None:
        self.session_factory, self.window = session_factory, window
        self.settings, self.transport, self.scheduler = settings, transport, scheduler
        self._tried: dict[str, float] = {}
        self._task: asyncio.Task[None] | None = None
        self.last_pass_at: datetime | None = None

    async def _problem(self, db: Session, key: str, text_: str) -> bool:
        from app import alerts

        if alerts._is_open(db, key):
            return False
        t = time.monotonic()
        if t - self._tried.get(key, float("-inf")) < RETRY_AFTER:
            return False
        self._tried[key] = t
        return await alerts.notify_owner(db, key, text_, settings=self.settings, transport=self.transport, cooldown=False, open_=True)

    async def _fixed(self, db: Session, key: str, text_: str) -> bool:
        from app import alerts

        if not alerts._is_open(db, key):
            return False
        if await alerts.notify_owner(db, f"{key}:recovered", text_, settings=self.settings, transport=self.transport, cooldown=False):
            alerts._close(db, key)
            self._tried.pop(key, None)
            return True
        return False

    async def check(self, now: datetime | None = None, mono: float | None = None) -> dict[str, int]:
        now = now or utcnow()
        out = {"alerts": 0, "recovered": 0}
        self.last_pass_at = now
        with self.session_factory() as db:
            # 1) 5xx rate
            snap = self.window.snapshot(mono)
            if ErrorWindow.tripped(snap):
                routes = "\n".join(f"- {r}: {n}" for r, n in snap["routes"])
                types = ", ".join(f"{t} x{n}" for t, n in snap["types"])
                msg = (f"Price Chat alert: server errors\n{snap['errors']} of {snap['requests']} requests failed (5xx) in the "
                       f"last 5 min.\nTop routes:\n{routes}\nErrors: {types}\nDetails: search the Railway logs for 'error=' "
                       f"or the request ids.\nTime: {_when(now)}")
                out["alerts"] += await self._problem(db, KEY_HTTP, msg)
            elif ErrorWindow.healthy(snap):
                out["recovered"] += await self._fixed(db, KEY_HTTP, f"Price Chat: recovered\nServer errors are back to normal "
                                                                    f"({snap['errors']} in the last 5 min).\nTime: {_when(now)}")
            sched = self.scheduler
            if sched is None:
                return out
            # 2) jobs much slower than usual
            slow = sched.slow_jobs()
            if slow:
                lines = "\n".join(f"- {sched.specs[n].label} ({n}): {_secs(v['last_ms'] / 1000)}, usually {_secs(v['median_ms'] / 1000)}"
                                  f" ({int(v['streak'])} runs in a row)" for n, v in sorted(slow.items()) if n in sched.specs)
                logger.info("ops watchdog: slow jobs: %s", lines.replace("\n", " | "))
                out["alerts"] += await self._problem(db, KEY_SLOW, f"Price Chat alert: background jobs running slow\n{lines}\n"
                                                                    f"Time: {_when(now)}")
            else:
                out["recovered"] += await self._fixed(db, KEY_SLOW, f"Price Chat: recovered\nBackground jobs are running at "
                                                                     f"their usual speed again.\nTime: {_when(now)}")
            # 3) the scheduler stopped / jobs not starting
            dead = sched._loop_task is not None and sched._loop_task.done()
            stalled = stalled_jobs(db, sched, now)
            if dead or stalled:
                lines = (["- the scheduler loop has stopped (no background job will run until a restart)"] if dead else []) + [f"- {s}" for s in stalled[:8]]
                more = f"\n(+{len(stalled) - 8} more)" if len(stalled) > 8 else ""
                out["alerts"] += await self._problem(db, KEY_STALLED, "Price Chat alert: background jobs not running\n"
                                                                       + "\n".join(lines) + more + f"\nTime: {_when(now)}")
            else:
                out["recovered"] += await self._fixed(db, KEY_STALLED, f"Price Chat: recovered\nBackground jobs are running on "
                                                                        f"schedule again.\nTime: {_when(now)}")
            # 4) silence monitors (ND-2): one alert per incident, one "recovered"; "hold" / "off" / "warn" change nothing
            for m in silence_monitors(db, sched, now):
                if not m["notify"]:
                    continue
                if m["status"] == "alert":
                    from app import alerts

                    if m["key"] == "backup" and alerts._is_open(db, alerts.BACKUP_KEY):
                        continue  # system.backup_check already told the owner about this incident (one message, not two)
                    out["alerts"] += await self._problem(db, KEY_SILENCE + m["key"], m["alert"])
                elif m["status"] == "ok":
                    out["recovered"] += await self._fixed(db, KEY_SILENCE + m["key"], f"Price Chat: recovered\n{m['label']}: "
                                                                                     f"{m['detail']}.\nTime: {_when(now)}")
                elif m["status"] == "off":
                    from app import alerts

                    alerts._close(db, KEY_SILENCE + m["key"])  # switched off: nothing is expected any more
            # 5) the News Desk's delivery alerts (missed slots, a platform that didn't deliver), here as well as in the lanes: a paused or
            # switched-off Telegram lane never ran them (owner, 2026-11-21: "reliable owner alerts and watchdog monitoring")
            out["alerts"] += await newsdesk_delivery_alerts(db, now, self.settings, self.transport)
            # 6) news feeds failing for a day (the Federal Reserve's feed answered 404 for days, unnoticed)
            dead = dead_feeds(db, now)
            if dead:
                out["alerts"] += await self._problem(db, KEY_FEEDS, "Price Chat alert: News Desk feeds not working for 6 h or more\n"
                                                     + "\n".join(f"- {d}" for d in dead[:12]) + f"\nAdmin > X > News Desk > Feeds.\nTime: {_when(now)}")
            else:
                out["recovered"] += await self._fixed(db, KEY_FEEDS, f"Price Chat: recovered\nEvery News Desk feed is answering again.\nTime: {_when(now)}")
            # 7) alerts kept while no chat was linked or Telegram failed: delivered as soon as they can be
            from app import alerts

            out["kept_delivered"] = await alerts.flush_pending(db, settings=self.settings, transport=self.transport, now=now)
        return out

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(WATCH_EVERY)
            if getattr(self.scheduler, "standby", False):  # another scheduler holds the lease (app/scheduler/lease.py): it watches
                continue
            try:
                await self.check()
            except Exception:  # noqa: BLE001 - the watchdog must never die
                logger.warning("Ops watchdog pass failed", exc_info=True)

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None


# --- deep health (owner-only /api/health) ---------------------------------------------------------------------------


def _c(status: str, detail: str, **extra: Any) -> dict[str, Any]:
    return {"status": status, "detail": detail, **extra}


def _age(now: datetime, then: datetime | None) -> float | None:
    then = _aware(then)
    return None if then is None else round((now - then).total_seconds(), 1)


def deep_checks(db: Session, runtime: Any, watchdog: Any = None, window: ErrorWindow | None = None) -> dict[str, dict[str, Any]]:
    """Each subsystem: ok | warn | fail (off: not used / not running on this server)."""
    from app.models.routing import ScheduledJob

    now = utcnow()
    out: dict[str, dict[str, Any]] = {}

    t = time.perf_counter()
    try:
        db.execute(text("SELECT 1"))
        ms = round((time.perf_counter() - t) * 1000, 1)
        out["database"] = _c("ok" if ms < 100 else "warn" if ms < 1000 else "fail", f"round trip {ms} ms", ms=ms)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        return {"database": _c("fail", f"unreachable ({type(exc).__name__})")}

    try:
        from alembic.runtime.migration import MigrationContext

        from app.db.migrate import _script_heads

        code, current = list(_script_heads()), sorted(MigrationContext.configure(db.connection()).get_current_heads())
        out["migrations"] = _c("ok" if current == code else "fail", "up to date" if current == code else
                               "database revision differs from the code's migration head", code=code, database=current)
    except Exception as exc:  # noqa: BLE001
        out["migrations"] = _c("warn", f"couldn't read ({type(exc).__name__})")

    sched = getattr(runtime, "scheduler", None)
    task = getattr(sched, "_loop_task", None)
    if sched is None or task is None:
        out["scheduler"] = _c("off", "not running on this server")
    elif task.done():
        out["scheduler"] = _c("fail", "the scheduler loop has stopped")
    else:
        age = _age(now, sched.last_tick_at)
        limit = max(60.0, sched.tick_seconds * 6)
        out["scheduler"] = _c("ok" if age is not None and age < limit else "warn" if age is None or age < limit * 5 else "fail",
                              "alive" if age is not None and age < limit else "no recent tick", last_tick_age_s=age,
                              running=sched._active)
    if sched is not None and hasattr(sched, "status"):
        # ops hygiene (2026-12-17): may this process run jobs (role, refusal reason) and the one-scheduler lease (app/scheduler/)
        st = sched.status()
        lease = st.get("lease") or {}
        if st["state"] == "refused":
            out["scheduler_instance"] = _c("fail" if st.get("on_railway") else "warn", f"refused: {st['reason']}", **st)
        elif st["state"] == "standby":
            out["scheduler_instance"] = _c("warn", f"standby: {lease.get('other_holder') or 'another scheduler'} holds the lease", **st)
        elif st["state"] == "off":
            out["scheduler_instance"] = _c("off", f"role {st['role']}, scheduler not started", **st)
        else:
            out["scheduler_instance"] = _c("ok", f"role {st['role']}" + (", lease held" if lease.get("held") else ""), **st)
    if sched is not None and getattr(sched, "standby", False):
        out["job_backlog"] = _c("off", "standby: the lease holder runs the jobs")
    elif sched is not None:
        names = [n for n in sched.specs if n not in sched.disabled]
        late_before = now - timedelta(minutes=5)
        overdue = [r.name for r in db.scalars(select(ScheduledJob).where(ScheduledJob.enabled.is_(True), ScheduledJob.name.in_(names),
                                                                           ScheduledJob.next_run_at < late_before))]
        waiting = len(sched.queue()["waiting"])
        stalled = len(stalled_jobs(db, sched, now))
        n = len(overdue)
        st = "off" if task is None else "ok" if n == 0 and not stalled else "warn" if n <= 3 and not stalled else "fail"
        out["job_backlog"] = _c(st, f"{n} job(s) overdue > 5 min, {waiting} waiting, {stalled} stalled",
                                overdue=overdue[:10], waiting=waiting, stalled=stalled, slow=sorted(sched.slow_jobs()))
    # the silence monitors (ND-2) and jobs failing in a row (AR-19): a failing job or an old backup is a failure, a quiet News
    # Desk a warning; "hold" (outside the hours a monitor is judged) shows as ok
    for m in silence_monitors(db, sched, now):
        bad = "fail" if m["key"] in ("failing_jobs", "backup") else "warn"
        status = {"alert": bad, "hold": "ok"}.get(m["status"], m["status"])
        out[m["key"] if m["key"] == "failing_jobs" else f"monitor_{m['key']}"] = _c(status, m["detail"])

    try:
        from app.telegram.ingestion import get_bot_state

        on = bool(runtime.settings.telegram_configured) and sched is not None and "telegram.ingest" not in sched.disabled
        state = get_bot_state(db)
        age = _age(now, state.last_success_at)
        if not on:
            out["telegram_ingest"] = _c("off", "not read on this server", last_success_age_s=age)
        else:
            out["telegram_ingest"] = _c("ok" if age is not None and age < 300 else "warn" if age is not None and age < 1800 else "fail",
                                        f"last success {_ago(now, _aware(state.last_success_at))}", last_success_age_s=age)
        db.rollback()  # get_bot_state may have added the row: a health check writes nothing
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        out["telegram_ingest"] = _c("warn", f"couldn't read ({type(exc).__name__})")

    try:
        from app.models.tradingos import TsAssistState
        from app.tradingos import assist

        enabled = assist.config(db)["enabled"]
        st_row = db.get(TsAssistState, 1)
        seen = st_row.last_seen_at if st_row else None
        age = _age(now, seen)
        # Vortex is the owner's home PC: away is a warning, never a failure (the bot answers by itself meanwhile)
        status = "off" if not enabled else "ok" if age is not None and age <= assist.SEEN_WINDOW.total_seconds() else "warn"
        out["vortex_assist"] = _c(status, f"last seen {_ago(now, _aware(seen))}", last_seen_age_s=age)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        out["vortex_assist"] = _c("warn", f"couldn't read ({type(exc).__name__})")

    try:
        from app.models.vpn import VpnServer

        servers = list(db.scalars(select(VpnServer).where(VpnServer.enabled.is_(True))))
        online = sum(1 for v in servers if v.online)
        out["vpn_servers"] = _c("off" if not servers else "ok" if online == len(servers) else "fail" if online == 0 else "warn",
                                f"{online} of {len(servers)} online", online=online, total=len(servers))
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        out["vpn_servers"] = _c("warn", f"couldn't read ({type(exc).__name__})")

    try:
        from app.alerts import delivery_problem

        why = delivery_problem(db, runtime.settings)
        loud = "fail" if runtime.settings.is_production else "warn"  # production: nobody hears about a failed backup
        out["owner_alerts"] = _c("ok", "delivered by Telegram") if why is None else _c(loud, why)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        out["owner_alerts"] = _c("warn", f"couldn't read ({type(exc).__name__})")

    try:
        out["trending"] = trending_check(db, sched, now)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        out["trending"] = _c("warn", f"couldn't read ({type(exc).__name__})")

    if watchdog is not None:
        if watchdog._task is None:
            out["watchdog"] = _c("off", "not running on this server")
        else:
            age = _age(now, watchdog.last_pass_at)
            ok = watchdog._task.done() is False and (age is None or age < WATCH_EVERY * 3)
            out["watchdog"] = _c("ok" if ok else "fail", "alerts on errors / slow / stalled jobs" if ok else "stopped",
                                 last_pass_age_s=age)
    if window is not None:
        snap = window.snapshot()
        out["http_errors"] = _c("fail" if ErrorWindow.tripped(snap) else "ok",
                                f"{snap['errors']} server errors in {snap['requests']} requests (5 min)",
                                errors=snap["errors"], requests=snap["requests"], top_routes=snap["routes"])
    return out


def trending_check(db: Session, sched: Any, now: datetime) -> dict[str, Any]:
    """Trending Topics: off (not running here / switched off), warn (a source failing 3+ reads in a row, no run for over an hour, or its
    stop on), ok. Owner alerts for failing sources are sent by the job itself (app/trending/engine.check_health, deduplicated)."""
    from app.models.trending import TtSettings

    s = db.get(TtSettings, 1)
    if not _runs_here(db, sched, "newsdesk.trending"):
        return _c("off", "the Trending Topics job doesn't run on this server")
    if s is None or not s.enabled:
        return _c("off", "Trending Topics is switched off" if s is not None else "not run yet")
    state = s.state or {}
    failing = [h.get("name") for h in (state.get("health") or {}).values() if h.get("status") == "error" and int(h.get("fails") or 0) >= 3]
    last = (state.get("last_run") or {}).get("at")
    age = _age(now, datetime.fromisoformat(last)) if last else None
    if s.kill_switch:
        return _c("warn", "its stop is on: no trend post goes out", sources_failing=failing)
    if failing:
        return _c("warn", f"sources failing: {', '.join(str(f) for f in failing)}", sources_failing=failing, last_run_age_s=age)
    if age is not None and age > 3600:
        return _c("warn", f"no run for {_secs(age)}", last_run_age_s=age)
    return _c("ok", "scanning", last_run_age_s=age, mode=s.mode)


def worst(checks: dict[str, dict[str, Any]]) -> str:
    states = {c["status"] for c in checks.values()}
    return "fail" if "fail" in states else "warn" if "warn" in states else "ok"


# --- startup self-check -----------------------------------------------------------------------------------------------

# features that need their job in production's SCHEDULER_ONLY_JOBS once they are in use: (job, in use?, why)
def _features_in_use(db: Session | None) -> list[tuple[str, bool, str]]:
    vpn = False
    owner = False
    paying = False
    open_ = False
    if db is not None:
        try:
            from app.models.alerts import OwnerAlertSettings
            from app.models.vpn import VpnServer, VpnSettings

            vpn = db.scalar(select(VpnServer.id).where(VpnServer.enabled.is_(True)).limit(1)) is not None
            vs = db.get(VpnSettings, 1)
            paying, open_ = bool(vs and vs.payments_enabled), bool(vs and vs.enabled)
            row = db.get(OwnerAlertSettings, 1)
            owner = bool(row and row.enabled and row.telegram_chat.strip())
        except Exception:  # noqa: BLE001 - a self-check never stops the start
            db.rollback()
    return [
        ("vpn.sync", vpn, "Vortex VPN servers are enabled"),
        ("vpn.reconcile", paying, "Vortex VPN payments are on (a lost webhook would lose a customer's payment)"),
        ("vpn.reminders", open_, "Vortex VPN is open (trial and paid time end without a reminder)"),
        ("tradingbot.affiliate", True, "the Hyperliquid affiliate snapshot"),
        ("system.alerts", owner, "owner alerts are switched on"),
    ]


def startup_self_check(settings: Any, job_names: list[str], db: Session | None = None) -> list[str]:
    """Configuration problems worth knowing at boot. Logs ONE line (warning if any, info if none); never raises."""
    problems: list[str] = []
    try:
        key = settings.app_encryption_key
        if not (key and key.get_secret_value().strip()) and (settings.is_production or not DPAPI):
            problems.append("APP_ENCRYPTION_KEY is not set (stored secrets can't be encrypted here)")
        if settings.is_production and not settings.scheduler_enabled:
            problems.append("SCHEDULER_ENABLED is off in production (no background job runs)")
        if settings.scheduler_only_jobs.strip():
            off = settings.jobs_off(job_names)
            for job, used, why in _features_in_use(db):
                if used and job in job_names and job in off and job not in settings.disabled_jobs:
                    prefix = job.split(".")[0] + "."
                    problems.append(f"SCHEDULER_ONLY_JOBS leaves out {job} although {why} (add '{job}' or '{prefix}')")
        if settings.is_production and not settings.telegram_configured:
            problems.append("OWNER ALERTS ARE NOT BEING DELIVERED: no Telegram bot token on this server (alerts are kept until one is set)")
        elif db is not None and settings.is_production:
            from app.alerts import delivery_problem

            why = delivery_problem(db, settings)
            if why is not None:  # e.g. 2026-10-22..11-12: 21 failed backups reached only the logs
                problems.append(why.upper().split(":", 1)[0] + ":" + why.split(":", 1)[1])
    except Exception as exc:  # noqa: BLE001
        problems.append(f"self-check itself failed ({type(exc).__name__})")
    if problems:
        logger.warning("Startup self-check: %d problem(s): %s", len(problems), "; ".join(problems))
    else:
        logger.info("Startup self-check: configuration OK")
    return problems
