"""Telegram Bot Controller for the existing Price Chat bot: private-chat commands, the ENTER / REJECT / AUTO buttons on
signal cards, and publishing / updating cards in the signal group.

Account-specific answers only go to the member's private chat with the bot. The group only ever gets signal cards
(no balances, credentials, positions or names). ENTER never trades on its own: it sends the member a private preview
sized to their limits, and only their Confirm (within 5 minutes, single use) executes, in their own mode (PAPER by
default; TESTNET / LIVE only after they authorized an API wallet on the website). Keys are never asked for here.
"""

import asyncio
import logging
import re
import time
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import brand
from app.db.base import utcnow
from app.models.members import LinkedIdentity, Member
from app.models.tradingos import TsSignal, TsSignalAction
from app.tradingos import alerts, chart, market, performance, readout, signals, tickers, venues

logger = logging.getLogger(__name__)

SITE = "https://pricechat.live"
# /help (bot declutter, 2026-12-01): short and grouped, the most used first. Was 49 lines. Admin tools aren't listed (admins know them; the bot never mutes since 2026-11-10).
HELP = """👋 <b>Price Chat bot</b> · here's what I can do

<b>Market data</b>
/price BTC ETH · prices · /markets · today's market
/TSLA · any ticker: tap what you want to see
/indicator SUI · /scan KAS · /market BTC · /markets weekly

<b>Charts</b>
fc btc · quick chart · /chart BTC 1h rsi · chart and a short read
/ta BTC · support, resistance and a simple read
/insider NVDA · /filings TSLA · stocks, from SEC filings

<b>Technical analysis</b>
/signal · best setup now · /signal DOGE · one coin
/signals · open setups · /record · past results

<b>AI committee</b> (research)
/analyze BTC 4h · /debate ETH · /research SOL
/risk BTC · /committee status

<b>Market Battles</b>
/predict · today's battle · /stats · /leaderboard

<b>Alerts and ideas</b>
/alert BTC 85000 · price alerts in my DMs · /alerts
/idea BTC long tp 72000 inv 64000 why · /ideas

/passport · /rules · /vpn · /aiwithdraw (keeps AI off your messages)
Your trades: /positions · /close · /pause · Not financial advice."""
# QA 2026-12-08 (owner: "hide trading promotion and trading commands from the main menus, while preserving access to existing
# positions, withdrawals and safety controls"): /help has no trading section and no Hyperliquid pitch any more; one line keeps
# positions, close and pause findable for whoever already trades. The trading commands still work when typed, and "/help
# trading" still answers (HELP_TRADING): it just isn't advertised.
# GUMMY's and BAKED's own groups get their own short /help (owner: "simplify menus separately for Price Chat, GUMMY and BAKED").
HELP_GAME = {
    "gummy": """🍬 <b>GUMMY</b> · what can I do here?

/gummy · see GUMMY and take care of him
/league · GUMMY VS BAKED, this week's score
/rules · the group rules
/aiwithdraw · keep your messages out of AI""",
    "baked": """💚 <b>BAKED</b> · what can I do here?

/baked · see BAKED and take care of him
/league · GUMMY VS BAKED, this week's score
/rules · the group rules""",  # nothing said in BAKED's group is read or stored (ingestion), so no /aiwithdraw here
}
HELP_TRADING = """🤖 <b>Trading bot</b> (paper first: nothing trades without your Confirm)

<b>Account</b>
/status · /connect · /balance · /settings · /risk · /mainnet

<b>Trade</b>
/long BTC 5x · /short ETH 100 3x tp 3k · /open BTC long 5x
/enter (reply to a signal) · /preview BTC long 100 5x

<b>Manage</b>
/positions · /orders · /pnl · /trades
/sl 12 61000 · /tp 12 64000 · /cancel · /close · /closeall
/auto · /pause · /resume

Works here or in my DMs; buttons only work for whoever asked."""
CLOSED = ("TARGET_HIT", "STOP_HIT", "CLOSED", "EXPIRED", "CANCELLED")


def member_for(db: Session, telegram_user_id: int) -> Member | None:
    ident = db.scalar(select(LinkedIdentity).where(LinkedIdentity.platform == "telegram", LinkedIdentity.status == "active",
                                                   LinkedIdentity.platform_user_id == str(telegram_user_id)))
    m = db.get(Member, ident.member_id) if ident else None
    return m if m is not None and m.status == "active" else None


def has_access(db: Session, m: Member | None) -> bool:
    """The private trading service: a linked Kiwi Passport at the required rank (Earn's rule)."""
    if m is None:
        return False
    from app.tradingbot.service import rank_info, settings as earn_settings

    return bool(rank_info(db, m, earn_settings(db))["ok"])


def _min_rank(db: Session) -> int:
    from app.tradingbot.service import settings as earn_settings

    return earn_settings(db).min_rank_level


def buttons(sig: TsSignal, ref_url: str | None = None) -> list[list[dict[str, str]]] | None:
    """ENTER / REJECT / AUTO while the signal is open, and a Hyperliquid sign-up button (the referral link) under them."""
    signup = [[{"text": "🎁 Sign up on Hyperliquid · 4% off fees", "url": ref_url}]] if ref_url else []
    if sig.status in CLOSED:
        return signup or None
    return [[{"text": "ENTER", "callback_data": f"sig:{sig.id}:enter"}, {"text": "REJECT", "callback_data": f"sig:{sig.id}:reject"},
             {"text": "AUTO", "callback_data": f"sig:{sig.id}:auto"}], *signup]


async def _md(fn: Any, *args: Any) -> Any:
    return await asyncio.to_thread(fn, *args)


def _pct(x: float) -> str:
    return f"{x:+.2f}%"


def usd(x: float) -> str:
    """A signed dollar amount the way people read it: +$12.30 · -$4.00 · $0 (was "$+0.00")."""
    return "$0" if round(x, 2) == 0 else f"{'+' if x > 0 else '-'}${abs(x):,.2f}"


# ---------------------------------------------------------------- commands (private chats and groups)
PUBLIC = {"/start", "/help", "/markets", "/price", "/indicator", "/fc", "/chart", "/ta", "/scan", "/signals", "/signal", "/record", "/idea", "/ideas",
          "/committee", "/debate", "/research", "/analyze", "/analyse", "/analysis", "/rules", "/market", "/kiwi", "/passport", "/insider", "/filings", "/cool"}  # groups too ("/risk <coin>" as well: the committee's risk review)
MARKET_ARGS = {"/fc", "/chart", "/ta", "/scan", "/signal", "/price", "/indicator", "/committee", "/debate", "/research", "/cool"}
COMMITTEE = {"/committee", "/debate", "/research"}  # committeecmd.py (Kiwi AI Investment Committee)
ANALYZE = {"/analyze", "/analyse", "/analysis"}  # another name for /committee <coin>, in groups too
INDICATOR_WORDS = {"indicator", "indicators", "rsi"}  # "SUI indicator" / "sui rsi" -> /indicator SUI
PRIVATE = ({"/status", "/positions", "/pnl", "/connect", "/trades", "/risk", "/auto", "/pause", "/resume", "/close", "/vpn"} | alerts.COMMANDS
           | {"/open", "/enter", "/closeall", "/sl", "/tp", "/orders", "/cancel", "/balance", "/settings", "/preview", "/mainnet"})  # DMs only (tgtrade.py)
TRADE_LIMITED = {"/open", "/enter", "/closeall", "/sl", "/tp", "/orders", "/cancel", "/balance", "/settings", "/preview", "/mainnet", "/close",
                 "/positions", "/pnl", "/trades"}  # per-user limit (rate_limit "tg_trade"), private chats
# Trading also works in groups, in public (owner's decision 2026-11-10). Still private only: wallet linking (/connect), Kiwi VPN,
# price alerts and AUTO. In a group every trade button only works for the member who typed the command (see _not_yours).
GROUP_TRADING = PRIVATE - {"/connect", "/vpn", "/auto"} - alerts.COMMANDS
HEAVY = {"/chart", "/ta"}  # image replies that chart_routing "bot_chat" moves out of the main community chat
# Per-user throttle for the commands that fetch candles and draw or scan ("fc" is /chart): one per THROTTLE_SECONDS per
# Telegram user (rate_limit "tg_heavy"), so one person can't keep the listener busy for everyone else (TG-3). Only the
# commands read from Telegram are throttled (ingestion passes throttle=True). Over the limit: one short reply, then silence
# until a heavy command of theirs gets through again.
THROTTLED = {"/chart", "/ta", "/signal", "/scan", "/insider", "/filings", "/cool"}
THROTTLE_SECONDS = 10
THROTTLE_TEXT = "⏳ One chart, scan or signal every {} seconds, please. Try again in a moment."
_THROTTLE_WARNED: set[int] = set()  # users told about the limit since their last heavy command went through
HEADLINE = ("BTC", "ETH", "SOL", "HYPE")


# names people type ("fc gold", "/price bitcoin") -> the Hyperliquid perpetual. Gold is PAXG (a gold-backed token).
NAMES = {"BITCOIN": "BTC", "XBT": "BTC", "ETHEREUM": "ETH", "ETHER": "ETH", "SOLANA": "SOL", "HYPERLIQUID": "HYPE",
         "GOLD": "PAXG", "XAU": "PAXG", "DOGECOIN": "DOGE", "RIPPLE": "XRP", "CARDANO": "ADA", "CHAINLINK": "LINK",
         "AVALANCHE": "AVAX", "LITECOIN": "LTC", "POLKADOT": "DOT", "TRON": "TRX", "TONCOIN": "TON", "SUI": "SUI",
         "PEPE": "KPEPE", "SHIB": "KSHIB", "SHIBA": "KSHIB", "BONK": "KBONK"}
def coin_name(word: str) -> str:
    w = word.upper().lstrip("$")
    return NAMES.get(w, w)


FC_WORDS = {"fc", "forecast", "fcst", "forcast", "forecst"}  # P0 2026-12-22: "forecast btc", "btc fc 4h", misspelt "forcast"
FC_FILLER = {"for", "on", "in", "the", "of", "chart", "please", "pls", "plz", "tf", "timeframe", "me", "a", "pls."}
_TF_UNITS = {"m", "min", "mins", "minute", "minutes", "h", "hr", "hrs", "hour", "hours", "d", "day", "days", "w", "wk", "week", "weeks"}


def _fc_words(text: str, chartcmd: Any, tickers: Any) -> list[str]:
    """The words of a possible fc request, normalised: "forecast"/"fcst" -> "fc", "<coin> fc ..." -> "fc <coin> ...", filler words
    ("for", "on", "chart", "please") dropped and "4 hours" joined into "4hours". Anything that isn't an fc request comes back as typed."""
    words = text.strip().split()
    if not words:
        return words
    low = [w.lower().strip(",.!?") for w in words]
    if low[0] in FC_WORDS:
        rest = words[1:]
    elif len(words) >= 2 and low[1] in FC_WORDS and tickers.parse_symbol(words[0]) is not None:
        rest = [words[0], *words[2:]]
    else:
        return words
    out: list[str] = []
    for w in rest:
        lw = w.lower().strip(",.!?")
        if lw in FC_FILLER:
            continue
        if out and out[-1].isdigit() and lw in _TF_UNITS:
            out[-1] = out[-1] + lw
            continue
        out.append(w.strip(",!?"))
    return ["fc", *out]


def fc_command(text: str) -> str | None:
    """'TA BTC' -> '/ta BTC'. 'SUI indicator' / 'sui rsi 1h' -> '/indicator ...' (just those words, so chat isn't caught). 'fc gold', 'FC bitcoin',
    'Fc $SOL 4h', 'fc $BTCUSDT 15m rsi' (another price bot's habit) -> '/fc ...', only when every word after the market is a
    timeframe, chart option or exchange word, so ordinary chat starting with "fc" is left alone. None for anything else."""
    from app.tradingos import chartcmd, tickers

    words = _fc_words(text, chartcmd, tickers)
    if (2 <= len(words) <= 3 and words[1].lower() in INDICATOR_WORDS and tickers.parse_symbol(words[0]) is not None
            and (len(words) == 2 or chartcmd._timeframe(words[2].lower()))):
        return "/indicator " + " ".join([words[0].lstrip("$"), *words[2:]])
    if 2 <= len(words) <= 3 and words[0].lower() == "ta":  # "TA BTC" / "ta sol 1h" (2026-12-02). "ta" is also a word ("ta mate"), so the
        coin = words[1]  # coin must be $-marked, written in capitals, or a name we know
        known = {*NAMES, *NAMES.values(), *HEADLINE}
        if (tickers.parse_symbol(coin) is not None and (coin.startswith("$") or coin.isupper() or coin.upper() in known)
                and (len(words) == 2 or chartcmd._timeframe(words[2].lower()))):
            return "/ta " + " ".join([coin.lstrip("$"), *words[2:]])
        return None
    if len(words) < 2 or len(words) > 7 or words[0].lower() != "fc":
        return None
    if tickers.parse_symbol(words[1]) is None:
        return None
    for w in words[2:]:
        low = w.lower()
        if not (low in chartcmd.OPTIONS or chartcmd._timeframe(low) or low in tickers.VENUE_WORDS or low in tickers.KIND_WORDS):
            return None
    return "/fc " + " ".join([words[1].lstrip("$"), *words[2:]])


def is_ours(text: str, bot_username: str | None) -> bool:
    """In a group, answer "/price" and "/price@ourbot", never "/price@someotherbot"."""
    first = text.strip().split()[0]
    if "@" not in first:
        return True
    return bool(bot_username) and first.split("@", 1)[1].lower() == bot_username.lower()


def esc(t: str) -> str:
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _arrow(x: float) -> str:
    return f"▲ {x:.1f}%" if round(x, 1) > 0 else f"▼ {abs(x):.1f}%" if round(x, 1) < 0 else "0.0%"


def markets_digest(md: Any) -> str:
    """Curated highlights, not a dump: headline prices, the day's biggest movers among liquid markets, the most traded,
    and funding extremes. Liquid = at least $20M traded in 24h (so thin coins can't top the movers).
    Bot declutter (2026-12-01): prices without needless decimals (signalcard.px), funding as a yearly rate like /market, no
    command hints (they're in /help)."""
    from app.tradingos.signalcard import px

    _, ms = md.markets()
    liquid = [m for m in ms.values() if m.day_volume >= 20_000_000 and m.mark > 0]
    head = [ms[c] for c in HEADLINE if c in ms]
    lines = ["📊 <b>Hyperliquid market overview</b> · 24h"]
    lines += [f"<b>{tickers.cashtag(m.coin)}</b>  {px(m.mark)}  {_arrow(m.change_24h)}" for m in head]
    movers = sorted(liquid, key=lambda m: m.change_24h)
    up = [m for m in reversed(movers) if m.change_24h > 0][:3]
    down = [m for m in movers if m.change_24h < 0][:3]
    if up or down:
        lines.append("")
    if up:
        lines += ["<b>Up</b>  " + " · ".join(f"{tickers.cashtag(m.coin)} {_arrow(m.change_24h)}" for m in up)]
    if down:
        lines += ["<b>Down</b>  " + " · ".join(f"{tickers.cashtag(m.coin)} {_arrow(m.change_24h)}" for m in down)]
    vol = sorted(liquid, key=lambda m: -m.day_volume)[:3]
    total = sum(m.day_volume for m in ms.values())
    lines += ["<b>Top volume</b>  " + " · ".join(tickers.cashtag(m.coin) for m in vol) + f" · ${total / 1e9:.1f}B in all"]
    hot = max(liquid, key=lambda m: m.funding, default=None)
    cold = min(liquid, key=lambda m: m.funding, default=None)
    if hot and cold and (hot.funding > 0.00002 or cold.funding < -0.00002):
        def apr(f: float) -> str:
            return f"{abs(f) * 24 * 365 * 100:.0f}%/yr"
        lines += [f"<b>Funding</b>  {tickers.cashtag(hot.coin)} longs pay {apr(hot.funding)} · {tickers.cashtag(cold.coin)} "
                  + (f"shorts pay {apr(cold.funding)}" if cold.funding < 0 else f"longs pay {apr(cold.funding)}")]
    return "\n".join(lines)


SAFETY = "🔒 Never share a private key, seed phrase or API secret here, not even with me."
SAFETY_SHORT = "🔒 Never share a private key or seed phrase here, not even with me."


