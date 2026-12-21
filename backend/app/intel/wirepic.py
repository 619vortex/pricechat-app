"""The picture of a case's draft, in the owner-approved wire style (2026-12-19): turns a case into a media.Event, gathers what can really
be supplied (the market's own candles, the live board, the editor's licensed photograph library, a company's mark), lets media.choose decide and
draws the answer with newsvisuals. Text only is a normal answer: nothing here can fail a draft, and every refusal is kept in the meta.

The reads go through the case's ctx (candles, fetch, photo), so a test or a replay supplies its own. A photograph carries its licence and
credit from app.newsdesk.photography, which re-reads both from Wikimedia Commons."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.intel import media as M
from app.intel import newsvisuals as V
from app.models.investigations import InvCase, InvDraft

log = logging.getLogger(__name__)
CONTEXT = 56  # candles on a move's chart when the move itself needs fewer
BOARD_TILES = 24
BOARD_FRESH = timedelta(hours=1)  # the board is read live, so it can only show an event this recent
VENUES = {"hyperliquid": "Hyperliquid", "gmx": "GMX", "coinbase": "Coinbase", "bitstamp": "Bitstamp"}
NAMES = {5: "5m", 15: "15m", 60: "1h", 240: "4h", 1440: "1d"}
# a release's institution, or what it is about: keys of photography.LIBRARY
RELEASE = {"fed": "fed", "ecb": "ecb", "treasury": "treasury", "eia_wpsr": "oil", "eia_wngsr": "natgas"}
CLASS = {"oil": "oil", "gas": "natgas", "rates_us": "treasury"}
# a company's library subject. By ticker, never by name: Apple Hospitality REIT is not Apple
COMPANY = {"AAPL": "apple", "MSFT": "microsoft", "NVDA": "nvidia", "TSLA": "tesla", "AMZN": "amazon", "GOOGL": "google", "GOOG": "google",
           "META": "meta", "TSM": "tsmc", "JPM": "jpmorgan", "BRK.B": "berkshire", "BRK-B": "berkshire"}
# marks that are a company's. The folder also holds coins whose symbol is another company's ticker (SUI, LTC, LINK, SOL, ICP)
COMPANY_MARKS = frozenset({"AAPL", "AMD", "AMZN", "AVGO", "CAT", "COIN", "CRM", "CSCO", "GOOGL", "HD", "HOOD", "IBM", "INTC", "JPM", "LLY", "META", "MSFT",
                           "MSTR", "MU", "NFLX", "NVDA", "ORCL", "PLTR", "QCOM", "TSLA", "UBER", "V", "WMT"})


def _t(v: Any) -> datetime | None:
    try:
        d = v if isinstance(v, datetime) else datetime.fromisoformat(str(v))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _coin(t: dict[str, Any]) -> str:
    """The Hyperliquid market a case is about, or ""."""
    if t.get("coin"):
        return str(t["coin"])
    if t.get("kind") == "finding" and t.get("family") == "market":
        key = str((t.get("series") or [t.get("subject")])[0] or "")
        if key.startswith("px:"):
            from app.growth.collectors import XYZ_COIN

            name = key[3:].removesuffix(":close")
            return XYZ_COIN.get(name, name)
    if t.get("kind") == "cross":
        from app.newsdesk import marketlane as ml

        lead = [a for a in t.get("assets") or [] if a.get("asset") in ml.INSTRUMENTS]
        if lead:
            return str(ml.INSTRUMENTS[max(lead, key=lambda a: abs(float(a.get("pct") or 0)))["asset"]].coin)
    return ""


def _subject(t: dict[str, Any]) -> str:
    """The photograph library's key for what the case is about, or ""."""
    if t.get("kind") == "official":  # the wire's announcements and official fixings name their own subject
        return str(t.get("photo") or "")
    if t.get("kind") == "release":
        return RELEASE.get(str(t.get("cal")), "")
    if t.get("kind") == "filing":
        return COMPANY.get(str(t.get("ticker") or "").upper(), "")
    return CLASS.get(str(t.get("cls")), "") if t.get("kind") == "finding" else ""


