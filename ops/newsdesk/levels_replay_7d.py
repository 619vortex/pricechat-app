"""Seven-day replay of the price-level format (app/newsdesk/pricelevels, TERMINAL_LEVELS_FORMAT) on Hyperliquid's own candles, next to
Watcher Guru's real price posts (their public channel pages, t.me/s/WatcherGuru, saved as HTML).

    cd backend && python ../ops/newsdesk/levels_replay_7d.py --wg DIR_WITH_p*.html [--start ISO] [--end ISO] [--cache DIR]
                                                              [--md ../docs/terminal/levels-replay-2026-12-01.md] [--json ...json]

Read-only: Hyperliquid's public info API (candleSnapshot), nothing written anywhere but the outputs (and the optional candle cache); no
database, nothing posted. The lane's logic is the same code (pricelevels.first_reading / second_reading / screen / context / enqueue / due /
mark_posted / compose); the replay only supplies the readings:
- a reading = a candle close with trades: 1-minute candles where Hyperliquid still serves them (its last 5,000), 5-minute before that; the
  second (confirming) reading is the next candle, so 60 s (or 5 min) after the first, where the live lane reads 40 s later;
- perps only while their market is open (marketlane.is_open), like the lane;
- the 24-hour change from the reading 24 hours earlier; the wording's proof from hourly and daily candles that ended before the cross.
Not replayed: the oracle itself (candles are the perp's trades; for crypto they sit within a few dollars of the oracle), the mark/oracle
check, pauses, the % posts.
"""
from __future__ import annotations

import argparse
import bisect
import glob
import html as htmlmod
import json
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.newsdesk import marketlane as ml  # noqa: E402
from app.newsdesk import pricelevels as pl  # noqa: E402

UTC = timezone.utc
API = "https://api.hyperliquid.xyz/info"
WG_NAMES = {"bitcoin": "BTC", "btc": "BTC", "eth": "ETH", "ether": "ETH", "ethereum": "ETH", "solana": "SOL", "sol": "SOL", "xrp": "XRP",
            "gold": "GOLD", "silver": "SILVER", "s&p 500": "SPX", "nasdaq": None, "oil": "WTI"}


# --- data ---------------------------------------------------------------------------------------------------------------------------------


def candles(coin: str, interval: str, start: datetime, end: datetime, cache: Path | None) -> list[dict[str, Any]]:
    f = cache / f"{coin.replace(':', '_')}_{interval}_{int(start.timestamp())}_{int(end.timestamp())}.json" if cache else None
    if f and f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    rows = httpx.post(API, json={"type": "candleSnapshot", "req": {"coin": coin, "interval": interval, "startTime": int(start.timestamp() * 1000),
                                                                    "endTime": int(end.timestamp() * 1000)}}, timeout=60).json() or []
    out = [{"t": int(k["t"]), "T": int(k["T"]), "c": float(k["c"]), "h": float(k["h"]), "l": float(k["l"]), "n": int(k.get("n") or 0)} for k in rows]
    if f:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(out), encoding="utf-8")
    return out


class Market:
    def __init__(self, key: str, start: datetime, end: datetime, cache: Path | None) -> None:
        self.key, self.inst = key, ml.INSTRUMENTS[key]
        c = self.inst.coin
        m5 = candles(c, "5m", start - timedelta(days=1, hours=1), end, cache)
        m1 = candles(c, "1m", start - timedelta(days=1, hours=1), end, cache)
        first1 = m1[0]["t"] if m1 else 1 << 62
        rows = [k for k in m5 if k["T"] < first1] + m1
        self.readings = [((k["T"] + 1) / 1000, k["c"]) for k in rows if k["n"] > 0
                         and ml.is_open(self.inst, datetime.fromtimestamp((k["T"] + 1) / 1000, UTC))]
        self.one_minute_from = first1 / 1000
        self.ts = [t for t, _ in self.readings]
        h1 = candles(c, "1h", start - timedelta(days=9), end, cache)
        self.hourly = [((k["T"] + 1) / 1000, k["c"]) for k in h1]
        d1 = candles(c, "1d", start - timedelta(days=401), end, cache)
        self.daily = [(k["t"] / 1000, k["h"], k["l"]) for k in d1]

    def price_at(self, t: float) -> float | None:
        i = bisect.bisect_right(self.ts, t) - 1
        return self.readings[i][1] if i >= 0 and t - self.ts[i] < 4 * 86400 else None


# --- the replay -----------------------------------------------------------------------------------------------------------------------------