def welcome_group(names: list[str], bot_username: str) -> tuple[str, list[list[dict[str, str]]]]:
    """The one short welcome posted in the signal group when people join (the bot can't message anyone privately first)."""
    who = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
    text = (f"👋 Welcome {esc(who)}!\nSignals land here with ENTER / REJECT / AUTO. Tap <b>Start</b> for your private assistant: "
            "paper trading first, nothing trades without your OK.\n\n📜 Please read the group rules: /rules")
    return text, [[{"text": "▶ Start the bot", "url": f"https://t.me/{bot_username}?start=welcome"}]]


def _trader_line(db: Session, m: Member) -> str:
    """For a member who already trades (a held position or AUTO on): one line that keeps their positions, close and pause in
    reach. Everyone else: '' (trading isn't promoted any more, QA 2026-12-08). Reads only: no trading account is created."""
    from sqlalchemy import func

    from app.models.trading import TrAccount, TrPosition
    from app.tradingos.execution import HELD_STATES

    acc = db.scalar(select(TrAccount).where(TrAccount.member_id == m.id))
    if acc is None:
        return ""
    held = int(db.scalar(select(func.count()).select_from(TrPosition).where(TrPosition.account_id == acc.id,
                                                                             TrPosition.status.in_(HELD_STATES))) or 0)
    if not held and not acc.auto_enabled:
        return ""
    bits = ([f"{held} open position{'' if held == 1 else 's'}"] if held else []) + (["AUTO on"] if acc.auto_enabled else [])
    bits += ["NEW TRADES STOPPED"] if acc.paused else []
    return f"<b>Your trades</b>  {' · '.join(bits)}\n/positions · /close · /pause"


def onboarding(db: Session, m: Member | None) -> tuple[str, list[list[dict[str, str]]]]:
    """The private /start. QA 2026-12-08 (owner: hide trading promotion): what the bot does for everyone (market tools,
    Market Battles, the Kiwi Passport), no Hyperliquid pitch and no "tap ENTER on a signal". A member who already trades
    gets one line with their positions, close and pause (those always work)."""
    tools = ("Try: /price BTC · /chart BTC 1h · /signal · /alert BTC 85000\n"
             "⚔️ Market Battles: /predict · /stats · /leaderboard\n/help shows everything.")
    if m is None:
        return (f"👋 <b>Hi! I'm the Price Chat bot</b>, from @thepricechat\n\n{tools}\n\n"
                f"<b>Your Price Chat Passport:</b> link this Telegram to your free Passport for XP and rewards.\n\n{SAFETY_SHORT}",
                [[{"text": "Link my Price Chat Passport", "url": f"{SITE}/passport"}]])
    trades = _trader_line(db, m)
    return ("\n".join([f"👋 <b>Hi {esc(m.username)}!</b> Prices, charts and Market Battles from @thepricechat", "", tools,
                       *(["", trades] if trades else []), "", SAFETY_SHORT]),
            [[{"text": "Open my Price Chat Passport", "url": f"{SITE}/passport"}]])


def _is_main_chat(db: Session, chat_id: int, chat_username: str | None) -> bool:
    main = (signals.settings(db).main_chat or "").strip().lower()
    return bool(main) and (main == str(chat_id) or (bool(chat_username) and main.lstrip("@") == (chat_username or "").lower()))


# Under every command reply (Telegram links the @username itself), with the referral link on the SAME line (bot declutter,
# 2026-12-01: was two lines with two emojis). Owner rules kept: every command reply and photo carries the bot channel and the
# Hyperliquid referral link (bbe7ecb, 2026-11-07); the /signal card carries neither (owner, 2026-11-12: no promotional clutter).
# /start, /help and /connect pitch the referral themselves, so their footer is the channel alone (no second copy of the link).
CHANNEL_FOOTER = "\n\n📢 Signals: @botpricechat"
REF_WORDS = "4% off Hyperliquid fees"


def referral_url(db: Session) -> str | None:
    """The owner's Hyperliquid referral link (Earn settings › referral link), or None."""
    from app.tradingbot.service import settings as earn_settings

    try:
        url = (earn_settings(db).referral_url or "").strip()
    except Exception:  # noqa: BLE001 - a settings read must never block a reply
        return None
    return url if url.startswith("https://") else None


def tracked_url(db: Session, placement: str) -> str | None:
    """The referral link as shown: /api/r/{placement} counts the click, then 302s to referral_url (clicks.py). None when unset."""
    from app.tradingbot.clicks import tracked_url as _tracked

    return _tracked(placement) if referral_url(db) else None


def referral_line(db: Session, placement: str = "footer") -> str:
    """The sign-up line under replies, cards and announcements (Hyperliquid gives referred traders 4% off fees), or ''."""
    url = tracked_url(db, placement)
    return f"🎁 4% off Hyperliquid fees: {url}" if url else ""


def signup_block(db: Session, placement: str = "help") -> str:
    """The sign-up pitch at the top of /start and /help."""
    url = tracked_url(db, placement)
    if not url:
        return ""
    return f"🎁 <b>4% off Hyperliquid fees</b> with our link: {url}\n\n"


def footer(db: Session) -> str:
    """One line: the bot channel, then the Hyperliquid referral link."""
    url = tracked_url(db, "footer")
    return CHANNEL_FOOTER + (f" · {REF_WORDS}: {url}" if url else "")


FC_BOT_LINK = "\n\n🤖 Price Chat bot: @botpricechat"  # "fc" charts: the bot link without the word "signals" (fc never shows them)


def fc_footer(db: Session) -> str:
    """Under an "fc" chart, one line: the Price Chat bot link, then the Hyperliquid referral link."""
    url = tracked_url(db, "footer")
    return FC_BOT_LINK + (f" · {REF_WORDS}: {url}" if url else "")


FC_PICKED = "• {} •"  # the timeframe on show


def fc_buttons(words: list[str], tf: str) -> list[list[dict[str, str]]] | None:
    """The timeframe buttons under an "fc" chart: two rows, the one on show marked. Each press redraws the same chart on
    that timeframe (handle_callback, "fc:<tf>:<words>"). None when the words don't fit Telegram's 64-byte callback data."""
    from app.tradingos.chartcmd import FC_TIMEFRAMES

    words_s = " ".join(words)
    if not words_s or len(f"fc:15m:{words_s}".encode()) > 64:
        return None
    row = [{"text": FC_PICKED.format(t) if t == tf else t, "callback_data": f"fc:{t}:{words_s}"} for t in FC_TIMEFRAMES]
    return [row[:4], row[4:]]


def _fc_showing(message: dict[str, Any]) -> str | None:
    """The timeframe marked on a chart's buttons (what it shows now)."""
    for row in ((message.get("reply_markup") or {}).get("inline_keyboard") or []):
        for b in row:
            if str(b.get("text", "")).startswith("•"):
                return str(b.get("callback_data", "")).split(":")[1] if str(b.get("callback_data", "")).startswith("fc:") else None
    return None


_FC_BUSY: set[tuple[Any, Any]] = set()  # charts being redrawn: a second press waits for the first


async def _fc_callback(db: Session, client: Any, cq: dict[str, Any], uid: int, data: str) -> None:
    """A timeframe button under an "fc" chart: the same message gets the chart on that timeframe (photo, caption and
    buttons replaced in place). Chart only: no readout and no signal, as "fc"."""
    from app.tradingos import chartcmd

    msg = cq.get("message") or {}
    chat_id, mid = (msg.get("chat") or {}).get("id"), msg.get("message_id")
    parts = data.split(":", 2)
    if len(parts) != 3 or parts[1] not in chartcmd.FC_TIMEFRAMES or not parts[2].strip() or chat_id is None or mid is None:
        await _answer(client, cq, uid, "This chart can't be changed. Type fc BTC 15m for a new one.", dm=False)
        return
    tf, words = parts[1], parts[2].split()
    if _fc_showing(msg) == tf:
        await _answer(client, cq, uid, f"Already showing {tf}.", dm=False)
        return
    key = (chat_id, mid)
    if key in _FC_BUSY:
        await _answer(client, cq, uid, "Drawing the chart…", dm=False)
        return
    _FC_BUSY.add(key)
    try:
        md = market.data()
        try:
            req = chartcmd.parse([*words, tf], set((await _md(md.markets))[1]))
            png, caption, _ = await asyncio.to_thread(chartcmd.build_chart_response, db, md, req, venues.client(), signals.settings(db))
        except (chartcmd.ChartUsageError, market.MarketError, venues.NotFound, venues.Ambiguous) as e:
            await _answer(client, cq, uid, f"No {tf} chart right now: {str(e)[:150]}", alert=True, dm=False)
            return
        await client.edit_photo(chat_id, mid, png, caption + fc_footer(db), fc_buttons(words, tf), html=True)
        await _answer(client, cq, uid, f"{tf} chart", dm=False)
    finally:
        _FC_BUSY.discard(key)


# ---------------------------------------------------------------- /chart: the terminal buttons (owner, 2026-12-05)
CHART_PREFIX = "ch:"  # ch:t:<tf>:<words> timeframe · ch:f:<tf>:<words> Full Analysis · ch:a:<tf>:<coin> Set Alert (a WAIT)
# (chat, message) -> (when, timeframe, Full Analysis text): the analysis read with the caption that message shows (a press on a
# message not remembered here, e.g. after a restart, reads the market again)
_CHART_ANALYSIS: dict[tuple[Any, Any], tuple[float, str, str]] = {}
_CHART_ANALYSIS_TTL = 3600.0
_CHART_SENT: dict[tuple[Any, Any, str], float] = {}  # (chat, message, tf) -> when its Full Analysis went out
_CHART_BUSY: set[tuple[Any, Any]] = set()


def reset_chart_state() -> None:
    """Forget remembered Full Analysis texts and presses (tests start clean)."""
    _CHART_ANALYSIS.clear()
    _CHART_SENT.clear()
    _CHART_BUSY.clear()


def _chart_cb(action: str, tf: str, words: str) -> str | None:
    data = f"{CHART_PREFIX}{action}:{tf}:{words}"
    return data if words and len(data.encode()) <= 64 else None


def chart_buttons(words: list[str], tf: str, listing: Any, r: Any, trade_url: str | None) -> list[list[dict[str, str]]] | None:
    """Under a /chart: 15m / 1h / 4h / 1d (the one on show marked; a press redraws this same message), then Full Analysis and
    Set Alert, then Trade (a URL button: the tracked Hyperliquid sign-up link, never a raw link in the text). Set Alert reuses
    the alert flows: an active setup's entry-zone alert (alerts.button), else a message when this market turns into a valid
    LONG or SHORT setup (signalcard.setup_alert, as /signal's Alert Me). Hyperliquid perps only, like every alert; Trade too.
    Every callback fits Telegram's 64 bytes; a button that wouldn't is left out."""
    from app.tradingos.chartcmd import CHART_TIMEFRAMES

    words_s = " ".join(words)
    rows: list[list[dict[str, str]]] = []
    tfs = [{"text": FC_PICKED.format(t) if t == tf else t, "callback_data": cb} for t in CHART_TIMEFRAMES if (cb := _chart_cb("t", t, words_s))]
    if len(tfs) == len(CHART_TIMEFRAMES):
        rows.append(tfs)
    row2: list[dict[str, str]] = []
    full = _chart_cb("f", tf, words_s)
    if full:
        row2.append({"text": "📊 Full Analysis", "callback_data": full})
    hl = listing is not None and getattr(listing, "venue", "") == "hyperliquid"
    if hl and r is not None:
        alert = None
        if r.active and r.plan is not None and ":" not in listing.symbol:  # (alerts.parse_button splits on ":")
            got = alerts.button(listing.symbol, r.plan, tf)
            alert = got[0][0]["callback_data"] if got else None
        else:
            alert = _chart_cb("a", tf, listing.symbol)
        if alert:
            row2.append({"text": "🔔 Set Alert", "callback_data": alert})
    if row2:
        rows.append(row2)
    if hl and trade_url:
        rows.append([{"text": "⚡ Trade on Hyperliquid", "url": trade_url}])
    return rows or None


def _chart_showing(message: dict[str, Any]) -> str | None:
    for row in ((message.get("reply_markup") or {}).get("inline_keyboard") or []):
        for b in row:
            data = str(b.get("callback_data", ""))
            if str(b.get("text", "")).startswith("•") and data.startswith(CHART_PREFIX + "t:"):
                return data.split(":")[2]
    return None


def _remember_analysis(chat_id: Any, mid: Any, tf: str, details: str | None) -> None:
    if not details or chat_id is None or mid is None:
        return
    now = time.monotonic()
    _CHART_ANALYSIS[(str(chat_id), mid)] = (now, tf, details)
    if len(_CHART_ANALYSIS) > 500:
        for k in [k for k, (t, _, _) in _CHART_ANALYSIS.items() if now - t > _CHART_ANALYSIS_TTL] or list(_CHART_ANALYSIS)[:250]:
            _CHART_ANALYSIS.pop(k, None)


async def _chart_build(db: Session, md: Any, args: list[str]) -> tuple[Any, bytes, str, str | None, dict[str, Any]]:
    from app.tradingos import chartcmd

    req = chartcmd.parse(args, set((await _md(md.markets))[1]))
    meta: dict[str, Any] = {}
    png, caption, details = await asyncio.to_thread(chartcmd.build_full, db, md, req, venues.client(), signals.settings(db), False, meta)
    return req, png, caption, details, meta


async def _chart_callback(db: Session, client: Any, cq: dict[str, Any], uid: int, data: str) -> None:
    """A /chart button. Timeframe: the same message is edited in place (picture, caption and buttons: editMessageMedia).
    Full Analysis: the detailed reasoning as a reply to the chart (a photo caption can't hold it). Set Alert on a WAIT: a
    message when the market becomes a valid setup (signalcard.setup_alert)."""
    from app.tradingos import chartcmd

    msg = cq.get("message") or {}
    chat_id, mid = (msg.get("chat") or {}).get("id"), msg.get("message_id")
    parts = data.split(":", 3)
    if len(parts) != 4 or parts[1] not in ("t", "f", "a") or parts[2] not in market.INTERVALS or not parts[3].strip() or chat_id is None or mid is None:
        await _answer(client, cq, uid, "This chart can't be changed. Type /chart BTC 1h for a new one.", dm=False)
        return
    action, tf, words = parts[1], parts[2], parts[3].split()
    if action == "a":
        from app.tradingos import signalcard, tickers

        md = market.data()
        try:
            listing = await asyncio.to_thread(venues.resolve, tickers.symbol_args(words[:1])[0], md, venues.client())
        except (market.MarketError, venues.NotFound, venues.Ambiguous, TypeError):
            await _answer(client, cq, uid, "Couldn't read the market right now. Try again in a moment.", dm=False)
            return
        await signalcard.setup_alert(db, client, cq, uid, listing.symbol, listing.tag, tf, float(listing.price or 0))
        return
    if action == "f":
        key = (chat_id, mid, tf)
        if time.monotonic() - _CHART_SENT.get(key, -1e9) < 60:
            await _answer(client, cq, uid, "The full analysis is just above.", dm=False)
            return
        hit = _CHART_ANALYSIS.get((str(chat_id), mid))
        details = hit[2] if hit and hit[1] == tf and time.monotonic() - hit[0] <= _CHART_ANALYSIS_TTL else None
        if details is None:  # not built here recently (a restart): read the market again
            try:
                _, _, _, details, _ = await _chart_build(db, market.data(), [*words, tf])
            except (chartcmd.ChartUsageError, market.MarketError, venues.NotFound, venues.Ambiguous) as e:
                await _answer(client, cq, uid, f"No analysis right now: {str(e)[:150]}", alert=True, dm=False)
                return
            _remember_analysis(chat_id, mid, tf, details)
        _CHART_SENT[key] = time.monotonic()
        if len(_CHART_SENT) > 2000:
            for k in sorted(_CHART_SENT, key=_CHART_SENT.get)[:1000]:  # type: ignore[arg-type]
                _CHART_SENT.pop(k, None)
        await client.send_message(chat_id, details or "No analysis available.", reply_to=mid, html=True)
        await _answer(client, cq, uid, "", dm=False)
        return
    if _chart_showing(msg) == tf:
        await _answer(client, cq, uid, f"Already showing {tf}.", dm=False)
        return
    key2 = (chat_id, mid)
    if key2 in _CHART_BUSY:
        await _answer(client, cq, uid, "Drawing the chart…", dm=False)
        return
    _CHART_BUSY.add(key2)
    try:
        try:
            req, png, caption, details, meta = await _chart_build(db, market.data(), [*words, tf])
        except (chartcmd.ChartUsageError, market.MarketError, venues.NotFound, venues.Ambiguous) as e:
            await _answer(client, cq, uid, f"No {tf} chart right now: {str(e)[:150]}", alert=True, dm=False)
            return
        buttons = chart_buttons(words, tf, meta.get("listing"), meta.get("readout"), tracked_url(db, "chart"))
        await client.edit_photo(chat_id, mid, png, caption, buttons, html=True)
        _remember_analysis(chat_id, mid, tf, details)
        await _answer(client, cq, uid, f"{tf} chart", dm=False)
    finally:
        _CHART_BUSY.discard(key2)


