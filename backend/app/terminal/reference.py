"""The Terminal's reference while Telegram reads are paused (owner, 2026-12-03: t.me/s previews paused for Telegram's terms; "restore the
coverage that was lost using only permitted sources").

The benchmark (app/terminal/benchmark.py) measured us against four Telegram desks (Watcher.Guru first). While TELEGRAM_PREVIEW_READS is
off it measures us against INDEPENDENT OUTLETS instead, from data we already read legitimately: the News Desk's own feed items
(nd_stories: the publishers' RSS feeds in app/newsdesk/sources, each checked for its terms). No new source, request or cost.

Reference story: feed items from tier 1-2 outlets (officials, tier 0, are noted but never counted) joined into one story by the
benchmark's strict matcher (benchmark.Index / same(): the same subject and the same action or amount) within CLUSTER_WINDOW of the item
before. It "covers" a story when outlets with at least MIN_OWNERS different OWNERS carried it (two feeds of one publisher, or two titles of
one group such as MarketWatch and the Wall Street Journal, count once: OWNERS). Its time is the first outlet's own publication time (the
feed's date when it is plausible, else when we read it).

Measurements (benchmark.classify / scorecard / proposals / leads, the same outcomes vocabulary):
  we_first / we_later   our first post (Telegram, X) before or after the first outlet (lead_min / delay_min)
  seen_not_posted       in our scope, we read it (always: the reference comes from our own feeds), nothing went out within the settle time
  pending, out_of_scope as for the desks
  accuracy              outlets' corrections where a feed exposes them (a later title that corrects or retracts), and our own
                        corrections and deletions (the Admin corrections log, newsdesk.corrections)
"not_seen" (a source gap) cannot be measured against outlets we read ourselves: that part of the benchmark stays paused, and says so.

Computed by the benchmark job (newsdesk.benchmark, TERMINAL_BENCHMARK=on) at most every EVERY minutes, kept in ex_settings
(STATE_KEY): stories younger than HORIZON are re-judged each pass, older ones are settled; KEEP days are kept.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.terminal import benchmark as bench

REFERENCE = bench.REFERENCE
NAME = bench.REFERENCE_NAME
MIN_OWNERS = 2
CLUSTER_WINDOW = timedelta(hours=12)
HORIZON = timedelta(hours=bench.SETTLE + 2)  # re-judged while younger than this; settled after
KEEP = timedelta(days=8)
EVERY = timedelta(minutes=10)
MAX_ROWS = 3000
STATE_KEY = "terminal.reference"
PUBLISHED_SKEW = timedelta(hours=6)  # a feed's own date is trusted when it is at most this much before we read the item (and not after)
RULE = (f"A story counts when outlets of at least {MIN_OWNERS} different owners carried it (News Desk feeds only; officials noted, not "
        "counted); its time is the first outlet's. Read from our own licensed feeds: no Telegram data.")

# outlets that share an owner (sensitive.outlet_key names). Anything not listed is its own owner.
OWNERS: dict[str, str] = {
    "marketwatch": "News Corp", "wall street journal": "News Corp", "barrons": "News Corp", "dow jones": "News Corp", "dow jones newswires": "News Corp",
    "new york post": "News Corp", "the times": "News Corp",
    "fox business": "Fox Corporation", "fox news": "Fox Corporation",
    "cnbc": "Comcast (NBCUniversal)", "nbc news": "Comcast (NBCUniversal)", "sky news": "Comcast (NBCUniversal)",
    "cbs news": "Paramount", "cbs moneywatch": "Paramount",
    "abc news": "Disney",
    "politico": "Axel Springer", "business insider": "Axel Springer", "insider": "Axel Springer",
    "axios": "Cox Enterprises",
    "financial times": "Nikkei", "nikkei asia": "Nikkei",
    "coindesk": "Bullish",
    "bitcoin magazine": "BTC Inc",
    "yahoo finance": "Yahoo", "yahoo news": "Yahoo", "yahoo": "Yahoo",
    "bbc": "BBC", "bbc world": "BBC",
    "the war zone": "Recurrent Ventures",
    "mining.com": "Glacier Media",
}
# a later title that corrects or retracts the story: a correction signal (never inferred beyond the words)
CORRECTION = re.compile(r"^\s*(correction|corrected|clarification|editor'?s note)\b|\b(corrects|corrected|retracts?|retracted|retraction|"
                        r"walks? back|clarifies)\b", re.I)


def _utc(v: datetime | None) -> datetime | None:
    if v is None:
        return None
    return v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v.astimezone(timezone.utc)


def owner_of(outlet: str) -> str:
    from app.trending import sensitive

    k = sensitive.outlet_key(outlet)
    return OWNERS.get(k, k)


# ------------------------------------------------------------------ building the reference

def feed_items(db: Session, since: datetime, until: datetime) -> list[dict[str, Any]]:
    """The News Desk's feed items in a window: [{id, at, outlet, owner, tier, title, link}]. `at` is the outlet's own time when plausible."""
    from app.models.newsdesk import NdStory

    out = []
    for r in db.execute(select(NdStory.id, NdStory.title, NdStory.source, NdStory.tier, NdStory.link, NdStory.created_at, NdStory.published_at)
                        .where(NdStory.created_at >= since, NdStory.created_at <= until)):
        read = _utc(r.created_at)
        own = _utc(r.published_at)
        at = own if own is not None and read is not None and read - PUBLISHED_SKEW <= own <= read else read
        if at is None or not (r.title or "").strip():
            continue
        out.append({"id": int(r.id), "at": at, "outlet": r.source, "owner": owner_of(r.source), "tier": int(r.tier), "title": r.title, "link": r.link})
    return out


def _add(idx: bench.Index, entry: dict[str, Any]) -> None:
    idx.items.append(entry)
    i = len(idx.items) - 1
    for tok in set().union(*(bench._tokens(t) for t in entry["titles"])):
        idx.by[tok].append(i)
    idx.names.append(set())


def build(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Feed items joined into stories (each item joins the earliest story it matches within CLUSTER_WINDOW). Every story with at least one
    outlet (tier 1-2), as {key, id, headline, at, owners, n_owners, outlets, official, corrected, titles}."""
    idx = bench.Index([])
    clusters: list[list[dict[str, Any]]] = []
    for it in sorted(items, key=lambda i: (i["at"], i["id"])):
        hits = idx.matches(it["title"], it["at"] - CLUSTER_WINDOW, it["at"] + timedelta(minutes=5))
        if hits:
            members = hits[0]["ref"]
            members.append(it)
        else:
            members = [it]
            clusters.append(members)
        _add(idx, {"at": it["at"], "titles": [it["title"]], "ref": members})
    return [s for s in (summarise(m) for m in clusters) if s]