def confirmed_crosses(m: Market, start: float, end: float) -> tuple[list[dict[str, Any]], int]:
    """The lane's two readings on one market: (held crosses, first readings that weren't held)."""
    lv: dict[str, Any] = {}
    out, unheld = [], 0
    rs = [(t, p) for t, p in m.readings if start <= t <= end]
    i = 0
    while i < len(rs):
        t, p = rs[i]
        cands = pl.first_reading(lv, {m.key: p}, [m.key])
        if cands and i + 1 < len(rs):
            t2, p2 = rs[i + 1]
            held = pl.second_reading(lv, cands, {m.key: p2})
            if held:
                _, level, up, px = held[0]
                out.append({"key": m.key, "level": level, "up": up, "price": px, "at": t2, "first_at": t})
                i += 2
                continue
            unheld += 1
        i += 1
    return out, unheld


def simulate(markets: dict[str, Market], keys: list[str], start: datetime, end: datetime) -> dict[str, Any]:
    crosses: list[dict[str, Any]] = []
    unheld = 0
    for k in keys:
        cs, u = confirmed_crosses(markets[k], start.timestamp(), end.timestamp())
        crosses += cs
        unheld += u
    crosses.sort(key=lambda x: x["at"])
    lv: dict[str, Any] = {"assets": {}, "queue": []}
    posts: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    weak: list[dict[str, Any]] = []
    cancelled = 0

    def emit(now_ts: float) -> None:
        for g in pl.due(lv, datetime.fromtimestamp(now_ts, UTC)):
            at = datetime.fromtimestamp(now_ts, UTC)
            pl.mark_posted(lv, g, at)
            _, plain = pl.compose(g)
            posts.append({"at": at.isoformat(), "ts": now_ts, "text": plain, "headline": plain.split("\n")[0],
                          "items": [{k: x[k] for k in ("key", "level", "up", "price", "chg24", "phrase")} | {"crossed_at": x["at"]} for x in g]})

    def flush_until(t: float) -> None:
        while (ripe := pl.next_due(lv)) is not None and ripe <= t:
            emit(ripe)

    for c in crosses:
        flush_until(c["at"])
        now = datetime.fromtimestamp(c["at"], UTC)
        m = markets[c["key"]]
        why = pl.screen(lv, c["key"], c["level"], now)
        if why:
            blocked.append({**c, "why": why, "at_iso": now.isoformat()})
            continue
        ref = m.price_at(c["at"] - 86400)
        chg = (c["price"] / ref - 1) * 100 if ref else None
        w = pl.weak(m.inst, c["up"], chg)
        if w:
            weak.append({**c, "why": "weak: " + w, "at_iso": now.isoformat(), "chg24": chg})
        ctx = pl.context(c["key"], c["level"], c["up"], c["price"], now, m.hourly, m.daily)
        if pl.enqueue(lv, pl.item(m.inst, c["level"], c["up"], c["price"], chg, ctx, now, weak=bool(w))) == "cancelled":
            cancelled += 1
    flush_until(end.timestamp() + 3600)
    posted = {(x["key"], x["crossed_at"]) for q in posts for x in q["items"]}
    rode = sum(1 for w in weak if (w["key"], w["at"]) in posted)
    blocked += [w for w in weak if (w["key"], w["at"]) not in posted]
    return {"crosses": len(crosses), "unheld": unheld, "blocked": blocked, "cancelled": cancelled, "posts": posts, "weak_rode_along": rode}


# --- Watcher Guru --------------------------------------------------------------------------------------------------------------------------------


LEVEL_RE = re.compile(r"(Bitcoin|BTC|ETH|Ether(?:eum)?|Solana|SOL|XRP|Gold|Silver|S&P 500|Nasdaq|Oil)\s+(?:officially\s+)?"
                      r"(crashes|falls|drops|dips|plunges|reclaims|breaks|surges|rises|climbs|jumps|hits)\s*(under|below|above|over|back above)?\s*"
                      r"\$?([\d][\d,]*(?:\.\d+)?)", re.I)


