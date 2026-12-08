"""Market-first Telegram (owner, 2026-11-29): one branded format, no link previews, no public source lists, and news that has to earn its
place on a markets channel. Telegram only: nothing here touches what X posts (X's words live in the event's package, never rewritten here).

Switch: the same TERMINAL_MARKET_FIRST as the market lane (app/newsdesk/marketlane). preview: the channel is unchanged; every news post the
lane would send also goes to the owner's chat in the new format, with the decision ("would post" / "would hold: no market link") so the two
can be compared. live: the channel gets the new format and the filters below.

The format (every post): a picture (licensed photo or Price Chat card, never another site's link preview); one bold headline in sentence
case; one or two sentences that don't repeat it; attribution only where it's required; @thepricechat last.

Attribution kept in public (owner: "retain public attribution where legally, contractually or editorially required"):
- a single outlet's report or exclusive ("..., Bloomberg reports") - the headline said whose report it is;
- official statements and allegations stay in the sentence as written ("the ministry said", "prosecutors say");
- licence credits a data source demands (alternative.me's Fear & Greed). Everything else (outlet lists, links, verification) stays on the
  story in the Terminal (NdTelegramPost.sources, the event's evidence).

News filter for a markets channel: politics, war, crime and disasters need a market link (an asset, company, commodity, energy site,
shipping, sanctions, trade, central banks, inflation and similar) unless the event is a verified major one. Podcasts, live blogs and
"latest" round-ups are refused. A story already on the channel in the last 7 days isn't posted again.
"""

from __future__ import annotations

import html
import re
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.newsdesk import NdEvent, NdTelegramPost

SIGN = "@thepricechat"
FINANCIAL = {"crypto", "stocks", "commodities", "economics", "markets", "market"}
REPEAT_DAYS = 7
REPEAT_JACCARD = 0.5

MARKET_LINK = re.compile(
    r"\b(oil|crude|brent|wti|opec\+?|gas|lng|refiner(y|ies)|pipelines?|aramco|energy (infrastructure|grid|prices?|supply|exports?)|power grid"
    r"|tankers? (attacked|seized|hit|struck|ablaze)|shipping|ships?|vessels?|strait|hormuz|red sea|suez|ports?|freight|container"
    r"|sanctions?|tariffs?|export controls?|trade (war|deal|talks)|embargo|blockade|price cap"
    r"|central bank|fed|federal reserve|ecb|boj|bank of (england|japan)|interest rates?|rate (cut|hike)s?|inflation|cpi|gdp|jobs report|payrolls|recession|bonds|bond (markets?|yields?|sale|issuance)|yields?|treasur(y|ies)"
    r"|default|debt|imf|currency|dollar|euro|yen|yuan|ruble|devalu\w*"
    r"|stocks?|shares|markets?|index|nasdaq|s&p|dow|etfs?|ipo|earnings|revenue|profit|valuation|prices? (soar|surge|jump|spike|fall|drop|plunge|slump)\w*|(soar|surge|jump|spike)\w* prices?"
    r"|bitcoin|crypto\w*|stablecoins?|tether|ether(eum)?|solana|exchange|bank(s|ing)?|fund|investors?"
    r"|gold|silver|copper|platinum|wheat|grain|commodit\w+|minerals?|rare earths?|chips?|semiconductors?|nvidia|apple|microsoft|amazon|google|alphabet|meta|tesla|openai)\b",
    re.I)
ROUNDUP = re.compile(r"(\b(latest|live|live updates|as it happened|what we know|morning brief|evening brief|podcast|newsletter|week in review)\b\s*[:|-])"
                     r"|^\s*(middle east|ukraine|gaza|israel|iran|russia|war|world) latest\b", re.I)
