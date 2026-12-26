"""The fast wire (2026-12-19): short factual posts the moment something is found, in shadow. Nothing here publishes.

    MARKET    the lane's own lines (marketlane.INSTRUMENTS) over 1, 4 and 24 hours, on any venue that answers, shown by a second venue
    BOARD     most of the big coins moving together; the US session's close across large stocks
    LIQUIDATION  forced closures in an hour on the venues that mark them (app.intel.liquidations)
    RECORD    highest / lowest since a checked date: live prices, ECB reference rates, Treasury yields (app.intel.records)
    OFFICIAL  announcements read at the institution, and company figures from SEC filings (app.intel.official)

Each find becomes a case (origin "wire") and a draft with its picture from app.intel.wirepic, so Admin, the owner's review and the photo-repeat
rule work as for every other case. Market captions are fixed templates over measured numbers: no model writes them, and a source whose terms
forbid AI use (markets.NO_AI) can't reach one, because only official text is ever handed to the caption model.

Labels are earned, from the event's own time, never from when we noticed:
    BREAKING  a decision on interest rates, a market shock (SHOCK) or a company filing of the first rank, within JUST_IN of it happening
    JUST IN   anything else within JUST_IN
    (none)    older than that, or a move that was already past its line half an hour ago"""

from __future__ import annotations

import hashlib
import logging
import re
import statistics
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.intel import liquidations as LQ
from app.intel import markets as MK
from app.intel import official as OF
from app.intel import records as RC
from app.models.investigations import InvCase, InvDraft

log = logging.getLogger(__name__)
JUST_IN = timedelta(minutes=30)
SIGN = "@thepricechat"
SHOCK = {"crypto": 10.0, "metals": 5.0, "stocks": 4.0, "energy": 8.0, "fx": 2.0}  # percent in a day (half of it in an hour): BREAKING
REPEAT = timedelta(hours=12)  # one post per market and direction, unless the move has grown by GROWN
GROWN = 1.5
NEW = 0.8  # half an hour ago the move was still under this share of its line: hovering around the line is not news that just came in
BOARD_MIN, BOARD_SHARE, BOARD_MEDIAN = 15, 0.8, 4.0  # coins read, share moving one way, median percent
MIN_IMPORTANCE = 6
STATISTICS = ("census", "bea", "bls", "ons")  # "publishes its monthly figures" says nothing without one of them
POLITICAL = ("whitehouse", "ustr", "ec")  # institutions that speak about everything: only what touches a market
RATES = re.compile(r"\b(raises?|cuts?|lowers?|holds?|keeps?|maintains?|leaves?)\b.*\b(rates?|bank rate|basis points)\b|\binterest rates? (unchanged|at)\b", re.I)
NY = ZoneInfo("America/New_York")
VENUE = {"hyperliquid": "Hyperliquid", "gmx": "GMX", "coinbase": "Coinbase", "bitstamp": "Bitstamp"}
PERPETUAL = {"hyperliquid", "gmx", "coinbase"}  # perpetual contracts and oracle prices: for anything but a crypto-asset, never the market's own price


def label(at: datetime, now: datetime, major: bool, *, fresh: bool = True) -> str:
    if not fresh or not timedelta(0) <= now - at <= JUST_IN:
        return ""
    return "BREAKING" if major else "JUST IN"


def caption(lab: str, text: str, sources: list[str]) -> str:
    return f"{lab + ': ' if lab else ''}{text}\nSource: {', '.join(sources)}\n\n{SIGN}"


def level_step(price: float) -> float:
    """The round number readers watch at this price: the largest of 1 or 5 x 10^n within 7% of it."""
    n = 10.0 ** -6
    best = n
    while n <= price:
        for s in (n, 5 * n):
            if s <= price * 0.07:
                best = max(best, s)
        n *= 10
    return best