def wg_posts(folder: Path) -> list[dict[str, Any]]:
    seen: dict[int, dict[str, Any]] = {}
    for f in sorted(glob.glob(str(folder / "p*.html"))):
        s = Path(f).read_text(encoding="utf-8")
        for blk in s.split("tgme_widget_message_wrap")[1:]:
            m = re.search(r'data-post="WatcherGuru/(\d+)"', blk)
            tm = re.search(r'<time datetime="([^"]+)"', blk)
            tx = re.search(r"tgme_widget_message_text[^>]*>(.*?)</div>", blk, re.S)
            if not (m and tm and tx):
                continue
            text = re.sub(r"<[^>]+>", "", htmlmod.unescape(re.sub(r"<br/?>", "\n", tx.group(1)))).strip()
            seen[int(m.group(1))] = {"id": int(m.group(1)), "at": datetime.fromisoformat(tm.group(1)), "text": text}
    out = []
    for pid in sorted(seen):
        p = seen[pid]
        head = p["text"].split("\n")[0]
        if "chance" in head.lower() or "%" in head and "in the past" not in head and "surges" not in head and "crash" not in head:
            continue
        items = []
        for ln in p["text"].split("\n"):
            for mm in LEVEL_RE.finditer(ln):
                name, verb, prep, num = mm.group(1), mm.group(2).lower(), (mm.group(3) or "").lower(), mm.group(4).replace(",", "")
                rest = ln[mm.end():mm.end() + 1]
                if rest == "%" or "billion" in ln.lower():
                    continue
                up = verb in ("reclaims", "surges", "rises", "climbs", "jumps", "hits") or prep in ("above", "over", "back above")
                if verb in ("breaks",) and prep in ("under", "below"):
                    up = False
                items.append({"name": name, "key": WG_NAMES.get(name.lower()), "level": float(num), "up": up, "line": ln.strip()})
        pct = re.search(r"(surges|crashes|jumps|plunges|dumps|soars)[^\n]*?(\d+)%", head, re.I)
        if items or pct:
            out.append({**p, "items": items, "headline": head})
    return out


def compare(wg: list[dict[str, Any]], posts: list[dict[str, Any]], markets: dict[str, Market], window: timedelta = timedelta(hours=3)) -> list[dict[str, Any]]:
    rows = []
    for p in wg:
        for it in p["items"] or [{"name": p["headline"][:60], "key": None, "level": None, "up": None, "line": p["headline"]}]:
            row: dict[str, Any] = {"wg_id": p["id"], "wg_at": p["at"].isoformat(), "wg_line": it["line"], "key": it["key"], "level": it["level"], "up": it["up"]}
            if it["key"] is None or it["key"] not in markets:
                row["result"] = "not tracked" if it["key"] is None else "not in this run"
                rows.append(row)
                continue
            step = pl.STEPS[it["key"]]
            best = None
            for q in posts:
                for x in q["items"]:
                    if x["key"] != it["key"] or x["up"] != it["up"] or abs(q["ts"] - p["at"].timestamp()) > window.total_seconds():
                        continue
                    if abs(x["level"] - it["level"]) <= step + 1e-9:
                        d = (q["ts"] - p["at"].timestamp()) / 60
                        cand = (abs(x["level"] - it["level"]) > 1e-9, abs(d), q, x, d)
                        if best is None or cand[:2] < best[:2]:
                            best = cand
            m = markets[it["key"]]
            row["hl_crossed_at"] = hl_cross_time(m, it["level"], it["up"], p["at"])
            if best:
                _, _, q, x, d = best
                row.update({"result": "exact level" if abs(x["level"] - it["level"]) < 1e-9 else "adjacent level", "ours_at": q["at"], "ours": q["headline"], "ours_line": x["phrase"],
                            "minutes": round(d, 1)})
            else:
                row["result"] = "missed"
            rows.append(row)
    return rows


def hl_cross_time(m: Market, level: float, up: bool, wg_at: datetime) -> str | None:
    """When Hyperliquid's price last went to that side of WG's level before WG posted (up to 12 hours before, 1 hour after)."""
    t1 = wg_at.timestamp() + 3600
    side = None
    found = None
    for t, p in m.readings:
        if t < wg_at.timestamp() - 12 * 3600:
            continue
        if t > t1:
            break
        s = p > level
        if side is not None and s != side and s == up:
            found = t
        side = s
    return datetime.fromtimestamp(found, UTC).isoformat() if found else None


def noisy(posts: list[dict[str, Any]], hours: float = 6) -> list[dict[str, Any]]:
    """A post on an asset followed within `hours` by one the other way on the same asset (a whipsaw the reader sees)."""
    out = []
    flat = [(q["ts"], x["key"], x["up"], q["headline"]) for q in posts for x in q["items"]]
    for i, (t, k, up, h) in enumerate(flat):
        for t2, k2, up2, h2 in flat[i + 1:]:
            if k2 == k and up2 != up and t2 - t <= hours * 3600:
                out.append({"first": h, "first_at": datetime.fromtimestamp(t, UTC).isoformat(), "then": h2,
                            "then_at": datetime.fromtimestamp(t2, UTC).isoformat(), "hours": round((t2 - t) / 3600, 1)})
                break
    return out