ROUNDUP_URL = re.compile(r"/(podcasts?|live|liveblog|live-blog|newsletters?)/|[?&]live", re.I)
OUTLET_TAIL = re.compile(r"\s*(?:[:\-–—|]\s*|,\s*)(?:according to\s+)?(Bloomberg|Reuters|the Financial Times|Financial Times|FT|WSJ|The Wall Street Journal|"
                         r"CNBC|The Information|Axios|Semafor|AP|AFP|BBC|CNN|NYT|The New York Times|Politico|Barron's|MarketWatch|The Block|CoinDesk|"
                         r"Cointelegraph|DL News|Unchained|The Defiant)(?:\s+(?:reports?|says|reported))?\s*\.?\s*$")
REPORT_TAIL = re.compile(r"\s*[:\-–—]\s*(report|reports|sources|source says|sources say)\s*\.?\s*$", re.I)
BOILER = re.compile(r"\s*(These are allegations, not findings\.|Source:.*$|Via .*$|🔗.*$)", re.I | re.M)
KEEP_UPPER = {"SEC", "ETF", "CEO", "IPO", "GDP", "CPI", "PCE", "US", "UK", "EU", "UAE", "AI", "BTC", "ETH", "SOL", "XRP", "FAA", "FBI", "DOJ",
              "FTX", "WTI", "LNG", "IEA", "OECD", "WHO", "UN", "S&P", "NFT", "DEX", "CEX"}
STOP = {"the", "a", "an", "of", "to", "in", "on", "for", "and", "or", "as", "at", "by", "with", "from", "is", "are", "was", "be", "its", "it", "after",
        "over", "into", "amid", "says", "said", "new", "more"}


def mode(settings: Any) -> str:
    return str(getattr(settings, "terminal_market_first", "off") or "off")


def news_rules_live(settings: Any) -> bool:
    """The news filter and the branded format are on for the channel: with the whole market-first switch live, or on their own
    (TERMINAL_TG_NEWS_RULES=live, owner 2026-11-30: "enforce financial relevance on the live Telegram pipeline now")."""
    return mode(settings) == "live" or str(getattr(settings, "terminal_tg_news_rules", "off") or "off") == "live"


# Words of MARKET_LINK that also name places or non-financial things (owner, 2026-12-01 URGENT: message 252 "Israeli settlers target
# churches in attacks on Palestinian villages" passed as a market story because its summary said "West Bank"). Removed before matching.
NOT_MARKET = re.compile(
    r"\b(west|left|south|north|east) bank\b|\b(food|blood|sperm|river|data|memory|power|seed|gene) banks?\b"
    r"|\b(prisoner|hostage|captive|detainee|body|bodies|fire|gunfire|rocket|missile|cultural|student|information|views?) exchanges?\b"
    r"|\bexchanges? (of|between) (fire|gunfire|prisoners|hostages|captives|detainees|bodies|strikes|blows|views)\b"
    r"|\b(relief|aid|humanitarian|charity|emergency|refugee|victims'?|memorial|scholarship|legal defen[cs]e) funds?\b"
    r"|\bships? of the desert\b|\b(hospital|rescue|migrant|aid|flotilla) ships?\b|\bflotilla\b",
    re.I)


def market_link(ev: NdEvent) -> str:
    """The words that tie a story to a market ("" = none). Place names and non-financial uses of market words don't count."""
    text = NOT_MARKET.sub(" ", f"{ev.headline or ''} {ev.title or ''} {ev.summary or ''}")
    m = MARKET_LINK.search(text)
    return m.group(0) if m else ""


MAJOR_SCORE = 80


LIVE_LABEL = re.compile(r"^\s*[\w .'’-]{2,40}?\b(?:latest|live|live updates)\s*[:|\-–—]\s*", re.I)


def live_event(title: str) -> str:
    """The event after a live blog's label ("Middle East latest: Bahrain says ..." -> "Bahrain says ..."); the title itself otherwise."""
    t = (title or "").strip()
    rest = LIVE_LABEL.sub("", t, count=1)
    return rest if len(rest.split()) >= 4 else ("" if rest != t else t)


