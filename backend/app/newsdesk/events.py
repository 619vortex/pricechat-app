"""The shared editorial desk: one decision per story or market move, released once, delivered by X and Telegram each on its own.

PACING (owner QA 2026-12-04, "flexible pacing for ordinary news rather than rigid slots"): there are no fixed posting times. A MAJOR
verified story or measured move goes at once (only the minimum gap and the burst guard hold it); otherwise the best candidate goes once
the spacing for its editorial tier (FLOW_GAP) has passed since the last post, while it is still news (FLOW_MAX_AGE, FLOW_NOTABLE_MAX_AGE).
Nothing is ever posted to fill a quota: FLOW_SAFETY_PER_DAY is a malfunction guard, and Telegram's posts-a-day setting is the ceiling.

Every few minutes (from whichever lane runs first) `decide`:
1. judges fresh stories with the evidence rules (app/newsdesk/chaos) and scores those that pass from 0 to 100 (app/newsdesk/virality);
2. (market moves are not the desk's: the market lane posts them, app/newsdesk/marketlane. The desk's own Yahoo move detector, its
   liquidation flushes and data posts were retired on 2026-12-08, after months held by the licence pause; Yahoo prices only verify);
3. folds other outlets and reworded headlines into the event they belong to, and turns real developments of a story already out into updates;
4. releases at most one event (_release_slot). A released event goes to both platforms; each records its own delivery.

An update needs a real development (a bigger figure, an arrest, a halt, an official confirmation) and replies to the original.
"""

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.newsdesk import NdEvent, NdStory
from app.newsdesk import brief, chaos, checks, editorial, engagement, headline, livedata, moves, newsworthy, quality, safety, sources, urgency, virality
from app.newsdesk import gate, importance

logger = logging.getLogger(__name__)


@dataclass
class Policy:
    regular_bar: int = 56  # the lowest score a story may be released at (queue gates, data posts, the wire style's updates)
    # owner, 2026-11-10: important stories were losing their scores while they waited (Ukraine talks 67 -> 43, Saudi pipeline 56 -> 31).
    # Verified important news (verified_important) keeps its eligibility up to hold_hours, its best score fading hold_decay a point an
    # hour after HOLD_INTERVAL_MIN, and is rechecked (significance, repeats, diversity, the checks) before it goes.
    # owner, 2026-11-15 (today's news first): 6 h, not 10. Past six hours a story is stale; only a real development (an update) goes.
    hold_hours: timedelta = timedelta(hours=6)
    hold_decay: float = 1.0
    # major breaking news, confirmed by two or more independent credible outlets, goes at once instead of waiting for a slot
    # owner, 2026-11-10: 70, and only clear financial, market or major geopolitical significance (editorial.breaking_worthy); routine
    # political controversy never breaks ("Pete Hegseth decries impeachment push" broke at 67 in the replay)
    breaking_bar: int = 70  # its score now (fresh), not a remembered best
    breaking_max_age: timedelta = timedelta(minutes=90)  # from first publication: breaking means it just happened
    breaking_per_day: int = 2
    min_gap: timedelta = timedelta(minutes=20)
    asset_cooldown: timedelta = timedelta(hours=6)
    updates_per_story: int = 2
    update_gap: timedelta = timedelta(minutes=30)
    news_ttl: timedelta = timedelta(hours=6)  # a story older than this isn't released
    market_ttl: timedelta = timedelta(minutes=45)
    deliver_news: timedelta = timedelta(hours=2)  # a platform that can't deliver in this time misses it
    deliver_market: timedelta = timedelta(minutes=40)
    market_bar: int = 70  # a price move or liquidation flush on its own needs this to be posted: no small "price alert" posts
    experiments: bool = True  # about one story in five tries its runner-up factual hook (app/newsdesk/viral)
    priority_bonus: int = 6  # ranking only, never the bar: Bitcoin, Ethereum, Hyperliquid, macro, commodities, geopolitics come first
    # owner, 2026-11-20: the desk's own canonical names too (editorial.canon: GOLD, SILVER, OIL, SPX, IXIC). A silver move is filed as
    # "SILVER", so before this a silver crash never counted as a priority subject
    priority_assets: frozenset[str] = field(default_factory=lambda: frozenset({"BTC", "ETH", "HYPE", "$BTC", "$ETH", "$HYPE", "BTC-USD", "ETH-USD", "GC=F", "CL=F", "SI=F", "^GSPC", "^IXIC",
                                                                             "GOLD", "SILVER", "OIL", "SPX", "IXIC"}))
    # the wire style (app/newsdesk/wire, network.post_style "wire"): exceptional market moves and material updates may break too, under a
    # rolling cap (breaking_per_6h) as well as the daily one
    wire: bool = False
    breaking_per_6h: int = 0  # 0 = no rolling cap (the older styles)
    breaking_market_age: timedelta = timedelta(minutes=30)  # a measured move breaks only while it is happening


# the wire style's breaking lane (owner, 2026-11-14: "publish meaningful breaking updates quickly ... a sane rate limit so breaking can't
# flood the channel"): at most 3 a day and 2 in any six hours
WIRE_BREAKING_PER_DAY = 3
INCIDENT_SLOT_MAX_MIN = 180  # an infrastructure incident is posted (unless major) only within 3 h of its first report
WIRE_BREAKING_PER_6H = 2


# Owner, 2026-11-09: "every telegram post will also post a tweet". X waits for Telegram's outcome on each event and posts exactly what
# Telegram delivered: X's own daily limit and category switches no longer drop one, and X gets extra time after Telegram's delivery.
X_FOLLOWS_TELEGRAM = True
X_AFTER_TELEGRAM = timedelta(hours=1)  # how long X may still post an event after Telegram delivered it
TG_WAITING = ("pending", "queued")  # "uncertain": Telegram may well have posted it, so X follows
POLICY = Policy()
DUBAI = timezone(timedelta(hours=4), "Dubai")
PRIORITY_TOPICS = {"macro", "hack", "liquidations", "etf", "failure", "geopolitics", "flows"}
PRIORITY_CATEGORIES = {"economics", "commodities", "politics"}
PRIORITY_WORDS = re.compile(r"\b(bitcoin|btc|ethereum|ether|eth|hyperliquid|hype|fed|federal reserve|rate (?:cut|hike)|inflation|cpi|jobs report|tariffs?|sanctions?|"
                            r"war|missile|ceasefire|opec|oil|gold|treasur(?:y|ies)|recession)\b", re.I)
STRONG = ("official", "two outlets", "price data", "exchange data")
# For the bar (never the ranking), a news story is judged by its best score before freshness (facts["peak"]) for HOLD_INTERVAL_MIN: a strong
# story is still strong an hour later, and one that more outlets picked up since counts them. Older than that, freshness counts.
# Freshness always decides between candidates. (The interval is the four hours between the six Dubai slots of the old schedule.)
HOLD_INTERVAL_MIN = 240


CREDIBLE = ("official", "two outlets")
# important enough to be held for longer or to break at once: verified significance (geopolitics, regulation, mega-cap
# corporate, institutions, flows, macro data) or a chaos topic. A story only about a price moving, or a whale, is not.
IMPORTANT_TOPICS = {"hack", "scam", "failure", "controversy", "macro", "etf", "flows", "geopolitics", "regulation", "corporate", "structure"}


def outlets_of(ev: NdEvent) -> set[str]:
    """Distinct outlets reporting it (one outlet seen through two of its feeds counts once)."""
    return {str(s.get("name") or "").strip().lower() for s in ev.sources or []} - {""}


def verified_important(ev: NdEvent) -> bool:
    """An important news story independently confirmed by at least two different credible outlets (the desk's curated feeds)."""
    if ev.kind not in ("news", "update") or ev.evidence not in CREDIBLE or len(outlets_of(ev)) < 2:
        return False
    return bool((ev.facts or {}).get("importance")) or (ev.topic or "") in IMPORTANT_TOPICS


def held_score(ev: NdEvent, now: datetime, p: Policy) -> float:
    """What a candidate stands at for the bar. A story's best score counts for HOLD_INTERVAL_MIN; verified important news keeps it up
    to hold_hours, fading hold_decay a point per hour after that interval. Freshness always decides the ranking between candidates."""
    if ev.kind == "market":
        return float(ev.virality)
    interval = HOLD_INTERVAL_MIN
    peak = float((ev.facts or {}).get("peak") or 0)
    age = _age(ev, now)
    if age <= interval:
        return max(float(ev.virality), peak)
    if verified_important(ev) and age <= p.hold_hours.total_seconds() / 60:
        return max(float(ev.virality), peak - p.hold_decay * (age - interval) / 60)
    return float(ev.virality)
RELEASED = "released"


# Owner, 2026-12-03: "fix the terminal according to the previous trending posts". The channel's best stretch (11-10..11-19) followed sagas
# readers knew, chapter by chapter: the Nvidia CEO scandal, the $6.3B Binance hack, the Anthropic IPO. The size test (importance.judge)
# refuses a chapter with no figure, casualty or completed market event ("Nvidia's Huang faces US Congress grilling", "US subpoenas Nvidia"),
# so every chapter after 11-24 was missed. A chapter qualifies as NOTABLE (a slot, never breaking) when the channel has told the saga at
# least SAGA_MIN_POSTS times in SAGA_DAYS, two outlets carry it and the headline states a concrete step, not an opinion about the saga.
SAGA_DAYS, SAGA_MIN_POSTS = 30, 2
SAGA_NAMES = re.compile(importance.MEGA.pattern[:-3] + r"|huang|jensen huang|musk|elon musk|saylor|cz|changpeng zhao|sbf|bankman-fried|"
                        r"do kwon|justin sun|zuckerberg|altman|sam altman|bezos|dimon|buffett|powell|lutnick|bessent|kraken|robinhood|bybit|okx|"
                        r"hyperliquid|ftx|grayscale|ripple|mercado bitcoin)\b", re.I)
SAGA_STEP = re.compile(r"\b(testif\w*|subpoena\w*|grill\w*|hearings?|faces? (?:us |u\.s\. )?(?:congress|senate|lawmakers|questions|charges|trial|"
                       r"lawsuits?|probes?|investigations?)|(?:counter)?sues|sued|lawsuits?|charged|charges|indict\w*|arrest\w*|extradit\w*|resign\w*|"
                       r"steps? down|ousted|fired|(?:opens?|launch\w*|pursue\w*|expands?|widens?|ends?|drops?|closes?) (?:an? |its |the )?(?:\w+ )?"
                       r"(?:probe|investigation|case)|raid\w*|fined|fines?|settle\w*|rul(?:es|ing)|court (?:orders?|blocks?)|judge (?:orders?|blocks?|"
                       r"rules)|bann?(?:ed|s)|freez\w*|frozen|seiz\w*|approv\w*|reject\w*|block(?:s|ed)|recall\w*|acquir\w*|buys|to buy|merg(?:es|ed|"
                       r"er (?:agreed|approved|deal|agreement))|files? for|delist\w*|halts?|suspend\w*|admits?|confirms?|pleads?|guilty|sentenc\w*|"
                       r"returns? (?:as|to)|reinstat\w*|cleared|recover\w*|return\w* \$)\b", re.I)
SAGA_DOUBT = re.compile(r"\b(could|may|might|considering|weighs|mulls|possible|reportedly|rumou?r\w*|alleges?|allegedly|opinion|analysis|"
                        r"what (?:to|we) know|explainer)\b|\?$", re.I)