def with_referral(db: Session, text: str, placement: str = "footer") -> str:
    ref = referral_line(db, placement)
    return f"{text}\n{ref}" if ref else text


class _ReplyTo:
    """A group trading command's client: everything it posts in that group replies to the member's own command, so a trade
    button under it can tell whose it is (_not_yours)."""

    def __init__(self, client: Any, chat_id: int, reply_to: int) -> None:
        self._c, self._chat, self._reply = client, chat_id, reply_to

    def __getattr__(self, name: str) -> Any:
        return getattr(self._c, name)

    async def send_message(self, chat_id: Any, text: str, *args: Any, **kw: Any) -> Any:
        if str(chat_id) == str(self._chat) and len(args) < 3 and kw.get("reply_to") is None:
            kw["reply_to"] = self._reply
        return await self._c.send_message(chat_id, text, *args, **kw)


def _not_yours(cq: dict[str, Any], uid: int) -> bool:
    """A trade button pressed in a group by someone other than the member it was made for. Buttons act on the PRESSER's
    account, so without this another member pressing "Close all" would close their own positions. Fails closed: a group
    button with no known owner works for nobody."""
    msg = cq.get("message") or {}
    if (msg.get("chat") or {}).get("type", "private") == "private":
        return False
    owner = ((msg.get("reply_to_message") or {}).get("from") or {}).get("id")
    return owner is None or int(owner) != int(uid)


class _Footed:
    """The Telegram client for one command: every message and photo caption it sends ends with the footer (bot channel +
    referral link) when it fits Telegram's limit, else it goes without. HTML is never sliced mid-line (a cut tag or entity
    makes Telegram refuse the whole message)."""

    def __init__(self, client: Any, foot: str = CHANNEL_FOOTER) -> None:
        self._c = client
        self._foot = foot

    def __getattr__(self, name: str) -> Any:
        return getattr(self._c, name)

    def _footed(self, text: str, limit: int) -> str:
        if _u16(text + self._foot) <= limit:  # raw HTML is never shorter than what Telegram counts
            return text + self._foot
        return _whole_lines(text, limit)

    async def send_message(self, chat_id: int | str, text: str, *a: Any, **kw: Any) -> Any:
        return await self._c.send_message(chat_id, self._footed(text, 4096), *a, **kw)

    async def send_photo(self, chat_id: int | str, png: bytes, caption: str, *a: Any, **kw: Any) -> Any:
        if not self._foot.strip() or _u16(caption + self._foot) <= 1024:
            return await self._c.send_photo(chat_id, png, caption + self._foot, *a, **kw)
        # a full caption: the bot channel and referral links follow as their own message, so a reply never goes without them
        out = await self._c.send_photo(chat_id, png, _whole_lines(caption, 1024), *a, **kw)
        await self._c.send_message(chat_id, self._foot.strip(), html=True)
        return out


def _u16(s: str) -> int:
    """Telegram's length: UTF-16 code units (an emoji is two)."""
    return len(s.encode("utf-16-le")) // 2


def _whole_lines(text: str, limit: int) -> str:
    """Over the limit: keep whole lines only (tags never span a line here); a single overlong line goes as is."""
    cut = len(text)
    while _u16(text[:cut]) > limit:
        cut = text.rfind("\n", 0, cut)
        if cut <= 0:
            return text
    return text[:cut]


async def handle_command(db: Session, client: Any, chat_id: int, user_id: int, text: str, group: bool = False, reply_to: int | None = None,
                         chat_username: str | None = None, author: str | None = None, throttle: bool = False) -> None:
    """Every Telegram command runs inside tgtrade.telegram_surface: with Telegram mainnet execution off (the default) or the
    emergency stop on, nothing reached from here can sign a mainnet action (exchange.guard_signed is the backstop)."""
    from app.tradingos import tgtrade

    with tgtrade.telegram_surface(db):
        await _handle_command(db, client, chat_id, user_id, text, group, reply_to, chat_username, author, throttle)


async def _handle_command(db: Session, client: Any, chat_id: int, user_id: int, text: str, group: bool = False, reply_to: int | None = None,
                          chat_username: str | None = None, author: str | None = None, throttle: bool = False) -> None:
    raw = client
    parts0 = text.strip().split()
    pitched = parts0 and parts0[0].split("@")[0].lower() in ("/start", "/help", "/connect")  # the channel alone under these (no referral link: 2026-12-08)
    client = _Footed(client, CHANNEL_FOOTER if pitched else footer(db))
    db.commit()  # (a first run creates settings rows): no write transaction waits on Telegram or an exchange below
    parts = text.strip().split()
    cmd = parts[0].split("@")[0].lower()
    if cmd in ANALYZE:  # "/analyze btc" (owner, 2026-12-27): the AI committee's summary, the same as "/committee btc"
        cmd, parts = "/committee", ["/committee", *parts[1:]]
    if cmd in ("/long", "/short", "/buy", "/sell") and len(parts) > 1:  # "/long btc 20x" = "/open btc long 20x"
        parts = ["/open", parts[1], "long" if cmd in ("/long", "/buy") else "short", *parts[2:]]
        cmd = "/open"
    # market commands keep the words as typed (a Solana contract address is case-sensitive); the parsers ignore case
    args = parts[1:] if cmd in MARKET_ARGS else [p.upper() for p in parts[1:]]
    brief = cmd == "/fc"  # "fc sui": the chart and its read, no signal (that's /signal sui)
    if cmd == "/fc":  # "fc bitcoin": another price bot's habit, answered with our 4h chart (any /chart option still works)
        from app.tradingos.chartcmd import _timeframe

        cmd, args = "/chart", (args + ([] if any(_timeframe(a.lower()) for a in args[1:]) else ["4h"]) if args else [])
    if throttle and cmd in THROTTLED and await _throttled(raw, chat_id, user_id, reply_to):
        return
    if throttle and cmd in TRADE_LIMITED and await _trade_limited(raw, chat_id, user_id):
        return
    if cmd == "/services" or (cmd == "/start" and not group and len(parts) > 1 and parts[1].lower().startswith("services")):
        from app.kiwi import registry as kiwi_registry  # Kiwi Services (app/kiwi/tg.py, KIWI_SERVICES_MODE)
        from app.kiwi import tg as kiwi_tg

        src = "command" if cmd == "/services" else kiwi_tg.parse_start(parts[1])
        if src is not None:
            if group:
                if kiwi_registry.mode() == "live":
                    await kiwi_tg.group_reply(db, raw, chat_id, reply_to)
                    return
            elif kiwi_registry.open_for(db, user_id):
                await kiwi_tg.open_menu(db, raw, chat_id, user_id, src)
                return
            elif cmd == "/services" and kiwi_registry.mode() != "off":  # in the menu for everyone, open to the preview only
                from app.vpn import tg as vpn_tg

                vpn_line = " Vortex VPN is open already: /vpn" if vpn_tg.open_for(db, user_id) else ""
                await raw.send_message(chat_id, "🌀 <b>Vortex AI Services</b> are opening soon for Price Chat members." + vpn_line, html=True)
                return
    if cmd == "/vpn" or (cmd == "/start" and not group and len(parts) > 1):  # Kiwi VPN in the bot (app/vpn/tg.py, VPN_TELEGRAM_MODE)
        from app.vpn import tg as vpn_tg

        src = "command" if cmd == "/vpn" else vpn_tg.parse_start(parts[1])
        if src is not None:
            if group:
                if vpn_tg.mode() == "live":
                    await vpn_tg.group_reply(db, raw, chat_id, reply_to)
                    return
            elif vpn_tg.open_for(db, user_id):
                await vpn_tg.open_dashboard(db, raw, chat_id, user_id, src)
                return
    if cmd == "/start" and not group and len(parts) > 1 and (sym := start_ticker(parts[1])):
        # a news post's "🔎 $CRCL in the bot" button (t.me/<bot>?start=tk_CRCL, owner 2026-12-22: engagement): the ticker's own menu
        if await _ticker_menu(client, chat_id, "/" + sym, group, reply_to, db, user_id):
            return
    if cmd not in PUBLIC | PRIVATE and len(parts) == 1 and await _ticker_menu(client, chat_id, parts[0], group, reply_to, db, user_id):
        return
    if cmd not in PUBLIC | PRIVATE:
        if not group:  # in groups an unknown command is usually another bot's: stay quiet
            await client.send_message(chat_id, f"🤔 I don't know {esc(cmd)} yet. /help lists what I do.", html=True)
        return
    if group and cmd in ("/help", "/rules", "/start") and len(parts) == 1:
        # QA 2026-12-08: /help and /rules sent 16 times gave 16 long replies. In a group each answers at most once a minute
        # per chat (the listener's calls only: throttle=True); a repeat inside the minute is ignored, the first is still above.
        if throttle and _repeat_in_chat(chat_id, "/rules" if cmd == "/rules" else "/help"):
            return
        game = game_group(db, chat_id, chat_username)
        if game:  # GUMMY's and BAKED's own groups: their own short help, the rules, and no Price Chat footer or trading link
            from app.telegram.moderation import RULES_TEXT

            out = RULES_TEXT.replace("Price Chat group rules", "Group rules") if cmd == "/rules" else HELP_GAME[game]
            await raw.send_message(chat_id, out, html=True, reply_to=reply_to)
            return
    if cmd == "/start" and not group:  # the private welcome: what the bot does, and an existing trader's own positions line
        starter = member_for(db, user_id)
        if starter is not None:
            from app.tradingbot.service import bot_started

            try:
                bot_started(db, starter)  # the website's Telegram step turns done on its own
            except Exception:  # noqa: BLE001 - never blocks the welcome
                db.rollback()
        text_, btns = onboarding(db, starter)  # no Hyperliquid pitch or sign-up button any more (owner, 2026-12-08)
        from app.vpn import tg as vpn_tg

        from app.kiwi import registry as kiwi_registry

        kiwi_row = []
        if vpn_tg.open_for(db, user_id):  # Kiwi VPN, once it's open (VPN_TELEGRAM_MODE)
            kiwi_row.append({"text": "🛡️ Get VPN", "callback_data": "vpn:open:menu"})
        if kiwi_registry.open_for(db, user_id):  # Kiwi Services, once open (KIWI_SERVICES_MODE)
            kiwi_row.append({"text": "🌀 Vortex AI Services", "callback_data": "svc:menu"})
        if kiwi_row:
            btns = [*btns, kiwi_row]
        await client.send_message(chat_id, text_, btns, html=True)
        return
    committee = cmd in COMMITTEE or (cmd == "/risk" and len(parts) > 1)  # "/risk BTC": the committee; "/risk": your limits
    if group and cmd == "/enter":  # replying to a signal in the group: the preview goes to the member privately, nothing private here
        await _enter_from_group(db, client, chat_id, user_id, args, reply_to)
        return
    if group and cmd in PRIVATE and cmd not in GROUP_TRADING and not committee:
        from app.telegram.ingestion import get_bot_state

        name = get_bot_state(db).bot_username or "cryptopricechatbot"
        what = "Alerts are set" if cmd in alerts.COMMANDS else "Account commands work"
        await client.send_message(chat_id, f"{what} privately: t.me/{name}", reply_to=reply_to)
        return
    if cmd == "/help" and len(parts) > 1 and parts[1].lower() in ("trading", "trade", "bot"):  # the trading commands (still answered, not advertised)
        await client.send_message(chat_id, HELP_TRADING, html=True, reply_to=reply_to)
        return
    if cmd == "/help" and len(parts) > 1 and await _trade_check(db, client, chat_id, user_id, text, reply_to):
        return
    s = signals.settings(db)
    db.commit()
    bot_chat = (s.publish_chat or "").strip()
    redirect = (group and cmd in HEAVY and s.chart_routing == "bot_chat" and _is_main_chat(db, chat_id, chat_username)
                and bot_chat.lower() not in ("", str(chat_id), "@" + (chat_username or "").lower()))
    try:
        if cmd in ("/idea", "/ideas"):
            reply = await _idea_command(db, chat_id, user_id, cmd, parts[1:], author)
        elif committee:  # market research for anyone, groups too (the words keep their case: contract addresses)
            from app.tradingos import committeecmd

            reply = await committeecmd.command(db, client, chat_id, user_id, cmd, parts[1:], reply_to, chat_username, footer(db))
        elif cmd == "/vpn":  # device names keep the case they were typed in
            reply = await vpn_command(db, client, chat_id, user_id, parts[1:])
        elif redirect:  # the chart goes to Bot Chat; the main chat gets one short line pointing there
            reply = await _command(db, client, bot_chat, user_id, cmd, args, None, brief=brief)
            if reply is None:
                reply = f"📊 Posted in Bot Chat to keep this chat readable: t.me/{esc(bot_chat.lstrip('@'))}"
        else:
            if group and cmd in GROUP_TRADING and reply_to:
                client = _ReplyTo(client, chat_id, reply_to)
            reply = await _command(db, client, chat_id, user_id, cmd, args, reply_to, brief=brief)
    except market.MarketError as e:
        reply = f"Couldn't read the market data right now: {esc(str(e))}"
    except venues.Ambiguous as e:
        reply = venues.ambiguity_text(e)
    except venues.NotFound as e:
        reply = esc(str(e))
    except Exception:  # noqa: BLE001 - a command must never break the ingestion loop
        logger.exception("bot command %s failed", cmd)
        reply = "Something went wrong on my side. Try again in a moment."
    if reply:
        await client.send_message(chat_id, reply, html=True, reply_to=reply_to)
    logger.info("Bot answered %s in %s chat %s", "fc" if brief else cmd, "a group" if group else "a private", chat_id if group else "-")


HELP_GAP_SECONDS = 60
_HELP_SHOWN: dict[tuple[int, str], float] = {}  # (chat, "/help" or "/rules") -> when it was last answered there (monotonic)


def _repeat_in_chat(chat_id: int, what: str, now: float | None = None) -> bool:
    """True when `what` (/help or /rules) was already answered in this chat less than HELP_GAP_SECONDS ago."""
    now = time.monotonic() if now is None else now
    key = (int(chat_id), what)
    if now - _HELP_SHOWN.get(key, float("-inf")) < HELP_GAP_SECONDS:
        logger.info("Repeated %s in a group ignored (once per %ss per chat)", what, HELP_GAP_SECONDS)
        return True
    if len(_HELP_SHOWN) > 1_000:  # bounded: forgetting only means one more answer
        _HELP_SHOWN.clear()
    _HELP_SHOWN[key] = now
    return False


def game_group(db: Session, chat_id: int | str, chat_username: str | None = None) -> str | None:
    """'gummy' or 'baked' when this chat is GUMMY's or BAKED's own group: GUMMY_LIFE_CHAT / BAKED_LIFE_CHAT (an @username or an
    id), or the chat his game message lives in. None anywhere else. GUMMY without a chat of his own lives in the Price Chat
    group, which stays Price Chat's (its help, its menu)."""
    from app.config.settings import get_settings
    from app.gummy_game import characters
    from app.models.exchange import ExSetting

    s = get_settings()
    uname = (chat_username or "").lstrip("@").lower()
    for c in characters.ALL.values():
        conf = str(getattr(s, f"{c.key}_life_chat", "") or "").strip()
        if not conf:
            continue
        if conf == str(chat_id) or (uname and conf.lstrip("@").lower() == uname):
            return c.key
        row = db.get(ExSetting, c.state_key)
        if row is not None and ((row.value or {}).get("msg") or {}).get("chat") == chat_id:
            return c.key
    return None