def summarise(members: list[dict[str, Any]]) -> dict[str, Any] | None:
    outlets = [m for m in sorted(members, key=lambda m: (m["at"], m["id"])) if m["tier"] >= 1]
    if not outlets:
        return None
    first = outlets[0]
    owners: list[str] = []
    shown: list[dict[str, Any]] = []
    for m in outlets:
        if m["owner"] not in owners:
            owners.append(m["owner"])
            shown.append({"name": m["outlet"], "owner": m["owner"], "at": m["at"].isoformat(), "link": m["link"]})
    fix = next((m for m in outlets[1:] if CORRECTION.search(m["title"]) and not CORRECTION.search(first["title"])), None)
    return {"key": f"ref:{first['id']}", "id": first["id"], "headline": first["title"][:300], "at": first["at"].isoformat(),
            "owners": owners[:8], "n_owners": len(owners), "outlets": shown[:6],
            "official": any(m["tier"] == 0 for m in members),
            "corrected": {"outlet": fix["outlet"], "at": fix["at"].isoformat(), "title": fix["title"][:200], "link": fix["link"]} if fix else None,
            "titles": list(dict.fromkeys(m["title"][:300] for m in outlets))[:4]}


def covered(stories: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [s for s in stories if s["n_owners"] >= MIN_OWNERS]


class Ref:
    """A reference story shaped like a benchmark desk post (TbPost), so benchmark.classify / scorecard / proposals / leads read it as is."""

    source = REFERENCE
    removed_at = None

    def __init__(self, row: dict[str, Any]) -> None:
        self.row = row
        self.message_id = int(row["id"])
        self.headline = row["headline"]
        self.text = row["headline"]
        self.posted_at = datetime.fromisoformat(row["at"])
        self.url = (row.get("outlets") or [{}])[0].get("link")
        self.outcome = row.get("outcome") or "pending"
        self.match = row.get("match") or {}
        self.features = {"subject": row.get("subject") or bench.subject_of(row["headline"]), "outlets": row.get("n_owners"),
                         "edited": bool(row.get("corrected"))}  # an outlet's correction: the reference's correction signal


# ------------------------------------------------------------------ judging and keeping it

def _state(db: Session, now: datetime) -> tuple[Any, dict[str, Any]]:
    from app.models.exchange import ExSetting

    st = db.get(ExSetting, STATE_KEY)
    if st is None:
        st = ExSetting(key=STATE_KEY, value={}, updated_at=now)
        db.add(st)
        db.flush()
    return st, dict(st.value or {})


def judge(db: Session, now: datetime, stories: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """benchmark.classify on each covered story (our posts and our feed items around it). Settled at SETTLE hours: still nothing of ours
    then = seen_not_posted (the reference comes from our own feeds, so we always had it)."""
    if not stories:
        return []
    ats = [datetime.fromisoformat(s["at"]) for s in stories]
    lo, hi = min(ats) - bench.WINDOW_BEFORE, min(now, max(ats) + bench.WINDOW_AFTER)
    pub, saw = bench.index_pair(bench.published(db, lo, hi), bench.seen(db, lo, hi))
    out = []
    for s in stories:
        ref = Ref(s)
        outcome, match = bench.classify(ref, pub, saw, now)  # type: ignore[arg-type]
        if outcome in ("pending", "not_seen") and now - ref.posted_at > timedelta(hours=bench.SETTLE):
            outcome = "seen_not_posted"
            match.setdefault("why", "nothing of ours went out")
        out.append({**s, "subject": ref.features["subject"], "outcome": outcome, "match": match})
    return out


def compare(db: Session, now: datetime, state: dict[str, Any]) -> dict[str, int]:
    """Rebuild the reference over the last HORIZON (plus CLUSTER_WINDOW before, so a story's first outlet is found), judge it, and merge
    it into the kept rows: rows older than HORIZON are settled and kept as they are."""
    start = now - HORIZON
    fresh = judge(db, now, [s for s in covered(build(feed_items(db, start - CLUSTER_WINDOW, now))) if datetime.fromisoformat(s["at"]) >= start])
    kept = {k: v for k, v in (state.get("rows") or {}).items() if datetime.fromisoformat(v["at"]) < start
            and datetime.fromisoformat(v["at"]) >= now - KEEP}
    kept.update({s["key"]: s for s in fresh})
    rows = dict(sorted(kept.items(), key=lambda kv: kv[1]["at"])[-MAX_ROWS:])
    state["rows"] = rows
    return dict(Counter(s["outcome"] for s in fresh))


def tick(db: Session, now: datetime, force: bool = False) -> dict[str, Any]:
    """The benchmark job's reference pass (at most every EVERY minutes). Returns what it did."""
    st, state = _state(db, now)
    if not force and state.get("at") and now - datetime.fromisoformat(state["at"]) < EVERY:
        return {"skipped": "computed less than %d min ago" % int(EVERY.total_seconds() // 60)}
    counts = compare(db, now, state)
    state["at"] = now.isoformat()
    state["last"] = {"at": now.isoformat(), "judged": counts, "rows": len(state.get("rows") or {})}
    st.value, st.updated_at = state, now
    db.flush()
    return state["last"]


def rows(db: Session, since: datetime, until: datetime | None = None) -> list[Ref]:
    """The kept reference stories (covered by MIN_OWNERS+ owners) first published in [since, until], oldest first."""
    from app.models.exchange import ExSetting

    st = db.get(ExSetting, STATE_KEY)
    out = []
    for r in ((st.value or {}).get("rows") or {}).values() if st else []:
        at = datetime.fromisoformat(r["at"])
        if at >= since and (until is None or at <= until):
            out.append(Ref(r))
    return sorted(out, key=lambda r: r.posted_at)


def hits(db: Session, title: str, at: datetime, window: timedelta = timedelta(hours=12)) -> list[dict[str, Any]]:
    """In-scope reference stories that are this story: [{desk, source, at, min (outlet time minus `at`), outlets, names}]. The AI editor's
    "benchmark" while Telegram reads are paused: outlet data, never Telegram data."""
    at = _utc(at) or at
    cand = [r for r in rows(db, at - window, at + window) if r.outcome != "out_of_scope"]
    if not cand:
        return []
    idx = bench.Index([{"at": r.posted_at, "titles": list(r.row.get("titles") or [r.headline])[:4], "ref": r} for r in cand])
    out = []
    for h in idx.matches(title, at - window, at + window):
        r = h["ref"]
        out.append({"desk": NAME, "source": REFERENCE, "at": r.posted_at.isoformat(), "min": round((r.posted_at - at).total_seconds() / 60),
                    "outlets": int(r.row.get("n_owners") or 0), "names": [o["name"] for o in r.row.get("outlets") or []][:6],
                    "corrected": r.row.get("corrected")})
    return out


def corrections(db: Session, since: datetime, until: datetime) -> dict[str, Any]:
    """Accuracy: outlets' corrections on reference stories, and ours (the Admin corrections log: edits, correction replies, deletions)."""
    from app.models.newsdesk import NdValidation

    theirs = [r for r in rows(db, since, until) if r.row.get("corrected")]
    ours: Counter[str] = Counter()
    for v in db.scalars(select(NdValidation).where(NdValidation.kind == "correction", NdValidation.created_at >= since, NdValidation.created_at <= until)):
        d = v.data or {}
        if d.get("outcome") == "done":
            ours[str(d.get("action") or "other")] += 1
    return {"outlet_corrections": len(theirs), "ours": dict(ours), "ours_total": sum(ours.values()),
            "examples": [{"headline": r.headline[:160], "at": r.posted_at.isoformat(), **(r.row.get("corrected") or {})} for r in theirs[-5:]]}


# ------------------------------------------------------------------ the dashboard (benchmark.dashboard while paused)

def dashboard(db: Session, now: datetime, days: int = 7) -> dict[str, Any]:
    from app.models.exchange import ExSetting

    since = now - timedelta(days=days)
    refs = rows(db, since, now)
    ours = bench.published(db, since, now)
    st = db.get(ExSetting, bench.SETTINGS_KEY)
    bstate = dict(st.value) if st else {}
    _, rstate = _state(db, now)
    span = max(1e-9, min(days, max(((now - refs[0].posted_at).total_seconds() / 86400.0) if refs else days, 1 / 24)))
    score = bench.scorecard(refs)  # type: ignore[arg-type]
    desk = {"channel": REFERENCE, "name": NAME, "primary": True, "x": None, "health": {"read_at": rstate.get("at"), "problem": None, "failures": 0},
            "score": score, "style": {}, "reference": True}
    settled = [r for r in refs if r.outcome != "pending"]
    missed = [r for r in settled if r.outcome in ("not_seen", "seen_not_posted")]

    def item(r: Ref) -> dict[str, Any]:
        m = r.match or {}
        return {"desk": NAME, "at": r.posted_at.isoformat(), "headline": r.headline, "url": r.url, "outcome": r.outcome,
                "subject": r.features.get("subject"), "delay_min": m.get("delay_min"), "lead_min": m.get("lead_min"), "seen_min": m.get("seen_min"),
                "why": m.get("why"), "ours": m.get("ours"), "judge": m.get("judge"), "outlets": [o["name"] for o in r.row.get("outlets") or []]}

    daily: dict[str, Counter[str]] = defaultdict(Counter)
    for r in settled:
        if r.outcome != "out_of_scope":
            daily[r.posted_at.date().isoformat()][r.outcome] += 1
    delays = [float(r.match["delay_min"]) for r in settled if r.outcome == "we_later" and "delay_min" in r.match]
    return {"generated_at": now.isoformat(), "days": days, "rule": bench.LEAD_RULE, "primary": REFERENCE, "paused": bench.PAUSED,
            "reference": {"name": NAME, "rule": RULE, "computed_at": rstate.get("at"), "stories": len(refs),
                          "source_gap": "not measurable against outlets we read ourselves: paused with the Telegram reads",
                          "speed_median_min": round(statistics.median(delays), 1) if delays else None},
            "paused_desks": [m["name"] for m in bench.COMPETITORS.values()],
            "desks": [desk],
            "ours": {"published": len(ours), "stories": len(bench.stories(ours)), "telegram": sum(1 for o in ours if o["where"] == "telegram"),
                     "x": sum(1 for o in ours if o["where"] == "x"), "style": bench.our_style(ours, span)},
            "missed": [item(r) for r in sorted(missed, key=lambda r: r.posted_at, reverse=True)[:40]],
            "first": [item(r) for r in sorted((r for r in settled if r.outcome == "we_first"), key=lambda r: r.posted_at, reverse=True)[:25]],
            "later": [item(r) for r in sorted((r for r in settled if r.outcome == "we_later"), key=lambda r: -float(r.match.get("delay_min") or 0))[:25]],
            "only_us": bench.only_us(ours, refs)[:25],  # type: ignore[arg-type]
            "daily": [{"day": d, **dict(c)} for d, c in sorted(daily.items())],
            "leads": bench.leads(refs, now),  # type: ignore[arg-type]
            "proposals": bench.proposals(settled, bstate.get("proposals") or {}),  # type: ignore[arg-type]
            "accuracy": corrections(db, since, now),
            "last_pass": bstate.get("last_pass")}
