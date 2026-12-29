"""Primary intelligence for the AI editor (owner, 2026-11-30: "Feed market movements, anomalies, historical records and cross-asset
intelligence directly into the editor. Add SEC filings and exchange announcements.").

Every signal here is a fact we read from the primary source or computed from our own price data. None is a competitor's post and none is
published as such: each becomes (or confirms) a story the editor decides on (app/terminal/editor.py), so every signal goes through the
same verification floor and the same learning loop.

Primary sources (read by tick(), the job newsdesk.signals, every SIGNALS_SECONDS; each source has its own interval and a failure never
stops the others; health is in the Terminal):
- SEC EDGAR: the "latest filings" 8-K feed (sec.gov's public Atom page, the same plain User-Agent the News Desk already uses for sec.gov).
  Kept only for companies our readers follow (WATCH_COMPANIES) and material items (MATERIAL_ITEMS); item 9.01 alone never counts.
- Exchange announcements from the exchanges' own public channels: Upbit's notices API (new trading support / end of trading; Korean
  titles turned into a plain English line from the ticker and markets only), Binance's announcement API (new listings), Bybit's
  announcement API (GET api.bybit.com/v5/announcements/index: title, description, type {key, title}, tags, url, dateTimestamp,
  publishTime) and OKX's (GET www.okx.com/api/v5/support/announcements: data[].details[] with annType, title, url, pTime), both public,
  keyless and documented. Each is read three times a pass (the latest list, the new-listings list and the delistings list) at the
  source's own INTERVAL. Only listing, delisting, suspension and halt notices count (EXCHANGE_EVENT); promotions and campaigns never do.
  2026-12-03: these replace the exchanges' Telegram channels (t.me/s previews), which are no longer read at all (Telegram's terms; owner).
  Both APIs refused Railway's US servers on 2026-11-30 (Bybit 403, OKX 400); a refusal shows in the source's health, there is no fallback.
- Listings we detect ourselves: a new base asset in Coinbase Exchange's public product list, a new Hyperliquid perpetual (main and xyz).
  The first read of each list is the baseline: nothing already listed is ever reported as new.

Market intelligence (no network: the market lane's own price memory, Hyperliquid oracle readings every 5 minutes, marketlane.record):
- market: an asset past its own calibrated line (the market lane's lines, else the class floor) in two consecutive readings.
- anomaly: a move with its class flat (an isolated move: peers under ISOLATED_PEERS of their lines) or an extreme one (EXTREME x its line).
- cross: several asset classes moving together (risk-off / risk-on: CROSS_MIN_ASSETS assets in CROSS_MIN_CLASSES classes past
  CROSS_RATIO of their lines in the same risk direction), or a divergence between assets that usually move together (DIVERGE_PAIRS).
- record: the price above every daily close since a named date (or below every one), from Hyperliquid daily candles (RECORD_PER_PASS
  markets refreshed per pass, once a day each), at least RECORD_MIN_DAYS back. Wording names the window: never "all-time" unless our data
  covers it. The market lane's drafted statistics (biggest one-day move since, streaks) are read as records too.
"""

from __future__ import annotations

import copy
import asyncio
import html
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.benchmark import EdSignal

logger = logging.getLogger(__name__)

STATE_KEY = "terminal.signals"
CLOSES_KEY = "terminal.signal.closes"
UA = {"User-Agent": "PriceChatNewsDesk/1.0 (+https://pricechat.live)", "Accept": "application/json, application/atom+xml, application/xml;q=0.9, */*;q=0.5"}
TIMEOUT = 15.0

