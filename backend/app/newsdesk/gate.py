"""The one publish gate (Terminal simplification, step 3): "may this go out now?", asked by every News Desk lane at the moment it sends.

One function, may_publish(), runs the send-time rules in one order, each where the lane passes what the rule needs:
  1. stop      the News Desk's emergency stop (or the network's emergency pause): holds every lane, the owner's own sends included;
  2. paused    the Terminal's global automation pause (engine.automation_paused): holds the AUTOMATIC lanes only, never the owner's sends;
  3. rumour    an unverified story is never published (the Terminal's buttons; the desk's own lanes refuse rumours long before);
  4. picture   NO IMAGE = NO PUBLICATION (owner, 2026-12-04, Telegram and X): an uploaded picture, never words alone or a link preview;
  5. claim     the accuracy gate (checks.final_gate) on the exact text that goes out, against what the sources said.
It returns a Verdict: ok, or the first rule that refused and why. Next to it, the gate's cheap per-platform repeat guard: repeat_problem
(a released event, asked when a platform takes it up in events.pending, before any picture is made) and topic_repeat (a Terminal story).

Who calls it:
  - Telegram (telegram.send): every channel send (News Desk news, the market lane, a market statistic, the Terminal's button, Pulse, the
    AI editor, findings) runs stop, the pause for automatic lanes, the picture and, for News Desk news, the claim gate on the final caption;
  - X: both X lanes send through the one X sender (app/newsdesk/xsend), which asks may_publish at the send (stop; the pause for the
    News Desk's event posts; the claim gate when the lane passes the text's sources) and the picture rule (picture_problem). The News Desk
    runs the claim gate on its X text (following Telegram or its own) in engine.deliver_x, before the post is queued;
  - the repeat guard (repeat_problem) is asked for each released event when a platform takes it up (events.pending), before any picture
    is made; the Terminal's Telegram button asks it for its story too (topic_repeat);
  - Trending (app/trending/engine.publish) is not an automatic lane here: only the stop holds it; its words go through Trending's own gate
    (app/trending/gates, which includes the claim gate with the wire rules) right before every send, so it hands the X sender no source text.
Lane-specific counting (Telegram's daily ceiling and spacing, X's caps, the market lane's budget) stays in each lane; X's spend is counted
by the X client, one budget for both X lanes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

STOP = "stop"
PAUSED = "paused"
RUMOUR = "rumour"
PICTURE = "picture"
CLAIM = "claim"

# lanes the Terminal's global pause holds (owner, 2026-12-05: "one global automation pause"); the owner's own sends are never held by it
AUTOMATIC = frozenset({"newsdesk", "market-lane"})
NO_PICTURE = "no uploaded picture (owner, 2026-12-04: no image, no publication; article previews are not pictures)"
UNVERIFIED = "this story is unverified. Wait for a reliable outlet or an official source"
_UNSET: Any = object()


@dataclass(frozen=True)
class Verdict:
    ok: bool
    reason: str = ""
    check: str = ""

    def __bool__(self) -> bool:
        return self.ok


OK = Verdict(True)


def stop_reason(db: Any, lane: str = "owner") -> str:
    """Why nothing may go out on this lane right now ("" = it may): the emergency stop, then (automatic lanes only) the Terminal's pause."""
    return _held(db, lane).reason


def _held(db: Any, lane: str) -> Verdict:
    from app.newsdesk import engine

    if (stop := engine.emergency_stop(db)):
        return Verdict(False, stop, STOP)
    if lane in AUTOMATIC and (paused := engine.automation_paused(db)):
        return Verdict(False, paused, PAUSED)
    return OK


def picture_problem(picture: Any) -> str:
    """The picture rule: an uploaded picture (a licensed photo or a chart), never an article's preview or the words alone."""
    return "" if picture else NO_PICTURE


def claim_problems(text: str, source_text: str, chart_symbol: str = "", *, wire: bool = False) -> list[str]:
    """The accuracy (claim) gate on the exact final text: figures, people, accusations, quotations and tickers the sources don't support."""
    from app.newsdesk import checks

    return checks.final_gate(text, source_text, chart_symbol, wire=wire)