# --- report ----------------------------------------------------------------------------------------------------------------------------------


def summary(name: str, keys: list[str], sim: dict[str, Any], wg_rows: list[dict[str, Any]], start: datetime, end: datetime) -> dict[str, Any]:
    days = (end - start).total_seconds() / 86400
    per_day = Counter(q["at"][:10] for q in sim["posts"])
    mine = [r for r in wg_rows if r["key"] in keys]
    matched = [r for r in mine if r["result"] in ("exact level", "adjacent level")]
    return {"name": name, "markets": keys, "posts": len(sim["posts"]), "posts_per_day": round(len(sim["posts"]) / days, 2), "by_day": dict(sorted(per_day.items())),
            "confirmed_crosses": sim["crosses"], "first_readings_not_held": sim["unheld"], "blocked": Counter(_why(b["why"]) for b in sim["blocked"]),
            "cancelled_in_hold": sim["cancelled"], "weak_rode_along": sim["weak_rode_along"], "bundles": sum(1 for q in sim["posts"] if len(q["items"]) >= 3),
            "pairs": sum(1 for q in sim["posts"] if len(q["items"]) == 2),
            "wg_level_lines_on_these_markets": len(mine), "wg_matched": len(matched), "wg_exact": sum(1 for r in matched if r["result"] == "exact level"),
            "wg_minutes": [r["minutes"] for r in matched], "noisy": noisy(sim["posts"])}


def _why(w: str) -> str:
    if w.startswith("weak"):
        return "sideways (24-hour move too small)"
    if "posted this level" in w:
        return "same level within 12 h"
    return "daily cap" if "level posts in 24 hours" in w else w


