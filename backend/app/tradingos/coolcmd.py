"""/cool NVDA: the Deep Dive, an owner test (owner, 2026-12-22: "create something cool and let me test it under /cool").

Everything the bot learned today, on one card, with an AI brief that must earn its place:
  1. the numbers, gathered in parallel: price, tomorrow's expected move (arch GARCH, expected_move.py), the 4H trend and RSI (ta.py),
     trend strength and the last candle (TA-Lib, talib_read.py) and, for a US-listed company, the latest quarter and this year's
     insider trades (SEC EDGAR, edgarcmd.py);
  2. a three-part brief written by the committee's model (committee.llm.choose: the Spark's Vortex model, else the router's Ollama;
     paid models only inside the committee's budget) from those numbers alone;
  3. a fact check before anything is shown: every number in the brief must be one of the card's numbers, and it may not tell
     anyone to buy or sell or promise a price. A brief that fails is withheld and the card says so. The numbers are always shown.

Owner only while it is tested: public AI is not switched on (the owner's standing rule).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import date
from typing import Any

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

USAGE = "Usage: /cool NVDA · /cool BTC · a Deep Dive: the numbers and an AI brief checked against them"
NOT_YET = "🧪 /cool is being tested and isn't open yet."
AI_TIMEOUT = 75.0
ATTEMPTS = 2
BANNED = re.compile(r"\b(you should|should (buy|sell)|buy now|sell now|go long|go short|price target|target price|guarantee\w*|"
                    r"will (hit|reach|go to|rise to|fall to)|can't lose|to the moon|financial advice|targets?)\b", re.I)
NUM = re.compile(r"(?<![A-Za-z])[-−+]?\$?\d[\d,]*(?:\.\d+)?")
TIMEFRAMES = re.compile(r"\b\d+\s?(?:h|d|w|m|H|D|W|M)\b|\b(?:19|20)\d\d\b|\b10b5-1\b|\b(?:Q[1-4])\b", re.I)


class Brief(BaseModel):
    headline: str = Field(description="One short line: the single most important thing the numbers show")
    story: str = Field(description="Two or three plain sentences connecting the numbers: what is happening and how the pieces fit")
    watch: str = Field(description="One sentence: which of the given levels or facts to keep an eye on, and why")


SYSTEM = """You are Price Chat's market analyst. You write for regular people in a Telegram group: short, plain, concrete.
Use ONLY the facts in the JSON you are given. Every number you write must appear in those facts, written exactly the same
way: never round, never approximate ("over 100%"), never add numbers up. Leave a number out rather than change it.
Never invent numbers, news, reasons or dates. Never tell anyone to buy, sell, go long or short, never predict a price, and
never call a level a "target": support and resistance are only levels to watch.
If the facts disagree with each other (a strong company, a falling chart), say so plainly; that tension is the interesting part."""


def is_owner(db: Any, user_id: int) -> bool:
    from app.members.gummy_welcome import is_owner_tg

    try:
        return bool(is_owner_tg(db, user_id))
    except Exception:  # noqa: BLE001 - unknown owner = closed
        return False


# ---------------------------------------------------------------- 1. the numbers
def _fmt(v: float) -> str:
    from app.tradingos.market import fmt_price

    return fmt_price(v)


def gather(listing: Any, sym: str, company: tuple[int, str] | None, md: Any, vs: Any, today: date | None = None) -> dict[str, Any]:
    """The card's facts as display strings (what the AI may quote) and the rows shown under the brief. Each part is optional."""
    from app.tradingos import edgarcmd, expected_move, ta, talib_read, venues
    from app.tradingos.signals import closed

    facts: dict[str, Any] = {"asset": f"${sym}"}
    rows: list[str] = []
    if company:
        facts["company"] = company[1]
    if listing is not None:
        facts["price"] = _fmt(listing.price)
        if listing.change_24h is not None:
            facts["change_24h"] = f"{listing.change_24h:+.1f}%"
        try:
            est = expected_move.estimate([c.c for c in venues.candles(listing, "1d", expected_move.CANDLES_WANTED, md, vs)])
        except Exception:  # noqa: BLE001
            est = None
        if est:
            facts["expected_move_next_day"] = f"±{est['pct']:.1f}%"
            facts["expected_range_next_day"] = f"{_fmt(est['low'])} to {_fmt(est['high'])}"
            facts["expected_range_held_in_testing"] = "about 4 in 5 days stayed inside the range"
            rows.append(f"Expected move next day: ±{est['pct']:.1f}% ({_fmt(est['low'])} – {_fmt(est['high'])}), about 4 in 5 days stay inside")
        try:
            c = closed(venues.candles(listing, "4h", ta.SHOW + ta.WARM, md, vs), "4h")
            t = ta.analyze(c, "4h", listing.change_24h)
            tl = talib_read.read(c)
        except Exception:  # noqa: BLE001
            t, tl = None, None
        if t is not None:
            trend = {"up": "uptrend", "down": "downtrend"}.get(t.trend, "no clear trend")
            facts["trend_4h"] = f"{trend}; {t.structure}"
            if t.rsi is not None:
                facts["rsi_4h"] = f"{t.rsi:.0f}"
            res, sup = [lv.price for lv in t.resistances[:2]], [lv.price for lv in t.supports[:2]]
            if res:
                facts["resistance"] = [_fmt(x) for x in res]
            if sup:
                facts["support"] = [_fmt(x) for x in sup]
            lv = (f" · support {_fmt(sup[0])}" if sup else "") + (f" · resistance {_fmt(res[0])}" if res else "")
            rows.append(f"4H: {trend}" + (f" · RSI {t.rsi:.0f}" if t.rsi is not None else "") + lv)
        if tl:
            facts["trend_strength"] = talib_read.strength_words(tl)
            if tl.get("patterns"):
                facts["last_candle"] = talib_read.pattern_words(tl)
            rows.append("Trend strength: " + talib_read.strength_words(tl) + (f" · {talib_read.pattern_words(tl)}" if tl.get("patterns") else ""))
    if company:
        cik = company[0]
        try:
            res = edgarcmd.results(cik)
        except Exception:  # noqa: BLE001
            res = None
        if res and res.get("rev") is not None:
            facts["latest_quarter_end"] = f"{res['end']:%b %d, %Y}"
            facts["revenue"] = edgarcmd._money(res["rev"])  # noqa: SLF001
            parts = [f"revenue {facts['revenue']}{edgarcmd._change(res['rev'], res['rev_ago'])}"]  # noqa: SLF001
            if res["rev_ago"]:
                facts["revenue_change_vs_year_ago"] = edgarcmd._change(res["rev"], res["rev_ago"]).lstrip(", ")  # noqa: SLF001
            if res.get("net") is not None:
                facts["profit" if res["net"] >= 0 else "loss"] = edgarcmd._money(abs(res["net"]))  # noqa: SLF001
                if res["net_ago"]:
                    facts["profit_change_vs_year_ago"] = edgarcmd._change(res["net"], res["net_ago"]).lstrip(", ")  # noqa: SLF001
                parts.append(f"{'profit' if res['net'] >= 0 else 'loss'} {edgarcmd._money(abs(res['net']))}"  # noqa: SLF001
                             f"{edgarcmd._change(res['net'], res['net_ago'])}")  # noqa: SLF001
            rows.append(f"Quarter to {res['end']:%b %d}: " + "; ".join(parts))
        try:
            today = today or date.today()
            trades = edgarcmd.insider_trades(cik, today, since=date(today.year, 1, 1), limit=edgarcmd.STORY_FORMS)
        except Exception:  # noqa: BLE001
            trades = None
        if trades is not None:
            sold = sum(x["usd"] for x in trades if x["side"] == "sold")
            bought = sum(x["usd"] for x in trades if x["side"] == "bought")
            planned = sum(x["usd"] for x in trades if x["side"] == "sold" and x["plan"])
            facts["insiders_sold_this_year"] = edgarcmd._usd(sold)  # noqa: SLF001
            facts["insiders_bought_this_year"] = edgarcmd._usd(bought)  # noqa: SLF001
            if sold:
                facts["share_of_sales_pre_planned"] = f"{planned / sold * 100:.0f}%"
            rows.append(f"Insiders this year: sold {edgarcmd._usd(sold)}, bought {edgarcmd._usd(bought)}"  # noqa: SLF001
                        + (f" ({planned / sold * 100:.0f}% of sales pre-planned)" if sold else ""))
    return {"facts": facts, "rows": rows}