async def _throttled(client: Any, chat_id: int, user_id: int, reply_to: int | None) -> bool:
    """TG-3: True when this user's heavy command is over the limit (they get one polite line the first time, then nothing)."""
    from app.security.rate_limit import LIMITS

    if LIMITS["tg_heavy"].hit(f"tg:{user_id}") is None:
        _THROTTLE_WARNED.discard(user_id)
        return False
    logger.info("Heavy bot command throttled (user over %ss)", THROTTLE_SECONDS)
    if user_id in _THROTTLE_WARNED:
        return True
    if len(_THROTTLE_WARNED) > 10_000:  # bounded: forgetting only means someone may get the line once more
        _THROTTLE_WARNED.clear()
    _THROTTLE_WARNED.add(user_id)
    try:
        await client.send_message(chat_id, THROTTLE_TEXT.format(THROTTLE_SECONDS), reply_to=reply_to)
    except Exception as exc:  # noqa: BLE001 - the command is refused either way
        logger.warning("Throttle notice not sent (%s)", type(exc).__name__)
    return True


TRADE_LIMIT_TEXT = "⏳ Too many trading requests in a row. Nothing was sent: wait a few seconds and try again."


async def _trade_limited(client: Any, chat_id: int, user_id: int) -> bool:
    """Per-user limit on trading commands (rate_limit "tg_trade"): a burst of a few, then one every couple of seconds. Each
    reads Hyperliquid (whose REST weight limit is per IP, shared by the whole app), so one member can't drain it for everyone."""
    from app.security.rate_limit import LIMITS

    if LIMITS["tg_trade"].hit(f"tg:{user_id}") is None:
        return False
    logger.info("Trading command rate-limited")
    try:
        await client.send_message(chat_id, TRADE_LIMIT_TEXT)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Rate-limit notice not sent (%s)", type(exc).__name__)
    return True


async def fc_button_throttled(client: Any, cq: dict[str, Any]) -> bool:
    """TG-3: an "fc" timeframe button pressed too often by one user (each press redraws a chart). Over the limit the press
    gets a short toast (every button press must be answered anyway) and nothing is drawn."""
    from app.security.rate_limit import LIMITS

    uid = int((cq.get("from") or {}).get("id") or 0)
    if not uid or LIMITS["tg_fc_button"].hit(f"tg:{uid}") is None:
        return False
    await _answer(client, cq, uid, "One moment: wait a few seconds before the next timeframe.", dm=False)
    return True


async def _trade_check(db: Session, client: Any, chat_id: int, user_id: int, text: str, reply_to: int | None) -> bool:
    """'/help <trade>': Vortex's risk check (assist.py), groups and private chats. False when it's switched off (then /help
    answers as always)."""
    from app.tradingos import assist

    if not assist.config(db)["enabled"]:
        return False
    try:
        reply = await assist.start(db, client, chat_id, user_id, text, reply_to)
    except market.MarketError as e:
        db.rollback()
        reply = f"Couldn't read the market data right now: {esc(str(e))}"
    except Exception:  # noqa: BLE001 - a command must never break the ingestion loop
        logger.exception("trade check failed")
        db.rollback()
        reply = "Something went wrong, try again in a moment."
    if reply:
        await client.send_message(chat_id, reply, html=True, reply_to=reply_to)
    return True


async def _command(db: Session, client: Any, chat_id: int, user_id: int, cmd: str, args: list[str], reply_to: int | None = None,
                   brief: bool = False) -> str | None:
    md = market.data()
    m = member_for(db, user_id)
    if cmd in ("/start", "/help"):  # no Hyperliquid pitch at the top any more (owner, 2026-12-08: trading isn't promoted)
        return HELP
    if cmd == "/rules":  # the group rules (app/telegram/moderation.py), for anyone, groups too
        from app.telegram.moderation import RULES_TEXT

        return RULES_TEXT
    if cmd == "/market":  # one perp's numbers, for anyone, groups too (tgtrade.py)
        from app.tradingos import tgtrade

        return await _md(tgtrade.market_text, args[0].lstrip("$")) if args else "Usage: /market BTC"
    if cmd == "/markets":
        if args and args[0] in ("WEEKLY", "WEEK", "7D"):
            from app.tradingos import weekly

            return await asyncio.to_thread(weekly.build, md, db)
        if args:
            return "Try: /markets (today) or /markets weekly (the last 7 days)"
        return await _md(markets_digest, md)
    if cmd == "/price":
        sym, _ = tickers.symbol_args(args)
        if sym is None:
            return "Try: /price BTC · /price $BTCUSDT · /price $KAS bybit"
        words = {w.lower() for w in (*tickers.VENUE_WORDS, *tickers.KIND_WORDS)}
        coins = [a for a in args if tickers.parse_symbol(a) is not None and a.lower() not in words]
        if len(coins) > 1 and len(coins) == len(args):  # "/price btc eth sol": one line each (up to 8), resolved together
            async def line(word: str) -> str:
                one, _ = tickers.symbol_args([word])
                try:
                    return _price_line(await _md(venues.resolve, one, md, venues.client()))
                except (venues.NotFound, venues.Ambiguous):
                    return f"<b>{esc(word.upper().lstrip('$'))}</b>  not found"
            return "\n".join(await asyncio.gather(*(line(w) for w in coins[:8])))
        x = await _md(venues.resolve, sym, md, venues.client())
        return _price_line(x)  # just the price and the 24h move
    if cmd == "/indicator":
        return await _indicator(md, args)
    if cmd == "/chart":
        return await _chart(db, client, chat_id, md, args, reply_to, brief=brief)
    if cmd == "/ta":
        return await _ta(client, chat_id, md, args, reply_to)
    if cmd == "/cool":  # the Deep Dive (coolcmd.py): owner-only while it is tested
        from app.tradingos import coolcmd

        return await coolcmd.command(db, client, chat_id, user_id, args)
    if cmd in ("/insider", "/filings"):  # SEC EDGAR (edgarcmd.py, owner 2026-12-22)
        return await _edgar(cmd, args, client, chat_id)
    if cmd in ("/kiwi", "/passport"):  # the member's Kiwi Passport; with GUMMY Welcome on, the welcome reward card or its status
        from app.config.settings import get_settings
        from app.members import gummy_welcome

        await gummy_welcome.send_kiwi(db, client, get_settings(), chat_id, user_id, cmd.lstrip("/"), reply_to)
        return None
    if cmd == "/scan":
        return await _scan(db, md, args)
    if cmd == "/signals":
        open_ = db.scalars(select(TsSignal).where(TsSignal.status.in_(signals.OPEN), TsSignal.published_at.is_not(None))
                           .order_by(TsSignal.number.desc()).limit(5)).all()
        if not open_:
            return "No open signals right now. They only go out when every rule passes.\n/signal shows the best setup now."
        return "\n\n".join(esc(signals.card(x)) for x in open_)
    if cmd == "/record":  # the /signal track record (record.py): public, no user data
        from app.tradingos import record, signalcard

        if args and args[0].upper() == "IDEAS":  # the earlier plan ideas (before cards), by family
            return record.record_table(db)
        return signalcard.record_text(db)
    if cmd == "/connect":
        join = tracked_url(db, "start")
        return ("<b>Connect Hyperliquid</b> · 2 minutes\n"
                + (f"0. New to Hyperliquid? Sign up with our link (4% off fees; trading here needs it): {join}\n" if join else "")
                + f"1. {SITE}/earn → <b>Connect Hyperliquid API</b>\n"
                "2. On Hyperliquid › API, create an API wallet and authorize it\n"
                "3. Paste its key on the website. You stay in PAPER until you go live.\n\n" + SAFETY_SHORT)
    if cmd == "/signal":  # market analysis only (no account data), so it's answered for anyone, in groups too
        from app.tradingos.chartcmd import _timeframe

        st = signals.settings(db)
        tf = next((_timeframe(a.lower()) for a in args if _is_tf(a)), None) or st.timeframe
        coin_args = [a for a in args if not _is_tf(a)]
        if not coin_args:  # no coin: the most promising setup across the most traded markets
            return await _best_signal(db, client, chat_id, reply_to, md, tf)
        sym, _ = tickers.symbol_args(coin_args)
        if sym is None:
            return "Try: /signal (the best setup now) · /signal DOGE · /signal $DOGE 1h"
        listing = await _md(venues.resolve, sym, md, venues.client())
        # the card (signalcard.py): the full rules where they run (Hyperliquid perps); elsewhere a chart read, WAIT, never a made-up plan.
        # Sent without the channel/referral footer: the card is the whole message.
        from app.tradingos import signalcard

        card, _ = await signalcard.build(db, md, listing, tf, _chat_type(chat_id))
        await signalcard.send(db, getattr(client, "_c", client), chat_id, card, reply_to)
        return None
    if cmd in alerts.COMMANDS:  # per Telegram user: no Passport needed
        return await alerts.command(db, user_id, cmd, args, md)
    # ---- the private trading service: a linked Kiwi Passport at the required rank
    if m is None:
        return f"Link your Price Chat Passport first: {SITE}/passport → Connect Telegram."
    if cmd == "/status":
        from app.tradingbot.service import rank_info, settings as earn_settings, wallet_of

        rk = rank_info(db, m, earn_settings(db))
        w = wallet_of(db, m)
        acc_ = _acc(db, m)
        return "\n".join([f"<b>{esc(m.username)}</b> · Price Chat Rank {rk['current']['level']} {esc(rk['current']['name'])}"
                          + ("" if rk["ok"] else f" (trading needs Rank {rk['required']['level']})"),
                          f"Mode {acc_.mode} · wallet {'connected' if w else 'not connected (/connect)'}"
                          + (" · NEW TRADES STOPPED" if acc_.paused else "")])
    if not has_access(db, m):
        return f"The trading service opens at Price Chat Rank {_min_rank(db)}. Level up on {SITE}/passport."
    from app.tradingos import tgtrade

    if cmd in tgtrade.COMMANDS:  # /open, /enter, /closeall, /sl, /tp, /orders, /cancel, /balance, /settings
        return await tgtrade.command(db, client, chat_id, m, cmd, args)
    if cmd in ("/positions", "/pnl"):
        from app.tradingbot.service import wallet_of

        w = wallet_of(db, m)
        acc_ = _acc(db, m)
        if cmd == "/positions":
            if w is None:
                return await _md(tgtrade.bot_positions_text, db, acc_)
            # the bot's positions and the member's own Hyperliquid account (mainnet) are read at the same time (speed, 2026-12-01)
            first, acc = await asyncio.gather(_md(tgtrade.bot_positions_text, db, acc_), _md(md.positions, w.address))
            rows = [f"<b>{esc(p['coin'])}</b> {p['side']} {abs(p['size'])} @ {market.fmt_price(p['entry'])} · uPnL {usd(p['pnl'])}"
                    + (f" · liq {market.fmt_price(p['liq'])}" if p["liq"] else "") for p in acc["positions"]]
            return first + f"\n\n<b>Your Hyperliquid account</b> · equity ${acc['equity']:,.2f}\n" + ("\n".join(rows) if rows else "No open positions.")
        from app.tradingos import execution

        res = execution.results(db, acc_)[acc_.mode]
        out = [f"<b>Bot results · {acc_.mode}</b>: {res['trades']} closed · net {usd(res['net'])} · fees ${res['fees']:,.2f}"
               + (f" · win rate {res['win_rate']}%" if res["win_rate"] is not None else "")]
        if w is not None:
            from app.tradingbot.hyperliquid import InfoClient, pnl_summary

            pn = pnl_summary(await _md(InfoClient().portfolio, w.address))
            out.append("<b>Your Hyperliquid P&amp;L</b>  " + (" · ".join(f"{k} {usd(v['pnl'])}" for k, v in pn.items()) if pn else "no history yet"))
        return "\n".join(out)
    return await _trading_command(db, client, chat_id, m, cmd, args)


async def vpn_command(db: Session, client: Any, chat_id: int, user_id: int, words: list[str]) -> str | None:
    """/vpn in the member's private chat while VPN_TELEGRAM_MODE is off (or for anyone outside the preview): their Kiwi VPN
    devices as text. `/vpn add <name> [server]` sends a one-time setup link (app/vpn/setup.py): the config, with its private
    key, is made on that page and never sent in Telegram (owner, 2026-12-17). `/vpn delete <id>` removes one."""
    from app.security.rate_limit import LIMITS
    from app.vpn import service as vpn

    if int(chat_id) != int(user_id):  # never in a group, even if a caller forgets to check
        return "Account commands work privately."
    m = member_for(db, user_id)
    if m is None:
        return f"Link your Price Chat Passport first: {SITE}/passport → Connect Telegram."
    view = await asyncio.to_thread(vpn.overview, db, m)
    sub = words[0].lower() if words else ""
    if sub in ("add", "new", "create"):
        if not view["eligible"]:
            return esc(view["reason"] or "Vortex VPN isn't available.")
        rest = words[1:]
        online = [s for s in view["servers"] if s["online"]]
        server = None
        if len(rest) > 1:  # "/vpn add laptop frankfurt" or "/vpn add laptop 2": the last word picks the server
            key = rest[-1].lower().lstrip("#")
            server = next((s for s in view["servers"] if key in (str(s["id"]), s["name"].lower(), s["region"].lower(),
                                                                   s["country_code"].lower())), None)
            if server is not None:
                rest = rest[:-1]
        if server is None:
            if not online:
                return "No Vortex VPN server is online right now. Try again later."
            server = next((s for s in online if s.get("recommended")), None) or min(online, key=lambda s: (s["load"], s["id"]))
        from app.vpn import setup as vpn_setup

        name = " ".join(rest) or "phone"
        platform = "ios" if any(w in name.lower() for w in ("iphone", "ipad", "ios")) else "android"
        try:
            name = vpn.clean_name(name)
            await asyncio.to_thread(vpn.device_precheck, db, m, name, server["id"])  # refused before the rate limit (audit M1)
        except vpn.VpnError as e:
            return esc(str(e))
        if LIMITS["vpn_setup_link"].hit(str(user_id)) is not None:
            return "Too many setup links. Please wait a few minutes."
        url, row = vpn_setup.create(db, vpn.account_of(db, m), platform, server["id"], name=name)
        db.commit()
        await client.send_message(chat_id, (f"🛡️ <b>{esc(row.device_name)}</b> · {esc(server['name'])}\nOpen this link on the device, press "
                                            "🔐 Get my config and import it in the WireGuard app. It works once, for 15 minutes. "
                                            "No config or key is ever sent here."),
                                  [[{"text": "🔐 Get my config", "url": url}]], html=True)
        return None
    if sub in ("delete", "remove", "del"):
        if len(words) < 2 or not words[1].lstrip("#").isdigit():
            return "Usage: /vpn delete 3 (the number from /vpn)"
        try:
            await asyncio.to_thread(vpn.delete_device, db, m, int(words[1].lstrip("#")))
        except vpn.VpnError as e:
            return esc(str(e))
        return "Device deleted."
    lines = ["🛡 <b>Vortex VPN</b>"]
    if not view["eligible"]:
        lines.append(esc(view["reason"] or "Vortex VPN isn't available."))
    names = {s["id"]: s["name"] for s in view["servers"]}
    for d in view["devices"]:
        seen = d["last_handshake"][:16].replace("T", " ") + " UTC" if d["last_handshake"] else "never connected"
        lines.append(f"#{d['id']} <b>{esc(d['name'])}</b> · {esc(names.get(d['server_id'], '?'))} · {seen}")
    if view["eligible"]:
        if not view["devices"]:
            lines.append("No devices yet.")
        lines.append(f"{len(view['devices'])} of {view['max_devices']} devices.")
        if view["servers"]:
            lines.append("Servers: " + ", ".join(f"{s['id']} {esc(s['name'])}{'' if s['online'] else ' (offline)'}{' (recommended)' if s.get('recommended') else ''}"
                                               for s in view["servers"]))
        use = view.get("usage") or {}
        if use.get("paused_until"):
            lines.append(f"⏸ Paused: you've used this month's data. It resumes on {use['paused_until'][:10]} (UTC).")
        lines.append("/vpn add phone (recommended server) · /vpn add iphone 2 (server 2)\n/vpn delete 3 · Get the WireGuard app, "
                     "then open the setup link I send.")
    return "\n".join(lines)