def _saga_names(text: str) -> set[str]:
    out = {m.group(0).lower() for m in SAGA_NAMES.finditer(text or "")}
    return {"nvidia" if n in ("huang", "jensen huang") else "binance" if n in ("cz", "changpeng zhao") else n for n in out}


def saga_chapter(db: Session, ev: NdEvent, now: datetime) -> str:
    """"" unless `ev` is the next concrete chapter of a saga the channel has been telling; else the saga's name and the step."""
    head = ev.title or ev.headline or ""
    if ev.kind != "news" or len(outlets_of(ev)) < 2 or SAGA_DOUBT.search(head):
        return ""
    step = SAGA_STEP.search(head)
    names = _saga_names(head)
    if not step or not names:
        return ""
    told = db.execute(select(NdEvent.title, NdEvent.headline).where(NdEvent.status == RELEASED, NdEvent.id != ev.id,
                                                                     NdEvent.kind.in_(("news", "update")),
                                                                     NdEvent.released_at >= now - timedelta(days=SAGA_DAYS))).all()
    for name in sorted(names):
        n = sum(1 for t, h in told if name in _saga_names(f"{t or ''} {h or ''}"))
        if n >= SAGA_MIN_POSTS:
            return f"the next chapter of the {name.title()} story we have told {n} times ({step.group(0)})"
    return ""
FAMILIES = ({"hack", "scam", "failure"}, {"controversy"})  # Bybaz hacked, then Bybaz halts withdrawals: one story
ESCALATE = re.compile(r"\b(lazarus|north korea\w*|behind the|blamed?|attribut\w+|(?:reopen|resum)\w* withdrawals|outflows|refund\w*|arrest\w*|charged|indict\w*|bankrupt\w*|insolven\w*|(?:halt|paus|suspend|freez)\w* (?:all )?withdrawals|seiz\w+|frozen|confirms?|confirmed|"
                      r"recover\w*|returns? (?:the )?funds|delist\w*|sentenc\w*|guilty|shut(?:s|ting)? down|collaps\w*|liquidat\w+|depeg\w*|steps? down|stepped down|resign\w*|ousted|fired|launder\w*|"
                      r"fbi|doj|justice department|criminal)\b", re.I)


NUMBERS = ("market_bar", "regular_bar", "updates_per_story")
MINUTES = ("min_gap", "asset_cooldown")


def policy(desk_state: dict[str, Any] | None = None) -> Policy:
    """The plan, with any override stored in the desk's state.policy: the numbers above as integers, and the gaps as "<name>_minutes"."""
    p = Policy()
    for k, v in ((desk_state or {}).get("policy") or {}).items():
        if not isinstance(v, int) or isinstance(v, bool) or v < 0:
            continue
        if k in NUMBERS and v <= 100:
            setattr(p, k, v)
        elif k.endswith("_minutes") and k[:-8] in MINUTES and v <= 2880:
            setattr(p, k[:-8], timedelta(minutes=v))
    p.experiments = (desk_state or {}).get("experiments", True) is not False  # Viral Engine 2.0 hook experiments (Admin switch)
    from app.newsdesk import network

    if network.post_style(desk_state) == "wire":
        p.wire = True
        # the daily breaking cap stays the desk's own (2026-11-16: the wire style became the standard; publishing limits unchanged)
        p.breaking_per_day = min(p.breaking_per_day, WIRE_BREAKING_PER_DAY)
        p.breaking_per_6h = WIRE_BREAKING_PER_6H
    return p


# owner QA 2026-12-04, recovery phase 2: "Stop making important news wait four hours. Publish significant verified stories when they happen.
# Use flexible pacing for ordinary news rather than rigid slots." Flexible pacing ("flow") keeps every editorial check of the old slot
# pipeline (_release_slot) but releases the best story whenever the spacing for its tier has passed since the last post. The six fixed
# Dubai slots and the older "windows" plan were removed on 2026-12-08 (production had run flow only since 12-04).
FLOW_GAP = {"major": timedelta(minutes=20), "significant": timedelta(minutes=45), "notable": timedelta(minutes=100)}
FLOW_NOTABLE_MAX_AGE = timedelta(hours=3)  # an ordinary story is posted while it is news, or not at all
# replay 2026-12-04: a story confirmed by a second outlet 7-11 h after the first report was posted at once as fresh (689, 560, 475 min)
FLOW_MAX_AGE = {"significant": timedelta(hours=4), "major": timedelta(hours=8)}
FLOW_SAFETY_PER_DAY = 16  # a malfunction guard (a feed or a judgement gone wrong), not a quota


def slot_label(t: datetime) -> str:
    """A time as Dubai shows it (HH:MM): what the owner's alerts quote."""
    return t.astimezone(DUBAI).strftime("%H:%M")


def refused_by_checks(ev: NdEvent) -> bool:
    """Released, and then both platforms' own checks refused it: nothing went out and nothing will (owner, 2026-12-02: "Make the slot picker
    continue through eligible stories if a candidate fails publication checks"). A delivery that failed, was missed or is uncertain is NOT
    this: the next story would hit the same fault, and an uncertain post may be out."""
    # owner QA 2026-12-04 ("Refill publishing slots whenever a candidate fails"): the channel is what readers see. Telegram refusing the
    # story (its checks) or holding it (no picture) leaves the slot open for the next story, whatever X did (19 of 45 slots went empty)
    return ev.tg_status in ("skipped", "held")


