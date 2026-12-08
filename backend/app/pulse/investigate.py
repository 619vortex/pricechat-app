"""The owner's /pulse submission, investigated independently (owner, 2026-12-03: "/pulse must be extremely simple").

The owner sends `/pulse <headline>` or `/pulse <link>` (or `/pulse` and then the headline or link as the next message); the dashboard has
the same single field. Then, with no further input:
1. a link to an ordinary news site is read once (its title and description: og:title / og:description / <title>). A Telegram link (t.me,
   telegram.me, telegram.org) is NEVER fetched: it is only a pointer, and only the words the owner typed are used;
2. our permitted sources are searched for the same story (checks.same_event): News Desk events and stories (its feeds and the outlets in
   them), Trending Topics' signals and topics (incl. the GDELT items the discovery sources stored) and one targeted GDELT DOC search;
3. scope, verification (2 independent reliable outlets or a primary source; the submission itself is only a signal), stage and a proposed
   headline (app/pulse/draft, every gate) are worked out like any candidate's;
4. the answer goes back to the owner's private chat (and the dashboard): verified or not yet and by which sources, stage, proposed headline.
Nothing is published from here.
"""

from __future__ import annotations

import html as _html
import ipaddress
import logging
import re
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote, urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.pulse import PlCandidate

logger = logging.getLogger(__name__)

URL = re.compile(r"https?://\S+", re.I)
TELEGRAM_HOSTS = ("t.me", "telegram.me", "telegram.org", "telegram.dog", "telesco.pe")
SEARCH_HOURS = 48
MAX_BYTES = 600_000
UA = "Mozilla/5.0 (compatible; PriceChatPulse/1.0)"  # generic: no personal details
GDELT = "https://api.gdeltproject.org/api/v2/doc/doc?query={q}&mode=artlist&maxrecords=25&timespan=24h&sort=datedesc&format=json"


def parse(text: str) -> tuple[str, str | None]:
    """(headline the owner typed, the first link)."""
    t = (text or "").strip()
    m = URL.search(t)
    link = m.group(0).rstrip(").,;]>\"'") if m else None
    head = " ".join(URL.sub(" ", t).split())
    return head, link


def is_telegram(url: str | None) -> bool:
    host = (urlparse(url or "").hostname or "").lower().removeprefix("www.")
    return any(host == h or host.endswith("." + h) for h in TELEGRAM_HOSTS)


def fetchable(url: str | None) -> bool:
    """An ordinary public web page: http(s), a real host name (no IP literals, no localhost), never Telegram."""
    if not url:
        return False
    u = urlparse(url)
    host = (u.hostname or "").lower()
    if u.scheme not in ("http", "https") or not host or "." not in host or host.endswith((".local", ".internal", "localhost")) or is_telegram(url):
        return False
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        return True


def _meta(page: str, *names: str) -> str:
    for n in names:
        m = re.search(rf"<meta[^>]+(?:property|name)=[\"']{re.escape(n)}[\"'][^>]*content=[\"']([^\"']+)", page, re.I) or \
            re.search(rf"<meta[^>]+content=[\"']([^\"']+)[\"'][^>]*(?:property|name)=[\"']{re.escape(n)}[\"']", page, re.I)
        if m:
            return " ".join(_html.unescape(m.group(1)).split())
    return ""


async def read_article(url: str, transport: Any = None) -> dict[str, Any]:
    """{"title", "description", "site"} of a news article, or {"error"}. One GET, size-capped, no Telegram."""
    if not fetchable(url):
        return {"error": "not fetched (a Telegram link or not an ordinary web page)"}
    try:
        async with httpx.AsyncClient(transport=transport, follow_redirects=True, timeout=httpx.Timeout(10, connect=5)) as client:
            r = await client.get(url, headers={"User-Agent": UA, "Accept": "text/html"})
        if is_telegram(str(r.url)):
            return {"error": "redirected to Telegram: not read"}
        if r.status_code != 200:
            return {"error": f"HTTP {r.status_code}"}
        page = r.text[:MAX_BYTES]
    except httpx.HTTPError as e:
        return {"error": type(e).__name__}
    title = _meta(page, "og:title", "twitter:title")
    if not title and (m := re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)):
        title = " ".join(_html.unescape(m.group(1)).split())
    return {"title": title[:300], "description": _meta(page, "og:description", "description", "twitter:description")[:600],
            "site": _meta(page, "og:site_name")[:80]}


def local_matches(db: Session, title: str, now: datetime) -> list[dict[str, Any]]:
    """Our own permitted sources that tell the same story: desk events and stories, Trending's signals (news, GDELT) and topics."""
    from app.models.newsdesk import NdEvent, NdStory
    from app.models.trending import TtSignal
    from app.newsdesk import checks

    since = now - timedelta(hours=SEARCH_HOURS)
    mine = checks.tokens(title)

    def same(t: str) -> bool:
        return bool(t) and len(mine & checks.tokens(t)) >= 2 and checks.same_event(title, t)

    out: list[dict[str, Any]] = []
    for s in db.scalars(select(NdStory).where(NdStory.created_at >= since)):
        if same(s.title):
            out.append({"name": s.source, "url": s.link, "title": s.title, "summary": (s.summary or "")[:400], "kind": "primary" if s.tier == 0 else "outlet",
                        "found_in": "News Desk feeds"})
    for ev in db.scalars(select(NdEvent).where(NdEvent.created_at >= since, NdEvent.kind.in_(("news", "update")))):
        if same(ev.title):
            out += [{"name": x.get("name"), "url": x.get("url"), "title": ev.title, "kind": "outlet", "found_in": "News Desk events"} for x in ev.sources or []]
    for sig in db.scalars(select(TtSignal).where(TtSignal.last_seen >= since)):
        if same(sig.title):
            kind = "primary" if sig.source == "status" else "outlet" if sig.reliable and sig.source == "news" else "signal"
            out.append({"name": sig.outlet, "url": sig.url, "title": sig.title, "summary": (sig.summary or "")[:400], "kind": kind,
                        "found_in": f"Trending ({sig.source})"})
    return out