def _is_tf(word: str) -> bool:
    from app.tradingos.chartcmd import _timeframe

    return bool(_timeframe(word.lower()))


def _price_line(x: Any) -> str:
    """/price: the asset, its price (without needless decimals: signalcard.px) and the 24h move. Nothing else."""
    from app.tradingos.signalcard import px

    chg = f"  {_arrow(x.change_24h)} 24h" if x.change_24h is not None else ""
    return f"<b>{esc(tickers.cashtag(x.base) if x.base else x.tag)}</b>  {px(x.price)}{chg}"


async def _indicator(md: Any, args: list[str]) -> str:
    """'SUI indicator' / /indicator SUI [tf]: the price line and the three main indicators (RSI, MACD, EMA 20/50), 4h by default."""
    from app.tradingos import indicators
    from app.tradingos.chartcmd import _timeframe

    sym, _ = tickers.symbol_args([a for a in args if not _is_tf(a)])
    if sym is None:
        return "Try: SUI indicator · /indicator SUI · /indicator $SUI 1h"
    tf = next((_timeframe(a.lower()) for a in args if _is_tf(a)), None) or "4h"
    x = await _md(venues.resolve, sym, md, venues.client())
    candles = await _md(venues.candles, x, tf, 120, md, venues.client())
    lines = indicators.main_three_lines(indicators.main_three([c.c for c in signals.closed(candles, tf)]))
    if not lines:
        return _price_line(x) + f"\nNot enough {tf} history for the indicators yet."
    return "\n".join([_price_line(x) + f" · {readout.tf_label(tf)}", *(esc(line) for line in lines)])


SCAN_TOP = 15  # /signal without a coin: how many of the most traded Hyperliquid markets are compared


def _chat_type(chat_id: int | str) -> str:
    return "private" if isinstance(chat_id, int) and chat_id > 0 else "group"  # Telegram groups have negative ids (or @names)


def _closest(md: Any, reads: list[Any], tf: str, st: Any) -> list[tuple[float, str, str, int, int, str]]:
    """No setup anywhere: the markets nearest one, by the share of a side's conditions met (signalcard's own conditions)."""
    from app.tradingos import indicators as ind_
    from app.tradingos import signalcard

    btc = None
    out = []
    for a in reads:
        cs = signals.closed(md.candles(a.coin, tf, 201), tf)[-200:]
        x = signalcard.context([c.c for c in cs], [c.h for c in cs], [c.l for c in cs], [c.v for c in cs])
        if x is None or len(cs) < 120:
            continue
        if a.coin != "BTC" and btc is None:
            bc = [c.c for c in signals.closed(md.candles("BTC", tf, 121), tf)]
            b50 = ind_.ema(bc, 50)
            btc = (bc[-1], b50[-1]) if b50 else None
        gates = signalcard.market_gates(a.indicators, st.min_volume_usd, st.max_spread_bps)
        if any(not g.ok for g in gates):
            continue  # blocked both ways (thin book, low volume): not "close"
        for side in ("LONG", "SHORT"):
            conds = signalcard.side_conditions(side, x, tf, a.indicators.get("funding_h"), btc if a.coin != "BTC" else None)
            met = sum(c.ok for c in conds) + len(gates)  # counted like the card: the market rules (all passing here) and the side's
            need = next((c.need for c in conds if not c.ok), "")
            out.append((met / (len(conds) + len(gates)), a.coin, side, met, len(conds) + len(gates), need))
    return sorted(out, key=lambda r: -r[0])


async def best_signal(db: Session, md: Any, tf: str, chat_type: str = "group") -> tuple[Any, str]:
    """/signal alone and the daily brief: (the best LONG/SHORT card across the most traded markets, its lead line), or
    (None, a WAIT summary naming the markets closest to a setup and what each still needs). Analysis on request, never traded."""
    from app.tradingos import signalcard

    st = signals.settings(db)
    gate = asyncio.Semaphore(4)

    async def one(coin: str) -> Any:
        async with gate:
            try:
                return await _md(signals.analyze, md, coin, tf, st.min_volume_usd, st.max_spread_bps, st.min_rr)
            except market.MarketError:
                return None

    coins = [m.coin for m in await _md(md.top, SCAN_TOP, st.min_volume_usd)]
    reads = [a for a in await asyncio.gather(*(one(c) for c in coins)) if a]
    if not reads:
        return None, "Couldn't read the markets right now. Try /signal BTC."
    setups = sorted((a for a in reads if a.decision in ("LONG", "SHORT")), key=lambda a: -a.score)
    if setups:
        listing = await _md(venues.resolve, tickers.symbol_args([setups[0].coin])[0], md, venues.client())
        card, _ = await signalcard.build(db, md, listing, tf, chat_type)
        if card.verdict != "WAIT":  # (a setup can vanish between two reads on a candle close)
            return card, f"🏆 <b>Best setup of the {len(coins)} most traded markets</b>"
    near = (await _md(_closest, md, reads, tf, st))[:3]
    lines = [f"⏸ <b>WAIT</b> · no trade · none of the top {len(coins)} markets has a setup on {tf}"]
    if near:
        lines += ["<b>Closest</b>", *(f"• {esc(tickers.cashtag(coin))} {side} {met}/{n} · needs {esc(need)}" for _, coin, side, met, n, need in near),
                  f"/signal {near[0][1]} for its card."]
    return None, "\n".join([*lines, "<i>Not financial advice.</i>"])


async def _best_signal(db: Session, client: Any, chat_id: int | str, reply_to: int | None, md: Any, tf: str) -> str | None:
    from app.tradingos import signalcard

    card, text = await best_signal(db, md, tf, _chat_type(chat_id))
    if card is None:
        return text
    await signalcard.send(db, getattr(client, "_c", client), chat_id, card, reply_to, lead=text)
    return None


BRIEF_WINDOW = 3  # hours after brief_hour it may still go out (a deploy or restart at 08:00 doesn't lose the day)


async def daily_brief(db: Session, client: Any, md: Any = None, now: Any = None) -> str:
    """tradingos.brief: once a day at brief_hour (UTC) in publish_chat: the market overview, then the most promising /signal
    setup with its chart and the track-record line. The date is saved before sending: at most once a day across restarts."""
    s = signals.settings(db)
    chat = (s.publish_chat or "").strip()
    now = now or utcnow()
    today = now.date().isoformat()
    if not s.brief_enabled or not chat:
        return "off"
    if s.brief_sent_on == today:
        return "already sent today"
    if not s.brief_hour <= now.hour < s.brief_hour + BRIEF_WINDOW:
        return f"waiting for {s.brief_hour:02d}:00 UTC"
    md = md or market.data()
    # the overview and the best setup are read at the same time (speed, 2026-12-01); a failed setup read still sends the overview
    digest, best = await asyncio.gather(_md(markets_digest, md), best_signal(db, md, s.timeframe, "brief"), return_exceptions=True)
    if isinstance(digest, BaseException):
        raise digest
    if isinstance(best, BaseException):
        logger.error("daily brief: no setup (%s)", best)
        db.rollback()
        card, lead = None, ""
    else:
        card, lead = best
    signals.settings(db).brief_sent_on = today
    db.commit()
    try:
        await client.send_message(chat, f"☀️ <b>Daily brief</b> · {now:%a %d %b}\n\n{digest}", html=True)
    except Exception:
        signals.settings(db).brief_sent_on = None  # nothing went out: the next run tries again
        db.commit()
        raise
    if card is None:  # no setup today: only the overview goes out
        return "sent (overview only)"
    try:
        from app.tradingos import signalcard

        await signalcard.send(db, client, chat, card, lead=lead)
    except Exception as e:  # noqa: BLE001 - the overview went out: not retried (no duplicates)
        logger.info("daily brief setup skipped: %s", e)
        return "sent (overview only)"
    return "sent"


async def _chart(db: Session, client: Any, chat_id: int | str, md: Any, args: list[str], reply_to: int | None, note: str | None = None,
                 brief: bool = False) -> str | None:
    """A chart with the compact readout caption; details that don't fit a photo caption follow as one message."""
    from app.tradingos import chartcmd

    try:
        req = chartcmd.parse(args, set((await _md(md.markets))[1]))
    except chartcmd.ChartUsageError as e:
        return esc(str(e))
    if brief:  # "fc btc": the chart, the timeframe buttons and the two links, nothing else (no readout, no signal, no notes)
        png, caption, _ = await asyncio.to_thread(chartcmd.build_chart_response, db, md, req, venues.client(), signals.settings(db))
        raw = getattr(client, "_c", client)  # not the usual footer: fc has its own (no "Signals" line)
        await raw.send_photo(chat_id, png, caption + fc_footer(db), fc_buttons(chartcmd.fc_words(args), req.tf), reply_to=reply_to, html=True)
        return None
    # /chart: the compact terminal (owner, 2026-12-05). The caption and the buttons are the whole message: no footer and no
    # raw referral link (Trade is a URL button); the reasoning is behind Full Analysis (ch:f), a timeframe press edits it.
    meta: dict[str, Any] = {}
    png, caption, details = await asyncio.to_thread(chartcmd.build_full, db, md, req, venues.client(), signals.settings(db), False, meta)
    if note:  # on top of the caption when it fits, else first in Full Analysis
        line = f"ℹ️ {esc(note)}\n"
        if len(line) + len(caption) <= chartcmd.CAPTION_LIMIT:
            caption = line + caption
        else:
            details = line + (f"\n{details}" if details else "")
    words = chartcmd.fc_words(args)
    raw = getattr(client, "_c", client)
    buttons = chart_buttons(words, req.tf, meta.get("listing"), meta.get("readout"), tracked_url(db, "chart"))
    sent = await raw.send_photo(chat_id, png, caption, buttons, reply_to=reply_to, html=True)
    _remember_analysis((((sent or {}).get("chat") or {}).get("id") if isinstance(sent, dict) else None) or chat_id,
                       sent.get("message_id") if isinstance(sent, dict) else None, req.tf, details)
    return None


# ---------------------------------------------------------------- /TSLA: one asset's menu (owner, 2026-12-22: "user do /tsla and get options")
TICKER_PREFIX = "tk:"  # tk:<action>:<SYMBOL>
TICKER_ACTIONS = {"p": ("💲 Price", "/price"), "c": ("📈 Chart", "/fc"), "t": ("📊 TA", "/ta"), "s": ("🎯 Signal", "/signal"),
                  "f": ("📄 Filings", "/filings"), "i": ("🕵️ Insiders", "/insider"), "d": ("🧪 Deep Dive", "/cool")}
TICKER_RX = r"[A-Za-z][A-Za-z0-9]{0,9}"
START_TICKER = "tk_"  # /start tk_CRCL: a channel post's button opens that ticker's menu


def start_ticker(payload: str) -> str | None:
    """The ticker in a /start payload "tk_CRCL", or None for any other payload (vpn, services, welcome, ad_...)."""
    p = (payload or "").strip()
    return p[len(START_TICKER):].upper() if p.startswith(START_TICKER) and re.fullmatch(TICKER_RX, p[len(START_TICKER):]) else None
# other group bots' everyday commands: never read as a ticker in a group (BAN, ID and the like are real coins or stocks too)
NOT_TICKERS = {"ban", "unban", "warn", "unwarn", "mute", "unmute", "kick", "id", "info", "admin", "admins", "report", "settings", "rank",
               "top", "gm", "gn", "me", "ping", "mod", "filter", "filters", "notes", "lock", "unlock", "purge", "del", "pin", "unpin",
               "welcome", "captcha", "verify", "game", "play", "balance", "tip", "wallet", "airdrop", "buybot", "ca", "chart"}


def ticker_buttons(sym: str, market: bool, company: bool, owner: bool = False) -> list[list[dict[str, str]]]:
    codes = (["p", "c", "t"] if market else []) + (["s"] if market else []) + (["f", "i"] if company else []) + (["d"] if owner else [])
    keys = [{"text": TICKER_ACTIONS[c][0], "callback_data": f"{TICKER_PREFIX}{c}:{sym}"} for c in codes]
    return [keys[i:i + 3] for i in range(0, len(keys), 3)]


async def _ticker_menu(client: Any, chat_id: int | str, word: str, group: bool, reply_to: int | None, db: Any = None,
                       user_id: int | None = None) -> bool:
    """A bare unknown command that names an asset ("/TSLA", "/btc"): its price and buttons for what to see. False when it names
    nothing (the caller then answers as for any unknown command), and in a group for another bot's command ("/ban", "/x@otherbot")."""
    from app.tradingos import edgarcmd

    head, _, at = word.lstrip("/").partition("@")
    if not re.fullmatch(TICKER_RX, head) or (group and (at or head.lower() in NOT_TICKERS)):
        return False
    sym = head.upper()
    listing = None
    try:
        one, _ = tickers.symbol_args([sym])
        listing = await _md(venues.resolve, one, market.data(), venues.client())
    except Exception:  # noqa: BLE001 - no market: maybe still a company
        listing = None
    name = None
    coin = listing is not None and not str(getattr(listing, "symbol", "")).startswith("xyz:")  # stocks trade as trade.xyz markets
    if listing is not None and getattr(listing, "base", None) and re.fullmatch(TICKER_RX, str(listing.base)):
        sym = str(listing.base).upper()  # "/NVIDIA" -> NVDA: the SEC and every button know the ticker, not the name
    try:  # a coin keeps its own buttons: BTC is also the SEC ticker of a Bitcoin ETF
        name = None if coin else (await asyncio.to_thread(edgarcmd.company, sym))[1]
    except Exception:  # noqa: BLE001 - not a US-listed company, or SEC unreachable
        name = None
    if listing is None and name is None:
        return False
    top = _price_line(listing) if listing is not None else f"<b>${esc(sym)}</b>"
    text = top + (f"\n{esc(name)}" if name else "") + "\nWhat do you want to see?"
    from app.tradingos import coolcmd

    owner = db is not None and user_id is not None and coolcmd.is_owner(db, user_id)  # the Deep Dive is still the owner's test
    await client.send_message(chat_id, text, ticker_buttons(sym, listing is not None, name is not None, owner), html=True, reply_to=reply_to)
    return True


async def _ticker_callback(db: Session, client: Any, cq: dict[str, Any], uid: int, data: str) -> None:
    """A button under a /TSLA menu: runs that command for the asset in the same chat, as if typed (same limits, same replies)."""
    msg = cq.get("message") or {}
    chat = msg.get("chat") or {}
    parts = data.split(":")
    if len(parts) != 3 or parts[1] not in TICKER_ACTIONS or not re.fullmatch(TICKER_RX, parts[2]) or chat.get("id") is None:
        await _answer(client, cq, uid, EXPIRED, dm=False)
        return
    label, cmd = TICKER_ACTIONS[parts[1]]
    await _answer(client, cq, uid, label.split(" ", 1)[1] + "…", dm=False)
    await _handle_command(db, client, chat["id"], uid, f"{cmd} {parts[2]}", group=chat.get("type") in ("group", "supergroup"),
                          reply_to=msg.get("message_id"), chat_username=chat.get("username"), throttle=True)


async def _edgar(cmd: str, args: list[str], client: Any = None, chat_id: int | str | None = None) -> str:
    """/insider NVDA, /filings TSLA: from SEC EDGAR (edgarcmd.py). US-listed companies only; a coin gets a plain pointer to fc and /ta."""
    from app.growth.primary import FetchError
    from app.tradingos import edgarcmd

    words = [a for a in args if a.strip()]
    if not words or not re.fullmatch(r"\$?[A-Za-z][A-Za-z0-9.\-]{0,9}", words[0]):
        return edgarcmd.USAGE_INSIDER if cmd == "/insider" else edgarcmd.USAGE_FILINGS
    if client is not None and chat_id is not None:  # the first read of a busy company takes several seconds: show "typing..."
        try:
            await client.send_chat_action(chat_id, "typing")
        except Exception:  # noqa: BLE001 - only a courtesy
            pass
    try:
        return await asyncio.to_thread(edgarcmd.insider_text if cmd == "/insider" else edgarcmd.filings_text, words[0])
    except edgarcmd.NotACompany as e:
        return esc(str(e))
    except (FetchError, OSError, ValueError, KeyError):
        logger.warning("%s %s: SEC EDGAR unreadable", cmd, words[0], exc_info=True)
        return "SEC EDGAR couldn't be read just now. Try again in a minute."