def latency(ev: NdEvent, now: datetime) -> dict[str, int | None]:
    """Measured minutes: the story's first report -> now, and our first sight of it -> now."""
    seen = _utc(ev.first_seen, now)
    return {"event_to_release_min": int(_age(ev, now)), "detect_to_release_min": int((now - seen).total_seconds() // 60) if seen else None}


def priority(ev: NdEvent, p: Policy) -> bool:
    f = ev.facts or {}
    assets = {str(a).upper() for a in (f.get("assets") or [])} | {str(t).upper() for t in (f.get("tickers") or [])} | canon_assets(ev)
    return bool(assets & p.priority_assets or ev.topic in PRIORITY_TOPICS or ev.category in PRIORITY_CATEGORIES or PRIORITY_WORDS.search(ev.headline or ""))


def canon_assets(ev: NdEvent) -> set[str]:
    """The event's assets by the desk's canonical names (editorial.canon), so a move filed as "SILVER" and a data post filed as "SI=F" are
    the same asset (owner, 2026-11-20: silver went out as two events, #870 the 24-hour move and #880 the one-day drop, and the asset
    cooldown compared "SILVER" with "SI=F"). Liquidation flushes keep their own "LIQ:" key: a flush is its own story."""
    return {(str(a).upper() if str(a).upper().startswith("LIQ:") else editorial.canon(str(a))) for a in ((ev.facts or {}).get("assets") or []) if a}


def urgency_of(ev: NdEvent) -> str:
    return str(((ev.facts or {}).get("urgency") or {}).get("level") or "")


def _utc(at: datetime | None, now: datetime) -> datetime | None:
    return at if at is None or at.tzinfo else at.replace(tzinfo=now.tzinfo)


# --- what each event is --------------------------------------------------------------------------------------------


def brief_of(ev: NdEvent, now: datetime) -> brief.Brief:
    """The shared format's view of an event, for either platform's text and the card."""
    f = ev.facts or {}
    age = int(_age(ev, now))  # from the first report (QA 2026-12-04)
    return brief.Brief(int(ev.virality), float(ev.virality), ev.label, ev.topic, list(f.get("tickers") or []), str(f.get("flag") or ""), True, bool(f.get("alleged")), age,
                       [virality.describe(ev.parts or {})], bool(f.get("falling")))


def _stat(title: str, tag: str, measured: tuple[str, float, float] | None) -> str:
    """The one figure the card shows large: a dollar amount from the story, or the measured move."""
    m = brief.AMOUNT.search(title or "")
    if m:  # "$1 billion" -> "$1B", "$46 million" -> "$46M": the source's own figure, written short
        return f"${m.group(1)}{'T' if m.group(2).lower() in ('trillion', 'tn') else 'B' if m.group(2).lower() in ('billion', 'bn', 'b') else 'M'}"
    if measured:
        return f"{'+' if measured[1] > 0 else '-'}{abs(measured[1]):.1f}%"
    pm = brief.PERCENT.search(title or "")
    return pm.group(0) if pm else ""


def _engagement_points(adj: dict[str, float], topic: str) -> float:
    return float(adj.get(topic, 0.0))


def discovery_points(evidence: str, lead: str, outlets: set[str]) -> float:
    """Owner, 2026-11-11: our own verified discoveries lead, generic single-publisher headlines follow. A story the desk confirmed across
    three or more independent outlets, or with a World Monitor catalog outlet among them, or from an official source earns points; the
    two-outlet floor and a single attributed outlet earn none."""
    every = {lead, *outlets}
    if evidence == "official":
        return 2.0
    if evidence != "two outlets" or len(every) < 2:
        return 0.0
    # two outlets is the evidence floor every verified story already meets: only wider confirmation earns more
    return (3.0 if len(every) >= 3 else 0.0) + (2.0 if any(sources.via(n) for n in every) else 0.0)


def score_story(v: chaos.Verdict, quotes: dict[str, sources.Quote], now: datetime, adj: dict[str, float]) -> tuple[virality.Score, dict[str, Any], str]:
    """(score, facts, headline) for a story that passed the evidence rules."""
    story, b = v.story, v.brief
    published = _utc(story.published_at, now)
    outlets = {o.source for o in v.others if o.source != story.source}
    near = {o.source for o in v.others if o.source != story.source and o.published_at and published and abs((_utc(o.published_at, now) - published).total_seconds()) <= 3 * 3600}
    measured = None
    tag = ""
    spark: list[float] = []
    claim = chaos.claim_of(story.title or "")
    lead = len(" ".join((story.title or "").split()[:3]))
    if claim is not None and claim.at < lead and published is not None:
        q = quotes.get(claim.symbol)
        if q is not None and chaos.verify(claim, q, published)[0] == "confirmed":
            group = chaos.GROUP.get(claim.symbol, "stock")
            # a US stock or index is never tagged with a rolling window (Telegram 203: a session is measured from the previous close), and a
            # tag is a real part of the move: half its alert line at least, never "(BTC -0.4% IN 1H)"
            measured = None if group in moves.EQUITY_GROUPS else moves.biggest(q, {"group": group}, published)
            if measured and measured[2] < 0.5:
                measured = None
            if measured and (claim.direction == 0 or (measured[1] > 0) == (claim.direction > 0)):
                tag = headline.price_tag(claim.asset, measured[0], measured[1])
                spark = moves.spark(q, published)
            else:
                measured = None
    age_min = max(0.0, (now - published).total_seconds() / 60) if published else 999
    if v.importance is not None:
        s = editorial.importance_score(v.importance, evidence=v.evidence, outlets=len(outlets), outlets_3h=len(near), age_minutes=age_min, title=story.title or "")
    else:
        s = virality.news(title=story.title or "", summary=story.summary or "", evidence=v.evidence, lead_topic=b.topic, outlets=len(outlets), outlets_3h=len(near),
                          age_minutes=age_min, alleged=b.alleged, tickers=b.tickers, measured_ratio=measured[2] if measured else 0.0, engagement=_engagement_points(adj, b.topic))
    bonus = discovery_points(v.evidence, story.source, outlets)
    if bonus:
        s = virality._finish({**{k: x for k, x in s.parts.items() if k != "freshness"}, "discovery": bonus}, age_min)
    head = headline.news(story.title or "", tag=tag)
    told = " ".join(f"{x.title} {x.summary or ''}" for x in [story, *v.others]) + f" {v.price_check} {tag}"
    assets = [claim.asset] if claim is not None and claim.at < lead else []  # the asset the headline leads with: "Bitcoin ... as Wall Street sells off" is Bitcoin's
    facts = {"tickers": b.tickers, "flag": b.flag, "alleged": b.alleged, "falling": b.falling, "risk": b.topic in ("hack", "scam", "failure"), "price_check": v.price_check,
             "price_tag": tag, "told": told[:4000], "assets": assets, "stat": _stat(story.title or "", tag, measured), "spark": spark,
             "published_at": published.isoformat() if published else None, "story_ids": [story.id, *[o.id for o in v.others]], "outlets": sorted({story.source, *outlets}),
             "first_reported_at": _first_report(story, v.others, now)}
    if v.importance is not None:
        facts["importance"] = {"kind": v.importance.kind, "why": v.importance.why}
    if measured and claim is not None and measured[2] >= 1 and published is not None:
        # the story's own move, past its alert line by our prices: the picture can be the real chart of it
        q = quotes[claim.symbol]
        cut = published.timestamp()
        pts = [(int(t), float(c)) for t, c, _ in q.bars if cut - 86400 <= t <= cut and c > 0]
        if len(pts) >= 10:
            step = max(1, len(pts) // 120)
            facts.update({"points": [list(x) for x in pts[::step]], "pct": round(measured[1], 2), "window": measured[0], "coin": claim.asset,
                          "name": {"OIL": "Brent crude" if claim.symbol == "BZ=F" else "WTI crude"}.get(claim.asset, claim.asset), "data_source": "Yahoo Finance"})
    return s, facts, head


def _sources(v: chaos.Verdict) -> list[dict[str, Any]]:
    out, names = [], set()
    for x in [v.story, *sorted(v.others, key=lambda o: (o.tier, o.published_at or datetime.max))]:
        if x.source not in names and (x.link or "").startswith("https://") and len(out) < 3:
            names.add(x.source)
            out.append({"name": x.source, "url": x.link, "at": x.published_at.isoformat() if x.published_at else None,
                        "title": (x.title or "")[:200], "lede": (x.summary or "")[:300]})  # confirm.origin: whose report it repeats
    return out


def _summary(v: chaos.Verdict) -> str:
    from app.newsdesk.telegram import _from_feed

    return brief.summary_short(_from_feed(v.story, v.others)[1])


# --- clustering and updates ----------------------------------------------------------------------------------------


def _same(ev: NdEvent, story: NdStory, links: set[str]) -> bool:
    """One story: the same link, a close headline, or the same names (two of them, or one and the same kind of event: Binance and a hack)."""
    if ev.key == f"story:{story.link}" or story.link in links:
        return True
    mine, theirs = checks.names(story.title), checks.names(ev.title)
    if mine and theirs and not mine & theirs:
        return False  # Bybaz hacked and Qorvex hacked are two stories, however alike the wording
    shared_names = checks.distinctive_names(story.title) & checks.distinctive_names(ev.title)
    family = next((f for f in FAMILIES if ev.topic in f), {ev.topic})
    if shared_names and ev.topic and ev.topic in ("hack", "scam", "failure", "controversy") and family & set(virality.topics_in(story.title or "")):
        return True
    # owner, 2026-11-14 (post 166: a footballer's death merged into a hospital strike on "Israeli" and "Gaza"): same-event evidence, not
    # shared countries, adjectives or ordinary words (checks.same_event)
    return checks.same_event(ev.title or "", story.title or "")


# A development must be a reported fact, not a maybe (owner, 2026-11-10: "allowed story developments contain genuinely new sourced facts").
HEDGED = re.compile(r"\b(could|may|might|would|reportedly|rumou?r\w*|sources? say|people familiar|considering|weighs?|weighing|mulls?|eyes|"
                    r"set to|expected to|poised to|likely|speculat\w*|unconfirmed)\b|\?\s*$", re.I)
CONFIRM = {"confirm", "confirms", "confirmed"}


def development(story: NdStory, parent: NdEvent, told_before: list[str] | tuple[str, ...] = ()) -> str:
    """What's materially new in this story against everything already told about it (the event out and its updates), or "" if it's the
    same news again. Only a fact the outlet reports: a hedged headline ("could", "reportedly", "set to", a question) is no development,
    and a bare "confirms" counts only from an official source."""
    title = story.title or ""
    if HEDGED.search(title):
        return ""
    told = " | ".join([str((parent.facts or {}).get("told") or parent.title), str(parent.title or ""), *told_before])
    new_usd, old_usd = brief._amount_usd(title), max((brief._amount_usd(t) for t in told.split(" | ")), default=0)
    if new_usd and old_usd and new_usd >= old_usd * 1.25:
        return "a bigger figure"
    words = {w.lower() for w in ESCALATE.findall(title)} - {w.lower() for w in ESCALATE.findall(told)}
    if story.tier != 0:
        words -= CONFIRM
    if words:
        return f"new: {sorted(words)[0]}"
    if story.tier == 0 and parent.evidence != "official":
        return "an official source"
    return ""


# --- decide --------------------------------------------------------------------------------------------------------


async def decide(db: Session, now: datetime, *, quotes: dict[str, sources.Quote], categories: dict[str, bool] | None = None,
                 desk_state: dict[str, Any] | None = None, daily: dict[str, Any] | None = None) -> dict[str, Any]:
    """One pass of the desk. Safe to run from both lanes: event keys are unique and release is one row at a time."""
    safety.migrate_pause(db, now)  # once: the old unscoped automatic market pause moves to the scope its anomalies justify (2026-11-24)
    try:  # established wars in the desk's own record (importance.established_wars): strikes inside them are significant, not major
        importance.WARS = importance.established_wars(newsworthy.told(db, now), now)
    except Exception as e:  # noqa: BLE001 - without it only Russia-Ukraine counts as established
        logger.info("newsdesk events: established wars unreadable (%s)", type(e).__name__)
    p = policy(desk_state)
    adj = engagement.adjustments(db, now)
    recent = list(db.scalars(select(NdEvent).where(NdEvent.created_at >= now - TRACK)))
    out = {"stories": 0, "updates": 0, "released": None}
    _expire(db, recent, now, p)
    # stories
    rows = list(db.scalars(select(NdStory).where(NdStory.created_at >= now - timedelta(hours=36))))
    ready, held = chaos.candidates(rows, quotes, now, max_age=p.news_ttl, categories=categories)
    for v in [*ready, *important(held, rows, now)]:
        out["stories"] += _offer_story(db, v, recent, quotes, now, adj, p)
    # the daily closes (cached 20 min) and these quotes are kept for the price checks made from them later (app/newsdesk/livedata, urgency):
    # verification only. The desk no longer turns them into market posts (the market lane does, from Hyperliquid; owner 2026-12-08)
    from app.newsdesk import datapost

    if daily is None:
        try:
            daily = await datapost.fetch_all()
        except Exception as e:  # noqa: BLE001 - without history a price check reads its own (livedata)
            logger.info("newsdesk events: daily closes: %s", type(e).__name__)
            daily = {}
    livedata.remember(quotes, daily)  # a post made from these seconds later uses them as its re-read (app/newsdesk/livedata)
    db.commit()
    out["updates"] = sum(1 for e in recent if e.kind == "update" and e.status == "candidate")
    # held figures (implausible, contradicted by a second market) are recorded and reported, and enough of them pause market posts,
    # before anything is released in this pass (app/newsdesk/safety)
    out["held"] = await safety.settle(db, now)
    released = release(db, now, p)
    db.commit()
    if released is not None:
        _render_for(db, released, now)
    out["released"] = released.id if released is not None else None
    db.commit()
    return out


def _gpu_on(db: Session) -> bool:
    from app.newsdesk import engine

    return render_queue_enabled(engine.settings_row(db).state or {})


def render_queue_enabled(state: dict[str, Any]) -> bool:
    from app.newsdesk import render_queue

    return render_queue.enabled(state)


def _render_for(db: Session, ev: NdEvent, now: datetime) -> None:
    try:
        if not _gpu_on(db):
            return
        from app.newsdesk import render_queue

        if render_queue.on_release(db, ev, now) is not None:
            db.commit()
    except Exception as e:  # noqa: BLE001
        logger.info("newsdesk events: render on release: %s", type(e).__name__)
        db.rollback()


MAJOR_KIND = {"markets": "macro", "corporate": "corporate", "geopolitics": "geopolitics", "incident": "infrastructure", "disaster": "geopolitics", "hack": "corporate"}


def _major_significance(story: NdStory) -> "editorial.Significance | None":
    from app.terminal import intel

    title = story.title or ""
    if intel.RUMOR.search(title):
        return None
    kind, why = intel.impact_class(title, story.summary or "", [], {})
    return editorial.Significance(MAJOR_KIND[kind], 28.0, f"major: {why}") if kind else None


_BROAD_KIND = (("death of a major figure", "corporate"), ("bank failure", "macro"), ("market threshold", "macro"), ("attack", "geopolitics"),
               ("military", "geopolitics"), ("deployment", "geopolitics"), ("disaster", "geopolitics"), ("central-bank", "macro"),
               ("economic data", "macro"), ("trade measure", "macro"), ("hack", "corporate"), ("failure", "corporate"))


def _broad_significance(story: NdStory, outlets: int, official: bool) -> "editorial.Significance | None":
    from app.newsdesk import importance

    d = importance.judge(story.title or "", story.summary or "", outlets=outlets, official=official)
    if importance.ORDER.get(d.tier, 0) < importance.ORDER[importance.SIGNIFICANT]:
        return None
    kind = next((k for words, k in _BROAD_KIND if words in d.reason), "corporate")
    return editorial.Significance(kind, 28.0 if d.tier == importance.MAJOR else 24.0, d.reason[:120])


def important(held: list[chaos.Verdict], rows: list[NdStory], now: datetime) -> list[chaos.Verdict]:
    """Stories the chaos filter turned away only for not being market chaos, that still matter (app/newsdesk/editorial.significance):
    geopolitics, regulation milestones, mega-cap corporate shocks, big institutions on crypto rails, large ETF flows. Verified only by an
    official source or a second outlet; a single outlet's word is not enough here."""
    out = []
    for v in held:
        if v.status not in ("rejected", "held") or not editorial.admissible(v.why):
            continue
        sig = editorial.significance(v.story.title or "", v.story.summary or "")
        if sig is None:
            # owner, 2026-11-18 replay: "Nasdaq enters correction as Wall Street sells off" and "Nvidia beats estimates as revenue jumps 103%
            # to $115.8 billion" (two outlets each) never became events: neither chaos nor significance() reads them as news that matters
            sig = _major_significance(v.story)
        others = editorial.corroborating(v.story, rows)
        if sig is None:
            # owner QA 2026-12-04: "Remove the restrictive market chaos filter and replace it with broad editorial significance." Anything
            # the general editor judges significant or major (a major figure's death, a bank failure, a depeg, a yield or currency
            # threshold, an attack, a disaster...) is a candidate, verified like the rest (an official source or a second outlet)
            sig = _broad_significance(v.story, len({o.source for o in others} | {v.story.source}), v.story.tier == 0)
        if sig is None:
            continue
        evidence = "official" if v.story.tier == 0 else "two outlets" if {o.source for o in others} - {v.story.source} else ""
        if not evidence:
            continue
        b = brief.assess(v.story, others, now)
        b.topic, b.falling = sig.kind, False
        b = brief.relabel(b, strong=True)
        out.append(chaos.Verdict(v.story, "post", "", evidence, b, others, "", importance=sig))
    return out


def _expire(db: Session, recent: list[NdEvent], now: datetime, p: Policy = POLICY) -> None:
    for e in recent:
        if e.status == "candidate" and e.expires_at is not None and _utc(e.expires_at, now) <= now:
            if verified_important(e) and _age(e, now) < p.hold_hours.total_seconds() / 60:
                e.expires_at = now + p.hold_hours - timedelta(minutes=_age(e, now))  # held: eligible until hold_hours after it broke
                continue
            e.status = "missed"
            e.why = e.why or "no slot before it went stale"


def _insert(db: Session, recent: list[NdEvent], ev: NdEvent) -> bool:
    try:
        with db.begin_nested():
            db.add(ev)
            db.flush()
    except IntegrityError:
        return False
    recent.append(ev)
    return True


def _offer_story(db: Session, v: chaos.Verdict, recent: list[NdEvent], quotes: dict[str, sources.Quote], now: datetime, adj: dict[str, float], p: Policy) -> int:
    story = v.story
    links = {story.link, *[o.link for o in v.others]}
    match = None
    for ev in sorted(recent, key=lambda e: e.id or 0):
        horizon = TRACK if ev.status == RELEASED else timedelta(hours=24)  # a story out there is tracked for five days (Viral Engine 2.0)
        if ev.status in ("missed", "rejected"):
            continue  # an earlier telling that never went out (it expired waiting) mustn't swallow the story's later, fresher tellings
        if ev.kind in ("news", "update") and _same(ev, story, {str(x.get("url")) for x in ev.sources or []}) and _utc(ev.created_at, now) >= now - horizon:
            match = ev if ev.parent_id is None else (db.get(NdEvent, ev.parent_id) or ev)  # an update's story is its original's
            break
    if match is None and any(r.key == f"story:{story.link}" for r in recent):
        return 0
    score, facts, head = score_story(v, quotes, now, adj)
    if match is not None and match.status != RELEASED:
        lead_story = ((match.facts or {}).get("story_ids") or [None])[0]
        if match.status == "candidate" and (lead_story == story.id or score.total > match.virality):
            _fill(match, v, score, facts, head, now, quotes, adj, p.experiments)  # the leading story scored now (it fades as it ages), or a stronger telling of it
        elif match.status == "candidate":
            if not checks.corroborates(match.title or "", story.title or "", b_lede=story.summary or "",
                                       a_lede=next((str(x.get("lede") or "") for x in match.sources or [] if isinstance(x, dict)), "")):
                return 0  # one story (_same) but not a second report of this event: never counted as another outlet (2026-12-17 audit)
            match.sources = _merge_sources(match.sources, _sources(v))
            match.facts = {**(match.facts or {}), "outlets": sorted(set((match.facts or {}).get("outlets") or []) | set(facts["outlets"]))}
        return 0
    if match is not None:
        if any(story.link == str(x.get("url")) for e in recent if e.id == match.id or e.parent_id == match.id for x in e.sources or []):
            return 0
        kids = list(db.scalars(select(NdEvent).where(NdEvent.parent_id == match.id, NdEvent.status.in_(("candidate", RELEASED)))))
        what = development(story, match, [str(k.title or "") for k in kids])
        if not what or len(kids) >= p.updates_per_story or any(story.link == str(x.get("url")) for k in kids for x in k.sources or []):
            return 0
        ev = NdEvent(key=f"update:{story.link}"[:200], kind="update", parent_id=match.id, first_seen=now, expires_at=now + p.news_ttl / 2, status="candidate")
        _fill(ev, v, score, facts, head, now, quotes, adj, p.experiments)
        first = _utc(match.released_at, now)
        ev.facts = {**ev.facts, "development": what, "assets": [], "kicker": f"UPDATE · first reported {first.day} {first:%b}" if first else "UPDATE",
                    "development_source": {"outlet": story.source, "url": story.link, "headline": story.title, "since": parent_told(match)}}
        ev.topic = match.topic or ev.topic
        _inherit_magnitude(ev, match)
        return 1 if _insert(db, recent, ev) else 0
    published = _utc(story.published_at, now) or now
    first = datetime.fromisoformat(facts["first_reported_at"]) if facts.get("first_reported_at") else published
    ev = NdEvent(key=f"story:{story.link}"[:200], kind="news", first_seen=now, expires_at=min(published, _utc(first, now) or published) + p.news_ttl,
                 status="candidate")
    _fill(ev, v, score, facts, head, now, quotes, adj, p.experiments)
    if not _insert(db, recent, ev):
        return 0
    _measure(ev, "candidate", db)
    return 1


def _measure(ev: NdEvent, stage: str, db: Session | None = None) -> None:
    """One production log line per candidate (owner, 2026-11-19: validate the gate on NEW real events, rejected ones included): the
    audience score, evidence, decision and exact reason, and what the extraordinary path would do. Log only: never changes a decision."""
    import json

    try:
        out = newsworthy.shadow(ev.title or ev.headline or "", ev.summary or "", outlets=len(outlets_of(ev)), evidence=str(ev.evidence or ""))
        if db is not None:  # story memory's view (shadow: the repeat gate already decided), owner 2026-11-19
            from app.newsdesk import memory

            out["memory"] = memory.followup(db, ev.title or ev.headline or "", ev.summary or "")
        logger.info("editorial candidate: %s", json.dumps({"id": ev.id, "stage": stage, "kind": ev.kind, "virality": int(ev.virality or 0), **out},
                                                         ensure_ascii=False))
        if db is not None:  # kept in production (app/newsdesk/validation): Terminal › Settings › Validation
            from app.newsdesk import validation

            validation.record_candidate(db, ev, out)
    except Exception as e:  # noqa: BLE001
        logger.info("editorial candidate: #%s not measured (%s)", ev.id, type(e).__name__)


def _inherit_magnitude(ev: NdEvent, parent: NdEvent) -> None:
    """An update is as big as its story: "Binance CFO steps down after record hack" carries the $6.3B of the hack it follows, though its own
    headline names no figure. Only the magnitude is inherited; severity, evidence and freshness stay the update's own."""
    parts = dict(ev.parts or {})
    own, theirs = float(parts.get("magnitude") or 0), float((parent.parts or {}).get("magnitude") or 0)
    if theirs <= own:
        return
    fresh = float(parts.get("freshness") or 1.0)
    parts["magnitude"] = theirs
    ev.parts = parts
    ev.virality = float(max(0, min(100, int(round(ev.virality + (theirs - own) * fresh)))))


def _merge_sources(a: list[Any], b: list[Any]) -> list[Any]:
    out, names = [], set()
    for x in [*(a or []), *(b or [])]:
        if x.get("name") not in names and len(out) < 3:
            names.add(x.get("name"))
            out.append(x)
    return out


ANGLE_MAX = 5.0  # the most a strong factual hook adds when slot stories are ranked; the score and every bar are judged without it


def _angle(ev: NdEvent, v: chaos.Verdict, quotes: dict[str, sources.Quote] | None, now: datetime, adj: dict[str, float] | None, experiments: bool = True) -> None:
    """Viral Engine 2.0: pitch the story five ways (app/newsdesk/viral), keep the plan on the event, and let a strong factual hook rank it
    a little higher among stories that already cleared the bar (facts.angle_bonus). Never raises: a story without a plan is simply posted
    the way it was before."""
    from app.newsdesk import viral

    try:
        learned = {k.split(":", 1)[1]: x for k, x in (adj or {}).items() if k.startswith("hook:")}
        since = _utc(v.story.published_at, now) or _utc(ev.first_seen, now)
        pl = viral.plan(ev, [v.story, *v.others], quotes, now, learned, since=since, experiments=experiments)
    except Exception as e:  # noqa: BLE001
        logger.info("newsdesk events: no viral plan for %s (%s)", ev.key, type(e).__name__)
        return
    bonus = round(max(0.0, min(ANGLE_MAX, (pl.chosen.score - 40) / 8)), 1) if pl.chosen is not None else 0.0
    ev.facts = {**(ev.facts or {}), "viral": pl.out(), "angle_bonus": bonus}


def _fill(ev: NdEvent, v: chaos.Verdict, score: virality.Score, facts: dict[str, Any], head: str, now: datetime,
          quotes: dict[str, sources.Quote] | None = None, adj: dict[str, float] | None = None, experiments: bool = True) -> None:
    b = v.brief
    ev.title, ev.headline, ev.summary = (v.story.title or "")[:300], head[:300], _summary(v)
    ev.topic, ev.evidence, ev.category = b.topic, v.evidence, v.story.category or "viral"
    # what the story is worth before freshness fades it, the best yet: the slot bar is judged on this (slots are 4 h apart; news_ttl caps age)
    fresh = float((score.parts or {}).get("freshness") or 1.0)
    peak = max(float((ev.facts or {}).get("peak") or 0), round(float(score.total) / max(fresh, 0.55)))
    kept = {k: (ev.facts or {})[k] for k in ("blocked",) if k in (ev.facts or {})}  # the owner's block survives a re-scoring
    old_first = (ev.facts or {}).get("first_reported_at")
    if old_first and (not facts.get("first_reported_at") or str(old_first) < str(facts["first_reported_at"])):
        facts = {**facts, "first_reported_at": old_first}  # the first report never moves later as newer outlets join (QA 2026-12-04)
    ev.virality, ev.parts, ev.facts, ev.sources = float(score.total), score.parts, {**facts, "peak": peak, **kept}, _sources(v)
    if quotes is not None:
        _angle(ev, v, quotes, now, adj, experiments)


# --- release -------------------------------------------------------------------------------------------------------


def _outage_story(ev: NdEvent) -> bool:
    """An infrastructure outage (app/newsdesk/incidents), whichever path admitted it (importance, or the chaos filter's "failure" topic). An
    exchange's halt that is still in force stays news for longer (withdrawals frozen); a resolved one does not."""
    from app.newsdesk import incidents

    inc = incidents.detect(ev.title or "")
    return inc is not None and (inc.kind != "exchange" or inc.resolved)


def release(db: Session, now: datetime, p: Policy = POLICY) -> NdEvent | None:
    """At most one event per pass. The best candidate that fits the plan goes; the others say why they wait."""
    out = [e for e in db.scalars(select(NdEvent).where(NdEvent.status == RELEASED, NdEvent.released_at >= now - timedelta(hours=24)))
           if not refused_by_checks(e)]  # a story that went out nowhere holds back no other (the gap, the asset, the subject)
    waiting = sorted(db.scalars(select(NdEvent).where(NdEvent.status == "candidate")), key=lambda e: (-e.virality, e.id))
    held = [e for e in waiting if held_market(db, e)]
    for e in held:  # a pause, or a move no second market confirmed: it waits (and expires); news goes on. Said on each one
        why = held_market(db, e)
        if why.startswith("market-data posts are paused"):
            why += " (" + str(_pause_reason(db) or "owner") + ")"
        importance.record(e, importance.judge_event(e, _age(e, now)), "safety", "held", now, why)
    if held:
        waiting = [e for e in waiting if e not in held]
    over = []
    for e in waiting:  # owner, 2026-12-04: one market budget for every route (app/newsdesk/marketlane.desk_budget)
        if market_post(e) and (why := _market_budget(db, e, now)):
            importance.record(e, importance.judge_event(e, _age(e, now)), "safety", "held", now, f"market budget: {why}")
            over.append(e)
    if over:
        waiting = [e for e in waiting if e not in over]
    if not waiting:
        return None
    return _release_slot(db, now, p, out, waiting)


def memory(db: Session, ev: NdEvent, covered: list[editorial.Covered], now: datetime) -> str:
    """THE repeat check (owner, 2026-11-23: one decision pipeline): is this event already out, on any lane, with nothing materially new?
    One question, asked once at release for every candidate (review); after the release only the publish gate's per-platform guard (gate.repeat_problem) is asked again. Four detectors behind it, strictest first: the
    story signature against released events (editorial.repeat_verdict, which knows a material development), what the channel actually
    delivered this week (quality.already_posted, by story identity), the event family across every lane (newsworthy.repeat_of: Telegram,
    X, Trending, the Terminal; same figure, same death toll), and one incident told in other words (_same_incident, which turns a material
    development into an update that replies to the original). Returns the reason ("" when it is new). A repeat is folded away for good
    (status superseded)."""
    if _repeat(ev, covered, now):
        return ev.why or "a repeat of a story already out"
    told = quality.already_posted(db, ev, now)
    if told:
        ev.status, ev.why = "superseded", told
        return told
    title = ev.title or ev.headline or ""
    rep = newsworthy.repeat_of(title, ev.summary or "", newsworthy.told(db, now, skip_event=ev.id, platform="telegram"), now)
    if rep:
        ev.status, ev.why = "superseded", f"a repeat: {rep}"
        return ev.why
    return _same_incident(db, ev, now)


def _root(db: Session, ev: NdEvent) -> NdEvent:
    seen = 0
    while ev.parent_id and seen < 10:
        parent = db.get(NdEvent, ev.parent_id)
        if parent is None:
            break
        ev, seen = parent, seen + 1
    return ev


def _same_incident(db: Session, ev: NdEvent, now: datetime, p: "Policy | None" = None) -> str:
    """One incident told in other words (quality.same_incident), against what was released in the last 72 hours. Nothing new: folded away
    (superseded). A material development (quality.incident_development): it goes as an UPDATE of the original (kind update, parent_id: the
    lanes reply to the original), at most updates_per_story per story. Owner, 2026-11-23: no duplicates, never at the cost of a real
    development."""
    if ev.kind not in ("news", "update"):
        return ""
    p = p or POLICY
    title = ev.title or ev.headline or ""
    out = list(db.scalars(select(NdEvent).where(NdEvent.status == RELEASED, NdEvent.id != ev.id, NdEvent.kind.in_(("news", "update")),
                                                NdEvent.released_at >= now - timedelta(hours=quality.INCIDENT_WINDOW_H))))
    same = [e for e in out if quality.same_incident(e.title or e.headline or "", title, (now - _utc(e.released_at, now)).total_seconds() / 3600)]
    if not same:
        return ""
    root = _root(db, min(same, key=lambda e: _utc(e.released_at, now)))
    if ev.kind == "update" and ev.parent_id == root.id:
        return ""  # already this story's update: the update rules (events.development) decided
    thread = [root] + list(db.scalars(select(NdEvent).where(NdEvent.parent_id == root.id, NdEvent.status == RELEASED)))
    dev = quality.incident_development(title, ev.summary or "", [e.title or e.headline or "" for e in thread])
    if not dev:
        ev.status, ev.why = "superseded", f"the same incident as #{root.id} (\"{(root.headline or root.title or '')[:80]}\"), nothing materially new"
        ev.facts = {**(ev.facts or {}), "merged_into": root.id}
        return ev.why
    updates = sum(1 for e in thread if e.id != root.id)
    if updates >= p.updates_per_story:
        ev.status, ev.why = "superseded", f"a development of #{root.id} ({dev}), but it already had {updates} updates"
        return ev.why
    ev.kind, ev.parent_id = "update", root.id
    ev.facts = {**(ev.facts or {}), "development": dev, "new_because": dev}
    return ""


def review(db: Session, waiting: list[NdEvent], now: datetime, p: Policy, out: list[NdEvent]) -> list[tuple[NdEvent, "importance.Decision"]]:
    """Every waiting candidate, through the one pipeline, in this order: the owner's block, the repeat check, the rules that keep a thread
    coherent (an update needs its original out; a second move on one asset is an update), then the editor's judgement (app/newsdesk/
    importance). Each refusal is recorded on the event with its reason (facts.decisions; ev.why). Returns the eligible ones with their
    verdicts, best first: tier, then score (+ the priority subjects' bonus and a strong angle, - the diversity penalty)."""
    from app.config.settings import get_settings
    from app.newsdesk import readers, tgformat

    covered = editorial.coverage(db, now)
    keep: list[tuple[NdEvent, importance.Decision]] = []
    for ev in waiting:
        age = _age(ev, now)
        if _blocked(ev):
            importance.record(ev, None, "owner", "held", now, ev.why)
            continue
        rep = memory(db, ev, covered, now)
        if rep:
            importance.record(ev, None, "repeat", "refused", now, rep)
            continue
        if ev.kind == "update":
            parent = db.get(NdEvent, ev.parent_id) if ev.parent_id else None
            if parent is None or parent.status != RELEASED:
                importance.record(ev, None, "thread", "waiting", now, "an update: its original never went out")
                continue
        if ev.kind in ("news", "update") and age > INCIDENT_SLOT_MAX_MIN and _outage_story(ev):
            importance.record(ev, None, "recency", "refused", now, f"an infrastructure incident first reported {int(age)} min ago: news while it happens")
            continue
        d = importance.judge_event(ev, age)
        if ev.kind in ("news", "update") and (hold := next((f for f in d.facts if f in importance.HOLD), None)):
            from app.newsdesk import confirm

            importance.record(ev, d, "verify", "waiting", now, f"{hold} ({confirm.confirmed(ev, strict=hold == importance.AWAITING)[1]})")  # owner, 12-04
            continue
        if ev.kind == "update" and d.tier == importance.NOISE and (ev.facts or {}).get("development"):
            # a material development of a story we told (events.development measured it) is worth telling, at least as notable
            d = importance.Decision(importance.NOTABLE, importance.TIER_AT[-1][1], f"notable: an update ({(ev.facts or {})['development']})", d.facts, d.parts, d.verified)
        if d.tier == importance.NOISE and (saga := saga_chapter(db, ev, now)):
            d = importance.Decision(importance.NOTABLE, importance.TIER_AT[-1][1], f"notable: {saga}", d.facts, d.parts, True)
        if d.tier == importance.NOISE:
            importance.record(ev, d, "judge", "refused", now)
            continue
        if why := tgformat.refused_everywhere(get_settings(), ev, now, d.reason if d.tier == importance.MAJOR else ""):
            importance.record(ev, d, "relevance", "refused", now, why)  # never takes a slot both platforms would then refuse
            continue
        keep.append((ev, d))

    def order(x: tuple[NdEvent, importance.Decision]) -> tuple[int, float, int]:
        ev, d = x
        bonus = (p.priority_bonus if priority(ev, p) else 0) + float((ev.facts or {}).get("angle_bonus") or 0)
        bonus += readers.rank_bonus(db, ev)  # what readers enjoy (app/newsdesk/readers): +/-4 at most, ranking only, 0 unless live
        return (-d.rank, -(d.score + bonus - editorial.diversity(ev, covered, now)[0]), ev.id)

    return sorted(keep, key=order)


# Owner, 2026-11-24: "Do not impose an arbitrary daily limit on genuinely major breaking news." There is no daily count for MAJOR stories or
# MAJOR market moves (it was 6 and 3 a day). What stays: the minimum gap between posts, the asset cooldown, the repeat check (one event, one
# post) and a BURST guard, which is a malfunction detector, not a quota: more than MAJOR_BURST distinct majors released inside BURST_WINDOW
# means a feed or a judgement is probably broken; the next one waits for a person and the owner is told.
MAJOR_BURST = 4
BURST_WINDOW = timedelta(minutes=60)
MAJOR_PER_DAY = None  # removed 2026-11-24 (kept as a name for old imports)


def major_burst(out: list[NdEvent], now: datetime) -> str:
    """Why a major is held as a probable malfunction ("" = it isn't)."""
    recent = [e for e in out if (e.facts or {}).get("major") or (e.facts or {}).get("market_major")]
    recent = [e for e in recent if now - _utc(e.released_at, now) < BURST_WINDOW]
    if len(recent) >= MAJOR_BURST:
        return (f"{len(recent)} major posts in the last {int(BURST_WINDOW.total_seconds() // 60)} minutes: an unusual burst, held for a person "
                "(a feed or the judgement may be broken)")
    return ""


def _release(db: Session, ev: NdEvent, d: "importance.Decision", now: datetime, slot_kind: str, why: str, extra: dict[str, Any] | None = None) -> NdEvent | None:
    """The factual checks, then the release. A post that fails the checks is rejected with the reason and the next candidate is tried."""
    age = _age(ev, now)
    f = ev.facts or {}
    if ev.kind == "update":
        label = brief.UPDATE
    elif ev.kind == "data":
        label = ""
    else:
        label = virality.label_for(int(max(ev.virality, d.score)), topic=ev.topic, strong=ev.evidence in STRONG, age_minutes=age, risk=bool(f.get("risk")))
        if ev.kind in ("news",) and not (d.tier == importance.MAJOR and age <= 90):
            label = ""  # BREAKING / JUST IN only for a major event within 90 minutes of the first report (owner, 2026-11-18)
    if ev.kind in ("news", "update"):
        # owner, 2026-11-18: "why should anyone care, and is it new on ANY lane?" asked of EVERY release, breaking and flexible pacing alike.
        # It was asked only by the slot and market-major paths, which e3b8373 / 7ec5344 / 6b75b15 removed: from then on the verdict was
        # measured (nd_validation) but never applied (2026-12-17 audit: event #2766 measured REJECT at 17:16, Telegram message 413 at 17:24).
        nw_why, _ = _newsworthy(db, ev, label, now)  # the label stays the importance tier's (major, within 90 minutes)
        if nw_why:
            if newsworthy_mode() == "enforce":
                ev.why = nw_why
                importance.record(ev, d, "newsworthy", "refused", now, nw_why)
                return None  # held, with its reason; it is asked again next pass (a second outlet or a development can change it)
            logger.info("editorial gate (shadow, NEWSDESK_NEWSWORTHY_GATE=shadow): #%s released although: %s", ev.id, nw_why[:200])
    problem = preflight(ev, label, now)
    if problem:  # both platforms must be able to carry it, or neither does
        ev.status = "rejected"
        importance.record(ev, d, "checks", "rejected", now, f"failed the checks: {problem}")
        return None
    ev.status, ev.slot, ev.released_at, ev.label = RELEASED, slot_kind, now, label
    ev.facts = {**(ev.facts or {}), "latency": latency(ev, now), **(extra or {})}
    if market_post(ev):
        from app.newsdesk import marketlane

        marketlane.count_desk(db, now, _market_major(ev))
    if d.tier == importance.MAJOR:
        ev.facts = {**ev.facts, "major": d.reason}
    editorial.stamp(ev, now)
    importance.record(ev, d, "release", "released", now, f"{why}: {d.reason}" + (f"; new because {f['new_because']}" if f.get("new_because") else ""))
    ev.x_status = ev.tg_status = "pending"
    logger.info("newsdesk events: released #%s (%s, %s, score %.0f) [%s] (event %s min, seen %s min ago): %s", ev.id, why, d.tier, d.score, ev.evidence,
                ev.facts["latency"]["event_to_release_min"], ev.facts["latency"]["detect_to_release_min"], (ev.headline or "")[:100])
    return ev


SIGNIFICANT_BREAKING_PER_DAY = 4  # owner, 2026-12-03: significant verified news breaks on both platforms (a few a day, majors uncounted)


def _significant_breaks() -> bool:
    """NEWSDESK_SIGNIFICANT_BREAKING=on: a SIGNIFICANT story confirmed by two outlets is posted at once (owner, 2026-12-03). off: only majors."""
    from app.config.settings import get_settings

    return str(getattr(get_settings(), "newsdesk_significant_breaking", "off")) == "on"


def _release_slot(db: Session, now: datetime, p: Policy, out: list[NdEvent], waiting: list[NdEvent]) -> NdEvent | None:
    """Every release, importance first (owner, 2026-11-23; flexible pacing since 2026-12-04):
    1. a MAJOR verified story goes now, outside the diversity rule and any daily count; only the minimum gap between posts and the burst
       guard (MAJOR_BURST in BURST_WINDOW) hold it. A SIGNIFICANT story confirmed by two outlets may break too when
       NEWSDESK_SIGNIFICANT_BREAKING is on, within SIGNIFICANT_BREAKING_PER_DAY and two in six hours;
    2. otherwise the best story goes once the spacing for its tier has passed (_release_flow); a story failing the factual checks is
       rejected and the next one is tried; every candidate that waits says why (tier, score, reason)."""
    ranked = review(db, waiting, now, p, out)
    day = [e for e in out if now - _utc(e.released_at, now) < timedelta(hours=24)]
    last = max((_utc(e.released_at, now) for e in day), default=None)
    gap_ok = last is None or now - last >= p.min_gap
    majors_today = sum(1 for e in day if (e.facts or {}).get("major"))
    breaking_today = sum(1 for e in day if e.slot == "breaking" and not (e.facts or {}).get("major") and not (e.facts or {}).get("market_major"))
    covered = editorial.coverage(db, now)
    # 2. breaking
    six_h = sum(1 for e in day if e.slot == "breaking" and not (e.facts or {}).get("major") and not (e.facts or {}).get("market_major")
                and now - _utc(e.released_at, now) < timedelta(hours=6))

    for ev, d in ranked:
        # owner, 2026-11-23: immediate breaking ONLY for verified MAJOR events; significant and notable stories are paced
        if ev.kind not in ("news", "update") or not d.verified or _age(ev, now) > p.breaking_max_age.total_seconds() / 60:
            continue
        if d.tier != importance.MAJOR:
            # owner, 2026-12-03 URGENT: "Publish significant verified breaking news on both Telegram and X." A SIGNIFICANT story confirmed by two
            # outlets breaks too, at most SIGNIFICANT_BREAKING_PER_DAY a day and 2 in six hours; anything less is paced.
            if not (_significant_breaks() and d.tier == importance.SIGNIFICANT and len(outlets_of(ev)) >= 2
                    and breaking_today < SIGNIFICANT_BREAKING_PER_DAY and six_h < 2):
                _note_breaking_miss(ev, f"{d.tier}, not major: it takes the next slot", now)
                continue
        held = "" if gap_ok else f"under {int(p.min_gap.total_seconds() // 60)} minutes since the last post"
        held = held or major_burst(out, now)  # never a daily count (owner, 2026-11-24)
        if held:
            _note_breaking_miss(ev, held, now)
            importance.record(ev, d, "breaking", "waiting", now, f"{d.tier}, held from breaking: {held}")
            continue
        rel = _release(db, ev, d, now, "breaking", f"breaking ({d.tier}, confirmed by {len(outlets_of(ev))} outlets), posted now")
        if rel is not None:
            return rel
    # 2. flexible pacing: the best story goes once the spacing for its tier has passed (owner QA 2026-12-04)
    return _release_flow(db, now, p, out, ranked, last, covered)


def _release_flow(db: Session, now: datetime, p: Policy, out: list[NdEvent], ranked: list[tuple[NdEvent, "importance.Decision"]],
                  last: datetime | None, covered: Any) -> NdEvent | None:
    """Flexible pacing: a significant story waits FLOW_GAP after the last post, a notable one longer and only while it is fresh and verified;
    diversity ranks and holds a notable story from a desk that just posted twice, never a significant one; no fixed hours, no daily quota."""
    day = [e for e in out if now - _utc(e.released_at, now) < timedelta(hours=24)]
    if len(day) >= FLOW_SAFETY_PER_DAY:
        for ev, d in ranked:
            importance.record(ev, d, "pacing", "waiting", now, f"{len(day)} posts in 24 hours: the safety guard (a malfunction check, not a quota)")
        return None
    for ev, d in ranked:
        gap = FLOW_GAP.get(d.tier, FLOW_GAP["notable"])
        if last is not None and now - last < gap:
            importance.record(ev, d, "pacing", "waiting", now, f"{d.tier}: next post {int((gap - (now - last)).total_seconds() // 60) + 1} min after the spacing ({d.reason})")
            continue
        limit = FLOW_MAX_AGE.get(d.tier)
        if limit is not None and ev.kind in ("news", "update") and _age(ev, now) > limit.total_seconds() / 60:
            importance.record(ev, d, "pacing", "refused", now, f"a {d.tier} story first reported {int(_age(ev, now))} min ago: no longer news")
            continue
        if d.tier == importance.NOTABLE and ev.kind in ("news", "update"):
            if not d.verified:
                importance.record(ev, d, "pacing", "waiting", now, f"a notable story from one outlet: it goes only once confirmed ({d.reason})")
                continue
            if _age(ev, now) > FLOW_NOTABLE_MAX_AGE.total_seconds() / 60:
                importance.record(ev, d, "pacing", "refused", now, f"a notable story first reported {int(_age(ev, now))} min ago: no longer news")
                continue
            run = editorial.diversity(ev, covered, now)[1]
            if run:
                importance.record(ev, d, "diversity", "waiting", now, f"{run} (a notable story; significant ones are never held by it)")
                continue
        rel = _release(db, ev, d, now, "slot", f"flexible pacing: {d.tier}, {int((now - last).total_seconds() // 60) if last else 'no'} min since the last post")
        if rel is not None:
            return rel
    return None


STRONG_BYPASS_PER_DAY = 3  # owner, 2026-11-18: strong (not major) stories that may break through the lane's limits in 24 h


def newsworthy_mode() -> str:
    """NEWSDESK_NEWSWORTHY_GATE: "shadow" (the default since the owner's 12-17 decision: measured and recorded only) or "enforce" (a REJECT holds the story)."""
    from app.config.settings import get_settings

    return "shadow" if str(getattr(get_settings(), "newsdesk_newsworthy_gate", "shadow") or "shadow") == "shadow" else "enforce"


def delivery_newsworthy(db: Session, ev: NdEvent, now: datetime) -> str:
    """Asked by every platform before it delivers a news story or update (editorial.delivery_gate): "" to go ahead, or why not.
    The verdict given at release stands (judging again with a later rule refused released events on both platforms, e3b8373); an event
    with no verdict (released before the gate was restored, or taken up by a path that never asked it, such as the Telegram substitute)
    is judged now, once, and its verdict kept."""
    if getattr(ev, "kind", "") not in ("news", "update") or newsworthy_mode() != "enforce":
        return ""
    v = (ev.facts or {}).get("newsworthy")
    if isinstance(v, dict) and v.get("ok") is False:
        return f"not newsworthy: {v.get('why') or 'refused by the editorial gate'}"
    if isinstance(v, dict) and (v.get("ok") is True or v.get("why")):
        return ""  # passed (records from before 2026-12-17 have no "ok": they were only written on a pass)
    why, _ = _newsworthy(db, ev, "", now)
    return f"not newsworthy: {why.removeprefix('not published: ')}" if why else ""


def _newsworthy(db: Session, ev: NdEvent, label: str, now: datetime) -> tuple[str, str]:
    """The last editorial question before any release, slot or breaking (owner, 2026-11-18): why should anyone care, and is it new on ANY
    lane (Telegram, X, Trending, released events)? Returns (why not, or "", the label it may carry). A slot is never filled for its own
    sake: when nothing passes, the slot stays empty. BREAKING / JUST IN only for a MAJOR consequence within 90 minutes of the first report."""
    title = ev.title or ev.headline or ""
    if ev.kind not in ("news", "update"):  # a market move's repeat check is the release's own (memory), run before this
        return "", label
    # a release goes to both platforms: it is a repeat when the channel already carried the event (X then skips it on its own if X did)
    a = newsworthy.judge(db, title, ev.summary or "", now, age_min=_age(ev, now), skip_event=ev.id, platform="telegram", outlets=len(outlets_of(ev)))
    try:  # Intelligence shadow (app/intel/gate): records what the semantic gate would decide; off by default, never changes this decision
        from app.intel import gate

        gate.observe(db, "newsdesk", f"event:{ev.id}", title, ev.summary or "", sorted(outlets_of(ev)), a.ok, evidence=ev.evidence or "",
                     rules_assessment=a, now=now)
    except Exception:  # noqa: BLE001
        logger.debug("intel shadow hook failed", exc_info=True)
    if not a.ok:
        if newsworthy_mode() == "enforce":  # in shadow the story is not held by this, so it is no reason it did not break
            _note_breaking_miss(ev, a.reason, now)
        logger.info("editorial gate: #%s refused (interest %s): %s | %s", ev.id, a.interest, a.reason[:200], title[:100])
        from app.newsdesk import validation

        validation.record_gate(db, ev, False, a.interest, a.reason)
        ev.facts = {**(ev.facts or {}), "newsworthy": {"ok": False, "why": a.reason[:400], "interest": a.interest, "at": now.isoformat()}}
        return f"not published: {a.reason}", label
    ev.facts = {**(ev.facts or {}), "newsworthy": {"ok": True, "why": a.why, "strength": a.strength, "stop_scroll": a.stop_scroll, "parts": a.parts,
                                                   "interest": a.interest, "at": now.isoformat()}}
    logger.info("editorial gate: #%s qualifies (%s, interest %s): %s | %s", ev.id, a.strength, a.interest, (a.pitch or a.why)[:160], title[:100])
    from app.newsdesk import validation

    validation.record_gate(db, ev, True, a.interest, a.pitch or a.why)  # measured in production (owner, 2026-11-18)
    if ev.kind == "update" or not label:
        return "", label
    return "", (label if a.strength == "major" and _age(ev, now) <= 90 else "")


def verified_major(ev: NdEvent) -> bool:
    """Two or more independent credible outlets on a major event, whatever topic the desk filed it under (production replay: the Apple
    outage was filed as a stock "move", so verified_important said no)."""
    return ev.kind in ("news", "update") and ev.evidence in CREDIBLE and len(outlets_of(ev)) >= 2 and bool(major_breaking(ev))


def major_breaking(ev: NdEvent) -> str:
    """Why this verified news event is major enough to break through the lane's spacing and caps (app/terminal/intel.impact_class), or "".
    Never a hedged or speculative report; two or more independent outlets are already required (verified_important)."""
    from app.newsdesk import incidents
    from app.terminal import intel

    title = ev.title or ""
    if ev.kind not in ("news", "update") or intel.RUMOR.search(title):
        return ""
    names = outlets_of(ev)
    inc = incidents.detect(title, ev.summary or "")
    parts = {"incident": {"major": True, "verified": len(names) >= 2, "label": inc.label}} if inc is not None and inc.major else {}
    srcs = [{"source": "news", "outlet": n, "title": title, "reliable": True, "extra": {}} for n in names]
    kind, why = intel.impact_class(title, ev.summary or "", srcs, parts)
    return why if kind else ""


_MISSES_LOGGED: dict[tuple[int, str, str], None] = {}


def _note_breaking_miss(ev: NdEvent, reason: str, now: datetime) -> None:
    """Why a fresh, verified important story did not break between slots: kept on the event (facts.breaking_miss, Admin shows facts) and
    logged once per reason, so production shows exactly what held a story back (2026-11-16: the Iran drone strike on a US base in Bahrain
    waited 130 minutes for a slot and nothing said why)."""
    f = ev.facts or {}
    if f.get("breaking_miss") != reason:
        ev.facts = {**f, "breaking_miss": reason}
    key = (ev.id, ev.title or "", reason)  # the facts are rewritten when a story is re-scored, so the log keeps its own memory (per process)
    if key in _MISSES_LOGGED:
        return
    _MISSES_LOGGED[key] = None
    while len(_MISSES_LOGGED) > 2000:
        _MISSES_LOGGED.pop(next(iter(_MISSES_LOGGED)))
    logger.info("newsdesk events: #%s not breaking (%s) [%s %s, %d outlets, %d min old]: %s", ev.id, reason, int(ev.virality), ev.evidence,
                len(outlets_of(ev)), int(_age(ev, now)), (ev.headline or ev.title or "")[:100])


TRACK = timedelta(days=5)  # how long a story we posted is followed for material developments (updates_per_story caps how many go out)


def parent_told(parent: NdEvent) -> str:
    return str((parent.facts or {}).get("told") or parent.title or "")[:200]


def _repeat(ev: NdEvent, covered: list[editorial.Covered], now: datetime) -> bool:
    """The same story as one already out, with nothing materially new: folded away for good (status superseded), with the reason."""
    v = editorial.repeat_verdict(ev, covered, now)
    if v.ok:
        if v.reason:
            f = ev.facts or {}
            src = f.get("development_source") or {}
            reason = v.reason
            if ev.kind == "update" and f.get("development"):
                reason += f" ({f['development']}" + (f", reported by {src.get('outlet')}: \"{str(src.get('headline') or '')[:120]}\"" if src else "") + ")"
            ev.facts = {**f, "new_because": reason}
        return False
    ev.status, ev.why = "superseded", v.reason
    ev.facts = {**(ev.facts or {}), "merged_into": v.same_as}
    return True


def _blocked(ev: NdEvent) -> bool:
    """The owner blocked this candidate from Admin's preview queue: it waits, never released, until unblocked."""
    b = (ev.facts or {}).get("blocked") or {}
    if b.get("on"):
        ev.why = "blocked by the owner" + (f": {b.get('reason')}" if b.get("reason") else "")
        return True
    return False


FAILED = ("missed", "failed", "skipped", "uncertain")


ALERT_HOURS = 6
_alerted: dict[str, datetime] = {}  # this process: each alert key handled once per ALERT_HOURS, even while the owner chat is unset (no log spam)


def _fresh(key: str, now: datetime) -> bool:
    last = _alerted.get(key)
    if last is not None and now - last < timedelta(hours=ALERT_HOURS):
        return False
    _alerted[key] = now
    return True


async def alert_slots(db: Session, now: datetime) -> int:
    """Owner alerts, never silent: a platform that failed to deliver a released post, important stories lost, publishing failing
    repeatedly. Returns how many were sent. (Named for the six-slot schedule it was written for; under flexible pacing every release is
    owed, owner 2026-12-05.)"""
    from app.alerts import notify_owner

    sent = 0
    kinds = ("breaking", "slot")
    for ev in db.scalars(select(NdEvent).where(NdEvent.status == RELEASED, NdEvent.slot.in_(kinds),
                                               NdEvent.released_at >= now - timedelta(hours=ALERT_HOURS))):
        for platform, status, note in (("Telegram", ev.tg_status, ev.tg_note), ("X", ev.x_status, ev.x_note)):
            key = f"newsdesk:delivery:{ev.id}:{platform}"
            if status in FAILED and _fresh(key, now):
                at = _utc(ev.released_at, now)
                sent += await notify_owner(db, key, f"News Desk: the {at.astimezone(DUBAI):%H:%M} Dubai {(urgency_of(ev) or 'major') + ' market move' if (ev.facts or {}).get('market_major') else 'news post' if ev.slot == 'slot' else 'breaking post'} "
                                           f"(event #{ev.id}) was not delivered to {platform}: {status}" + (f" ({(note or '')[:240]})" if note else "") + "."
                                           f"\n{(ev.headline or '')[:160]}\nCheck Admin > Terminal.", now=now)
    sent += await _alert_important_lost(db, now)
    sent += await _alert_publishing(db, now)
    return sent


PUBLISH_FAILS = 2  # in a row before the owner is told
OUT = {"telegram": ("delivered", "uncertain"), "x": ("published", "dry_run", "uncertain")}
BROKE = ("failed", "missed")
PUBLISH_KEY = "newsdesk:publishing"  # not a digest kind: told at once


async def _alert_publishing(db: Session, now: datetime) -> int:
    """Owner, 2026-12-02: "Alert me when ... publishing fails repeatedly". Three stories in a row went out nowhere on 12-01/12-02 and every
    failure waited for the daily digest. PUBLISH_FAILS releases in a row that went out on no platform, or that one platform failed to
    deliver: ONE message at once, and one when a post goes out again. Only finished releases count. Never raises."""
    from app import alerts

    try:
        rows = list(db.scalars(select(NdEvent).where(NdEvent.status == RELEASED, NdEvent.released_at >= now - timedelta(hours=24),
                                                     NdEvent.tg_status.not_in(TG_WAITING), NdEvent.x_status.not_in(TG_WAITING))
                               .order_by(NdEvent.released_at.desc()).limit(12)))
        sent = 0

        def run(bad: Any) -> list[NdEvent]:
            got: list[NdEvent] = []
            for e in rows:
                if not bad(e):
                    break
                got.append(e)
            return got

        for key, what, bad in (
                (f"{PUBLISH_KEY}:nowhere", "went out on neither platform", lambda e: e.tg_status not in OUT["telegram"] and e.x_status not in OUT["x"]
                 and e.tg_status not in ("held", "deleted")),
                (f"{PUBLISH_KEY}:telegram", "were not delivered to Telegram", lambda e: e.tg_status in BROKE),
                (f"{PUBLISH_KEY}:x", "were not delivered to X", lambda e: e.x_status in BROKE)):
            failing = run(bad)
            is_open = alerts._is_open(db, key)
            if len(failing) >= PUBLISH_FAILS and not is_open:
                lines = [f"🚨 News Desk: {len(failing)} posts in a row {what}:"]
                lines += [f"- {slot_label(_utc(e.released_at, now))} Dubai #{e.id} \"{(e.headline or e.title or '')[:80]}\": Telegram {e.tg_status}"
                          f"{f' ({e.tg_note[:90]})' if e.tg_note else ''}; X {e.x_status}{f' ({e.x_note[:90]})' if e.x_note else ''}" for e in failing[:4]]
                sent += await alerts.notify_owner(db, key, "\n".join(lines) + "\nCheck Admin > Terminal.", now=now, cooldown=False, open_=True)
            elif rows and not failing and is_open:
                e = rows[0]
                if await alerts.notify_owner(db, f"{key}:recovered", f"✅ News Desk: posts go out again (#{e.id} \"{(e.headline or e.title or '')[:80]}\").",
                                             now=now, cooldown=False):
                    alerts._close(db, key)
                    sent += 1
        return sent
    except Exception as e:  # noqa: BLE001 - an alert never breaks the lane that asked
        logger.warning("newsdesk events: the publishing alert failed (%s)", type(e).__name__)
        db.rollback()
        return 0


IMPORTANT = ("major", "significant")


def _tier(ev: NdEvent) -> str:
    return str(((ev.facts or {}).get("editor") or {}).get("tier") or "")


async def _alert_important_lost(db: Session, now: datetime) -> int:
    """Owner, 2026-11-23: "Alert me when significant stories are rejected". A major or significant story (the editor's tier) that ended
    without going out (missed: no slot before it went stale; rejected: it failed the factual checks) is told once, with its last reason.
    Repeats (superseded) are not losses and are not told. Never raises."""
    from app.alerts import notify_owner

    try:
        lost = [e for e in db.scalars(select(NdEvent).where(NdEvent.status.in_(("missed", "rejected")), NdEvent.updated_at >= now - timedelta(hours=6)))
                if _tier(e) in IMPORTANT and not (e.facts or {}).get("lost_alerted")]
        if not lost:
            return 0
        lines = [f"News Desk: {len(lost)} {'story' if len(lost) == 1 else 'stories'} rated major or significant did not go out:"]
        for e in lost[:6]:
            lines.append(f"- #{e.id} {_tier(e)}, {e.status}: \"{(e.headline or e.title or '')[:120]}\": {(e.why or 'no reason recorded')[:220]}")
        lines.append("Check Admin > Terminal (each story's decision history is on the event).")
        key = "newsdesk:lost:" + ",".join(str(e.id) for e in lost[:6])
        sent = await notify_owner(db, key, "\n".join(lines), now=now) if _fresh(key, now) else 0
        for e in lost:
            e.facts = {**(e.facts or {}), "lost_alerted": now.isoformat()}
        db.commit()
        return sent
    except Exception as e:  # noqa: BLE001 - an alert never breaks the lane that asked
        logger.warning("newsdesk events: the lost-story alert failed (%s)", type(e).__name__)
        db.rollback()
        return 0


def schedule(db: Session, now: datetime) -> dict[str, Any]:
    """What Admin shows about delivery: the last post per platform, and the last 24 hours' releases a platform didn't deliver (a story
    Telegram's own checks refused is not one: the next story was tried instead)."""
    day = db.scalars(select(NdEvent).where(NdEvent.status == RELEASED, NdEvent.released_at >= now - timedelta(hours=24)).order_by(NdEvent.released_at))
    last_tg = db.scalar(select(NdEvent).where(NdEvent.tg_status == "delivered").order_by(NdEvent.released_at.desc()).limit(1))
    last_x = db.scalar(select(NdEvent).where(NdEvent.x_status.in_(("published", "dry_run"))).order_by(NdEvent.released_at.desc()).limit(1))
    return {"schedule": "flow",
            "last_telegram": {"event": last_tg.id, "at": last_tg.released_at.isoformat() if last_tg.released_at else None, "message_id": last_tg.tg_message_id} if last_tg else None,
            "last_x": {"event": last_x.id, "at": last_x.released_at.isoformat() if last_x.released_at else None, "status": last_x.x_status} if last_x else None,
            "failures": [{"event": e.id, "dubai": slot_label(_utc(e.released_at, now)), "x": e.x_status, "telegram": e.tg_status} for e in day
                         if not refused_by_checks(e) and (e.tg_status in FAILED or e.x_status in FAILED)]}


def preflight(ev: NdEvent, label: str, now: datetime) -> str:
    """Write the event for X and for Telegram and run the desk's checks on both, before it's released. A summary that fails is dropped
    (the headline can stand alone); a headline that fails stops the event. Returns the problem, or ""."""
    from app.newsdesk.telegram import MAX_LEN

    keep = ev.label
    ev.label = label
    try:
        b = brief_of(ev, now)
        f = ev.facts or {}
        names = [x["name"] for x in ev.sources or []][:3]
        told = f"{f.get('told') or ev.title} {ev.headline} {ev.summary} {' '.join(b.tickers)}"
        x = brief.x_text(ev.headline, (ev.sources or [])[:2], b, ev.key)
        rx = checks.check_post(x, source_text=told, source_names=names[:2], breaking=label == brief.BREAKING)
        if not rx.ok:
            return f"X: {rx.reason}"
        srcs = [{"name": s["name"], "url": s["url"]} for s in ev.sources or []][:3]
        for summary in ([ev.summary, ""] if ev.summary else [""]):
            _, plain, _ = brief.telegram_html(ev.headline, summary, srcs, b, ev.key, [])
            rt = brief.check(plain, source_text=told, names=names, brief=b, max_len=MAX_LEN)
            if rt.ok:
                ev.summary = summary
                return ""
        return f"Telegram: {rt.reason}"
    finally:
        ev.label = keep


def too_old_to_deliver(ev: NdEvent, now: datetime) -> str:
    """Why a released news story is too old to go out now, or "" (production 2026-12-04 17:04: #1885 released 701 min after the first report,
    then held by a Telegram outage; delivery must not post it later still). A short grace covers a delivery delayed by a retry."""
    if ev.kind not in ("news", "update"):
        return ""
    f = ev.facts or {}
    major = bool(f.get("major")) or urgency_of(ev) == urgency.MAJOR
    limit = FLOW_MAX_AGE["major" if major else "significant"] + timedelta(minutes=30)
    age = _age(ev, now)
    return f"first reported {int(age)} min ago: no longer news" if age > limit.total_seconds() / 60 else ""


def _age(ev: NdEvent, now: datetime) -> float:
    """Minutes since the development was first reported (QA 2026-12-04: not since the newest outlet's article, which made 20 of 37
    releases over 6 h old look fresh, and gave 15 of 31 JUST IN / BREAKING labels to stories over an hour old)."""
    f = ev.facts or {}
    key = "first_reported_at" if f.get("first_reported_at") else "published_at"
    at = _utc(datetime.fromisoformat(f[key]), now) if f.get(key) else _utc(ev.first_seen, now)
    return max(0.0, (now - at).total_seconds() / 60) if at else 0.0


FIGURE = re.compile(r"\d[\d,]*(?:\.\d+)?")
YEAR = re.compile(r"(?:19|20)\d\d")


def _first_report(story: Any, others: list[Any], now: datetime) -> str | None:
    """The earliest publication among the outlets telling this event (an outlet more than 48 h before the lead is another story)."""
    lead = _utc(story.published_at, now)
    if lead is None:
        return None
    figures = _figures(getattr(story, "title", "") or "")
    times = [lead] + [t for o in others if (t := _utc(getattr(o, "published_at", None), now)) is not None and timedelta(0) <= lead - t <= timedelta(hours=48)
                      and (not figures or figures & _figures(getattr(o, "title", "") or ""))]
    return min(times).isoformat()


def _figures(title: str) -> set[str]:
    """The figures a headline states (years left out). An earlier article counts as the same first report only if it states one of the lead's
    figures: Telegram 282 (12-04), "U.S. unexpectedly lost 6,000 jobs", was dated from a preview published before the 13:30 UTC release."""
    return {x.replace(",", "") for x in FIGURE.findall(title) if not YEAR.fullmatch(x)}


# --- what each platform delivers -----------------------------------------------------------------------------------


def liquidation_post(ev: NdEvent) -> bool:
    return (ev.topic or "") == "liquidations" or any(str(a).startswith("LIQ:") for a in ((ev.facts or {}).get("assets") or []))


def _market_major(ev: NdEvent) -> bool:
    return bool((ev.facts or {}).get("market_major")) or urgency_of(ev) == urgency.MAJOR


def _market_budget(db: Session, ev: NdEvent, now: datetime) -> str:
    from app.newsdesk import marketlane

    try:
        return marketlane.desk_budget(db, now, _market_major(ev))
    except Exception:  # noqa: BLE001 - a budget read that fails holds the market post, never news
        logger.exception("market budget check failed")
        return "the budget could not be read"


def held_market(db: Session, ev: NdEvent) -> str:
    """Why a market post is held by a pause ("" = it isn't): the owner's (or a price-data safety stop's) market_pause holds every market
    post; a liquidation-data stop (liq_pause) holds liquidation posts only (owner, 2026-11-23: "A liquidation-data problem must never
    silence independently verified market news")."""
    if not market_post(ev):
        return ""
    if market_paused(db):
        return "market-data posts are paused"
    # owner, 2026-11-30: no post built on data that isn't cleared for publication (Yahoo, exchange feeds). An outlet's reported story is not
    # built on our data even when we checked its figure against prices (2026-12-04: the NYT's "Bitcoin plunges on encryption warnings",
    # PUBLISH/major, was held as a Yahoo post); its picture can't be a Yahoo chart while the pause is on (clean.fetch_bars)
    if not (ev.facts or {}).get("lane") and ev.kind != "news":
        from app.config.settings import get_settings

        if str(getattr(get_settings(), "terminal_uncleared_market_data", "live")) == "paused":
            return ("licence pause: built on data not cleared for publication (Yahoo prices or exchange liquidation feeds); "
                    "cleared Hyperliquid data goes through the market lane and Terminal findings")
    if liquidation_post(ev):
        if liquidations_paused(db):
            return "liquidation posts are paused (liquidation data held as implausible)"
    else:  # 2026-11-24: a price-data safety stop holds only its own asset class (state.class_pause), never liquidation-paused or other classes
        from app.models.newsdesk import NdSettings

        s = db.get(NdSettings, 1)
        state = (s.state or {}) if s is not None else {}
        if state.get("class_pause"):
            f = ev.facts or {}
            symbols = [str(f.get("symbol") or "")] + [str(x.get("symbol") or "") for x in (f.get("figures") or []) if isinstance(x, dict)]
            for sym in [x for x in symbols if x and x != "CRYPTO"]:
                why = safety.class_paused(state, sym)
                if why:
                    return why
    return ""


def liquidations_paused(db: Session) -> bool:
    from app.models.newsdesk import NdSettings

    s = db.get(NdSettings, 1)
    return bool((s.state or {}).get("liq_pause")) if s is not None else False


def market_post(ev: NdEvent) -> bool:
    """A post made of the desk's own measured market data: a price move, a level, a data post or a liquidation flush."""
    f = ev.facts or {}
    return ev.kind in ("market", "data") or bool(f.get("symbol")) or (ev.topic or "") == "liquidations"


# owner, 2026-11-21 (Phase 0 deployment): desk-measured market posts stay paused from the moment this code runs until the owner explicitly
# resumes them (PUT /newsdesk/settings {"market_pause": false}). There was no way to pause them before the deploy (the switch is new),
# so the safe default is "paused": no window in which a market post can go out unreviewed.
MARKET_PAUSE_DEFAULT = True


def _pause_reason(db: Session) -> str:
    from app.models.newsdesk import NdSettings

    s = db.get(NdSettings, 1)
    return str(((s.state or {}).get("market_pause_reason") if s is not None else "") or "")


def market_paused(db: Session) -> bool:
    """Owner's switch (News Desk settings, market_pause): no desk-measured market post is released or delivered while it is on. Unset:
    MARKET_PAUSE_DEFAULT."""
    from app.models.newsdesk import NdSettings

    s = db.get(NdSettings, 1)
    if s is None:
        return MARKET_PAUSE_DEFAULT
    value = (s.state or {}).get("market_pause")
    return MARKET_PAUSE_DEFAULT if value is None else bool(value)


def pending(db: Session, platform: str, now: datetime) -> list[NdEvent]:
    """Released events this platform still owes, oldest first. One it can no longer deliver in time is marked missed, for this platform only."""
    col = NdEvent.x_status if platform == "x" else NdEvent.tg_status
    rows = list(db.scalars(select(NdEvent).where(NdEvent.status == RELEASED, col.in_(("pending", "queued")), NdEvent.released_at >= now - timedelta(hours=12)).order_by(NdEvent.released_at, NdEvent.id)))
    out = []
    for ev in rows:
        why_held = held_market(db, ev)
        if why_held:
            mark(ev, platform, "skipped", why_held)
            logger.info("newsdesk events: %s won't deliver #%s: %s", platform, ev.id, why_held)
            continue
        limit = POLICY.deliver_market if ev.kind == "market" or (ev.facts or {}).get("symbol") else POLICY.deliver_news
        if platform == "x" and X_FOLLOWS_TELEGRAM and ev.tg_status in ("delivered", "uncertain"):
            limit += X_AFTER_TELEGRAM  # Telegram posted it near the end of its window: X still follows
        # the owner's block and the per-platform repeat guard of the publish gate (app/newsdesk/gate), on every platform, every time
        problem = too_old_to_deliver(ev, now) or gate.repeat_problem(db, ev, now, platform)
        if problem:
            mark(ev, platform, "skipped", problem)
            logger.info("newsdesk events: %s won't deliver #%s: %s", platform, ev.id, problem)
            continue
        if now - _utc(ev.released_at, now) > limit and getattr(ev, f"{'x' if platform == 'x' else 'tg'}_status") == "pending":
            mark(ev, platform, "missed", "not delivered in time")
            continue
        out.append(ev)
    db.commit()
    return out


def mark(ev: NdEvent, platform: str, status: str, note: str = "", *, post_id: int | None = None, message_id: int | None = None) -> None:
    if platform == "x":
        ev.x_status, ev.x_note = status, note[:300]
        if post_id is not None:
            ev.x_post_id = post_id
    else:
        ev.tg_status, ev.tg_note = status, note[:300]
        if post_id is not None:
            ev.tg_post_id = post_id
        if message_id is not None:
            ev.tg_message_id = message_id


def event_out(ev: NdEvent) -> dict[str, Any]:
    return {"id": ev.id, "kind": ev.kind, "parent_id": ev.parent_id, "headline": ev.headline, "label": ev.label, "topic": ev.topic, "evidence": ev.evidence, "virality": ev.virality,
            "why": ev.why, "status": ev.status, "slot": ev.slot, "sources": ev.sources, "released_at": ev.released_at.isoformat() if ev.released_at else None,
            "x": {"status": ev.x_status, "note": ev.x_note, "post_id": ev.x_post_id}, "telegram": {"status": ev.tg_status, "note": ev.tg_note, "message_id": ev.tg_message_id}}


def overview(db: Session, now: datetime) -> dict[str, Any]:
    rows = list(db.scalars(select(NdEvent).where(NdEvent.created_at >= now - timedelta(hours=48)).order_by(NdEvent.id.desc()).limit(60)))
    day = [e for e in rows if e.status == RELEASED and e.released_at and _utc(e.released_at, now) >= now - timedelta(hours=24)]
    return {"released_24h": {"slot": sum(1 for e in day if e.slot == "slot"), "breaking": sum(1 for e in day if e.slot == "breaking")},
            "schedule": schedule(db, now), "events": [event_out(e) for e in rows]}
