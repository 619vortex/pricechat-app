"""A Pulse draft: our own concise headline (1-2 sentences, attributed, no copied wording) and the picture, through the existing writer and
EVERY existing accuracy gate:

- Trending Topics' writer (app/trending/writer: the model writer when the desk's model and key are set, else its rules);
- Trending's final gate (app/trending/gates.gate), which runs the News Desk's checks (app/newsdesk/checks.check_post: length, links,
  mentions, advice, rumour, attribution, figures, tickers) and the claim gate (checks.claim_problems through final_gate), plus buzz,
  controversy, bait, question and the sensitive-subject rules (app/trending/sensitive);
- the story's identity and the editorial bar (gates.story_problems: worth a post, one article's story). Its "off this account's beat"
  rule is a market-relevance filter, which the owner does not apply to Pulse;
- own words: the first sentence may not be the outlet's headline (owner: "no copied wording").
The Terminal's market-relevance filters are deliberately NOT applied (owner, 2026-12-03).

Picture: the News Desk's own pipeline (app/newsdesk/lanepictures, owner 2026-12-04): a V4 chart for a market move, the Visual Editor's
licensed photograph of the person, company, place or event (licence read live from Commons every time), else the source article's own
large link preview. Nothing: the candidate is held (no image, no publication). Never a picture from a Telegram post.
"""

from __future__ import annotations

import html as _html
import logging
import re
from typing import Any

from app.models.pulse import PlCandidate
from app.pulse import verify as pv

logger = logging.getLogger(__name__)

OWN_WORDS_MAX = 0.8  # fingerprint similarity of our first sentence to any source headline at or above this: copied wording


def lead_source(c: PlCandidate) -> dict[str, Any] | None:
    """The source the facts come from: a primary source first, then the first reliable outlet."""
    srcs = list(c.sources or [])
    for want in ("primary", "outlet"):
        for s in srcs:
            if pv.kind_of(s) == want and (s.get("title") or c.title):
                return s
    return None


def brief(c: PlCandidate) -> Any:
    from app.trending import sensitive, writer

    lead = lead_source(c) or {}
    outlets = [str(s.get("name") or "") for s in c.sources or [] if pv.kind_of(s) in ("outlet", "primary") and s.get("name")]
    others = [(str(s.get("name") or ""), str(s.get("title") or "")) for s in c.sources or []
              if s is not lead and pv.kind_of(s) in ("outlet", "primary") and s.get("title")]
    head = str(lead.get("title") or c.title)
    source_text = " ".join([head, str(lead.get("summary") or ""), *[t for _, t in others[:6]]])
    sens = sensitive.classify(f"{head} {lead.get('summary') or ''}")
    return writer.Brief(key=c.key, category=c.category or "world", headline=head, outlet=str(lead.get("name") or ""), outlets=outlets,
                        others=others, summary=str(lead.get("summary") or ""), sensitive=sens, source_text=source_text)


def own_words_problem(text: str, c: PlCandidate) -> str | None:
    from app.newsdesk import checks

    first = re.split(r"(?<=[.!?])\s+|\n", (text or "").strip(), maxsplit=1)[0]
    fp = checks.fingerprint(first)
    for s in c.sources or []:
        t = str(s.get("title") or "")
        if t and checks.similarity(fp, checks.fingerprint(t)) >= OWN_WORDS_MAX:
            return f"copies {s.get('name') or 'a source'}'s headline wording: Pulse writes its own words (edit the text before approving)"
    return None


async def write(settings: Any, b: Any, use_model: bool = True) -> tuple[str, str]:
    """(text, writer): the model writer when configured, else Trending's rules."""
    from app.trending import writer

    text = await writer.model(settings, b) if use_model else None
    if text:
        return writer.keep_one_cashtag(text.strip()), "model"
    t, _angle = writer.rules(b)
    return t, "rules"


def check(text: str, c: PlCandidate, b: Any) -> dict[str, Any]:
    """Every gate, in order. {"ok", "checks", "reason"}."""
    from app.trending import gates

    names = [b.outlet] if b.outlet else []
    reliable = len({pv.owner_of(s) for s in c.sources or [] if pv.kind_of(s) in ("outlet", "primary")})
    g = gates.gate(text, source_text=b.source_text, source_names=names, reliable_count=reliable)
    out = list(g["checks"])
    for p in gates.story_problems(text, lead_title=b.headline, lead_summary=b.summary, measured="", outlet=b.outlet, category="pulse"):
        out.append({"check": "story", "passed": False, "detail": p})
    ow = own_words_problem(text, c)
    out.append({"check": "own_words", "passed": ow is None, "detail": ow or "our own words"})
    ok = all(x["passed"] for x in out)
    return {"ok": ok, "checks": out, "reason": next((x["detail"] for x in out if not x["passed"]), "")}