async def _ta(client: Any, chat_id: int | str, md: Any, args: list[str], reply_to: int | None) -> str | None:
    """/ta BTC [tf]: a basic technical analysis (ta.py), 4H by default: one chart with levels and trendlines, plain text, no
    entries, stops or targets (that's /signal)."""
    from app.tradingos import ta

    words, tf = ta.parse_tf(args)
    sym, _ = tickers.symbol_args(words)
    if sym is None:
        return ta.USAGE
    vs = venues.client()
    listing = await _md(venues.resolve, sym, md, vs)
    png, caption = await asyncio.to_thread(ta.build, md, listing, tf, vs)
    await client.send_photo(chat_id, png, caption, reply_to=reply_to, html=True)
    return None


async def _scan(db: Session, md: Any, args: list[str]) -> str:
    """/scan $KAS: every market for the asset (Hyperliquid perp, Binance / Bybit / OKX spot and perpetual, else DEX), most
    liquid first, with the readout of the most liquid one. Real tickers only; exchanges that can't be read are named."""
    sym, _ = tickers.symbol_args([a for a in args if not _is_tf(a)])
    if sym is None:
        return "Try: /scan $KAS · /scan $BTCUSDT · /scan 0x… (a DEX token)"
    from app.tradingos.chartcmd import _timeframe

    tf = next((_timeframe(a.lower()) or "4h" for a in args if _is_tf(a)), "4h")
    found, errors = await _md(venues.scan, sym, md, venues.client())
    head = f"🔎 <b>{esc(tickers.cashtag(sym.base) if sym.base else sym.display)}</b> · where it trades"
    if not found:
        return head + "\nNo market found." + "".join(f"\n· {esc(v)}: {esc(e)}" for v, e in errors.items())
    from app.tradingos.signalcard import px

    rows = []
    for x in found[:6]:
        chg = f" ({x.change_24h:+.1f}%)" if x.change_24h is not None else ""
        vol = f" · {readout.usd_short(x.volume_24h)}" if x.volume_24h else ""
        rows.append(f"{esc(x.headline)}  {px(x.price)}{chg}{vol}")
    best = found[0]
    lines = [head, *rows]
    lines += [f"{esc(v)}: {esc(e)}" for v, e in errors.items()]
    chart_hint = best.token_address if best.venue == "dex" else f"{best.tag} {best.venue}"
    try:
        c = await _md(venues.candles, best, tf, 200, md, venues.client())
        r = await _md(readout.read, best, c, tf, md, signals.settings(db))
        verdict = f"<b>{r.signal}</b> · " + (f"no trade · {esc(r.signal_note)}" if r.signal == "WAIT" else "passes every rule")
        lines += ["", f"<b>{esc(best.tag)}</b> {readout.tf_label(tf)} · {esc(best.label)}: {verdict} ({r.rules})",
                  esc(r.short or f"trend {r.trend.lower()}"),
                  f"Support {px(r.support) if r.support else 'n/a'} · Resistance {px(r.resistance) if r.resistance else 'n/a'}",
                  f"💡 {esc(r.take)}"]
    except market.MarketError as e:
        lines += ["", f"Readout unavailable: {esc(str(e))}"]
    lines += [f"Chart: /chart {esc(chart_hint)} {tf}"]
    return "\n".join(lines)


async def _idea_command(db: Session, chat_id: int, user_id: int, cmd: str, words: list[str], author: str | None) -> str:
    """/idea and /ideas: community opinions, stored apart from signals (ideas.py)."""
    from app.tradingos import ideas

    md = market.data()
    if cmd == "/ideas":
        return await asyncio.to_thread(ideas.latest, db, md, words[0] if words else None)
    m = member_for(db, user_id)
    try:
        idea = await asyncio.to_thread(ideas.submit, db, md, words, user_id, author or (m.username if m else None), chat_id, m.id if m else None)
    except ideas.IdeaError as e:
        return esc(str(e))
    return ideas.confirmation(idea)


# ---------------------------------------------------------------- trading controls (private chat only)
def _acc(db: Session, m: Member) -> Any:
    from app.tradingos import execution

    acc = execution.account(db, m)
    db.commit()
    return acc


def _pos_line(p: Any) -> str:
    f = market.fmt_price
    if p.status == "CLOSED":
        return f"#{p.id} {esc(p.coin)} {p.side} · closed ({esc(p.close_reason or '')}) · {usd(p.realized_pnl)}"
    return (f"#{p.id} <b>{esc(p.coin)}</b> {p.side} {p.size:g} @ {f(p.entry_px or 0)} · stop {f(p.stop)} · TP1 {f(p.tp1)}"
            + (" ✓" if p.tp1_done else "") + f" · TP2 {f(p.tp2)} · {p.status}")


async def _trading_command(db: Session, client: Any, chat_id: int, m: Member, cmd: str, args: list[str]) -> str | None:
    from app.models.trading import TrPosition
    from app.tradingos import execution

    acc = _acc(db, m)
    if cmd == "/risk":
        return "\n".join([f"<b>Mode: {acc.mode}</b>" + (" (real money)" if acc.mode == "LIVE" else ""),
                          f"Max leverage {acc.max_leverage}x (isolated) · max loss per trade ${acc.max_loss_per_trade_usd:,.2f}",
                          f"Max margin per trade {acc.max_allocation_pct:g}% of equity · max open positions {acc.max_positions}",
                          f"Daily loss limit ${acc.daily_loss_limit_usd:,.2f} (today {usd(execution.daily_pnl(db, acc))})",
                          f"Contracts: {esc(acc.allowed_coins) or 'any published signal'} · new trades "
                          + ("STOPPED (/resume)" if acc.paused else "on (/pause)"), "Change them: /settings"])
    if cmd == "/auto":
        if not acc.auto_enabled:
            return f"AUTO is off. Turn it on, with your limits, at {SITE}/earn."
        until = f" until {acc.auto_until:%Y-%m-%d %H:%M} UTC" if acc.auto_until else ""
        return f"AUTO is on ({acc.mode}){until}, within your limits (/risk). /pause stops new trades."
    if cmd == "/pause":
        acc.paused, acc.paused_reason = True, "STOP NEW TRADES (Telegram)"
        signals.audit(db, f"m:{m.id}", "stop_new_trades", None, via="telegram")
        db.commit()
        return "⏸ <b>NEW TRADES STOPPED.</b> Open positions keep their stop and targets. /resume to restart."
    if cmd == "/resume":
        if acc.paused_reason and acc.paused_reason.startswith("Protection failed"):
            return f"New trades were stopped by a safety check ({esc(acc.paused_reason)}). Review it on {SITE}/earn first."
        acc.paused, acc.paused_reason = False, None
        signals.audit(db, f"m:{m.id}", "resume_new_trades", None, via="telegram")
        db.commit()
        return "▶️ New trades on again, within your limits (/risk)."
    if cmd in ("/trades", "/close"):
        rows = db.scalars(select(TrPosition).where(TrPosition.account_id == acc.id).order_by(TrPosition.id.desc()).limit(10)).all()
        live = [p for p in rows if p.status in execution.CLOSABLE and p.size > 0]  # a position whose stop failed must be closable here too
        if cmd == "/close":
            if args:
                from app.tradingos import tgtrade

                why = tgtrade.live_off_position(db, m, int(args[0].lstrip("#"))) if args[0].lstrip("#").isdigit() else None
                if why:
                    return esc(why)
                try:
                    pos = await asyncio.to_thread(execution.close_position, db, m, int(args[0].lstrip("#")))
                except ValueError:
                    return "Usage: /close 12"
                except execution.TradeError as e:
                    return esc(str(e))
                return f"Closed #{pos.id} {esc(pos.coin)} · {usd(pos.realized_pnl)}"
            if not live:
                return "No open bot positions."
            await client.send_message(chat_id, "Close which position? (market, reduce-only; only this bot's position and its own orders)",
                                      [[{"text": f"Close #{p.id} {p.coin} {p.side}", "callback_data": f"cl:{p.id}"}] for p in live])
            return None
        res = execution.results(db, acc)[acc.mode]
        head = (f"<b>{acc.mode} results</b>: {res['trades']} closed · net {usd(res['net'])} · fees ${res['fees']:,.2f}"
                + (f" · win rate {res['win_rate']}%" if res["win_rate"] is not None else ""))
        return head + "\n" + ("\n".join(_pos_line(p) for p in rows) if rows else "No bot trades yet. Tap ENTER on a signal.")
    return "I don't know that one. /help lists everything."


# ---------------------------------------------------------------- the buttons on signal cards
async def _answer(client: Any, cq: dict[str, Any], uid: int, text: str, alert: bool = False, dm: bool = True) -> None:
    """Answer a button press. Telegram refuses answers that come too late (the bot reads presses in batches, and a preview
    reads the exchange first): then the same text goes to the member privately, so a result is never lost."""
    try:
        await client.answer_callback(cq["id"], text, alert=alert)
        return
    except Exception as exc:  # noqa: BLE001
        logger.warning("Button answer refused (%s: %s)", type(exc).__name__, str(exc)[:160])
    if dm:
        try:
            await client.send_message(uid, esc(text), html=True)
        except Exception as exc:  # noqa: BLE001 - the member never pressed Start: nothing else can reach them
            logger.warning("Button result not delivered (%s: %s)", type(exc).__name__, str(exc)[:160])


EXPIRED = "This button has expired."


async def _tell(db: Session, client: Any, cq: dict[str, Any], uid: int, text: str, group_text: str | None = None) -> None:
    """A trade button's result, to the member privately. QA 2026-12-08: a member who never pressed Start confirmed a trade in a
    group; Telegram refused the private message, so the trade happened and they saw nothing. Now, when the private message
    fails for a button pressed in a group, the result goes to that group under the same message (group_text when the private
    text holds more than the group already saw), with a hint to press Start. In a private chat a failure is raised as before."""
    try:
        await client.send_message(uid, text, html=True)
        return
    except Exception as exc:  # noqa: BLE001 - decided below
        msg = cq.get("message") or {}
        chat = msg.get("chat") or {}
        if chat.get("type", "private") == "private" or chat.get("id") is None:
            raise
        logger.info("Trade result not sent privately (%s); posted in the group instead", type(exc).__name__)
    from app.telegram.ingestion import get_bot_state

    name = get_bot_state(db).bot_username or "cryptopricechatbot"
    await client.send_message(chat["id"], f"{group_text or text}\n\nPress Start in t.me/{name} to get your trade results privately.",
                              html=True, reply_to=msg.get("message_id"))


async def _enter_from_group(db: Session, client: Any, chat_id: int, user_id: int, args: list[str], reply_to: int | None) -> None:
    """/enter replying to a signal card in a group: the preview goes to the member's private chat; the group hears only that."""
    from app.telegram.ingestion import get_bot_state
    from app.tradingos import tgtrade

    name = get_bot_state(db).bot_username or "cryptopricechatbot"
    m = member_for(db, user_id)
    if m is None or not has_access(db, m):
        await client.send_message(chat_id, f"Trading works privately for linked Price Chat Passports: t.me/{name}", reply_to=reply_to)
        return
    try:
        reply = await tgtrade.command(db, client, user_id, m, "/enter", args)
        if reply:
            await client.send_message(user_id, reply, html=True)
    except Exception:  # noqa: BLE001 - never pressed Start: private messages aren't possible yet
        await client.send_message(chat_id, f"Open t.me/{name} and press Start first: trade previews are private.", reply_to=reply_to)
        return
    await client.send_message(chat_id, "Sent you a private preview.", reply_to=reply_to)


async def handle_callback(db: Session, client: Any, cq: dict[str, Any]) -> None:
    """Button presses run inside tgtrade.telegram_surface too (see handle_command)."""
    from app.tradingos import tgtrade

    with tgtrade.telegram_surface(db):
        await _handle_callback(db, client, cq)


TRADE_BUTTONS = ("mo:", "ca:", "pr:", "cf:", "cl:", "sig", "sc:")


async def trade_button_throttled(client: Any, cq: dict[str, Any]) -> bool:
    """Per-user limit on trading buttons (ENTER, Confirm, Close...; rate_limit "tg_trade_button"), checked by the listener
    like the "fc" buttons. Over it the press gets a short toast and nothing else happens."""
    from app.security.rate_limit import LIMITS

    uid = int((cq.get("from") or {}).get("id") or 0)
    if not uid or str(cq.get("data") or "")[:3] not in TRADE_BUTTONS or LIMITS["tg_trade_button"].hit(f"tg:{uid}") is None:
        return False
    await _answer(client, cq, uid, "One moment: too many presses in a row. Nothing was sent.", dm=False)
    return True


async def _handle_callback(db: Session, client: Any, cq: dict[str, Any]) -> None:
    data = str(cq.get("data") or "")
    uid = int((cq.get("from") or {}).get("id") or 0)
    if data[:3] in ("mo:", "mn:", "ca:", "pr:", "cf:", "cx:", "cl:") and uid and _not_yours(cq, uid):
        await _answer(client, cq, uid, "This button is for the member who asked. Type the command yourself. Nothing was sent.", alert=True, dm=False)
        return
    if data[:3] in ("mo:", "mn:", "ca:", "pr:") and uid:  # Telegram trading's Confirm / Cancel (tgtrade.py)
        from app.tradingos import tgtrade

        m = member_for(db, uid)
        if m is None:
            await _answer(client, cq, uid, "Connect your Price Chat Passport first.", alert=True)
            return
        await _answer(client, cq, uid, "Working…", dm=False)
        await _tell(db, client, cq, uid, await tgtrade.callback(db, client, m, uid, data))
        return
    if data[:3] in ("cf:", "cx:", "cl:") and uid:
        await _trade_callback(db, client, cq, uid, data)
        return
    if data.startswith("fc:") and uid:  # a timeframe button under an "fc" chart
        await _fc_callback(db, client, cq, uid, data)
        return
    if data.startswith(CHART_PREFIX) and uid:  # a /chart button: timeframe, Full Analysis, Set Alert (a WAIT)
        await _chart_callback(db, client, cq, uid, data)
        return
    if data.startswith(TICKER_PREFIX) and uid:  # a /TSLA menu button
        await _ticker_callback(db, client, cq, uid, data)
        return
    if data.startswith("cm:") and uid:  # the committee's views (committeecmd.py)
        from app.tradingos import committeecmd

        await committeecmd.callback(db, client, cq)
        return
    if data.startswith("sc:") and uid:  # a /signal card's buttons (signalcard.py)
        from app.tradingos import signalcard

        await signalcard.callback(db, client, cq, uid, data)
        return
    if data.startswith("pa:") and uid:  # 🔔 Alert me at entry (under /signal)
        await alerts.callback(db, client, cq, uid, data)
        return
    if not data.startswith("sig:") or not uid:
        # QA 2026-12-08: an unknown or stale button (an old keyboard, a retired game's) was never answered, so it kept spinning
        await _answer(client, cq, uid, EXPIRED, dm=False)
        return
    try:
        _, sid, action = data.split(":")
        sig = db.get(TsSignal, int(sid))
    except ValueError:
        await _answer(client, cq, uid, EXPIRED, dm=False)
        return
    if sig is None or action not in ("enter", "reject", "auto"):
        await _answer(client, cq, uid, "This signal isn't available.", dm=False)
        return
    if sig.status in CLOSED:
        await _answer(client, cq, uid, f"Signal #{sig.number:03d} is {signals.STATUS_LABEL[sig.status].lower()}.")
        return
    m = member_for(db, uid)
    verified = has_access(db, m)
    if not verified or m is None:
        await _answer(client, cq, uid, f"Connect your Price Chat Passport (Rank {_min_rank(db)}) first: {SITE}/earn", alert=True)
        return
    if action == "enter":
        from app.tradingos import tgtrade

        # Price Chat's referral, from Hyperliquid's own record; owner setting telegram_trading.gate_signal_enter (default on)
        from app.tradingos import execution as _ex

        if tgtrade.killed(db):
            await _answer(client, cq, uid, tgtrade.KILLED[:195], alert=True)
            return
        if _ex.account(db, m).mode == "LIVE" and not tgtrade.mainnet_allowed(db):  # mainnet off: a read-only preview, privately
            text = await asyncio.to_thread(tgtrade.signal_preview_only, db, m, sig)
            try:
                await client.send_message(uid, text, html=True)
            except Exception:  # noqa: BLE001 - never pressed Start
                await _answer(client, cq, uid, tgtrade.LIVE_OFF[:195], alert=True, dm=False)
                return
            await _answer(client, cq, uid, "Mainnet preview sent privately. Real-money orders from Telegram are off.", dm=False)
            return
        why = tgtrade.live_off(db, _ex.account(db, m).mode) or (await tgtrade.gate_for_entry(db, m) if tgtrade.gate_signal_enter(db) else None)
        if why:
            await _answer(client, cq, uid, why[:195], alert=True)
            return
        await _enter(db, client, cq, m, uid, sig)
        return
    db.add(TsSignalAction(signal_id=sig.id, who=f"tg:{uid}", member_id=m.id if m else None, telegram_user_id=uid, action=action, verified=True))
    try:
        db.commit()
    except IntegrityError:  # a double tap / a repeated callback: one answer per person per signal
        db.rollback()
        await _answer(client, cq, uid, "Already noted.", dm=False)
        return
    signals.audit(db, f"tg:{uid}", f"button_{action}", sig)
    db.commit()
    text = {"reject": f"Skipped #{sig.number:03d} for you. Nothing was traded.",
            "auto": f"AUTO is set on {SITE}/earn with your own limits (mode, size, max loss, duration). Nothing was enabled from this button."}[action]
    await _answer(client, cq, uid, text, alert=action != "reject")