def _query(title: str) -> str:
    from app.newsdesk import checks

    words = [w for w in re.findall(r"[A-Za-z][A-Za-z0-9'-]{2,}", title) if w.lower() not in checks.STOP][:6]
    return " ".join(f'"{w}"' if " " in w else w for w in words)


async def gdelt_search(title: str, transport: Any = None) -> tuple[list[dict[str, Any]], str]:
    """One targeted GDELT DOC search (the news index the Terminal's discovery already reads). Outlets in our known list count as outlets;
    any other site is a signal."""
    from app.newsdesk import checks
    from app.pulse.engine import outlet_for

    q = _query(title)
    if len(q.split()) < 2:
        return [], "too few words to search"
    try:
        async with httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(8, connect=4)) as client:
            r = await client.get(GDELT.format(q=quote(q + " sourcelang:english")), headers={"User-Agent": UA, "Accept": "application/json"})
        if r.status_code != 200:
            return [], f"GDELT: HTTP {r.status_code}"
        body = r.json()
    except (httpx.HTTPError, ValueError) as e:
        return [], f"GDELT: {type(e).__name__}"
    out = []
    for a in (body or {}).get("articles") or []:
        t, url = str(a.get("title") or "").strip(), str(a.get("url") or "")
        if not t or not url.startswith("http") or is_telegram(url) or not checks.same_event(title, t):
            continue
        name = outlet_for(url)
        out.append({"name": name or str(a.get("domain") or "web"), "url": url, "title": t[:300], "kind": "outlet" if name else "signal", "found_in": "GDELT"})
    return out[:12], ""


async def investigate(db: Session, settings: Any, text: str, now: datetime, *, via: str = "dashboard", transport: Any = None,
                      search_web: bool = True) -> dict[str, Any]:
    """Submit, search, assess and draft. Returns the report (also kept on the candidate's investigation)."""
    from app.models.newsdesk import NdStory
    from app.pulse import engine

    head, link = parse(text)
    notes: list[str] = []
    article: dict[str, Any] = {}
    if link and is_telegram(link):
        notes.append("Telegram link: used only as a pointer (never opened)")
    elif link:
        article = await read_article(link, transport=transport)
        if article.get("error"):
            notes.append(f"the article couldn't be read ({article['error']})")
    headline = head or str(article.get("title") or "")
    if not headline:
        return {"ok": False, "message": "I need a headline: the link alone couldn't be read" + (" (Telegram links are never opened)" if link and is_telegram(link) else "")
                + ". Send /pulse with the headline in your own words."}
    c = engine.submit(db, now, headline=headline, link=link, via=via)
    if article.get("title") and link and not is_telegram(link):
        c.sources = [{**s, "title": article["title"], "summary": article.get("description") or ""} if s.get("url") == link else s for s in c.sources or []]
        if article.get("description") and not c.summary:
            c.summary = article["description"]
    found = local_matches(db, c.title, now)
    if search_web:
        web, problem = await gdelt_search(c.title, transport=transport)
        found += web
        if problem:
            notes.append(problem)
    c.sources = engine.merge_sources(list(c.sources or []), found)
    stories = list(db.scalars(select(NdStory).where(NdStory.created_at >= now - timedelta(hours=SEARCH_HOURS))))
    v = engine.assess(c, now, stories, db)
    if any(engine.pv.kind_of(s) in ("outlet", "primary") for s in c.sources or []):
        await engine.redraft(db, settings, c, now)
    report = {"ok": True, "candidate": c.id, "title": c.title, "verified": bool(v["verified"]), "by": v["by"], "verify_reason": v["reason"],
              "scope": c.scope_reason, "scope_ok": c.scope_ok, "stage": c.stage, "why": c.why, "score": c.score,
              "found": [{"name": f.get("name"), "url": f.get("url"), "in": f.get("found_in"), "kind": engine.pv.kind_of(f)} for f in found][:12],
              "proposed": (c.draft or {}).get("text") or "", "draft_ok": bool((c.draft or {}).get("ok")), "draft_reason": (c.draft or {}).get("reason") or "",
              "notes": notes, "at": now.isoformat()}
    c.investigation = report
    db.commit()
    report["message"] = message(report)
    return report


def message(r: dict[str, Any]) -> str:
    """The reply in the owner's chat: plain text."""
    if not r.get("ok"):
        return str(r.get("message") or "Not taken.")
    lines = [f"📡 Pulse #{r['candidate']}: {r['title']}"]
    lines.append(("✅ Verified by " + ", ".join(r["by"])) if r["verified"] else f"⏳ Not yet verified: {r['verify_reason']}")
    lines.append(f"Scope: {r['scope']}")
    if r.get("stage"):
        lines.append(f"Stage: {r['stage']} · score {r['score']:.0f}")
    if r.get("why"):
        lines.append(r["why"])
    if r.get("proposed"):
        lines.append(f"Proposed headline{'' if r['draft_ok'] else ' (held: ' + r['draft_reason'][:120] + ')'}:\n{r['proposed']}")
    else:
        lines.append("Proposed headline: none yet (no reliable outlet found to write from)")
    if r.get("notes"):
        lines.append("Notes: " + "; ".join(r["notes"]))
    lines.append("Nothing is published from here: approve in Admin › Telegram Pulse (approval mode only).")
    return "\n".join(lines)[:3900]


def latest_for(db: Session, cid: int) -> PlCandidate | None:
    return db.get(PlCandidate, cid)