def is_major(ev: NdEvent, major: str = "") -> bool:
    """A verified major global event: the desk's own major judgement with a score of at least MAJOR_SCORE ("major: people killed, an attack on
    energy or shipping (score 84; ...)"), from two outlets or an official source. The desk's wider "hard geopolitical event" isn't enough."""
    f = ev.facts or {}  # `major`: the judgement before the release writes it on the event (events.review)
    m = re.search(r"\(score (\d+)", str(f.get("major") or major or ""))
    return bool(m) and int(m.group(1)) >= MAJOR_SCORE and (ev.evidence or "") in ("official", "two outlets", "two outlets+")


def news_problem(db: Session | None, ev: NdEvent, now: datetime, major: str = "") -> str:
    """Why a desk news event doesn't belong on the market-first channel ("" = it does)."""
    links = [str(x.get("url") or "") for x in ev.sources or []]
    # owner QA 2026-12-04: #1850 "MIDDLE EAST LATEST: IRGC SAYS THREE OIL TANKERS HIT NAVAL MINES ..." emptied the 12:00 UTC slot. A live
    # blog's label in front of one event is that event; only a round-up with no single event, or a story told ONLY by live blogs, is refused
    heads = [live_event(ev.title or ""), live_event(ev.headline or "")]
    if any(h and ROUNDUP.search(h) for h in heads) or not any(heads) or (links and all(ROUNDUP_URL.search(u) for u in links)):
        return "a podcast, live blog or round-up, not one story"
    if (ev.category or "") not in FINANCIAL and not market_link(ev) and not is_major(ev, major):
        # owner, 2026-12-03 URGENT ("restore broad, interesting news coverage... don't introduce more rigid filters"): a story no longer needs a
        # market link. It needs to be in the scope the owner approved for Telegram Pulse (world, geopolitics, economics, crypto, technology,
        # AI, science, business), which leaves out gossip, rumours, clickbait, crime with no wider consequence, sport and curiosities.
        from app.pulse import scope

        sc = scope.classify(ev.headline or ev.title or "", ev.summary or "")
        if not sc["ok"]:
            return f"outside the channel's news scope ({ev.category or 'news'}): {sc['reason']}"
    # a story already on the channel (repeat_of, 7 days) is the publish gate's per-platform repeat guard (app/newsdesk/gate.repeat_problem)
    return ""


def refused_everywhere(settings: Any, ev: NdEvent, now: datetime, major: str = "") -> str:
    """Why neither platform may carry this story ("" = one may). Both platforms' rules must be live: with one off, that platform still posts
    it. Asked BEFORE a slot is spent (2026-12-02: the 00:00, 04:00 and 08:00 Dubai slots went to a ground stop, a Kyiv strike and a migrant
    boat that Telegram then refused, and the channel was silent for 16 hours)."""
    if ev.kind not in ("news", "update") or not news_rules_live(settings) or str(getattr(settings, "terminal_x_news_rules", "off")) != "live":
        return ""
    return news_problem(None, ev, now, major)


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9$%]+", (s or "").lower()) if w not in STOP and len(w) > 1}


def repeat_of(db: Session, head: str, now: datetime, days: int = REPEAT_DAYS) -> str:
    """A post on the channel in the last 7 days about the same thing (most content words shared)."""
    a = _words(head)
    if len(a) < 3:
        return ""
    for p in db.scalars(select(NdTelegramPost).where(NdTelegramPost.status.in_(("delivered", "uncertain")), NdTelegramPost.created_at >= now - timedelta(days=days))):
        b = _words(p.headline or p.title or "")
        if b and len(a & b) / len(a | b) >= REPEAT_JACCARD:
            return f"already on the channel: message {p.message_id} ({(p.headline or '')[:80]})"
    return ""