async def _enter(db: Session, client: Any, cq: dict[str, Any], m: Member, uid: int, sig: TsSignal) -> None:
    """ENTER: a private preview sized to the member's limits, with Confirm / Cancel. Nothing is sent to the exchange yet."""
    from app.tradingos import execution

    try:
        it = await asyncio.to_thread(execution.preview, db, m, sig)
    except execution.TradeError as e:
        await _answer(client, cq, uid, f"#{sig.number:03d} not entered: {str(e)[:170]}", alert=True)
        return
    except market.MarketError:
        await _answer(client, cq, uid, "Couldn't read Hyperliquid right now. Try again in a moment.", alert=True)
        return
    try:
        await client.send_message(uid, esc(execution.preview_text(sig, it)), [[{"text": "✅ Confirm", "callback_data": f"cf:{it.token}"},
                                                                                {"text": "Cancel", "callback_data": f"cx:{it.token}"}]], html=True)
    except Exception:  # noqa: BLE001 - the member never pressed Start in the bot: private messages aren't possible yet
        from app.telegram.ingestion import get_bot_state

        name = get_bot_state(db).bot_username or "cryptopricechatbot"
        await _answer(client, cq, uid, f"Open t.me/{name} and press Start, then ENTER again: your preview is private.", alert=True, dm=False)
        return
    await _answer(client, cq, uid, "Preview sent to you privately. Confirm there within 5 minutes.", dm=False)


async def _trade_callback(db: Session, client: Any, cq: dict[str, Any], uid: int, data: str) -> None:
    """Confirm / Cancel on a private preview, and Close on a position. Only the member's own intents and positions."""
    from app.tradingos import execution

    m = member_for(db, uid)
    if m is None:
        await _answer(client, cq, uid, "Connect your Price Chat Passport first.", alert=True)
        return
    kind, arg = data[:2], data[3:]
    from app.tradingos import tgtrade

    why = ((tgtrade.entry_off(db) or tgtrade.live_off_intent(db, m, arg)) if kind == "cf"
           else tgtrade.live_off_position(db, m, int(arg)) if kind == "cl" and arg.isdigit() else None)
    if why:
        await _answer(client, cq, uid, why[:195], alert=True)
        return
    try:
        if kind == "cx":
            execution.cancel_intent(db, m, arg)
            await _answer(client, cq, uid, "Cancelled. Nothing was traded.")
            return
        if kind == "cl":
            await _answer(client, cq, uid, "Closing…", dm=False)
            pos = await asyncio.to_thread(execution.close_position, db, m, int(arg))
            await _tell(db, client, cq, uid, f"Closed #{pos.id} {esc(pos.coin)} · ${pos.realized_pnl:+,.2f}",
                        group_text=f"Closed #{pos.id} {esc(pos.coin)}.")  # the P&L only privately
            return
        await _answer(client, cq, uid, "Sending the order…", dm=False)  # a refused answer never stops the order or its result
        pos = await asyncio.to_thread(execution.confirm, db, m, arg)
        signals.audit(db, f"m:{m.id}", "tg_signal_enter", db.get(TsSignal, pos.signal_id), position=pos.id, status=pos.status, mode=pos.mode,
                      via="telegram")
        db.commit()
    except (execution.TradeError, ValueError) as e:
        await client.send_message(uid, esc(str(e)), html=True)
        return
    except market.MarketError:
        await client.send_message(uid, "Couldn't read Hyperliquid right now. Nothing was sent.")
        return
    f = market.fmt_price
    if pos.status == "OPEN":
        text = (f"<b>{pos.mode} · filled</b> {esc(pos.coin)} {pos.side} {pos.size:g} @ {f(pos.entry_px or 0)}\n"
                f"Stop {f(pos.stop)} · TP1 {f(pos.tp1)} (half) · TP2 {f(pos.tp2)} · {pos.leverage}x isolated\n/trades · /close")
    else:
        text = f"<b>{pos.mode} · {pos.status}</b> {esc(pos.error or '')}\nNew trades were stopped for safety. See /trades."
    await client.send_message(uid, text, html=True)
    sig = db.get(TsSignal, pos.signal_id)
    if sig is not None:
        await refresh(db, client, sig)


# ---------------------------------------------------------------- publishing
def _card(db: Session, sig: TsSignal) -> str:
    return signals.card(sig, signals.participation(db, sig), performance.record_line(performance.record_of(db, sig)))


async def publish(db: Session, client: Any, sig: TsSignal, actor: str) -> TsSignal:
    """Post the signal card (chart + caption + buttons) to the signal group. Idempotent: a published signal isn't reposted."""
    s = signals.settings(db)
    if sig.tg_message_id:
        return sig
    md = market.data()
    candles = await _md(md.candles, sig.coin, sig.timeframe, 120)
    png = await asyncio.to_thread(chart.render, candles, f"#{sig.number:03d} {tickers.cashtag(sig.coin)} · {sig.side}", (sig.entry_lo, sig.entry_hi),
                                  sig.stop, sig.target, f"{sig.timeframe} · {sig.strategy}")
    if sig.status == "PENDING_REVIEW":
        sig.status = "WAITING"
    try:
        msg = await client.send_photo(s.publish_chat, png, with_referral(db, _card(db, sig), "card"),
                                      buttons(sig, tracked_url(db, "card")))
    except Exception as e:  # noqa: BLE001
        sig.tg_error = f"{type(e).__name__}: {str(e)[:200]}"
        signals.audit(db, actor, "publish_failed", sig, error=sig.tg_error)
        db.commit()
        raise
    sig.tg_chat, sig.tg_message_id, sig.tg_error = s.publish_chat, int(msg["message_id"]), None
    sig.published_at, sig.approved_by = utcnow(), actor
    signals.audit(db, actor, "published", sig, chat=s.publish_chat)
    from app.tradingos import brain

    brain.log(db, "signal", f"Signal #{sig.number:03d} {sig.coin} {sig.side} published to {s.publish_chat}", signal_id=sig.id, coin=sig.coin,
              source="telegram", data={"chat": s.publish_chat, "message_id": sig.tg_message_id})
    db.commit()
    return sig


async def refresh(db: Session, client: Any, sig: TsSignal) -> None:
    """Update the existing card in place (status, price, participation, model result)."""
    if not (sig.tg_chat and sig.tg_message_id):
        return
    try:
        await client.edit_caption(sig.tg_chat, sig.tg_message_id, with_referral(db, _card(db, sig), "card"),
                                  buttons(sig, tracked_url(db, "card")))
    except Exception as e:  # noqa: BLE001 - "message is not modified" and friends: the card stays as it was
        logger.info("card update skipped for #%s: %s", sig.number, e)


def announcement(sig: TsSignal, before: str) -> str | None:
    """A short group notification for a signal opening or closing (a NEW message, so members get notified; the card itself is
    edited in place). Every number is the signal record's. Results are the model's (unlevered, after fees), not anyone's fills."""
    tag = f"#{sig.number:03d} {tickers.cashtag(sig.coin)} {sig.side}"
    if sig.strategy == KITCHEN:
        return kitchen_announcement(sig, before)
    manual = " · ✍️ Manual setup" if sig.strategy in ("test", "manual") else ""
    now = f" @ {market.fmt_price(sig.last_price)}" if sig.last_price else ""
    res = f"\nSignal result: {sig.model_pnl_pct:+.2f}% (no leverage, after fees)" if sig.model_pnl_pct is not None else ""
    watch = f"\n\n👀 Watch the bot: {SITE.replace('https://', '')}/earn"
    if sig.status == "ACTIVE" and before in ("WAITING", "PENDING_REVIEW"):
        return (f"{'🟢' if sig.side == 'LONG' else '🔴'} {tag} is OPEN{manual}\nPrice reached the entry zone "
                f"{market.fmt_price(sig.entry_lo)} – {market.fmt_price(sig.entry_hi)}{now}.\n"
                f"🛑 Stop {market.fmt_price(sig.stop)} · ✅ TP1 {market.fmt_price(sig.target)}{watch}")
    if sig.status == "TARGET_HIT":
        return f"✅ {tag} CLOSED · TARGET HIT{now}{manual}{res}{watch}"
    if sig.status == "STOP_HIT":
        return f"🛑 {tag} CLOSED · STOP HIT{now}{manual}{res}{watch}"
    if sig.status == "CLOSED":
        return f"⏱ {tag} CLOSED after 48 hours{now}{manual}{res}{watch}"
    if sig.status == "EXPIRED" and before in ("WAITING", "PENDING_REVIEW") and sig.published_at:
        return f"⌛ {tag} EXPIRED{manual}\nThe entry zone was never reached, so nothing opened."
    return None


KITCHEN = "intraday_15m_v1"  # kitchen.STRATEGY (kept literal: kitchen imports the signal pipeline this module belongs to)
MODE_LABEL = {"PAPER": "🧪 PAPER · simulated, no real money", "TESTNET": "🧪 TESTNET · test money", "LIVE": "💵 LIVE · real money"}


def _model_label(sig: TsSignal) -> str:
    from app.tradingos import intraday

    an = sig.analysis if isinstance(sig.analysis, dict) else {}
    model = an.get("model")
    tf = "15m degen" if an.get("mode") == "degen" else "15m / 30m intraday"
    return f"{tf} · {intraday.LABEL.get(model, model)}" if model else sig.strategy


def kitchen_announcement(sig: TsSignal, before: str) -> str | None:
    """The kitchen's group notifications. Every number is the signal record's; results are the signal's own (unlevered,
    after fees), never anyone's account: members' trades follow their own settings."""
    tag = f"#{sig.number:03d} {tickers.cashtag(sig.coin)} {sig.side}"
    watch = f"\n\n👀 Watch the bot: {SITE.replace('https://', '')}/earn"
    now = f" @ {market.fmt_price(sig.last_price)}" if sig.last_price else ""
    if sig.status == "ACTIVE" and before in ("WAITING", "PENDING_REVIEW"):
        an = sig.analysis if isinstance(sig.analysis, dict) else {}
        entry = (f"⚡ Opened at market {market.fmt_price((sig.entry_lo + sig.entry_hi) / 2)}" if an.get("market_entry") else
                 f"Entry {market.fmt_price(sig.entry_lo)} – {market.fmt_price(sig.entry_hi)}{now}")
        hold = f" · max {an['max_hold_min']} min, then closed at market" if an.get("max_hold_min") else ""
        brain = (f"🧠 Setup Score: {an['ml_p'] * 100:.0f}% estimated chance of profit{'' if an.get('ml_filter') else ' (advisory)'}\n"
                 if isinstance(an.get("ml_p"), (int, float)) else "")
        rt = an.get("risk_team") if isinstance(an.get("risk_team"), dict) else None
        brain += f"🛡️ AI Risk Team: {rt['reason']}\n" if rt and rt.get("verdict") == "APPROVE" else ""
        return (f"{'🟢' if sig.side == 'LONG' else '🔴'} TRADE OPENED: {tickers.cashtag(sig.coin)} {sig.side}\n{tag} · {_model_label(sig)}\n"
                f"{entry}{hold}\n"
                f"🛑 Stop {market.fmt_price(sig.stop)} · ✅ TP1 {market.fmt_price(sig.target)}\n{brain}"
                f"Signal, not an account: your trades follow your own Earn settings.{watch}")
    if sig.status in ("TARGET_HIT", "STOP_HIT", "CLOSED"):
        how = {"TARGET_HIT": "TARGET HIT ✅", "STOP_HIT": "STOP HIT 🛑", "CLOSED": "time's up ⏱ closed at market"}[sig.status]
        res = f"\nSignal result: {sig.model_pnl_pct:+.2f}% (no leverage, after fees)" if sig.model_pnl_pct is not None else ""
        return f"🏁 TRADE CLOSED: {tag} · {how}{now}{res}{watch}"
    if sig.status == "EXPIRED" and before in ("WAITING", "PENDING_REVIEW") and sig.published_at:
        return f"⌛ {tag} EXPIRED: the entry zone was never reached, so nothing opened."
    return None


ANNOUNCE_WINDOW = timedelta(hours=2)  # only recent position changes are announced (never a backlog after a deploy)


def position_open_text(pos: Any, sig: TsSignal | None) -> str:
    return (f"{'🟢' if pos.side == 'LONG' else '🔴'} TRADE OPENED: {tickers.cashtag(pos.coin)} {pos.side}\n{MODE_LABEL.get(pos.mode, pos.mode)}\n"
            f"Entry {market.fmt_price(pos.entry_px or 0)} · size {pos.size:g} · {pos.leverage}x\n"
            f"🛑 Stop {market.fmt_price(pos.stop)} · ✅ TP1 {market.fmt_price(pos.tp1)} · TP2 {market.fmt_price(pos.tp2)}\n"
            + ("Your own trade (/open)" if sig is not None and sig.status == "MANUAL" else
               f"Strategy: {_model_label(sig) if sig else '—'}" + (f" · signal #{sig.number:03d}" if sig else ""))
            + f"\nMax loss at the stop ${pos.max_loss_usd:,.2f}\n\n{SITE}/earn")


def position_close_text(pos: Any, sig: TsSignal | None) -> str:
    sim = " (simulated)" if pos.mode == "PAPER" else ""
    return (f"🏁 TRADE CLOSED: {tickers.cashtag(pos.coin)} {pos.side} ({pos.close_reason or 'closed'})\n{MODE_LABEL.get(pos.mode, pos.mode)}\n"
            f"Entry {market.fmt_price(pos.entry_px or 0)} → exit {market.fmt_price(pos.exit_px or 0)}\n"
            f"Realized P&L after fees{sim}: ${pos.realized_pnl:+,.2f} (fees ${pos.fees:,.2f})\n"
            + ("Your own trade (/open)" if sig is not None and sig.status == "MANUAL" else f"Strategy: {_model_label(sig) if sig else '—'}")
            + f"\n\n{SITE}/earn")


def due_position_announcements(db: Session, now: Any = None) -> list[tuple[Any, str, str]]:
    """(position, "open" | "close", text) for the members' private chats, each marked as announced here (at most once:
    marked before sending, so a retry can never send it twice)."""
    from app.models.trading import TrPosition

    now = now or utcnow()
    since = now - ANNOUNCE_WINDOW
    out = []
    rows = db.scalars(select(TrPosition).where(TrPosition.entry_px.is_not(None), TrPosition.status.in_(("OPEN", "CLOSED")),
                                               TrPosition.created_at >= since, TrPosition.announced_open_at.is_(None)))
    for pos in rows:
        pos.announced_open_at = now
        if pos.status == "OPEN":
            out.append((pos, "open", position_open_text(pos, db.get(TsSignal, pos.signal_id))))
    for pos in db.scalars(select(TrPosition).where(TrPosition.status == "CLOSED", TrPosition.closed_at >= since,
                                                   TrPosition.announced_close_at.is_(None))):
        pos.announced_close_at = now
        pos.announced_open_at = pos.announced_open_at or now
        if pos.entry_px is not None:
            out.append((pos, "close", position_close_text(pos, db.get(TsSignal, pos.signal_id))))
    db.commit()
    return out