def md(report: dict[str, Any]) -> str:
    L: list[str] = []
    a = L.append
    a(f"# Price levels replay: {report['start'][:10]} to {report['end'][:10]}")
    a("")
    a("What the Watcher Guru-style level format (`TERMINAL_LEVELS_FORMAT`, `app/newsdesk/pricelevels.py`) would have posted over these 7 days, "
      "replayed on Hyperliquid's own candles with the lane's code, next to Watcher Guru's real price posts. Generated by "
      "`ops/newsdesk/levels_replay_7d.py` (read-only; nothing posted).")
    a("")
    a(f"Readings: 1-minute candles from {report['one_minute_from']} (Hyperliquid keeps the last 5,000), 5-minute candles before that, so crosses before "
      "then are seen up to 5 minutes late and confirmed 5 minutes later. Times are UTC.")
    a("")
    for run in report["runs"]:
        s = run["summary"]
        a(f"## {s['name']}")
        a("")
        mins = s["wg_minutes"]
        a(f"- **{s['posts']} posts in 7 days ({s['posts_per_day']} a day)**: {s['pairs']} pairs, {s['bundles']} bundles. By day: "
          + ", ".join(f"{d[5:]} {n}" for d, n in s["by_day"].items()))
        a(f"- {s['confirmed_crosses']} confirmed crosses (two readings, {pl.BUFFER:.1%} beyond); {s['first_readings_not_held']} first readings not held by the second; "
          f"not posted: " + (", ".join(f"{k} {v}" for k, v in s["blocked"].items()) or "none") + f"; cancelled in the hold (back across): {s['cancelled_in_hold']}; "
          f"weak crosses that rode along with a real one: {s['weak_rode_along']}.")
        a(f"- Watcher Guru level lines on these markets: {s['wg_level_lines_on_these_markets']}; matched {s['wg_matched']} ({s['wg_exact']} at the exact level)"
          + (f"; ours minus theirs: {', '.join(f'{m:+.0f}' for m in mins)} minutes" if mins else "") + ".")
        a(f"- Whipsaws (the other way on the same market within 6 hours): {len(s['noisy'])}")
        a("")
        a("| # | Time (UTC) | Post |")
        a("|---|---|---|")
        for i, q in enumerate(run["posts"], 1):
            body = q["text"].replace("\n@thepricechat", "").strip().replace("\n\n", "\n").replace("\n", " / ")
            a(f"| {i} | {q['at'][5:16].replace('T', ' ')} | {body} |")
        a("")
        if s["noisy"]:
            a("Whipsaws:")
            a("")
            for n in s["noisy"]:
                a(f"- {n['first_at'][5:16]} {n['first']} → {n['then_at'][5:16]} {n['then']} ({n['hours']} h)")
            a("")
    a("## Next to Watcher Guru")
    a("")
    a("Watcher Guru's price posts in the same days (t.me/s/WatcherGuru). Each level line is matched to our post on the same market, same direction, "
      "at the same level or the next grid level, within 3 hours: crypto lines against the default run, the others against the run with perps. "
      "\"HL crossed\" = when Hyperliquid's price last went to that side of their level before they posted.")
    a("")
    a("| WG time | Watcher Guru | Ours | Ours at | Minutes (ours − WG) | HL crossed |")
    a("|---|---|---|---|---|---|")
    for r in report["wg_rows"]:
        ours = r.get("ours") or r["result"]
        if r.get("ours"):
            ours = f"{r['ours_line']} ({r['result']}" + (f"; in \"{r['ours']}\")" if r["ours"] != f"JUST IN: {r['ours_line']}" else ")")
        a(f"| {r['wg_at'][5:16].replace('T', ' ')} | {r['wg_line']} | {ours} | {(r.get('ours_at') or '')[5:16].replace('T', ' ')} | "
          f"{'' if r.get('minutes') is None else format(r['minutes'], '+.0f')} | {(r.get('hl_crossed_at') or '')[5:16].replace('T', ' ')} |")
    a("")
    for line in report.get("notes") or []:
        a(line)
    return "\n".join(L) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--wg", default=None, help="folder with Watcher Guru's saved channel pages p*.html")
    ap.add_argument("--cache", default=None)
    ap.add_argument("--md", default=str(ROOT / "docs" / "terminal" / "levels-replay-2026-12-01.md"))
    ap.add_argument("--json", default=str(ROOT / "docs" / "terminal" / "levels-replay-2026-12-01.json"))
    a = ap.parse_args()
    end = datetime.fromisoformat(a.end) if a.end else datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    start = datetime.fromisoformat(a.start) if a.start else end - timedelta(days=7)
    cache = Path(a.cache) if a.cache else None
    keys_all = [*pl.CRYPTO, *pl.PERPS]
    markets = {k: Market(k, start, end, cache) for k in keys_all}
    runs = []
    for name, keys in (("Default: crypto only (TERMINAL_LEVELS_PERPS=off)", list(pl.CRYPTO)), ("With perps (TERMINAL_LEVELS_PERPS=on)", keys_all)):
        runs.append({"keys": keys, **simulate(markets, keys, start, end)})
    wg = [p for p in wg_posts(Path(a.wg)) if start - timedelta(hours=12) <= p["at"] <= end + timedelta(hours=12)] if a.wg else []
    by_run = []
    for run, name in zip(runs, ("Default: crypto only (TERMINAL_LEVELS_PERPS=off)", "With perps (TERMINAL_LEVELS_PERPS=on)")):
        rows = compare(wg, run["posts"], markets)
        by_run.append(rows)
        run["summary"] = summary(name, run["keys"], run, rows, start, end)
    # the table: crypto lines against the default run (what would post), the rest against the run with perps
    wg_rows = [a0 if a0.get("key") in pl.CRYPTO else a1 for a0, a1 in zip(*by_run)]
    report = {"start": start.isoformat(), "end": end.isoformat(), "one_minute_from": datetime.fromtimestamp(min(m.one_minute_from for m in markets.values()), UTC).isoformat(),
              "runs": [{"summary": r["summary"], "posts": r["posts"], "blocked": r["blocked"]} for r in runs], "wg_posts": [{**p, "at": p["at"].isoformat()} for p in wg],
              "wg_rows": wg_rows}
    Path(a.md).parent.mkdir(parents=True, exist_ok=True)
    Path(a.json).write_text(json.dumps(report, indent=1, default=str), encoding="utf-8", newline="\n")
    Path(a.md).write_text(md(report), encoding="utf-8", newline="\n")
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    for r in runs:
        s = r["summary"]
        print(s["name"], "posts", s["posts"], "per day", s["posts_per_day"], "crosses", s["confirmed_crosses"], "blocked", dict(s["blocked"]),
              "wg", s["wg_matched"], "/", s["wg_level_lines_on_these_markets"], s["wg_minutes"], "noisy", len(s["noisy"]))
    print("wrote", a.md, a.json)


if __name__ == "__main__":
    main()