def clean_headline(head: str, source_text: str = "") -> tuple[str, str]:
    """(headline in Price Chat style, the outlet whose report it is or ""). Labels, all-caps and an outlet tail come off; sentence case."""
    from app.newsdesk import network

    h = re.sub(r"^\s*(BREAKING|JUST IN|UPDATE|EXCLUSIVE|WATCH|LIVE)\s*[:\-–—]\s*", "", head or "", flags=re.I).strip()
    outlet = ""
    m = OUTLET_TAIL.search(h)
    if m:
        outlet, h = m.group(1), h[:m.start()].strip()
    h = REPORT_TAIL.sub("", h).strip()
    h = re.sub(r"^\s*[\w ]{2,30}\blatest\s*:\s*", "", h, flags=re.I)
    if h.isupper():  # an all-capitals headline: acronyms stay, other words are title-cased, then sentence case below decides
        from app.newsdesk import visual

        h = " ".join(w if re.sub(r"[^A-Z&]", "", w) in visual.ACRONYMS | KEEP_UPPER else w.capitalize() for w in h.split())
    h = network.sentence_case(h, source_text) if h else h
    h = " ".join(w.upper() if re.sub(r"[^A-Za-z&]", "", w).upper() in KEEP_UPPER and re.sub(r"[^A-Za-z&]", "", w).upper() != "US" else w
                 for w in h.split())  # SEC, ETF, CEO stay capitals ("us" the word is left alone)
    h = re.sub(r"\betfs\b", "ETFs", h, flags=re.I)
    return whole(h).rstrip(" .;:"), outlet


HEAD_MAX = 120  # owner, 2026-12-05 (editorial review): a headline is shortened only at a clause, never mid-word


def whole(h: str) -> str:
    """A headline made of whole words and closed brackets (Telegram 259 went out as 'Ust-Luga pilot identified "(Russia has not Offi': the
    source's title was cut inside a parenthesis). An unclosed bracket is dropped from its opening mark, an open quote is closed; a trailing ellipsis goes;
    over HEAD_MAX characters it is cut at the last clause break (comma, dash, colon, semicolon) or word before the limit."""
    t = re.sub(r"\s*(?:\.{3}|…)\s*$", "", (h or "").strip())
    for op, cl in (("(", ")"), ("[", "]")):  # an aside cut short says nothing: drop it
        if t.count(op) > t.count(cl):
            t = t[: t.rfind(op)]
    t = t.rstrip(" ,;:-–—(\"'“")
    if t.count('"') % 2:  # a quote left open: close it ("Strategy says "no plans to sell" keeps its meaning)
        t += '"'
    elif t.count("“") > t.count("”"):
        t += "”"
    if len(t) > HEAD_MAX:
        cut = t[:HEAD_MAX]
        brk = max(cut.rfind(", "), cut.rfind(" – "), cut.rfind(" — "), cut.rfind(": "), cut.rfind("; "))
        t = cut[:brk] if brk >= HEAD_MAX // 2 else cut[: cut.rfind(" ")]
        t = t.rstrip(" ,;:-–—")
    return t or (h or "").strip()


SUMMARY_LINE = False


def _fresh_minutes(ev: NdEvent, now: datetime) -> float | None:
    """Minutes since the development was first reported (facts.first_reported_at, else published_at, as wire.age_at_release), else since the
    desk first saw it. Telegram 282 (12-04) said JUST IN on a jobs report first published 115 minutes before: first_seen was 18 minutes."""
    f = ev.facts or {}
    for k in ("first_reported_at", "published_at"):
        try:
            t = datetime.fromisoformat(str(f.get(k)))
        except (TypeError, ValueError):
            continue
        t = t if t.tzinfo else t.replace(tzinfo=now.tzinfo)
        return (now - t).total_seconds() / 60
    if ev.first_seen is None:
        return None
    return (now - (ev.first_seen if ev.first_seen.tzinfo else ev.first_seen.replace(tzinfo=now.tzinfo))).total_seconds() / 60