# ---------------------------------------------------------------- 2. the brief, 3. its fact check
def _numbers(text: str) -> list[float]:
    out = []
    for m in NUM.findall(TIMEFRAMES.sub(" ", text)):
        try:
            out.append(abs(float(m.replace("−", "-").replace("$", "").replace(",", "").lstrip("+"))))
        except ValueError:
            continue
    return out


def check(brief: Brief, facts: dict[str, Any]) -> str | None:
    """None when the brief may be shown; else why not. Each number must be one of the facts' numbers (as written, 0.5% slack for
    rounding); small counting words like "2 people" are allowed only when the facts carry them too."""
    text = " ".join((brief.headline, brief.story, brief.watch))
    if not brief.headline.strip() or not brief.story.strip():
        return "empty"
    if len(text) > 900:
        return "too long"
    if BANNED.search(text):
        return "advice or a price call"
    known = _numbers(json.dumps(facts, ensure_ascii=False))
    for n in _numbers(text):
        if not any(abs(n - k) <= max(0.005 * k, 0.051) for k in known):
            return f"a number not in the data ({n:g})"
    return None


async def write_brief(db: Any, facts: dict[str, Any]) -> tuple[Brief | None, str]:
    """(brief, note): the brief when a model wrote one that passed the check; the note names the model or why there is none."""
    from app.committee import llm
    from app.tradingos import committeecmd

    rt = committeecmd.RUNTIME
    try:
        backend, why = await llm.choose(db, getattr(rt, "provider", None), getattr(rt, "gate", None))
    except Exception as e:  # noqa: BLE001
        return None, f"no AI model reachable ({type(e).__name__})"
    if backend.name == "rules":
        return None, f"no AI model available right now{f' ({why})' if why else ''}"
    base = "Facts (JSON):\n" + json.dumps(facts, ensure_ascii=False, indent=1) + llm._schema_note(  # noqa: SLF001
        llm.Call("deep_dive", "committee.synthesis", "", "", Brief))
    prompt, bad, brief = base, None, None
    for attempt in range(ATTEMPTS):  # a draft that fails the check gets one rewrite, told exactly what was wrong
        call = llm.Call(role="deep_dive", task="committee.synthesis", system=SYSTEM, prompt=prompt, schema=Brief, max_tokens=500,
                        temperature=0.3)
        try:
            reply = await asyncio.wait_for(backend.complete(call), AI_TIMEOUT)
            raw = reply.text.strip()
            raw = raw[raw.find("{"): raw.rfind("}") + 1] if "{" in raw else raw
            brief = Brief.model_validate_json(raw)
        except Exception as e:  # noqa: BLE001 - timeout, provider error, bad JSON
            logger.info("Deep Dive brief not written (%s)", type(e).__name__)
            return None, f"the AI didn't answer in time ({backend.name})"
        if backend.paid:
            try:
                llm.record(db, reply.tokens_in, reply.tokens_out, llm.cost_of(backend.name, reply.model, reply.tokens_in, reply.tokens_out))
            except Exception:  # noqa: BLE001
                logger.warning("Deep Dive cost not recorded", exc_info=True)
        bad = check(brief, facts)
        if not bad:
            break
        logger.info("Deep Dive draft %d failed the check: %s", attempt + 1, bad)
        prompt = (base + f"\n\nYour previous draft was rejected: it contained {bad}. Draft:\n{brief.model_dump_json()}\n"
                  "Rewrite it. Quote numbers exactly as they appear in the facts, or leave them out.")
    if bad:
        return None, f"the AI's brief was withheld: {bad}"
    return brief, f"AI brief by {reply.model}, every number checked against the data"