def due_skip_announcements(db: Session, now: Any = None) -> list[tuple[Any, str]]:
    """(account, text) for each AUTO skip recorded in the last ANNOUNCE_WINDOW, marked as told before sending (at most once)."""
    from app.models.trading import TrAccount, TrIntent

    now = now or utcnow()
    out = []
    for it in db.scalars(select(TrIntent).where(TrIntent.status == "SKIPPED", TrIntent.created_at >= now - ANNOUNCE_WINDOW)):
        plan = dict(it.plan or {})
        if plan.get("told_at") or not plan.get("skipped"):
            continue
        plan["told_at"] = now.isoformat()
        it.plan = plan  # a new dict, so the JSON change is saved
        sig, acc = db.get(TsSignal, it.signal_id), db.get(TrAccount, it.account_id)
        if sig is None or acc is None:
            continue
        out.append((acc, f"⏭️ AUTO skipped {tickers.cashtag(sig.coin)} {sig.side} #{sig.number:03d} ({sig.timeframe})\n"
                         f"Why: {str(plan['skipped'])[:300]}\nYour settings: {SITE}/earn"))
    db.commit()
    return out


async def announce_skips(db: Session, client: Any) -> int:
    """Tell each member, privately, when AUTO didn't take a signal and why (their timeframe, Kiwi config, limits...)."""
    sent = 0
    for acc, text in due_skip_announcements(db):
        ident = db.scalar(select(LinkedIdentity).where(LinkedIdentity.member_id == acc.member_id, LinkedIdentity.platform == "telegram",
                                                       LinkedIdentity.status == "active"))
        if ident is None:
            continue
        try:
            await client.send_message(int(ident.platform_user_id), esc(with_referral(db, text)), html=True)
            sent += 1
        except Exception as e:  # noqa: BLE001 - the member never pressed Start: logged, not retried (no duplicates)
            logger.info("AUTO skip notice for account %s skipped: %s", acc.id, e)
    return sent


async def announce_positions(db: Session, client: Any) -> int:
    """ORDER UP / KIWI FINISHED COOKING in each member's private chat with the bot (accounts are never posted in groups)."""
    from app.models.trading import TrAccount

    sent = 0
    for pos, kind, text in due_position_announcements(db):
        acc = db.get(TrAccount, pos.account_id)
        ident = db.scalar(select(LinkedIdentity).where(LinkedIdentity.member_id == acc.member_id, LinkedIdentity.platform == "telegram",
                                                       LinkedIdentity.status == "active")) if acc else None
        if ident is None:
            continue
        try:
            await client.send_message(int(ident.platform_user_id), esc(with_referral(db, text)), html=True)
            sent += 1
        except Exception as e:  # noqa: BLE001 - the member never pressed Start: logged, not retried (no duplicates)
            logger.info("position %s %s announcement skipped: %s", pos.id, kind, e)
    return sent


UNPROTECTED_KEY = "trading:unprotected:"  # + position id: the owner alert's key (app.alerts: at most once per 6 h while it lasts)


def unprotected_positions(db: Session) -> list[Any]:
    """Testnet / live bot positions still held with no confirmed stop-loss: the stop was refused and the emergency close didn't
    fill (PROTECTION_FAILED, size left, no resting stop)."""
    from app.models.trading import TrOrder, TrPosition

    rows = db.scalars(select(TrPosition).where(TrPosition.status == "PROTECTION_FAILED", TrPosition.mode != "PAPER", TrPosition.size > 0)).all()
    return [p for p in rows if db.scalar(select(TrOrder.id).where(TrOrder.position_id == p.id, TrOrder.kind == "sl",
                                                                  TrOrder.status == "RESTING").limit(1)) is None]


def unprotected_text(pos: Any, closes: int, exhausted: bool) -> str:
    from app.tradingos import execution

    head = (f"🚨 NO STOP-LOSS: your bot position {tickers.cashtag(pos.coin)} {pos.side} ({MODE_LABEL.get(pos.mode, pos.mode)}) "
            f"is open on Hyperliquid without a stop-loss.\nWhy: {(pos.error or 'the stop-loss was refused')[:300]}\n")
    if exhausted:
        body = (f"The bot tried to close it {closes} times and has stopped trying to close it. It keeps trying to place the stop-loss "
                "every minute.\n")
    else:
        body = (f"The bot tries to place the stop-loss again every minute, and to close the position ({closes} of "
                f"{execution.EMERGENCY_RETRIES} close attempts so far).\n")
    return (head + body + "To be safe, close it yourself now: app.hyperliquid.xyz → Positions → Close.\n"
            f"New bot trades are stopped on your account.\n\n{SITE}/earn")


async def announce_unprotected(db: Session, client: Any) -> dict[str, int]:
    """A position left without a stop-loss is never silent: the member gets a private message (once when it happens, once more
    when the emergency closes are used up), and the owner an alert for LIVE money (again every 6 h while it lasts, and one
    'recovered' message when it's protected or closed). Marked before sending, so a retry can never send a member twice."""
    from app import alerts as owner_alerts
    from app.models.alerts import OwnerAlert
    from app.models.trading import TrAccount, TrPosition
    from app.models.tradingos import TsAudit
    from app.tradingos import execution

    out = {"members_told": 0, "owner_alerts": 0, "owner_recovered": 0}
    open_ids = set()
    for pos in unprotected_positions(db):
        open_ids.add(pos.id)
        acc = db.get(TrAccount, pos.account_id)
        if acc is None:
            continue
        closes = execution._closes(db, pos)
        exhausted = closes >= execution.EMERGENCY_RETRIES
        text = unprotected_text(pos, closes, exhausted)
        action = "unprotected_told_final" if exhausted else "unprotected_told"
        told = db.scalar(select(TsAudit.id).where(TsAudit.actor == f"account:{acc.id}", TsAudit.action == action,
                                                 TsAudit.signal_id == pos.signal_id).limit(1))
        if told is None:
            db.add(TsAudit(actor=f"account:{acc.id}", action=action, signal_id=pos.signal_id, details={"position": pos.id, "mode": pos.mode}))
            db.commit()
            ident = db.scalar(select(LinkedIdentity).where(LinkedIdentity.member_id == acc.member_id, LinkedIdentity.platform == "telegram",
                                                           LinkedIdentity.status == "active"))
            if ident is not None and client is not None:
                try:
                    await client.send_message(int(ident.platform_user_id), esc(text), html=True)
                    out["members_told"] += 1
                except Exception as e:  # noqa: BLE001 - the member never pressed Start: logged (the owner alert still goes out)
                    logger.info("unprotected position %s notice skipped: %s", pos.id, e)
        if pos.mode == "LIVE":
            member = db.get(Member, acc.member_id)
            who = f"@{member.username}" if member is not None else f"member {acc.member_id}"
            otext = (f"Price Chat alert: LIVE position without a stop-loss\nMember: {who} (account {acc.id}), position {pos.id}\n"
                     f"{pos.coin} {pos.side} size {pos.size:g} · entry {pos.entry_px or 0:g} · stop {pos.stop:g}\n"
                     f"Close attempts: {closes} of {execution.EMERGENCY_RETRIES}" + (" (used up; only the stop is retried)" if exhausted else "")
                     + f"\nWhy: {(pos.error or '')[:300]}")
            out["owner_alerts"] += await owner_alerts.notify_owner(db, f"{UNPROTECTED_KEY}{pos.id}", otext, open_=True)
    for row in db.scalars(select(OwnerAlert).where(OwnerAlert.key.like(f"{UNPROTECTED_KEY}%"), OwnerAlert.open.is_(True))).all():
        rest = row.key[len(UNPROTECTED_KEY):]
        if not rest.isdigit() or int(rest) in open_ids:
            continue
        pos = db.get(TrPosition, int(rest))
        state = "closed" if pos is None or pos.status == "CLOSED" or pos.size <= 0 else "protected by a stop-loss again"
        coin = f"{pos.coin} {pos.side} " if pos is not None else ""
        if await owner_alerts.notify_owner(db, f"{row.key}:recovered", f"Price Chat: recovered\nLIVE position {rest} {coin}is {state}.",
                                           cooldown=False):
            out["owner_recovered"] += 1
            owner_alerts._close(db, row.key)
    return out


MAIN_CHAT_STATUSES = ("ACTIVE", "TARGET_HIT", "STOP_HIT", "CLOSED")  # opens and closes; "expired / burnt" stays in the signal group


def card_link(sig: TsSignal) -> str | None:
    """t.me link to the signal's card when the signal group is public (@name); a private group has no shareable link."""
    chat = str(sig.tg_chat or "")
    return f"https://t.me/{chat.lstrip('@')}/{sig.tg_message_id}" if chat.startswith("@") and sig.tg_message_id else None


async def announce(db: Session, client: Any, sig: TsSignal, before: str) -> bool:
    """The open / close notification, sent to the signal group (as a reply to its card) AND the main community chat
    (Settings → main chat) at the same time. Each send is independent: one failing never blocks or repeats the other.
    A failure is logged, not retried (no duplicates)."""
    text = announcement(sig, before)
    if not text or not (sig.tg_chat and sig.tg_message_id):
        return False
    main = (signals.settings(db).main_chat or "").strip()
    sends: list[tuple[str, Any]] = [("group", client.send_message(sig.tg_chat, with_referral(db, text), reply_to=sig.tg_message_id))]
    if main and main.lower() != str(sig.tg_chat).lower() and sig.status in MAIN_CHAT_STATUSES:
        link = card_link(sig)
        sends.append(("main", client.send_message(main, with_referral(db, text + (f"\n📊 Signal card: {link}" if link else "")))))
    results = await asyncio.gather(*(c for _, c in sends), return_exceptions=True)
    sent = []
    for (where, _), r in zip(sends, results):
        if isinstance(r, Exception):
            logger.info("announcement to the %s chat skipped for #%s: %s", where, sig.number, r)
        else:
            sent.append(where)
    if not sent:
        return False
    signals.audit(db, "tracker", "announced", sig, status=sig.status, chats=sent)
    db.commit()
    return True


# The "/" menus (QA 2026-12-08, owner: "hide trading promotion and trading commands from the main menus" and "simplify menus
# separately for Price Chat, GUMMY and BAKED"): short, one per place, only commands that answer there. Nothing here changes
# what works: every trading, account and safety command (/positions /close /closeall /pause /orders...) still answers when
# typed, and /help keeps positions, close and pause findable for whoever already trades.
MENU_PRIVATE = [("price", "Price, e.g. /price BTC ETH SOL"), ("chart", "Chart, e.g. /chart BTC 1h"), ("signal", "Best setup now, or one coin: /signal DOGE"),
                ("alert", "Price alert, e.g. /alert BTC 85000"), ("markets", "Market overview · /markets weekly"),
                ("predict", "Today's Market Battle"), ("stats", "Your Market Battles record"), ("leaderboard", "This week's best players"),
                ("passport", "Your Price Chat Passport and rewards"), ("aiwithdraw", "Keep your messages out of AI"), ("help", "All commands")]
MENU_GROUP = [("price", "Price, e.g. /price BTC ETH SOL"), ("chart", "Chart, e.g. /chart BTC 1h"), ("ta", "4H technical analysis, e.g. /ta BTC"),
              ("signal", "Best setup now, or one coin: /signal DOGE"), ("markets", "Market overview · /markets weekly"),
              ("alert", "Price alerts (set in my DMs)"), ("predict", "Today's Market Battle"), ("stats", "Your Market Battles record"),
              ("leaderboard", "This week's best players"), ("rules", "The group rules"), ("help", "All commands")]  # @thepricechat and other groups
MENU_GAME = {"gummy": [("gummy", "See GUMMY and take care of him"), ("league", "GUMMY VS BAKED: this week's score"),
                       ("rules", "The group rules"), ("help", "What I do here")],
             "baked": [("baked", "See BAKED and take care of him"), ("league", "GUMMY VS BAKED: this week's score"),
                       ("rules", "The group rules"), ("help", "What I do here")]}
_menu_set = False
MENU_VPN = ("vpn", f"{brand.VPN_MARK} {brand.VPN} · private browsing for members")
MENU_SERVICES = ("services", f"{brand.AI_MARK} {brand.AI_SERVICES} · all tools, one account")
# Taken out of the private "/" menu to make room for /services and /vpn (owner 2026-12-17: both in the menu, QA cap 12). Each still
# answers when typed: /leaderboard is one tap away under /stats and stays in the group menu, where Market Battles are played.
MENU_PRIVATE_DROPPED = ("leaderboard",)


def private_menu() -> list[tuple[str, str]]:
    """MENU_PRIVATE, plus "/services" (Kiwi Services, the main entry) and "/vpn" (KiwiVPN directly) before /help as soon as either
    KIWI_SERVICES_MODE or VPN_TELEGRAM_MODE is on (preview or live). To stay at the QA cap of 12, MENU_PRIVATE_DROPPED leave the
    private menu then (they still work when typed). Someone outside a preview who types /services is told it opens soon; /vpn
    answers everyone (the dashboard, or the plain device list outside the preview)."""
    from app.kiwi import registry as kiwi_registry
    from app.vpn import tg as vpn_tg

    if kiwi_registry.mode() == "off" and vpn_tg.mode() == "off":
        return MENU_PRIVATE
    base = [x for x in MENU_PRIVATE if x[0] not in MENU_PRIVATE_DROPPED]
    return [*base[:-1], MENU_SERVICES, MENU_VPN, base[-1]]


def menu_chats(db: Session | None) -> list[tuple[list[tuple[str, str]], int | str]]:
    """(menu, chat) for each group that gets a menu of its own: @thepricechat (the community group, as Admin knows it), and
    GUMMY's and BAKED's groups (where each game message lives, else GUMMY_LIFE_CHAT / BAKED_LIFE_CHAT). A game that lives in
    the community group (GUMMY without a chat of his own) adds nothing: that group keeps Price Chat's menu."""
    if db is None:
        return []
    from app.config.settings import get_settings
    from app.gummy_game import characters
    from app.models.exchange import ExSetting

    out: list[tuple[list[tuple[str, str]], int | str]] = []
    try:
        from app.community.reconnect import community_ids

        community = community_ids(db)[0]
    except Exception:  # noqa: BLE001 - unknown community: the all-groups menu covers it
        community = None
    if community:
        out.append((MENU_GROUP, community))
    s = get_settings()
    for c in characters.ALL.values():
        conf = str(getattr(s, f"{c.key}_life_chat", "") or "").strip()
        if not conf:
            continue
        row = db.get(ExSetting, c.state_key)
        chat = ((row.value or {}).get("msg") or {}).get("chat") if row is not None else None
        chat = chat or (conf if conf.startswith("@") else int(conf) if conf.lstrip("-").isdigit() else None)
        if chat and chat != community:
            out.append((MENU_GAME[c.key], chat))
    return out


async def ensure_menu(client: Any, db: Session | None = None) -> None:
    """Register the "/" command menus once per process: private chats, groups in general (Price Chat's), then one per group
    (Telegram's chat scope wins over all_group_chats). A group the bot can't set a menu for (not a member yet) is skipped
    and logged; the others still get theirs."""
    global _menu_set
    if _menu_set:
        return
    await client.set_commands(private_menu(), "default")
    await client.set_commands(private_menu(), "all_private_chats")
    await client.set_commands(MENU_GROUP, "all_group_chats")
    for menu, chat in menu_chats(db):
        try:
            await client.set_commands(menu, {"type": "chat", "chat_id": chat})
        except Exception as exc:  # noqa: BLE001 - cosmetic: that group keeps the all-groups menu
            logger.warning("Command menu not set for chat %s (%s: %s)", chat, type(exc).__name__, str(exc)[:160])
    _menu_set = True