def repeat_problem(db: Any, ev: Any, now: datetime, platform: str) -> str:
    """The per-platform repeat guard for a released event, asked when the platform takes it up ("" = not a repeat). The release already
    ran the one repeat check (events.memory); this catches what went out since, on this platform or in the story's history:
    - the owner's block and the story history (editorial.delivery_gate: the story signature, and the event's identity against what
      this platform carried before the release);
    - what the channel delivered or X published in the last week, by story identity (quality.already_posted);
    - Telegram only: a post on the channel in the last 7 days with most content words in common (tgformat.repeat_of, with the
      channel's news rules live), and one price card per asset per 12 hours across both lanes (marketlane.card_repeat);
    - X only: Trending Topics already tweeted the story (engine._trend_covered)."""
    from app.newsdesk import editorial, quality

    if (why := editorial.delivery_gate(db, ev, now, platform)):
        return why
    if (told := quality.already_posted(db, ev, now)):
        return told
    if platform == "telegram":
        f = ev.facts or {}
        if ev.kind in ("news", "update") and _news_rules_live():
            from app.newsdesk import tgformat

            if (rep := tgformat.repeat_of(db, ev.headline or ev.title or "", now)):
                return rep
        if f.get("symbol") and f.get("price") and not f.get("lane"):  # owner, 2026-12-05: one price card per asset per 12 h, both lanes
            from app.newsdesk import marketlane

            if (rep := marketlane.card_repeat(marketlane.channel_cards(db, now), str(f["symbol"]), float(f["price"]), float(f.get("change_pct") or 0) >= 0)):
                return rep
    elif platform == "x":
        from app.newsdesk import engine

        if (covered := engine._trend_covered(db, ev, now)):
            return covered
    return ""


def _news_rules_live() -> bool:
    from app.config.settings import get_settings
    from app.newsdesk import tgformat

    return tgformat.news_rules_live(get_settings())


def topic_repeat(db: Any, titles: list[str], now: datetime, *, topic_id: int | None = None) -> str:
    """The repeat guard for a Terminal story going to Telegram (it has no released event): the News Desk posted it on the channel in the
    last 48 hours (an event or a channel post with the same story), or the same real-world event went out on Telegram (newsworthy)."""
    from sqlalchemy import select

    from app.models.newsdesk import NdEvent, NdTelegramPost
    from app.newsdesk import newsworthy
    from app.newsdesk import telegram as lane
    from app.trending import coordinate

    for e in db.scalars(select(NdEvent).where(NdEvent.created_at >= now - timedelta(hours=48), NdEvent.tg_status.in_(("delivered", "publishing", "uncertain")))):
        if any(coordinate.same_story(a, b) for a in titles for b in (e.title, e.headline) if a and b):
            return f"the News Desk already posted this story on Telegram (event {e.id})"
    for p in db.scalars(select(NdTelegramPost).where(NdTelegramPost.created_at >= now - timedelta(hours=48), NdTelegramPost.status.in_(lane.COUNTED))):
        if any(coordinate.same_story(a, b) for a in titles for b in (p.title, p.headline) if a and b):
            return "this story is already on the Telegram channel"
    if titles and titles[0] and (rep := newsworthy.repeat_of(titles[0], "", newsworthy.told(db, now, platform="telegram", skip_topic=topic_id), now)):
        return rep
    return ""


def may_publish(db: Any, *, lane: str, platform: str, now: datetime, text: str | None = None, source_text: str | None = None,
                chart_symbol: str = "", wire: bool = False, picture: Any = _UNSET, rumour: bool = False) -> Verdict:
    """May this go out now, on this platform, from this lane? Each rule runs when the lane gives what it needs: the picture when `picture`
    is passed, the claim gate when `text` and `source_text` are. (`platform` names where it goes, for the record; the per-platform
    repeat guard is repeat_problem / topic_repeat, asked when the story is taken up, before any picture is made.)"""
    if not (held := _held(db, lane)):
        return held
    if rumour:
        return Verdict(False, UNVERIFIED, RUMOUR)
    if picture is not _UNSET and (why := picture_problem(picture)):
        return Verdict(False, why, PICTURE)
    if text is not None and source_text is not None and (problems := claim_problems(text, source_text, chart_symbol, wire=wire)):
        return Verdict(False, "; ".join(problems), CLAIM)
    return OK