# ---------------------------------------------------------------- the card
def card(sym: str, name: str | None, top: str, data: dict[str, Any], brief: Brief | None, note: str) -> str:
    from app.tradingos.bot import esc

    lines = [f"🧪 <b>Deep Dive</b> · {top}" + (f"\n{esc(name)}" if name else ""), ""]
    if brief:
        lines += [f"🤖 <b>{esc(brief.headline.strip())}</b>", esc(brief.story.strip()), f"👀 {esc(brief.watch.strip())}", ""]
    lines.append("<b>The numbers</b>")
    lines += [f"· {esc(r)}" for r in data["rows"]] or ["· (no market data right now)"]
    lines.append(f"\n<i>{esc(note)} · not financial advice</i>")
    return "\n".join(lines)


async def command(db: Any, client: Any, chat_id: Any, user_id: int, args: list[str]) -> str:
    from app.tradingos import bot, edgarcmd, market, tickers, venues

    if not is_owner(db, user_id):
        return NOT_YET
    words = [a for a in args if a.strip()]
    if not words or not re.fullmatch(r"\$?[A-Za-z][A-Za-z0-9]{0,9}", words[0]):
        return USAGE
    sym = words[0].lstrip("$").upper()
    try:
        await client.send_chat_action(chat_id, "typing")
    except Exception:  # noqa: BLE001
        pass
    md, vs = market.data(), venues.client()
    try:
        one, _ = tickers.symbol_args([sym])
        listing = await asyncio.to_thread(venues.resolve, one, md, vs)
    except Exception:  # noqa: BLE001
        listing = None
    coin = listing is not None and not str(getattr(listing, "symbol", "")).startswith("xyz:")
    if listing is not None and getattr(listing, "base", None) and re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,9}", str(listing.base)):
        sym = str(listing.base).upper()  # "/cool nvidia" -> NVDA, the ticker the SEC knows
    company = None
    if not coin:
        try:
            company = await asyncio.to_thread(edgarcmd.company, sym)
        except Exception:  # noqa: BLE001
            company = None
    if listing is None and company is None:
        return f"I couldn't find ${bot.esc(sym)} as a market or a US-listed company."
    data = await asyncio.to_thread(gather, listing, sym, company, md, vs)
    brief, note = await write_brief(db, data["facts"])
    top = bot._price_line(listing) if listing is not None else f"<b>${bot.esc(sym)}</b>"  # noqa: SLF001
    return card(sym, company[1] if company else None, top, data, brief, note)