def event_for(t: dict[str, Any], headline: str) -> M.Event:
    from app.newsdesk import photography as PH

    kind, coin = t.get("kind"), _coin(t)
    s = PH.BY_KEY.get(_subject(t))
    at = _t(t.get("at"))
    if kind == "board":
        return M.Event("market_wide", headline, end=at)
    if kind == "liquidation":
        return M.Event("liquidation", headline, symbols=(str(t.get("subject")),))
    if kind == "filing":
        return M.Event("corporate", headline, subjects=tuple(x for x in (s.name if s else "", str(t.get("name") or t.get("ticker") or "")) if x))
    if coin:
        end = _t(t.get("t_move") or t.get("at"))
        hours = {"1h": 1, "4h": 4}.get(str(t.get("window")), 24)
        start = _t(t.get("start")) or (end - timedelta(hours=hours) if end else None)
        return M.Event("market_wide" if kind == "cross" else "move", headline, symbols=(coin,), start=start, end=end)
    return M.Event("official", headline, subjects=(s.name,) if s else ())


def _candles(ctx: Any, ev: M.Event, prefer: str = "") -> list[M.Offer]:
    """The moved market's own candles up to the event, short ones for a short move."""
    if not ev.symbols or ev.start is None or ev.end is None:
        return []
    step = M.interval_for(ev.start, ev.end)
    need = int((ev.end - ev.start).total_seconds() // 60 // step) + 2
    count = min(M.MAX_CANDLES, max(CONTEXT, need))
    a = ev.end - timedelta(minutes=step * count)
    if hasattr(ctx, "candles_with_venue"):  # a markets.Router: the chart names the venue that answered
        venue, rows = ctx.candles_with_venue(ev.symbols[0], NAMES[step], a, ev.end, prefer=prefer)
    else:
        venue, rows = "hyperliquid", ctx.candles(ev.symbols[0], NAMES[step], a, ev.end)
    endms = ev.end.timestamp() * 1000
    ks = [V.Candle(datetime.fromtimestamp(r["t"] / 1000, tz=timezone.utc), r["o"], r["h"], r["l"], r["c"], r.get("v") or 0.0)
          for r in rows if r.get("n", 1) > 0 and r["t"] < endms][-count:]
    return [M.Offer("candles", ev.symbols[0], data={"times": [k.t for k in ks], "minutes": step, "rows": ks, "venue": venue})]


def _board(ctx: Any, t: dict[str, Any], ev: M.Event, now: datetime) -> list[M.Offer]:
    """The live board of the leading market's side (crypto, or stocks), its change over 24 hours: only for a day-long event that is happening now."""
    from app.intel import watch as W

    if t.get("tiles"):  # measured when the event was found, so it shows that moment whenever it is drawn
        return [M.Offer("heatmap", data={"count": len(t["tiles"]), "tiles": [tuple(x) for x in t["tiles"]], "title": t["title"], "note": t["note"]})]
    if t.get("window") == "1h" or not ev.symbols or ev.end is None or abs(now - ev.end) > BOARD_FRESH:
        return []
    stocks = ev.symbols[0].startswith("xyz:")
    tiles = []
    for r in sorted(W.snapshot(ctx.fetch), key=lambda r: -r["vol"]):
        cls, label = W.market_of(r["coin"])["cls"], r["coin"].split(":")[-1].upper()
        if r["coin"].startswith("xyz:") == stocks and cls == ("stock" if stocks else "crypto") and r["prev"] > 0:
            if not stocks or label in COMPANY_MARKS or V.logo(label) is None:  # never a coin's mark on a company
                tiles.append((label, r["vol"], (r["mark"] / r["prev"] - 1) * 100))
    tiles = tiles[:BOARD_TILES]
    return [M.Offer("heatmap", data={"count": len(tiles), "tiles": tiles, "title": "US stocks, 24 hours" if stocks else "Crypto, 24 hours"})]


def _bars(t: dict[str, Any]) -> list[M.Offer]:
    bars = [(datetime.fromisoformat(b[0]), b[1], b[2]) for b in t.get("bars") or []]
    return [M.Offer("liquidations", data={"times": [b[0] for b in bars], "bars": bars})] if bars else []


def _chart(t: dict[str, Any], spare: bool = False) -> list[M.Offer]:
    """The story's own figures. A spare one (a company's revenue beside news that isn't about revenue) is drawn only when nothing shows the subject."""
    ch = t.get("chart") or {}
    return [M.Offer("chart", str(t.get("name") or t.get("subject") or ""), data=dict(ch))] if ch.get("rows") and bool(ch.get("spare")) == spare else []


def _photo(ctx: Any, t: dict[str, Any], used: set[str]) -> list[M.Offer]:
    from app.newsdesk import photography as PH

    s, read = PH.BY_KEY.get(_subject(t)), getattr(ctx, "photo", None)
    got = read(s.key, used) if s and read else None
    if not got:
        return []
    img, m = got
    return [M.Offer("photo", s.name, licence=str(m.get("licence") or ""), provider=str((m.get("photo") or {}).get("provider") or ""),
                    url=str(m.get("url") or ""), person=bool(m.get("person")), data={"img": img, "credit": str(m.get("credit") or "")})]


def _logo(t: dict[str, Any], ev: M.Event) -> list[M.Offer]:
    tick = str(t.get("ticker") or "").upper()
    mark = V.logo(tick) if tick in COMPANY_MARKS else None
    return [M.Offer("logo", ev.subjects[-1], licence="assets/marks/SOURCES.md", data={"mark": mark})] if mark is not None and ev.subjects else []


def used_photos(db: Session, case_id: int, now: datetime) -> set[str]:
    """The photographs other cases' drafts carried lately. A case's own drafts (template, evidence writer) may share one."""
    from app.newsdesk import photos

    rows = db.scalars(select(InvDraft.chart_meta).where(InvDraft.case_id != case_id, InvDraft.created_at >= now - timedelta(days=photos.USED_DAYS)))
    return {str(m["photo"]) for m in rows if (m or {}).get("photo")}


def picture(db: Session, case: InvCase, headline: str, ctx: Any, now: datetime) -> tuple[bytes | None, dict[str, Any]]:
    """(PNG or None, meta: kind, why, refused, and the photograph's url and credit)."""
    t = dict(case.trigger or {})
    ev = event_for(t, headline)
    used = used_photos(db, case.id, now)
    offers: list[M.Offer] = []
    failed: list[str] = []
    for kind in M.plan(ev):
        try:
            offers += {"candles": lambda: _candles(ctx, ev, str(t.get("venue") or "")), "liquidations": lambda: _bars(t), "chart": lambda: _chart(t), "heatmap": lambda: _board(ctx, t, ev, now), "photo": lambda: _photo(ctx, t, used),
                       "logo": lambda: _logo(t, ev)}[kind]()
        except Exception as e:  # noqa: BLE001 - an unreachable source means one option fewer, never a failed draft
            failed.append(f"{kind}: could not be read ({type(e).__name__})")
    while True:
        c = M.choose(ev, offers, used)
        meta: dict[str, Any] = {"kind": c.kind, "why": c.why, "refused": failed + list(c.refused), "event": ev.type}
        o = c.offer
        if o is None:
            spare, t = _chart(t, True), {k: v for k, v in t.items() if k != "chart"}
            if spare and c.kind == "none" and ev.type in ("corporate", "official"):
                offers = spare
                continue
            return None, meta
        try:
            png = _draw(c.kind, o, t)
        except Exception as e:  # noqa: BLE001 - data that can't be drawn honestly: the next option
            failed.append(f"{c.kind}: {type(e).__name__}: {e}"[:200])
            offers = [x for x in offers if x is not o]
            continue
        if c.kind == "photo":
            meta.update(photo=o.url, credit=o.data["credit"], licence=o.licence)
        return png, meta


def _draw(kind: str, o: M.Offer, t: dict[str, Any]) -> bytes:
    if kind == "candles":
        name = str(t.get("name") or "") if t.get("coin") else ""
        return V.candles(o.data["rows"], name=name or o.subject.split(":")[-1], interval=NAMES[o.data["minutes"]], venue=VENUES.get(o.data["venue"], o.data["venue"]))
    if kind == "heatmap":
        return V.heatmap(o.data["tiles"], title=o.data["title"], note=o.data.get("note") or "Hyperliquid perpetuals. Bigger tile, more trading")
    if kind == "chart":
        return V.series(o.data["rows"], form=o.data["type"], title=o.data["title"], unit=o.data["unit"], note=o.data["note"])
    if kind == "liquidations":
        b = o.data["bars"]
        return V.liquidations(b, title=f"{t.get('subject')} liquidations, per minute", note=f"{t.get('where')}, {b[0][0]:%d %b %Y, %H:%M} to {b[-1][0] + timedelta(minutes=1):%H:%M} UTC")
    if kind == "photo":
        return V.photo(o.data["img"], o.data["credit"])
    return V.logo_card(o.data["mark"], bg=V.BG)


__all__ = ["event_for", "picture", "used_photos"]