# --- SEC ------------------------------------------------------------------------------------------------------------------------------
SEC_8K = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K&company=&dateb=&owner=include&start=0&count=100&output=atom"
# Companies Price Chat's readers follow: mega caps, crypto companies, miners, big banks and asset managers. Matched on EDGAR's filer name.
WATCH_COMPANIES: list[tuple[str, re.Pattern[str]]] = [(n, re.compile(rx, re.I)) for n, rx in [
    ("Nvidia", r"^NVIDIA CORP"), ("Apple", r"^Apple Inc"), ("Microsoft", r"^MICROSOFT CORP"), ("Tesla", r"^Tesla, Inc"),
    ("Meta", r"^Meta Platforms"), ("Alphabet", r"^Alphabet Inc"), ("Amazon", r"^AMAZON COM"), ("AMD", r"^ADVANCED MICRO DEVICES"),
    ("Broadcom", r"^Broadcom Inc"), ("Netflix", r"^NETFLIX"), ("Intel", r"^INTEL CORP"), ("Oracle", r"^ORACLE CORP"), ("Palantir", r"^Palantir"),
    ("Coinbase", r"^Coinbase Global"), ("Strategy", r"^(Strategy Inc|MicroStrategy)"), ("Robinhood", r"^Robinhood Markets"),
    ("Block", r"^Block, Inc"), ("Circle", r"^Circle Internet"), ("Galaxy Digital", r"^Galaxy Digital"), ("Bullish", r"^Bullish\b"),
    ("Gemini", r"^Gemini Space Station"), ("MARA", r"^MARA Holdings"), ("Riot Platforms", r"^Riot Platforms"), ("CleanSpark", r"^CleanSpark"),
    ("Core Scientific", r"^Core Scientific"), ("Hut 8", r"^Hut 8"), ("Metaplanet", r"^Metaplanet"), ("Trump Media", r"^Trump Media"),
    ("GameStop", r"^GameStop"), ("JPMorgan", r"^JPMORGAN CHASE"), ("Goldman Sachs", r"^GOLDMAN SACHS GROUP"), ("Bank of America", r"^BANK OF AMERICA CORP"),
    ("Citigroup", r"^CITIGROUP"), ("Morgan Stanley", r"^MORGAN STANLEY"), ("BlackRock", r"^BlackRock"), ("Berkshire Hathaway", r"^BERKSHIRE HATHAWAY"),
    ("Visa", r"^VISA INC"), ("Mastercard", r"^Mastercard"), ("PayPal", r"^PayPal Holdings"), ("CME Group", r"^CME GROUP"),
    ("Exxon Mobil", r"^EXXON MOBIL"), ("Chevron", r"^CHEVRON CORP"), ("Boeing", r"^BOEING CO"), ("Walmart", r"^Walmart"),
    ("SharpLink", r"^SharpLink"), ("BitMine", r"^BitMine"), ("Strive", r"^Strive"), ("Twenty One Capital", r"^Twenty One Capital"),
]]
MATERIAL_ITEMS = {
    "1.01": "material agreement", "1.02": "agreement terminated", "1.03": "bankruptcy or receivership", "1.05": "cybersecurity incident",
    "2.01": "acquisition or disposal completed", "2.02": "results of operations", "2.05": "exit or restructuring costs", "2.06": "material impairment",
    "3.01": "delisting notice", "4.02": "past financial statements no longer reliable", "5.01": "change in control", "5.02": "director or officer change",
    "7.01": "Regulation FD disclosure", "8.01": "other events",
}
ITEM = re.compile(r"Item\s+(\d\.\d\d)\s*:\s*([^<\n]+)", re.I)
SEC_TITLE = re.compile(r"^8-K(?:/A)?\s+-\s+(.+?)\s+\((\d{10})\)\s+\(Filer\)", re.I)

# --- exchanges ------------------------------------------------------------------------------------------------------------------------
BYBIT_ANN = "https://api.bybit.com/v5/announcements/index?locale=en-US&limit=20"
OKX_ANN = "https://www.okx.com/api/v5/support/announcements"
# per pass: the latest notices of every kind (halts and suspensions live there), then the listing and delisting lists, which the latest
# list's campaigns and network upgrades can push out of the first page
ANN_FEEDS = {"bybit": (BYBIT_ANN, BYBIT_ANN + "&type=new_crypto", BYBIT_ANN + "&type=delistings"),
             "okx": (OKX_ANN, OKX_ANN + "?annType=announcements-new-listings", OKX_ANN + "?annType=announcements-delistings")}
BYBIT_SKIP_TYPES = {"latest_activities"}  # Bybit's "Latest Campaigns"
EXCHANGE_EVENT = re.compile(r"\b(listing|will list|to list|lists|delist(s|ing|ed)?|suspen(d|ds|sion)|halt(s|ed)?|(spot|futures|perpetual|margin) trading is now live|"
                      r"now (live|available) for (spot|futures|perpetual) trading|launch(es)? .{0,40}(perpetual|spot|futures))\b", re.I)
UPBIT_ANN = "https://api-manager.upbit.com/api/v1/announcements?os=web&page=1&per_page=20&category=trade"
BINANCE_ANN = "https://www.binance.com/bapi/composite/v1/public/cms/article/list/query?type=1&catalogId=48&pageNo=1&pageSize=20"
COINBASE_PRODUCTS = "https://api.exchange.coinbase.com/products"
HL_INFO = "https://api.hyperliquid.xyz/info"
# Upbit's Korean notices: "이니시아(INIT) 신규 거래지원 안내 (KRW, BTC, USDT 마켓)" = new trading support; "거래지원 종료" = end of trading.
UPBIT_NEW, UPBIT_END = "신규 거래지원", "거래지원 종료"
UPBIT_TICKER = re.compile(r"\(([A-Z0-9]{2,12})\)")
UPBIT_MARKETS = re.compile(r"\(((?:KRW|BTC|USDT)(?:\s*,\s*(?:KRW|BTC|USDT))*)\s*마켓\)")
NOISE = re.compile(r"\b(campaign|competition|airdrop|giveaway|rewards?|promo|launchpool|earn|p2p|card|quest|showdown)\b", re.I)

# per-source minimum interval (seconds); the job itself runs every SIGNALS_SECONDS
INTERVAL = {"sec": 120, "okx": 180, "bybit": 300, "upbit": 180, "binance": 300, "coinbase": 900, "hyperliquid": 900}
SOURCE_NAMES = {"sec": "SEC EDGAR", "okx": "OKX (announcements API)", "bybit": "Bybit (announcements API)", "upbit": "Upbit", "binance": "Binance", "coinbase": "Coinbase",
                "hyperliquid": "Hyperliquid"}

# --- market intelligence --------------------------------------------------------------------------------------------------------------
ISOLATED_PEERS = 0.35  # the class median under this share of its lines while one asset passes its own: an isolated move
EXTREME = 2.5  # a move this many times its line is an anomaly by itself
CROSS_RATIO = 0.8
CROSS_MIN_ASSETS = 3
CROSS_MIN_CLASSES = 2
DIVERGE_PAIRS = [("BTC", "SPX"), ("GOLD", "SILVER"), ("BTC", "ETH")]
MOVE_COOLDOWN = timedelta(hours=6)
MOVE_GROWTH = 1.5
CROSS_COOLDOWN = timedelta(hours=4)
RECORD_MIN_DAYS = 30
RECORD_PER_PASS = 3
RECORD_REFRESH = timedelta(hours=20)
RISK = {"crypto": 1, "stocks": 1}  # risk assets: up = risk-on
HAVEN = {"GOLD": 1, "USDJPY": -1}  # gold up / the dollar down against the yen = risk-off