def crossed(price: float, ref: float) -> float | None:
    """The round level between the old price and the new one that the new price is now beyond, nearest the new price."""
    step = level_step(price)
    lv = (price // step) * step if price > ref else -(-price // step) * step
    lv = round(lv, 8)
    return lv if (ref < lv < price or price < lv < ref) else None


def money(v: float, inst: Any = None) -> str:
    if inst is not None and inst.fmt == "fx":
        return f"{v:.{inst.decimals}f}"
    unit = "" if inst is not None and inst.fmt == "index" else "$"
    return f"{unit}{v:,.0f}" if v >= 1000 or (v == int(v) and v >= 10) else f"{unit}{v:,.2f}" if v >= 1 else f"{unit}{v:.4f}".rstrip("0")


def usd(v: float) -> str:
    return f"${v / 1e6:,.1f} million" if v < 1e9 else f"${v / 1e9:,.2f} billion"


def move_text(inst: Any, m: dict[str, float], hours: int, rows: list[dict[str, Any]], now: datetime, tracker: str = "") -> str:
    up, n = m["pct"] > 0, abs(m["pct"])
    name = f"{inst.name} tracker {tracker}" if tracker else inst.name
    span = "an hour" if hours == 1 else f"{hours} hours"
    lv = crossed(m["price"], m["ref"])
    if lv:  # "rises above" only while the crossing itself is news: the closes of the last hour were still on the other side
        recent = [r["c"] for r in rows if r["T"] >= (now - timedelta(minutes=60)).timestamp() * 1000]
        if recent and any((c < lv) == up for c in recent):
            return f"{name} {'rises above' if up else 'falls below'} {money(lv, inst)}, {'up' if up else 'down'} {n:.1f}% in {span}."
    return f"{name} {'rises' if up else 'falls'} {n:.1f}% in {span} to {money(m['price'], inst)}."


def passed_at(rows: list[dict[str, Any]], hours: int, line: float, up: bool, now: datetime) -> datetime:
    """When the move went past its line: the close of the first bar of the unbroken run beyond it (5-minute bars, so it can be up to five minutes
    late, never early). As far back as the bars reach."""
    bars, at = [(r["T"], r["c"]) for r in rows], now
    for t, c in reversed(bars):
        ref = next((p for u, p in reversed(bars) if u <= t - hours * 3_600_000), None)
        if ref is None or ((c / ref - 1) * 100 if up else (1 - c / ref) * 100) < line:
            break
        at = datetime.fromtimestamp((t + 1) / 1000, tz=timezone.utc)
    return min(at, now)


# --- finds ----------------------------------------------------------------------------------------------------------------------------
# A find: {key, kind, at, text, sources (shown), licences (registry keys), major, fresh, url, trigger (for the picture), evidence}


def _rarity(router: MK.Router, inst: Any, pct: float, now: datetime) -> tuple[str, str] | None:
    """(venue, "seven months") since a 24-hour move this large was last possible in the market's own daily history, from two months up. Daily bars
    can't show every 24-hour window, so each day is given the largest move it could have held: the claim can be too modest, never too bold."""
    try:
        venue, rows = router.candles_with_venue(inst.coin, "1d", now - timedelta(days=365 * 8), now)
    except Exception:  # noqa: BLE001 - no history: the move is still news
        return None
    today = now.date()
    days = [(datetime.fromtimestamp(r["t"] / 1000, tz=timezone.utc).date(), r["h"], r["l"]) for r in rows]
    days = [d for d in days if d[0] < today - timedelta(days=1)]  # yesterday is inside the window itself
    if len(days) < 60 or (today - days[-1][0]).days > 6 or any((b[0] - a[0]).days > RC.MAX_HOLE for a, b in zip(days, days[1:])):
        return None
    last = next((b[0] for a, b in reversed(list(zip(days, days[1:]))) if ((b[1] / min(a[2], b[2]) - 1) if pct > 0 else (1 - b[2] / max(a[1], b[1]))) * 100 >= abs(pct)), days[0][0])
    n = (today - last).days
    return None if n < 61 else (venue, f"{n // 365} years" if n >= 730 else f"{n // 30.5:.0f} months")


def market_finds(router: MK.Router, now: datetime, keys: list[str] | None = None) -> list[dict[str, Any]]:
    from app.newsdesk import marketlane as ml

    out = []
    for key in keys or list(ml.INSTRUMENTS):
        inst = ml.INSTRUMENTS[key]
        lines = {h: inst.floors[f"h{h}"] for h in (1, 4, 24) if f"h{h}" in inst.floors}
        if not lines or not ml.is_open(inst, now - timedelta(minutes=1)):
            continue
        venue, rows, mv = router.moves(inst.coin, tuple(lines), now)
        past = [(abs(m["pct"]) / lines[h], h, m) for h, m in mv.items() if abs(m["pct"]) >= lines[h]]
        if not past:
            continue
        _, h, m = max(past, key=lambda x: x[0])
        first = {"venue": venue, "pct": m["pct"], "price": m["price"]}
        second = router.confirm(inst.coin, first, now - timedelta(hours=h), now)
        if second is None:
            log.info("wire: %s %+.2f%% on %s not shown by a second venue: held", key, m["pct"], venue)
            continue
        tracker = MK.TRACKER.get((venue, inst.coin), "")
        rare = _rarity(router, inst, m["pct"], now) if h == 24 else None
        big = SHOCK[inst.cls] * (0.5 if h <= 4 else 1)
        out.append({"key": f"move:{key}:{'up' if m['pct'] > 0 else 'down'}", "size": abs(m["pct"]), "kind": "move", "at": passed_at(rows, h, lines[h], m["pct"] > 0, now), "found": now, "fresh": abs(m["before"]) < NEW * lines[h],
                    "major": abs(m["pct"]) >= big, "text": move_text(inst, m, h, rows, now, tracker).rstrip(".") + (f", its biggest {'rise' if m['pct'] > 0 else 'fall'} in at least {rare[1]}." if rare else "."), "sources": [VENUE[venue]],
                    "licences": list(dict.fromkeys([venue, *rare[:1]])) if rare else [venue], "url": "",
                    "trigger": {"kind": "move", "subject": key, "name": f"{inst.name} ({tracker})" if tracker else inst.name, "coin": inst.coin, "cls": inst.cls, "venue": venue,
                                "start": (now - timedelta(hours=h)).isoformat(), "t_move": now.isoformat(), "pct": round(m["pct"], 3), "hours": h},
                    "evidence": {"first": first, "second": second, "line": lines[h], "window_hours": h, "ref": m["ref"]}})
    return out


def board_finds(router: MK.Router, rows: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """The big coins moving together."""
    coins = sorted((r for r in rows if not r["coin"].startswith("xyz:") and r["vol"] > 0 and r["coin"] not in MK.STABLE), key=lambda r: -r["vol"])[:24]
    if len(coins) < BOARD_MIN:
        return []
    pct = {r["coin"]: (r["mark"] / r["prev"] - 1) * 100 for r in coins}
    med = statistics.median(pct.values())
    if abs(med) < BOARD_MEDIAN or sum((p > 0) == (med > 0) for p in pct.values()) < BOARD_SHARE * len(pct):
        return []
    venue = coins[0]["venue"]
    for c in ("BTC", "ETH"):  # the board's own figures, checked on another venue
        if c not in pct or router.confirm(c, {"venue": venue, "pct": pct[c]}, now - timedelta(hours=24), now) is None:
            return []
    names = {"BTC": "Bitcoin", "ETH": "Ether", "SOL": "Solana", "XRP": "XRP"}
    lead = ", ".join(f"{names[c]} {'+' if pct[c] > 0 else '−'}{abs(pct[c]):.1f}%" for c in ("BTC", "ETH", "SOL") if c in pct)
    side = sum((p > 0) == (med > 0) for p in pct.values())
    return [{"key": f"board:crypto:{'up' if med > 0 else 'down'}", "size": abs(med), "kind": "board", "at": now, "timed": False, "fresh": False, "major": abs(med) >= 10,
             "text": f"Crypto {'rises' if med > 0 else 'falls'} across the board: {side} of the {len(pct)} most traded coins {'up' if med > 0 else 'down'} in 24 hours. {lead}.",
             "sources": [VENUE[venue]], "licences": [venue], "url": "",
             "trigger": {"kind": "board", "subject": "crypto", "cls": "crypto", "title": "Crypto, 24 hours", "note": f"{VENUE[venue]}. Bigger tile, more trading",
                         "tiles": [[r["coin"], r["vol"], pct[r["coin"]]] for r in coins], "at": now.isoformat()}, "evidence": {"median": med, "moves": pct}}]


def closes(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, 16, 0, tzinfo=NY).astimezone(timezone.utc)


def us_close_find(router: MK.Router, now: datetime) -> list[dict[str, Any]]:
    """The last US session, close to close, from perpetuals that follow the stocks. Says what it measured: these are not the exchange's prints."""
    from app.newsdesk import marketlane as ml

    inst, days, d = ml.INSTRUMENTS["SPX"], [], now.astimezone(NY).date()
    while len(days) < 2 and (now.date() - d).days < 8:
        if closes(d) < now and ml.is_open(inst, closes(d) - timedelta(minutes=5)):
            days.append(closes(d))
        d -= timedelta(days=1)
    if len(days) < 2 or now - days[0] > timedelta(hours=20):
        return []
    end, start = days

    def session(coin: str) -> dict[str, Any] | None:
        v, rows = router.candles_with_venue(coin, "1h", start - timedelta(hours=3), end)

        def at(t: datetime) -> float | None:
            x = [r for r in rows if r["T"] <= t.timestamp() * 1000]
            return x[-1]["c"] if x and t.timestamp() * 1000 - x[-1]["T"] < 2 * 3_600_000 else None

        a, b = at(start), at(end)
        return {"venue": v, "pct": (b / a - 1) * 100} if a and b else None

    spy, qqq = session("xyz:SP500"), session("xyz:XYZ100")
    tiles, vol = [], {c: p["vol"] for c, p in router.perps().items()} if router.up("coinbase") else {}
    for c in sorted((c for c in vol if c[4:] in MK.CB_STOCKS), key=lambda c: -vol[c]):
        if (s := session(c)) is not None:
            tiles.append([c[4:], max(vol[c], 1.0), s["pct"]])
    if not spy or not qqq or len(tiles) < 12:
        return []
    up, day = spy["pct"] > 0, end.astimezone(NY)
    side = "higher" if up else "lower"
    if (spy["pct"] > 0) != (qqq["pct"] > 0) or abs(spy["pct"]) < 0.3:
        side = "mixed" if (spy["pct"] > 0) != (qqq["pct"] > 0) else "little changed"
    sg = lambda p: f"{'+' if p > 0 else '−'}{abs(p):.1f}%"  # noqa: E731
    rose = sum(t[2] > 0 for t in tiles)  # how many, never one stock's own figure: thin contracts differ by a point or more between venues
    if side in ("higher", "lower") and (rose * 2 > len(tiles)) != up:
        return []  # the index and the stocks disagree: one of the two reads is wrong
    return [{"key": f"close:{day:%Y-%m-%d}", "size": abs(spy["pct"]), "kind": "board", "at": end, "timed": False, "fresh": True, "major": False,
             "text": f"US stocks end {day:%A} {side}. S&P 500 tracker SPY {sg(spy['pct'])}, Nasdaq-100 tracker QQQ {sg(qqq['pct'])}. {rose} of {len(tiles)} large stocks rise.",
             "sources": ["perpetual futures on GMX and Coinbase, close to close"], "licences": sorted({spy["venue"], qqq["venue"], "coinbase"}), "url": "",
             "trigger": {"kind": "board", "subject": "us_stocks", "cls": "stock", "title": f"US large stocks, {day.day} {day:%B}", "note": "Coinbase perpetuals, close to close. Bigger tile, more trading",
                         "tiles": tiles[:30], "at": end.isoformat()}, "evidence": {"spy": spy, "qqq": qqq, "from": start.isoformat(), "to": end.isoformat()}}]


def liquidation_finds(tape: LQ.Tape, now: datetime) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    names = {"BTC": "Bitcoin", "ETH": "Ether", "SOL": "Solana"}
    for coin in LQ.COINS:
        h = tape.hour(coin, now)
        total = h["long"] + h["short"]
        if total < LQ.LINE[coin]:
            continue
        run = 0.0
        at = now
        for b in h["bars"]:  # the minute in which the hour's total passed the line
            run += b[1] + b[2]
            if run >= LQ.LINE[coin]:
                at = min(now, b[0] + timedelta(minutes=1))
                break
        lead = "longs" if h["long"] >= h["short"] else "shorts"
        share = max(h["long"], h["short"]) / total
        seen = [LQ.NAMES[v] for v in h["venues"] if h["per"].get(v)]
        where = " and ".join([", ".join(seen[:-1]), seen[-1]] if len(seen) > 1 else seen)
        out.append({"key": f"liq:{coin}", "size": total, "kind": "liquidation", "at": at, "found": now, "fresh": True, "major": total >= LQ.MAJOR,
                    "text": f"{usd(total)} in {names[coin]} positions liquidated in one hour on {where}" + (f", {share * 100:.0f}% of it {lead}." if share >= 0.6 else "."),
                    "sources": [where], "licences": [v for v in h["venues"] if h["per"].get(v)], "url": "",
                    "trigger": {"kind": "liquidation", "subject": coin, "name": names[coin], "cls": "crypto", "at": now.isoformat(), "start": (now - timedelta(hours=1)).isoformat(),
                                "bars": [[b[0].isoformat(), b[1], b[2]] for b in h["bars"]], "where": where},
                    "evidence": {k: h[k] for k in ("long", "short", "per", "venues", "trades")}})
    return out


def record_finds(router: MK.Router, now: datetime, keys: tuple[str, ...] = ("BTC", "ETH", "SOL", "XRP", "GOLD", "SILVER", "WTI", "BRENT", "NATGAS", "SPX", "EURUSD")) -> list[dict[str, Any]]:
    from app.newsdesk import marketlane as ml

    out = []
    for key in keys:
        inst = ml.INSTRUMENTS[key]
        if not ml.is_open(inst, now - timedelta(minutes=1)):
            continue
        venue, rows, mv = router.moves(inst.coin, (1,), now)
        r = RC.price_record(router, inst.coin, mv[1]["price"], now) if mv else None
        if not r or r["venue"] != venue and venue != "coinbase" and not _same_market(router, inst.coin, r["venue"], mv[1]["price"], now):
            continue
        name = market_name(inst.name, inst.cls, venue, inst.coin)
        old = [x["h"] if r["high"] else x["l"] for x in rows if x["T"] <= (now - timedelta(minutes=30)).timestamp() * 1000 and x["t"] >= now.replace(hour=0, minute=0, second=0).timestamp() * 1000]
        fresh = bool(old) and (mv[1]["price"] > max(old) if r["high"] else mv[1]["price"] < min(old))
        out.append({"key": f"record:{key}:{'high' if r['high'] else 'low'}", "size": r["back"], "kind": "record", "at": now, "timed": False, "fresh": fresh, "major": False,
                    "text": f"{name} {'rises' if r['high'] else 'falls'} to {money(mv[1]['price'], inst)}, its {RC.words(r)}.", "sources": [VENUE[venue]], "licences": sorted({venue, r["venue"]}), "url": "",
                    "trigger": {"kind": "move", "subject": key, "name": name, "coin": inst.coin, "cls": inst.cls, "venue": r["venue"],
                                "start": (now - timedelta(days=min(80, r["back"]))).isoformat(), "t_move": now.isoformat()},
                    "evidence": {"record": {**r, "since": str(r["since"]), "first": str(r["first"])}, "price": mv[1]["price"]}})
    return out


def market_name(name: str, cls: str, venue: str, coin: str) -> str:
    """What a price is called in a story. A crypto venue's contract on gas or an index is not that market's own price: it says where."""
    tracker = MK.TRACKER.get((venue, coin), "")
    told = f"{name} tracker {tracker}" if tracker else name
    return f"{told} on {VENUE[venue]}" if cls != "crypto" and venue in PERPETUAL else told


def _same_market(router: MK.Router, coin: str, venue: str, price: float, now: datetime) -> bool:
    """Two venues' prices of one market may be compared only while they agree to half a percent."""
    rows = router.candles_from(venue, coin, "1h", now - timedelta(hours=3), now)
    return bool(rows) and abs(rows[-1]["c"] / price - 1) < 0.005


def official_record_finds(fetch: Any, now: datetime) -> list[dict[str, Any]]:
    out = []
    for r in RC.official_records(fetch, now):
        ecb = r["source"] == "ecb"
        hh = ZoneInfo("Europe/Berlin") if ecb else NY
        at = datetime(r["day"].year, r["day"].month, r["day"].day, 16, 0, tzinfo=hh).astimezone(timezone.utc)  # both are published around 16:00 local time
        out.append({"key": f"fix:{r['series']}:{r['day']}", "size": r["record"]["back"], "kind": "record", "at": at, "timed": False, "fresh": True, "major": False, "text": r["text"] + ".",
                    "sources": ["European Central Bank reference rates" if ecb else "US Treasury"], "licences": [r["source"]],
                    "url": "https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/" if ecb else
                           "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve",
                    "trigger": {"kind": "official", "subject": r["series"], "cls": "macro", "photo": "ecb" if ecb else "treasury", "at": at.isoformat()},
                    "evidence": {**r, "day": str(r["day"]), "record": {**r["record"], "since": str(r["record"]["since"]), "first": str(r["record"]["first"])}}})
    return out


def official_finds(fetch: Any, now: datetime, ask: Callable[..., Any] | None, *, seen: set[str], back: timedelta = timedelta(hours=12), limit: int = 25,
                   items: list[dict[str, Any]] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, str]]:
    """(finds, items read and left out with the reason, feed errors). `items` = already polled (the scheduled job keeps its own queue). An item
    whose caption isn't answered yet is left out of `seen`, so it comes back on the next pass."""
    errors: dict[str, str] = {}
    if items is None:
        items, errors = OF.poll(fetch, now, back=back, seen=seen)
    out, left = [], []
    for it in reversed(items[:limit]):  # as they were published: of two papers on one decision, the first tells it
        f: OF.Feed = it["feed"]
        try:
            text = OF.read_document(fetch, it)
        except Exception as e:  # noqa: BLE001
            text = ""
            log.info("wire: %s unreadable: %s", it["url"], type(e).__name__)
        if f.key.startswith("8k:") and not text:  # its title is ours, not the company's: nothing to say without the filing itself
            seen.add(OF.uid(it))
            left.append({"feed": f.key, "title": it["title"], "url": it["url"], "caption": "", "importance": None, "why": ["the filing's text could not be read from here"]})
            continue
        try:
            c = OF.caption(it, text, ask)
        except OF.Waiting:
            continue
        seen.add(OF.uid(it))
        ticker, company = it.get("ticker"), it.get("name")
        if f.key in OF.COMPANIES:
            ticker, company = OF.COMPANIES[f.key]
        if not c["text"] or (c["importance"] is not None and c["importance"] < MIN_IMPORTANCE) or (c["importance"] is None and ask is not None):
            why = c["problems"] or ["not important enough"]
        elif f.key in POLITICAL and not _market_words(c["text"]):
            why = ["no link to a market"]
        elif (f.key.startswith("8k:") and "results" in it["title"]) and not re.search(r"\$ ?\d|\d%", c["text"]):
            why = ["results without a figure"]
        elif f.key in STATISTICS and not re.search(r"\d", re.sub(r"\b(19|20)\d\d\b", "", c["text"])):
            why = ["a statistic without its figure"]
        elif any(_same_news(x, f.key, c["text"], it["at"]) for x in out):
            why = ["the same decision, told already"]
        else:
            why = []
        if why:
            left.append({"feed": f.key, "title": it["title"], "url": it["url"], "caption": c["text"], "importance": c["importance"], "why": why})
            continue
        out.append({"key": f"official:{hashlib.sha1(OF.uid(it).encode()).hexdigest()[:20]}", "size": float(c["importance"] or 0), "kind": "official", "at": it["at"], "fresh": True,
                    "topic": f.topic, "major": f.key in ("fed", "ecb", "boe", "boj", "snb", "boc", "rba", "rbnz", "riksbank", "rbi") and bool(RATES.search(c["text"])) or f.key.startswith("8k:") and (c["importance"] or 0) >= 9, "text": c["text"].rstrip(".") + ".", "flag": f.flag, "sources": [f.name],
                    "licences": [f.licence], "url": it["url"], "timed": it.get("timed", True), "found": it.get("found") or now,
                    "trigger": {"kind": "filing", "subject": f.key, "ticker": ticker, "name": company, "cls": "stock", "at": it["at"].isoformat()} if ticker else
                               {"kind": "official", "subject": f.key, "cls": "macro", "photo": f.photo, "at": it["at"].isoformat()},
                    "evidence": {"title": it["title"], "written_by": c["by"], "refused_drafts": c["problems"]}})
    return out, left, errors


def _market_words(text: str) -> str:
    from app.newsdesk import tgformat

    m = tgformat.MARKET_LINK.search(tgformat.NOT_MARKET.sub(" ", text)) or re.search(r"(?i)\b(free trade|trade (agreement|deal|pact)|acquisition|merger|takeover)\b", text)
    return m.group(0) if m else ""


def _same_news(x: dict[str, Any], feed: str, text: str, at: datetime) -> bool:
    """One institution, within a day: two lines about its rate decision, or two lines that share most of their words."""
    from app.newsdesk import tgformat

    if x["trigger"]["subject"] != feed or abs(at - x["at"]) > timedelta(hours=24):
        return False
    a, b = tgformat._words(x["text"]), tgformat._words(text)
    return bool(RATES.search(x["text"]) and RATES.search(text)) or len(a & b) >= 0.5 * len(a | b)


def filing_finds(fetch: Any, now: datetime, *, back: timedelta, subs: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    return [{"key": f"filing:{x['accession']}", "size": x["numbers"]["revenue"], "kind": "filing", "at": x["at"], "found": now, "fresh": False, "major": False, "text": x["text"],
             "sources": [f"{x['name']} {x['form']}, SEC"], "licences": ["sec_edgar"], "url": x["url"],
             "trigger": {"kind": "filing", "subject": x["ticker"], "ticker": x["ticker"], "name": x["name"], "cls": "stock", "at": x["at"].isoformat()},
             "evidence": {**x["numbers"], "period_end": x["period_end"], "cik": int(x["url"].split("/data/")[1].split("/")[0])}} for x in OF.filings(fetch, now, back=back, subs=subs)]  # never JUST IN: the company told it first


# --- storing --------------------------------------------------------------------------------------------------------------------------


def already(db: Session, f: dict[str, Any], now: datetime) -> bool:
    """Told within REPEAT, unless it has grown by GROWN; an announcement, a filing or a fixing is told once."""
    rows = list(db.scalars(select(InvCase).where(InvCase.key.like(f"wire:{f['key']}%")).order_by(InvCase.id.desc()).limit(5)))
    if f["kind"] in ("official", "filing", "exchange", "chain", "insider", "stake", "quarter", "positioning") or f["key"].startswith(("fix:", "close:")):
        return bool(rows)
    for c in rows:
        at = c.opened_at if c.opened_at.tzinfo else c.opened_at.replace(tzinfo=timezone.utc)
        if now - at < REPEAT and f["size"] < GROWN * float((c.trigger or {}).get("size") or 0):
            return True
    return False


def store(db: Session, f: dict[str, Any], ctx: Any, now: datetime, settings: Any = None, *, since: datetime | None = None) -> InvDraft | None:
    """A find as a verified case with one draft, its label, caption and picture. None when it was told already. `since` = the watch has run without
    a break from then on: an event after it was found live, so its delay is a real one (wirejobs.latency)."""
    from app.datasources import licence
    from app.intel import desk, wirepic
    from app.intel import editorial as ED

    if already(db, f, now):
        return None
    if f["kind"] == "official":  # the same decision from an earlier pass
        for c in db.scalars(select(InvCase).where(InvCase.key.like("wire:official:%"), InvCase.subject == f["trigger"]["subject"]).order_by(InvCase.id.desc()).limit(20)):
            when = datetime.fromisoformat(c.trigger["at"])
            if _same_news({"trigger": c.trigger, "text": c.question, "at": when}, f["trigger"]["subject"], f["text"], f["at"]):
                return None
    f["trigger"] = {k: v for k, v in f["trigger"].items() if v is not None}
    gate = ED.review(f)  # the editorial gate: nothing unfinished, unsupported or unchecked is ever a verified story
    verdict = desk.judge(db, f, now, gate=gate)
    lab = label(f["at"], now, f["major"], fresh=f["fresh"]) if verdict["decision"] in ("lead", "run") else ""
    text = f"{f['flag']} {f['text']}" if f.get("flag") else f["text"]
    c = InvCase(key=f"wire:{f['key']}:{now:%Y%m%d%H%M%S}"[:160], origin="wire", trigger={**f["trigger"], "size": f["size"]}, subject=str(f["trigger"].get("subject") or "")[:80],
                asset_class=str(f["trigger"].get("cls") or "macro")[:16], question=f["text"][:300], status={"pass": "verified", "investigate": "corroborating"}.get(gate["decision"], "rejected"), stage="publish",
                stages={"observe": {"at": now.isoformat(), "note": ", ".join(f["licences"])[:280]}, "publish": {"at": now.isoformat(), "note": "preview only"}},
                hypotheses=[], catalyst={}, budget={}, finding={"evidence": f["evidence"], "url": f["url"], "editorial": gate}, pending={}, opened_at=now,
                concluded_at=now, error="; ".join(gate["problems"])[:500])
    png, meta = wirepic.picture(db, c, f["text"], ctx, now)  # reads candles and photographs: before anything is written, so no lock is held meanwhile
    db.add(c)
    db.flush()
    missing = [x for x in dict.fromkeys(f["licences"]) if not licence.allowed(x, "publish", settings)]
    d = InvDraft(case_id=c.id, headline=text[:300], body=caption(lab, f"{text}\n\n{f['context']}" if f.get("context") else text, f["sources"]), x_text="", writer="wire", numbers=[], verified=gate["decision"] == "pass", problems=gate["problems"][:12], originality=0, band="",
                 licence="blocked" if missing else "publishable", blocked_by=missing, chart_png=png,
                 chart_meta={**meta, "label": lab, "sources": f["sources"], "url": f["url"], "event_at": f["at"].isoformat(), "found_at": (f.get("found") or now).isoformat(),
                             "drafted_at": datetime.now(timezone.utc).isoformat(), "live": bool(since and f.get("timed", True) and f["at"] >= since), "kind_of_news": f["kind"], "desk": verdict, **({"market": f["market"]} if f.get("market") else {})}, review="pending")
    db.add(d)
    db.commit()
    return d


__all__ = ["already", "board_finds", "caption", "crossed", "filing_finds", "label", "level_step", "liquidation_finds", "market_finds", "official_finds", "official_record_finds", "passed_at", "record_finds",
           "store", "us_close_find"]