def compose(message: dict[str, Any], ev: NdEvent, now: datetime) -> tuple[str, str]:
    """The market-first caption for a desk news post: (html, plain)."""
    told = f"{message.get('summary') or ''} {ev.summary or ''}"  # the reporting's own casing; never the Title Case headline itself
    head, outlet = clean_headline(str(message.get("headline") or ev.headline or ev.title or ""), told)
    if outlet:
        head = f"{head}, {outlet} reports"
    summary = BOILER.sub("", str(message.get("summary") or "")).strip()
    if summary and len(_words(summary) - _words(head)) < 3:  # says nothing the headline doesn't
        summary = ""
    if not SUMMARY_LINE:  # owner, 2026-12-04: picture, one short headline, @thepricechat; no copied description (Telegram 282 carried one)
        summary = ""
    if summary and not summary.endswith((".", "!", "?")):
        summary += "."
    credit = ""
    if "alternative.me" in f"{message.get('plain') or ''} {summary}".lower():
        credit = "Fear & Greed Index: alternative.me"
    elif not outlet and (src := next((str(x.get("name")) for x in (ev.sources or []) if isinstance(x, dict) and x.get("name")), "")):
        credit = f"Source: {src}"  # owner, 2026-12-04: attribution on every post (X already carries it); a name, never a link (no preview)
    label = ""
    f = ev.facts or {}
    if "BREAKING" in (ev.label or "") and is_major(ev):
        label = "BREAKING: "
    elif _fresh_minutes(ev, now) is not None and _fresh_minutes(ev, now) <= 30:  # from the FIRST REPORT, not when the desk saw it
        label = "JUST IN: "
    parts_html = [f"{label}<b>{html.escape(head, quote=False)}</b>"] + ([html.escape(summary, quote=False)] if summary else []) + ([html.escape(credit, quote=False)] if credit else []) + ["", SIGN]
    parts_plain = [f"{label}{head}"] + ([summary] if summary else []) + ([credit] if credit else []) + ["", SIGN]
    return "\n".join(parts_html), "\n".join(parts_plain)


SUBSTITUTE_MIN = 50.0  # the desk's own 0-100 score a waiting financial story needs to take a held political story's place
SUBSTITUTE_AGE = timedelta(hours=4)
WEAK = ("nothing happened", "no concrete consequence", "round-up", "repeat", "same story", "already posted", "hedged", "rumour", "rumor", "statement")


def substitute(db: Session, now: datetime, exclude: set[int] | None = None) -> NdEvent | None:
    """Owner, 2026-11-29: "Replace suppressed political stories with high-quality financial news." When the channel holds a political story,
    the best verified financial story the desk is holding takes its place on Telegram (only Telegram: its X status is never touched, so X
    keeps deciding for itself): a candidate from the last 4 hours, financial (crypto, stocks, commodities, economics, markets), two outlets or
    an official source, the desk's score at least SUBSTITUTE_MIN, not judged weak or a repeat, and not refused by the story history."""
    from app.newsdesk import gate

    rows = db.scalars(select(NdEvent).where(NdEvent.status == "candidate", NdEvent.kind == "news", NdEvent.tg_status == "pending",
                                            NdEvent.first_seen >= now - SUBSTITUTE_AGE, NdEvent.category.in_(sorted(FINANCIAL)))
                      .order_by(NdEvent.virality.desc()).limit(20))
    for ev in rows:
        if exclude and ev.id in exclude:
            continue
        if float(ev.virality or 0) < SUBSTITUTE_MIN or (ev.evidence or "") not in ("official", "two outlets", "two outlets+"):
            continue
        if any(w in (ev.why or "").lower() for w in WEAK):
            continue
        if news_problem(db, ev, now) or gate.repeat_problem(db, ev, now, "telegram"):
            continue
        return ev
    return None


__all__ = ["clean_headline", "compose", "market_link", "mode", "news_problem", "refused_everywhere", "repeat_of", "substitute"]