def _utc(v: datetime | None) -> datetime | None:
    if v is None:
        return None
    return v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v.astimezone(timezone.utc)


def _setting(db: Session, key: str, now: datetime) -> tuple[Any, dict[str, Any]]:
    from app.models.exchange import ExSetting

    st = db.get(ExSetting, key)
    if st is None:
        st = ExSetting(key=key, value={}, updated_at=now)
        db.add(st)
        db.flush()
    return st, copy.deepcopy(st.value or {})  # a real copy: changed in place, the old and new values are one object and nothing is saved


def add(db: Session, key: str, kind: str, source: str, title: str, at: datetime, *, url: str | None = None, tier: int = 0,
        facts: dict[str, Any] | None = None) -> EdSignal | None:
    """Store one signal once (the key is the dedupe). None when it was already there."""
    if db.scalar(select(EdSignal.id).where(EdSignal.key == key[:160])) is not None:
        return None
    sig = EdSignal(key=key[:160], kind=kind, source=source[:40], title=re.sub(r"\s+", " ", title).strip()[:300], url=(url or None) and url[:500],
                   at=_utc(at) or at, tier=tier, facts=facts or {})
    try:
        with db.begin_nested():
            db.add(sig)
            db.flush()
    except IntegrityError:
        return None
    return sig


# ================================================================== SEC 8-K

def parse_sec(atom: str) -> list[dict[str, Any]]:
    """EDGAR's latest-filings Atom page -> [{company, cik, items {num: text}, url, at, accession}] (8-K and 8-K/A)."""
    out = []
    for entry in atom.split("<entry>")[1:]:
        title = html.unescape(_tag(entry, "title"))
        m = SEC_TITLE.match(title)
        if not m:
            continue
        summary = html.unescape(_tag(entry, "summary"))
        items = {num: text.strip() for num, text in ITEM.findall(summary)}
        link = re.search(r'<link[^>]+href="([^"]+)"', entry)
        acc = re.search(r"accession-number=([\d-]+)", entry)
        upd = _tag(entry, "updated")
        try:
            at = datetime.fromisoformat(upd).astimezone(timezone.utc)
        except ValueError:
            continue
        out.append({"company": m.group(1).strip(), "cik": m.group(2), "amended": title.upper().startswith("8-K/A"), "items": items,
                    "url": link.group(1) if link else None, "at": at, "accession": acc.group(1) if acc else f"{m.group(2)}:{upd}"})
    return out


def _tag(text: str, name: str) -> str:
    m = re.search(rf"<{name}[^>]*>(.*?)</{name}>", text, re.S)
    return (m.group(1) if m else "").strip()


def watched(company: str) -> str | None:
    for name, rx in WATCH_COMPANIES:
        if rx.search(company):
            return name
    return None


def sec_signal(f: dict[str, Any]) -> dict[str, Any] | None:
    """A filing worth the editor's attention: a watched company and at least one material item. Title in plain words, items named."""
    name = watched(f["company"])
    if not name:
        return None
    material = [(n, MATERIAL_ITEMS[n]) for n in sorted(f["items"]) if n in MATERIAL_ITEMS]
    if not material:
        return None
    what = "; ".join(w for _, w in material[:3])
    form = "8-K/A" if f.get("amended") else "8-K"
    return {"key": f"sec:{f['accession']}", "title": f"{name} files {form} with the SEC: {what}", "url": f["url"], "at": f["at"],
            "facts": {"company": f["company"], "name": name, "cik": f["cik"], "form": form, "items": f["items"], "accession": f["accession"]}}


# ================================================================== exchanges

def exchange_kind(title: str) -> str | None:
    """listing | delisting | suspension for an exchange notice that is one (EXCHANGE_EVENT), None for anything else (campaigns, promotions,
    network upgrades, guides)."""
    if not title or NOISE.search(title) or not EXCHANGE_EVENT.search(title):
        return None
    return "delisting" if re.search(r"delist", title, re.I) else "suspension" if re.search(r"suspen|halt", title, re.I) else "listing"


TICKER_PAREN = re.compile(r"\(([A-Z0-9]{2,15})\)")
TICKER_PAIR = re.compile(r"\b([A-Z0-9]{2,15})[/-](?:USDT|USDC|USD|EUR|BTC)\b")
TICKER_CONTRACT = re.compile(r"\b([A-Z0-9]{2,15}?)(?:USDT|USDC|PERP|USD)\b")


def ticker_of(title: str) -> str | None:
    """The asset a notice is about, when the title names one: "(EGLD)", "SLX/USDT", "YINNUSDT". None for "Delist 2 Token(s)"."""
    for rx in (TICKER_PAREN, TICKER_PAIR, TICKER_CONTRACT):
        m = rx.search(title or "")
        if m and m.group(1) not in ("USDT", "USDC", "USD"):
            return m.group(1)
    return None