def to_html(text: str, c: PlCandidate) -> str:
    """The channel's caption: the first line bold; the "Via <outlet>" credit linked to the source article."""
    lines = (text or "").strip().split("\n")
    lead = lead_source(c) or {}
    url = str(lead.get("url") or "")
    out = []
    for i, line in enumerate(lines):
        esc = _html.escape(line)
        if i == 0 and esc:
            esc = f"<b>{esc}</b>"
        elif line.startswith("Via ") and url.startswith("https://"):
            esc = f"Via <a href=\"{_html.escape(url)}\">{_html.escape(line[4:])}</a>"
        out.append(esc)
    return "\n".join(out)


async def make(settings: Any, c: PlCandidate, *, text: str | None = None, use_model: bool = True) -> dict[str, Any]:
    """The draft and its checks. `text`: the owner's edited words (checked the same way)."""
    b = brief(c)
    writer_name = "owner"
    if text is None:
        text, writer_name = await write(settings, b, use_model)
        res = check(text, c, b)
        if not res["ok"] and writer_name == "model":  # the model's words failed a gate: the rules' words, checked the same way
            from app.trending import writer

            t2, _ = writer.rules(b)
            r2 = check(t2, c, b)
            if r2["ok"]:
                text, writer_name, res = t2, "rules", r2
    else:
        res = check(text, c, b)
    sens = b.sensitive
    return {"text": text, "html": to_html(text, c), "writer": writer_name, "ok": res["ok"], "reason": res["reason"], "checks": res["checks"],
            "outlet": b.outlet, "sensitive": ({"kind": sens["kind"], "tier": sens["tier"], "label": sens["label"]} if sens else None),
            "picture": picture_plan(text)}


def picture_plan(text: str) -> dict[str, Any]:
    """What the picture would be (no network): the library subject the words name, else text only."""
    from app.newsdesk import photography

    s = photography.subject_of(text or "")
    return {"plan": "library", "subject": s.key, "name": s.name} if s is not None else {"plan": "text_only", "why": "no library subject in the words"}


def outlet_sources(c: PlCandidate) -> list[dict[str, Any]]:
    from app.pulse import engine

    return [{"name": x.get("name"), "url": x.get("url")} for x in (c.sources or []) if engine.pv.kind_of(x) in ("outlet", "primary")][:6]


async def fetch_picture(text: str, c: PlCandidate | None = None, *, transport: Any = None, now: Any = None) -> tuple[bytes | None, dict[str, Any]]:
    """The candidate's picture from the News Desk's own pipeline (app/newsdesk/lanepictures.for_story). (png, meta) for a chart or a photo;
    (None, meta) with meta["preview"] when the source article's large preview is the picture; (None, meta) with meta["plan"] "held" when
    there is none: the candidate is not sent (owner, 2026-12-04: no image, no publication)."""
    from app.newsdesk import lanepictures

    title = (c.title if c is not None else "") or (text or "").split("\n")[0]
    words = " ".join(x for x in (text or "", (c.summary if c is not None else "") or "") if x)[:800]
    pic = await lanepictures.for_story(title, words, outlet_sources(c) if c is not None else [], (c.category if c is not None else "") or "news",
                                       platform="telegram", now=now, transport=transport, key=f"pulse:{getattr(c, 'id', '') or 'draft'}")
    m = pic.meta or {}
    meta = {"plan": pic.kind, "kind": pic.kind, "why": pic.why, "credit": pic.credit, "url": m.get("url"), "page": m.get("page"),
            "subject": m.get("library"), "licence": m.get("licence"), "instrument": m.get("instrument"), "preview": pic.preview}
    return (pic.image or None), {k: v for k, v in meta.items() if v not in (None, "")}


async def still_licensed(meta: dict[str, Any]) -> bool:
    """A queued library photograph is still in the library with a live licence. A chart is redrawn at approval and a preview re-read, so
    neither is reused here; a searched photo is never reused without the Visual Editor's fresh look."""
    from app.newsdesk import photography

    if meta.get("kind", "photo") != "photo":
        return False
    return bool(meta.get("subject") and meta.get("url")) and await photography.still_licensed(str(meta["subject"]), str(meta["url"]))