def _ms(v: Any) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(v) / 1000, timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _article(url: str) -> str:
    """A stable id from a notice's URL (the last path part), so the same notice in two of the lists is one signal."""
    return (url or "").rstrip("/").rsplit("/", 1)[-1][:120]


def bybit_signals(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Bybit's /v5/announcements/index reply -> listing / delisting / suspension signals. retCode other than 0 is an error."""
    if payload.get("retCode") != 0:
        raise ValueError(f"Bybit retCode {payload.get('retCode')}: {str(payload.get('retMsg'))[:60]}")
    out = []
    for a in ((payload.get("result") or {}).get("list") or []):
        title = re.sub(r"\s+", " ", str(a.get("title") or "")).strip()
        typ = (a.get("type") or {}).get("key") or ""
        kind = None if typ in BYBIT_SKIP_TYPES else exchange_kind(title)
        at = _ms(a.get("publishTime")) or _ms(a.get("dateTimestamp"))
        url = str(a.get("url") or "")
        if not kind or at is None or not url:
            continue
        out.append({"key": f"bybit:{_article(url)}", "title": f"Bybit: {title}", "url": url, "at": at,
                    "facts": {"exchange": "Bybit", "type": kind, "ticker": ticker_of(title), "category": typ, "tags": list(a.get("tags") or [])[:6]}})
    return out


def okx_signals(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """OKX's /api/v5/support/announcements reply -> listing / delisting / suspension signals. code other than "0" is an error."""
    if str(payload.get("code")) != "0":
        raise ValueError(f"OKX code {payload.get('code')}: {str(payload.get('msg'))[:60]}")
    out = []
    for page in payload.get("data") or []:
        for a in page.get("details") or []:
            title = re.sub(r"\s+", " ", str(a.get("title") or "")).strip()
            kind = exchange_kind(title)
            at = _ms(a.get("pTime"))
            url = str(a.get("url") or "")
            if not kind or at is None or not url:
                continue
            out.append({"key": f"okx:{_article(url)}", "title": f"OKX: {title}", "url": url, "at": at,
                        "facts": {"exchange": "OKX", "type": kind, "ticker": ticker_of(title), "category": a.get("annType")}})
    return out


ANN_PARSERS = {"bybit": (bybit_signals, "Bybit"), "okx": (okx_signals, "OKX")}


def upbit_signals(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Only new trading support and end-of-trading notices; the English line is built from the ticker and markets, never translated prose."""
    out = []
    for n in ((payload.get("data") or {}).get("notices") or []):
        title = str(n.get("title") or "")
        kind = "listing" if UPBIT_NEW in title else "delisting" if UPBIT_END in title else None
        if not kind:
            continue
        tickers = [t for t in UPBIT_TICKER.findall(title) if t not in ("KRW", "BTC", "USDT") or title.count("(") == 1]
        if not tickers:
            continue
        mk = UPBIT_MARKETS.search(title)
        markets = f" ({mk.group(1).replace(' ', '')} markets)" if mk else ""
        line = f"Upbit adds {', '.join(tickers[:4])} trading{markets}" if kind == "listing" else f"Upbit to end {', '.join(tickers[:4])} trading"
        try:
            at = datetime.fromisoformat(str(n.get("listed_at") or n.get("first_listed_at"))).astimezone(timezone.utc)
        except ValueError:
            continue
        out.append({"key": f"upbit:{n.get('id')}", "title": line, "url": f"https://upbit.com/service_center/notice?id={n.get('id')}", "at": at,
                    "facts": {"exchange": "Upbit", "type": kind, "tickers": tickers[:4], "original_title": title[:200]}})
    return out


def binance_signals(payload: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for cat in ((payload.get("data") or {}).get("catalogs") or []):
        for a in cat.get("articles") or []:
            title = str(a.get("title") or "").strip()
            if not title or NOISE.search(title):
                continue
            try:
                at = datetime.fromtimestamp(int(a.get("releaseDate")) / 1000, timezone.utc)
            except (TypeError, ValueError):
                continue
            code = a.get("code") or ""
            out.append({"key": f"binance:{code or title}", "title": f"Binance: {title}", "url": f"https://www.binance.com/en/support/announcement/{code}" if code else None,
                        "at": at, "facts": {"exchange": "Binance", "type": "listing"}})
    return out


def new_listings(previous: list[str] | None, current: list[str]) -> list[str]:
    """New names since the last read. The first read is the baseline: nothing is new."""
    if previous is None:
        return []
    old = set(previous)
    return [c for c in current if c not in old]


def coinbase_bases(products: list[dict[str, Any]]) -> list[str]:
    return sorted({str(p.get("base_currency") or "").upper() for p in products if str(p.get("status") or "online") == "online"
                   and not p.get("trading_disabled") and p.get("base_currency")})


# ================================================================== market intelligence (the market lane's price memory)

def board(lane_state: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    """Every open market's 1-hour and 24-hour move from the lane's readings, as a multiple of its own line. Sorted by the bigger multiple."""
    from app.newsdesk import marketlane as ml

    out = []
    cal = lane_state.get("cal") or {}
    for key, inst in ml.INSTRUMENTS.items():
        series = (lane_state.get("hist") or {}).get(key) or []
        if len(series) < 2 or not ml.is_open(inst, now) or series[-1][0] < (now - timedelta(minutes=15)).timestamp():
            continue
        last_t, last = series[-1]
        prev = series[-2][1]
        lines = (cal.get(key) or {}).get("lines") or {}
        row: dict[str, Any] = {"asset": key, "name": inst.name, "cls": inst.cls, "price": last, "at": int(last_t)}
        for w, span in (("1h", timedelta(hours=1)), ("24h", timedelta(hours=24))):
            ref = ml.from_history(lane_state, key, datetime.fromtimestamp(last_t, timezone.utc) - span, timedelta(minutes=15))
            if not ref:
                continue
            line = float(lines.get(w) or (lines.get("day") if w == "24h" else None) or inst.floors.get("h1" if w == "1h" else "h24")
                         or (inst.floors.get("day", 2.0) * (0.5 if w == "1h" else 1.0)))
            pct = (last / ref - 1) * 100
            prev_pct = (prev / ref - 1) * 100
            row[w] = {"pct": round(pct, 2), "line": round(line, 2), "ratio": round(abs(pct) / line, 2) if line else 0.0,
                      "held": abs(prev_pct) >= line and (prev_pct > 0) == (pct > 0)}  # the reading before agreed: two readings
        if "1h" in row or "24h" in row:
            out.append(row)
    out.sort(key=lambda r: -max(r.get("1h", {}).get("ratio", 0), r.get("24h", {}).get("ratio", 0)))
    return out


def _fmt(row: dict[str, Any], w: str) -> str:
    return f"{row['name']} {row[w]['pct']:+.2f}%"


def market_signals(rows: list[dict[str, Any]], now: datetime, mstate: dict[str, Any]) -> list[dict[str, Any]]:
    """Moves, anomalies and cross-asset patterns from the board. mstate remembers what was reported (cooldowns)."""
    out: list[dict[str, Any]] = []
    last = dict(mstate.get("moves") or {})
    by_cls: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_cls.setdefault(r["cls"], []).append(r)
    for r in rows:
        best = None
        for w in ("1h", "24h"):
            m = r.get(w)
            if m and m["ratio"] >= 1.0 and m["held"] and (best is None or m["ratio"] > r[best]["ratio"]):
                best = w
        if best is None:
            continue
        m = r[best]
        prev = last.get(r["asset"])
        if prev and now.timestamp() - prev["at"] < MOVE_COOLDOWN.total_seconds() and (prev["pct"] > 0) == (m["pct"] > 0) \
                and abs(m["pct"]) < MOVE_GROWTH * abs(prev["pct"]):
            continue
        peers = [p.get(best, {}).get("ratio", 0.0) for p in by_cls.get(r["cls"], []) if p["asset"] != r["asset"] and p.get(best)]
        peer_med = sorted(peers)[len(peers) // 2] if peers else None
        isolated = peer_med is not None and len(peers) >= 2 and peer_med < ISOLATED_PEERS
        extreme = m["ratio"] >= EXTREME
        kind = "anomaly" if (isolated or extreme) else "market"
        window = "in an hour" if best == "1h" else "in 24 hours"
        why = []
        if extreme:
            why.append(f"{m['ratio']:.1f}x its usual {best} line")
        if isolated:
            why.append(f"its class is flat (peers at {peer_med:.0%} of their lines)")
        title = f"{r['name']} {m['pct']:+.2f}% {window}" + (f" ({'; '.join(why)})" if why else "")
        out.append({"key": f"{kind}:{r['asset']}:{best}:{'up' if m['pct'] > 0 else 'down'}:{now:%Y%m%d%H}", "kind": kind, "title": title, "at": now,
                    "facts": {"asset": r["asset"], "name": r["name"], "cls": r["cls"], "window": best, "pct": m["pct"], "line": m["line"], "ratio": m["ratio"],
                              "price": r["price"], "isolated": isolated, "extreme": extreme, "peer_median_ratio": peer_med,
                              "data_source": "Hyperliquid oracle, two readings 5 minutes apart"}})
        last[r["asset"]] = {"at": now.timestamp(), "pct": m["pct"]}
    mstate["moves"] = {k: v for k, v in last.items() if now.timestamp() - v["at"] < 2 * MOVE_COOLDOWN.total_seconds()}
    out.extend(cross_signals(rows, now, mstate))
    return out


def _risk_dir(r: dict[str, Any], w: str) -> int:
    """+1 risk-on, -1 risk-off, 0 neither, for this asset's move."""
    pct = r[w]["pct"]
    if r["cls"] in RISK:
        return 1 if pct > 0 else -1
    if r["asset"] in HAVEN:
        return -HAVEN[r["asset"]] * (1 if pct > 0 else -1)
    return 0


def cross_signals(rows: list[dict[str, Any]], now: datetime, mstate: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    seen = dict(mstate.get("cross") or {})
    idx = {r["asset"]: r for r in rows}
    for w in ("1h", "24h"):
        for direction, word in ((-1, "Risk-off"), (1, "Risk-on")):
            hit = [r for r in rows if r.get(w) and r[w]["ratio"] >= CROSS_RATIO and _risk_dir(r, w) == direction]
            classes = {r["cls"] for r in hit}
            if len(hit) >= CROSS_MIN_ASSETS and len(classes) >= CROSS_MIN_CLASSES:
                key = f"risk:{w}:{direction}"
                if now.timestamp() - (seen.get(key) or 0) < CROSS_COOLDOWN.total_seconds():
                    continue
                seen[key] = now.timestamp()
                parts = ", ".join(_fmt(r, w) for r in hit[:5])
                out.append({"key": f"cross:{key}:{now:%Y%m%d%H}", "kind": "cross", "title": f"{word} across markets {'in an hour' if w == '1h' else 'in 24 hours'}: {parts}",
                            "at": now, "facts": {"pattern": word.lower(), "window": w, "assets": [{"asset": r["asset"], "pct": r[w]["pct"], "ratio": r[w]["ratio"]} for r in hit[:8]],
                                                 "classes": sorted(classes), "data_source": "Hyperliquid oracle"}})
        for a, b in DIVERGE_PAIRS:
            ra, rb = idx.get(a), idx.get(b)
            if not ra or not rb or not ra.get(w) or not rb.get(w):
                continue
            if ra[w]["ratio"] >= CROSS_RATIO and rb[w]["ratio"] >= CROSS_RATIO and (ra[w]["pct"] > 0) != (rb[w]["pct"] > 0):
                key = f"div:{a}:{b}:{w}"
                if now.timestamp() - (seen.get(key) or 0) < CROSS_COOLDOWN.total_seconds():
                    continue
                seen[key] = now.timestamp()
                out.append({"key": f"cross:{key}:{now:%Y%m%d%H}", "kind": "cross",
                            "title": f"{ra['name']} and {rb['name']} split {'in an hour' if w == '1h' else 'in 24 hours'}: {_fmt(ra, w)}, {_fmt(rb, w)}",
                            "at": now, "facts": {"pattern": "divergence", "window": w, "assets": [{"asset": a, "pct": ra[w]["pct"]}, {"asset": b, "pct": rb[w]["pct"]}],
                                                 "data_source": "Hyperliquid oracle"}})
    mstate["cross"] = {k: v for k, v in seen.items() if now.timestamp() - v < 2 * CROSS_COOLDOWN.total_seconds()}
    return out


def record_signal(asset: str, name: str, price: float, closes: list[list[Any]], now: datetime) -> dict[str, Any] | None:
    """The price above every daily close since a date (or below every one), at least RECORD_MIN_DAYS back. closes: [[iso day, close], ...]
    oldest first, completed days only. Wording names the window exactly."""
    past = [(d, c) for d, c in closes if d < now.date().isoformat()]
    if len(past) < RECORD_MIN_DAYS:
        return None
    for high in (True, False):
        beyond = [(d, c) for d, c in past if (c >= price if high else c <= price)]
        last_day = beyond[-1][0] if beyond else None
        span_start = past[0][0]
        back = (now.date() - datetime.fromisoformat(last_day).date()).days if last_day else (now.date() - datetime.fromisoformat(span_start).date()).days
        if back < RECORD_MIN_DAYS:
            continue
        word = "highest" if high else "lowest"
        when = f"since {datetime.fromisoformat(last_day):%d %B %Y}".replace(" 0", " ") if last_day else \
            f"in the {len(past)} daily closes of Hyperliquid data (since {datetime.fromisoformat(span_start):%d %B %Y})".replace(" 0", " ")
        cmp = "above every daily close" if high else "below every daily close"
        return {"key": f"record:{asset}:{'high' if high else 'low'}:{now.date().isoformat()}", "kind": "record",
                "title": f"{name} at its {word} {when}", "at": now,
                "facts": {"asset": asset, "name": name, "price": price, "high": high, "since": last_day, "days_back": back, "closes": len(past),
                          "statement": f"{name} is trading {cmp} {when}", "data_source": "Hyperliquid daily candles and oracle"}}
    return None


def lane_records(db: Session, since: datetime) -> list[dict[str, Any]]:
    """The market lane's drafted statistics (biggest one-day move since a date, streaks) as records."""
    from app.models.newsdesk import NdEvent

    out = []
    for ev in db.scalars(select(NdEvent).where(NdEvent.topic == "lane_stat", NdEvent.first_seen >= since)):
        st = (ev.facts or {}).get("stat") or {}
        out.append({"key": f"lanestat:{ev.key}", "kind": "record", "title": ev.headline or ev.title, "at": _utc(ev.first_seen),
                    "facts": {"asset": (ev.facts or {}).get("asset"), "stat": st, "statement": ev.summary[:400], "event": ev.id,
                              "data_source": "Hyperliquid session closes"}})
    return out


# ================================================================== the job

async def _get(client: httpx.AsyncClient, url: str, headers: dict[str, str] | None = None) -> tuple[Any, str | None]:
    try:
        r = await client.get(url, headers=headers or UA, timeout=TIMEOUT, follow_redirects=True)
    except httpx.HTTPError as e:
        return None, type(e).__name__
    if r.status_code != 200:
        return None, f"HTTP {r.status_code}" + (" (blocked here)" if r.status_code in (403, 451) else " (refused from this region)" if r.status_code == 400 else "")
    return r.text, None


def _due(state: dict[str, Any], src: str, now: datetime) -> bool:
    h = (state.get("health") or {}).get(src) or {}
    return not h.get("at") or now - datetime.fromisoformat(h["at"]) >= timedelta(seconds=INTERVAL[src])


def _health(state: dict[str, Any], src: str, now: datetime, error: str | None, n: int = 0) -> None:
    health = dict(state.get("health") or {})
    h = dict(health.get(src) or {})
    h["at"] = now.isoformat()
    if error:
        h["error"], h["fails"] = error[:120], int(h.get("fails") or 0) + 1
    else:
        h["ok_at"], h["error"], h["fails"], h["items"] = now.isoformat(), None, 0, n
        h["found"] = int(h.get("found") or 0)
    health[src] = h
    state["health"] = health


async def read_sources(db: Session, client: httpx.AsyncClient, now: datetime, state: dict[str, Any]) -> list[dict[str, Any]]:
    """Every due primary source, each in isolation. Returns candidate signals (not yet stored)."""
    found: list[dict[str, Any]] = []

    async def sec() -> None:
        from app.radar.catalysts import sec_ua  # SEC fair access: settings.sec_user_agent (SEC_USER_AGENT)

        text, err = await _get(client, SEC_8K, {**UA, "User-Agent": sec_ua()})
        if err:
            return _health(state, "sec", now, err)
        filings = parse_sec(text)
        for f in filings:
            s = sec_signal(f)
            if s:
                found.append({**s, "kind": "filing", "source": "SEC EDGAR", "src": "sec"})
        _health(state, "sec", now, None, len(filings))

    async def announcements(src: str) -> None:
        """The exchange's own announcement API: its lists one after the other (a few requests per INTERVAL), one signal per notice."""
        parse, exchange = ANN_PARSERS[src]
        from app.config.settings import get_settings

        if str(getattr(get_settings(), "exchange_notice_apis", "off")) != "on":  # licence not cleared (growth/sources: OKX personal
            return _health(state, src, now, "paused: API licence not cleared (EXCHANGE_NOTICE_APIS=off)")  # non-commercial, Bybit not permitted)
        got: dict[str, dict[str, Any]] = {}
        errors: list[str] = []
        for url in ANN_FEEDS[src]:
            text, err = await _get(client, url)
            if err:
                errors.append(err)
                continue
            try:
                for s in parse(json.loads(text)):
                    got.setdefault(s["key"], s)
            except (ValueError, TypeError, AttributeError) as e:
                errors.append(str(e)[:80] if isinstance(e, ValueError) and str(e).startswith(exchange) else f"unexpected reply ({type(e).__name__})")
        found.extend({**s, "kind": "exchange", "source": exchange, "src": src} for s in got.values())
        if errors:  # a list that failed is reported even when another answered
            return _health(state, src, now, f"{len(errors)} of {len(ANN_FEEDS[src])} lists failed: {errors[0]}")
        _health(state, src, now, None, len(got))

    async def okx() -> None:
        await announcements("okx")

    async def bybit() -> None:
        await announcements("bybit")

    async def upbit() -> None:
        text, err = await _get(client, UPBIT_ANN)
        if err:
            return _health(state, "upbit", now, err)
        got = upbit_signals(json.loads(text))
        found.extend({**s, "kind": "exchange", "source": "Upbit", "src": "upbit"} for s in got)
        _health(state, "upbit", now, None, len(got))

    async def binance() -> None:
        text, err = await _get(client, BINANCE_ANN)
        if err:
            return _health(state, "binance", now, err)
        got = binance_signals(json.loads(text))
        found.extend({**s, "kind": "exchange", "source": "Binance", "src": "binance"} for s in got)
        _health(state, "binance", now, None, len(got))

    async def coinbase() -> None:
        text, err = await _get(client, COINBASE_PRODUCTS)
        if err:
            return _health(state, "coinbase", now, err)
        bases = coinbase_bases(json.loads(text))
        lists = dict(state.get("lists") or {})
        for b in new_listings(lists.get("coinbase"), bases):
            found.append({"key": f"coinbase:new:{b}", "kind": "exchange", "source": "Coinbase", "src": "coinbase", "title": f"Coinbase Exchange lists {b}",
                          "url": "https://exchange.coinbase.com/markets", "at": now, "facts": {"exchange": "Coinbase", "type": "listing", "ticker": b,
                                                                                               "detected": "new base asset in Coinbase Exchange's public product list"}})
        lists["coinbase"] = bases
        state["lists"] = lists
        _health(state, "coinbase", now, None, len(bases))

    async def hyperliquid() -> None:
        names: list[str] = []
        for dex in ("", "xyz"):
            try:
                r = await client.post(HL_INFO, json={"type": "meta", **({"dex": dex} if dex else {})}, timeout=TIMEOUT)
                r.raise_for_status()
                names += [str(u["name"]) for u in (r.json().get("universe") or []) if not u.get("isDelisted")]
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
                return _health(state, "hyperliquid", now, type(e).__name__)
        lists = dict(state.get("lists") or {})
        for n in new_listings(lists.get("hyperliquid"), sorted(set(names))):
            shown = n.split(":", 1)[-1]
            found.append({"key": f"hl:new:{n}", "kind": "exchange", "source": "Hyperliquid", "src": "hyperliquid", "title": f"Hyperliquid lists a {shown} perpetual",
                          "url": "https://app.hyperliquid.xyz/trade", "at": now, "facts": {"exchange": "Hyperliquid", "type": "listing", "ticker": shown, "coin": n,
                                                                                         "detected": "new market in Hyperliquid's public meta"}})
        lists["hyperliquid"] = sorted(set(names))
        state["lists"] = lists
        _health(state, "hyperliquid", now, None, len(names))

    jobs = {"sec": sec, "okx": okx, "bybit": bybit, "upbit": upbit, "binance": binance, "coinbase": coinbase, "hyperliquid": hyperliquid}
    due = [(src, fn) for src, fn in jobs.items() if _due(state, src, now)]
    results = await asyncio.gather(*(fn() for _, fn in due), return_exceptions=True)
    for (src, _), res in zip(due, results):
        if isinstance(res, Exception):  # a parser surprise in one source never stops the rest
            _health(state, src, now, f"{type(res).__name__}")
    return found


async def refresh_closes(db: Session, now: datetime, reader: Any = None) -> int:
    """Daily closes for a few markets per pass (Hyperliquid 1d candles, free), kept in CLOSES_KEY for record_signal."""
    from app.newsdesk import marketlane as ml

    st, closes = _setting(db, CLOSES_KEY, now)
    todo = sorted(ml.INSTRUMENTS, key=lambda k: (closes.get(k) or {}).get("at") or "")
    reader = reader or ml.Reader()
    n = 0
    for key in todo:
        c = closes.get(key)
        if c and now - datetime.fromisoformat(c["at"]) < RECORD_REFRESH:
            continue
        if n >= RECORD_PER_PASS:
            break
        inst = ml.INSTRUMENTS[key]
        if inst.hours == "crypto":
            rows = await asyncio.to_thread(reader.candles, inst.coin, "1d", now - timedelta(days=400), now)
            series = [[datetime.fromtimestamp(k["t"] / 1000, timezone.utc).date().isoformat(), k["c"]] for k in rows if k["T"] / 1000 < now.timestamp()]
        else:
            got = await asyncio.to_thread(ml.session_closes, reader, inst, now)
            series = [[d.isoformat(), c] for d, c in got]
        closes[key] = {"at": now.isoformat(), "closes": series[-400:]}
        n += 1
    if n:
        st.value, st.updated_at = closes, now
    return n


def records(db: Session, lane_state: dict[str, Any], rows: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    _, closes = _setting(db, CLOSES_KEY, now)
    out = []
    for r in rows:
        c = (closes.get(r["asset"]) or {}).get("closes") or []
        s = record_signal(r["asset"], r["name"], float(r["price"]), c, now)
        if s:
            out.append(s)
    return out


async def tick(db: Session, now: datetime, client: httpx.AsyncClient | None = None, reader: Any = None) -> dict[str, Any]:
    """Read the due primary sources, compute the market signals, store what is new. The editor turns new signals into stories."""
    from app.newsdesk import marketlane as ml

    st, state = _setting(db, STATE_KEY, now)
    own = client is None
    client = client or httpx.AsyncClient()
    counts: dict[str, int] = {}
    try:
        found = await read_sources(db, client, now, state)
    finally:
        if own:
            await client.aclose()
    lane_state = ml.state_row(db).state or {}
    rows = board(lane_state, now)
    mstate = dict(state.get("market") or {})
    found += [{**s, "source": "Price Chat market data", "src": "market"} for s in market_signals(rows, now, mstate)]
    state["market"] = mstate
    try:
        await refresh_closes(db, now, reader)
    except Exception as e:  # noqa: BLE001 - records are extra; the rest goes on
        logger.warning("signals: daily closes not refreshed (%s)", type(e).__name__)
    found += [{**s, "source": "Price Chat market data", "src": "market"} for s in records(db, lane_state, rows, now)]
    found += [{**s, "source": "Price Chat market data", "src": "market"} for s in lane_records(db, now - timedelta(hours=6))]
    for s in found:
        if _utc(s["at"]) and _utc(s["at"]) < now - timedelta(hours=24):  # type: ignore[operator]
            continue  # an old announcement on a first read is history, not news
        sig = add(db, s["key"], s["kind"], s["source"], s["title"], s["at"], url=s.get("url"), facts=s.get("facts"))
        if sig is not None:
            counts[s["kind"]] = counts.get(s["kind"], 0) + 1
            if s.get("src") in (state.get("health") or {}):
                state["health"][s["src"]]["found"] = int(state["health"][s["src"]].get("found") or 0) + 1
    state["board"] = rows[:30]
    state["board_at"] = now.isoformat()
    state["last_pass"] = {"at": now.isoformat(), "new": counts}
    st.value, st.updated_at = state, now
    db.commit()
    logger.info("editor signals pass: new=%s sources=%s", counts or "-",
                ",".join(f"{k}:{'ok' if not v.get('error') else v['error']}" for k, v in (state.get("health") or {}).items()))
    return state["last_pass"]


def view(db: Session, now: datetime, hours: int = 24) -> dict[str, Any]:
    """Terminal: source health, the latest signals and the market board."""
    _, state = _setting(db, STATE_KEY, now)
    rows = list(db.scalars(select(EdSignal).where(EdSignal.at >= now - timedelta(hours=hours)).order_by(EdSignal.at.desc()).limit(60)))
    by_kind: dict[str, int] = {}
    for r in rows:
        by_kind[r.kind] = by_kind.get(r.kind, 0) + 1
    health = []
    for src, name in SOURCE_NAMES.items():
        h = (state.get("health") or {}).get(src) or {}
        health.append({"source": name, "ok": bool(h.get("ok_at")) and not h.get("error"), "error": h.get("error"), "last_ok": h.get("ok_at"),
                       "found": int(h.get("found") or 0)})
    return {"health": health, "counts": by_kind, "board": state.get("board") or [], "board_at": state.get("board_at"),
            "signals": [{"id": r.id, "kind": r.kind, "source": r.source, "title": r.title, "url": r.url, "at": _utc(r.at).isoformat(),  # type: ignore[union-attr]
                         "decision_id": r.decision_id} for r in rows[:30]]}
