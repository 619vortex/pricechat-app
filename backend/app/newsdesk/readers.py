"""Reader learning: what Price Updates' readers actually enjoy, from the owner's own Telegram Statistics (owner, 2026-12-03: "Make the AI
Editor learn from Price Updates' actual best-performing posts ... I will provide Telegram Statistics screenshots regularly. Build a simple
manual import ... Don't introduce more rigid filters or complicated scoring systems. Learn what our readers actually enjoy.")

WHERE THE NUMBERS COME FROM: only the owner. Nothing here reads Telegram (no t.me pages, no automated collection of views or reactions).
The owner pastes or types the numbers from Telegram's Statistics (Terminal › Settings › AI Editor › "Readers"); a screenshot can be
attached, and it is only stored and shown back so the numbers can be typed from it (no vision call: that would spend money).

THE IMPORT FORMAT (forgiving; one post per line, or a post line followed by number lines):
    t.me/Pricechatupdates/268  3.4K views  12 shares  45 reactions
    268 3,412 12 45                       <- post number, then views, shares, reactions (shares and reactions optional)
    #270: 2.1K views, 8 forwards
    BITCOIN SLIPS BELOW $90K | 1.9K | 5 | 22   <- a headline fragment works too (columns split by | or tab)
    as of 2026-12-03 18:00                <- optional: when the numbers were true (UTC); else the import time
Unlabelled numbers are views, then shares, then reactions. 3.4K, 1.2M, 3,412 and 3.412 are all understood. Every line that can't be
matched to one of our channel posts is listed back with the reason; nothing is guessed.

FAIR COMPARISON (equal age, same week)
- A reading taken t hours after the post is scaled to an estimated 72-hour value with views(t) = views72 * min(1, (t/72)^k). k is fitted
  from posts read more than once (median of ln(v2/v1)/ln(t2/t1)); until three such pairs exist the documented default DEFAULT_K = 0.4
  (about 64% of 72-hour views by 24 hours) is used. Readings under MIN_AGE_H are too early to say anything and are ignored.
- The channel grows, so each post is compared with the median post of its own ISO week: 1.0 is a typical post that week.
- performance = views^0.6 x interactions^0.4 (both relative to the week; interactions = reactions + 2 x shares) when interactions were
  given, else views alone. Hype/bait wording is never learnt from (x_learning.HYPE).

LESSONS (the AI editor's own store, ed_lessons, kind "readers")
- Features per post, from the same extractor the X learning uses (app/social/x_learning.features) on the headline as posted: topic, asset,
  the famous person or company named, headline length, a BREAKING / JUST IN label, photo vs chart vs text only, breaking vs slot, the
  Dubai time window.
- A pattern becomes a lesson only if, learnt on the OLDER half of the last 30 days, it would have ranked the NEWER half's better posts
  higher (pairwise ranking accuracy >= KEEP_ACC, on at least MIN_TEST posts with it). Re-checked every day: a kept lesson is dropped when
  that accuracy falls under DROP_ACC or its posts age out, with the reason.
- Applied (EDITOR_READER_LEARNING=live only): content lessons (topic, asset, name, record, big figure) add at most +/- MAX_BONUS points to a
  story's rank among stories that ALREADY passed every gate in their tier (events.review's order; the tier bars are 12+ points apart, so it
  never changes a tier, never admits or refuses anything). All kept lessons are shown to the AI editor as guidance (headline wording,
  picture, timing). Shadow (default): computed, validated and reported only.
"""

from __future__ import annotations

import logging
import math
import re
import time
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

KEY = "reader_learning"  # ex_settings: the last run's summary
DAYS = 30
MATCH_DAYS = 60  # how far back a pasted headline fragment is looked for
HORIZON_H = 72.0
DEFAULT_K = 0.4
MIN_AGE_H = 2.0
MIN_PAIRS = 3
MIN_POSTS = 20  # learnable posts before any lesson is drawn
MIN_WITH = 6  # posts with a pattern in the whole window
MIN_TRAIN = 3
MIN_TEST = 3
LIFT = 1.15
KEEP_ACC = 0.60
DROP_ACC = 0.55
TOP = 50
BONUS_PER = 2.0
MAX_BONUS = 4.0
SHOT_MAX = 4_000_000
RANKING = ("topic", "asset", "who", "named", "record", "bignum")


def mode(settings: Any) -> str:
    return str(getattr(settings, "editor_reader_learning", "shadow") or "shadow")


def _aware(v: datetime | None) -> datetime | None:
    return None if v is None else (v if v.tzinfo else v.replace(tzinfo=timezone.utc))


def _channel() -> str:
    from app.telegram.destinations import NEWS

    return NEWS.lstrip("@").lower()


# ------------------------------------------------------------------------------------------------------------------------ the import

NUM = r"\d[\d.,]*(?:\s?[KkMm]\b)?"
LABELS = {"views": r"views?|viewers|👁️?|👀", "forwards": r"shares?|forwards?|fwds?|reposts?|↗️?|🔁", "reactions": r"reactions?|reacts?|❤️?|👍|likes?"}
LINK = re.compile(r"(?:https?://)?t\.me/(?:s/)?([A-Za-z0-9_]+)/(\d+)", re.I)
REF = re.compile(r"^\s*(?:#|post\s*#?|msg\s*#?|message\s*#?)?(\d{1,7})(?![\d.,]*\s?[KkMm]\b)(?![.,]\d)\s*[:.)\-–—]?(?=\s|$)", re.I)
ASOF = re.compile(r"^\s*(?:as of|read|at)\s*[:\-]?\s*(\d{4}-\d{2}-\d{2}(?:[ T]\d{1,2}:\d{2})?)\s*(?:utc)?\s*$", re.I)


def number(s: str) -> int | None:
    """3.4K -> 3400, 1.2M, 3,412 / 3.412 -> 3412, 45 -> 45."""
    t = (s or "").strip().replace(" ", "")
    m = re.fullmatch(r"(\d[\d.,]*)([KkMm]?)", t)
    if not m:
        return None
    digits, suf = m.group(1), m.group(2).lower()
    try:
        if suf:
            return int(round(float(digits.replace(",", ".")) * (1000 if suf == "k" else 1_000_000)))
        if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", digits):
            return int(re.sub(r"[.,]", "", digits))
        return int(round(float(digits.replace(",", "."))))
    except ValueError:
        return None


def _labelled(line: str) -> tuple[dict[str, int], str]:
    got: dict[str, int] = {}
    for field, lab in LABELS.items():
        for rx in (rf"({NUM})\s*(?:{lab})(?!\w)", rf"(?<!\w)(?:{lab})\s*[:=]?\s*({NUM})"):
            m = re.search(rx, line, re.I)
            if m and field not in got:
                v = number(m.group(1))
                if v is not None:
                    got[field] = v
                    line = line[:m.start()] + " " + line[m.end():]
    return got, line


def _num_token(tok: str) -> str | None:
    t = tok.strip(",;:·|()[]—–-")
    return t if t and not tok.lstrip().startswith("$") and number(t) is not None and re.fullmatch(NUM.replace(r"\b", ""), t) else None


def _split(line: str) -> tuple[str, list[int]]:
    """(the text before the numbers, the unlabelled numbers in order)."""
    if "|" in line or "\t" in line:
        cols = [c.strip() for c in re.split(r"[|\t]", line) if c.strip()]
        head = [c for c in cols if number(c.replace(" ", "")) is None or not re.fullmatch(r"[\d.,\sKkMm]+", c)]
        nums = [number(c.replace(" ", "")) for c in cols if c not in head]
        return " ".join(head), [n for n in nums if n is not None]
    toks = line.split()
    nums: list[int] = []
    while toks and len(nums) < 3:
        t = _num_token(toks[-1])
        if t is None:
            if toks[-1].strip(",;:·|—–-") == "":
                toks.pop()
                continue
            break
        nums.insert(0, number(t))  # type: ignore[arg-type]
        toks.pop()
    return " ".join(toks).strip(" ,;:·|—–-"), nums


def _norm(s: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (s or "").lower()))


def _posts(db: Session, since: datetime) -> dict[int, Any]:
    """Our delivered channel posts by message id (the News channel's row first when two chats share a number)."""
    from app.models.newsdesk import NdTelegramPost

    ours = _channel()
    out: dict[int, Any] = {}
    rows = db.scalars(select(NdTelegramPost).where(NdTelegramPost.message_id.is_not(None), NdTelegramPost.delivered_at.is_not(None),
                                                   NdTelegramPost.delivered_at >= since))
    for p in rows:
        if p.chat and p.chat.startswith("@") and p.chat.lstrip("@").lower() != ours:
            continue  # another channel's post (a numeric chat id is the channel itself)
        mid = int(p.message_id)  # type: ignore[arg-type]
        if mid not in out or (p.chat or "").lstrip("@").lower() == ours:
            out[mid] = p
    return out


def _by_headline(fragment: str, posts: dict[int, Any]) -> tuple[int | None, str]:
    from app.terminal.edmemory import lexical

    f = _norm(fragment)
    if len(f) < 8:
        return None, "too short to match a headline: give the post number or its t.me link"
    scored = []
    for mid, p in posts.items():
        h = _norm(p.headline or p.title)
        s = 1.0 if f in h else lexical(fragment, p.headline or p.title)
        scored.append((s, mid))
    scored.sort(reverse=True)
    if not scored or scored[0][0] < 0.5:
        return None, "no channel post of the last 60 days matches this headline"
    if len(scored) > 1 and scored[1][0] > scored[0][0] - 0.1:
        return None, f"matches more than one post (#{scored[0][1]}, #{scored[1][1]}): give the post number"
    return scored[0][1], ""


def parse(text: str, posts: dict[int, Any], now: datetime, read_at: datetime | None = None) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """The pasted text -> (entries, problems). Entries: {message_id, views, forwards, reactions, read_at, line}."""
    entries: dict[tuple[int, str], dict[str, Any]] = {}
    problems: list[dict[str, str]] = []
    when = read_at or now
    current: tuple[int, str] | None = None
    ours = _channel()
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("//"):
            continue
        m = ASOF.match(line)
        if m:
            try:
                when = datetime.fromisoformat(m.group(1).replace(" ", "T") + ("" if ":" in m.group(1) else "T00:00")).replace(tzinfo=timezone.utc)
            except ValueError:
                problems.append({"line": raw[:200], "why": "couldn't read that date (use 2026-12-03 18:00)"})
                continue
            if when > now:
                problems.append({"line": raw[:200], "why": "that time is in the future: the import time is used"})
                when = now
            continue
        mid: int | None = None
        lk = LINK.search(line)
        if lk:
            if lk.group(1).lower() != ours:
                problems.append({"line": raw[:200], "why": f"t.me/{lk.group(1)} is not our channel (@{ours})"})
                current = None
                continue
            mid = int(lk.group(2))
            line = (line[:lk.start()] + " " + line[lk.end():]).strip()
        labelled, rest = _labelled(line)
        if mid is None:
            r = REF.match(rest)
            if r:
                mid = int(r.group(1))
                rest = rest[r.end():]
        head, nums = _split(rest) if mid is None else ("", [n for n in (number(t) for t in (_num_token(x) for x in rest.split()) if t) if n is not None][:3])
        if mid is None and head:
            mid, why = _by_headline(head, posts)
            if mid is None:
                problems.append({"line": raw[:200], "why": why})
                current = None
                continue
        if mid is not None:
            if mid not in posts:
                problems.append({"line": raw[:200], "why": f"post {mid} isn't one of our News Desk channel posts of the last {MATCH_DAYS} days"})
                current = None
                continue
            current = (mid, when.isoformat())
            entries.setdefault(current, {"message_id": mid, "views": None, "forwards": None, "reactions": None, "read_at": when, "line": raw[:200]})
        elif current is None:
            problems.append({"line": raw[:200], "why": "numbers without a post: start with the post number, its t.me link or its headline"})
            continue
        e = entries[current]
        for k, v in labelled.items():
            e[k] = v
        for v in nums:
            slot = next((k for k in ("views", "forwards", "reactions") if e[k] is None), None)
            if slot is None:
                break
            e[slot] = v
    out = []
    for e in entries.values():
        p = posts[e["message_id"]]
        if not e["views"]:
            problems.append({"line": e["line"], "why": "no view count"})
            continue
        delivered = _aware(p.delivered_at)
        if delivered and e["read_at"] < delivered:
            problems.append({"line": e["line"], "why": "the reading is dated before the post went out"})
            continue
        out.append({**e, "headline": (p.headline or p.title or "")[:140]})
    return out, problems


def import_text(db: Session, text: str, now: datetime, *, read_at: datetime | None = None, shot: bytes | None = None, shot_type: str | None = None,
                preview: bool = False, settings: Any = None) -> dict[str, Any]:
    """Parse, and (unless preview) store the readings, keep the import and its screenshot, and re-learn."""
    from app.models.newsdesk import NdReaderImport, NdReaderReading

    posts = _posts(db, now - timedelta(days=MATCH_DAYS))
    entries, problems = parse(text, posts, now, read_at)
    view = [{k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in e.items()} for e in entries]
    if preview:
        return {"preview": True, "entries": view, "problems": problems}
    if shot is not None and len(shot) > SHOT_MAX:
        raise ValueError("The screenshot is too large (4 MB at most).")
    imp = NdReaderImport(text=(text or "")[:20000], stored=len(entries), problems=problems, shot=shot, shot_type=(shot_type or None) if shot else None)
    db.add(imp)
    db.flush()
    for e in entries:
        row = db.scalar(select(NdReaderReading).where(NdReaderReading.message_id == e["message_id"], NdReaderReading.read_at == e["read_at"]))
        if row is None:
            row = NdReaderReading(message_id=e["message_id"], read_at=e["read_at"], views=0, source="owner")
            db.add(row)
        row.views, row.forwards, row.reactions, row.import_id = int(e["views"]), e["forwards"], e["reactions"], imp.id
    db.flush()
    learnt: dict[str, Any] | None = None
    if entries and settings is not None and mode(settings) != "off":
        learnt = learn(db, now, settings)
    db.commit()
    return {"preview": False, "import_id": imp.id, "stored": len(entries), "entries": view, "problems": problems, "learnt": learnt}


# ------------------------------------------------------------------------------------------------------------------------ measuring

def fit_k(series: dict[int, list[tuple[float, int]]]) -> tuple[float, int]:
    """(k, pairs): the growth exponent from posts read at two ages (first and last reading), else DEFAULT_K."""
    ks = []
    for pts in series.values():
        pts = sorted(p for p in pts if p[0] >= MIN_AGE_H)
        if len(pts) < 2:
            continue
        (a1, v1), (a2, v2) = pts[0], pts[-1]
        a2 = min(a2, HORIZON_H)
        if a1 >= HORIZON_H or a2 < 1.5 * a1 or v1 <= 0 or v2 < v1:
            continue
        ks.append(math.log(v2 / v1) / math.log(a2 / a1))
    if len(ks) < MIN_PAIRS:
        return DEFAULT_K, len(ks)
    return round(min(1.0, max(0.1, median(ks))), 3), len(ks)


def frac(age_h: float, k: float) -> float:
    return min(1.0, (max(age_h, MIN_AGE_H) / HORIZON_H) ** k)


def _picture(ev: Any) -> str:
    if ev is None:
        return "unknown"
    vis = (ev.facts or {}).get("visual") or {}
    kind = str(vis.get("kind") or "")
    if vis.get("telegram") == "text only" or kind == "text":
        return "text only"
    if kind == "photo":
        return "photo"
    if kind == "chart":
        return "chart"
    return "graphic" if kind else "unknown"


def features(headline: str, text: str = "", *, kind: str = "news", ev: Any = None, at: datetime | None = None) -> dict[str, Any]:
    """The patterns one post (or one candidate story: no text, no event) is grouped by. Content features come from the headline only, so a
    candidate in the slot ranking is read exactly as the posts it is compared with."""
    from app.social import x_learning

    f = x_learning.features(headline or "")
    topic = f["topic"] if not (f["topic"] == "other" and kind == "market") else "market move"
    words = len(re.findall(r"\w+", headline or ""))
    label = re.match(r"^\W*(BREAKING|JUST IN)\b", (text or headline or "").strip(), re.I)
    lane = "unknown"
    if ev is not None:
        lane = "breaking" if ev.slot == "breaking" or (ev.facts or {}).get("major") else "slot"
    return {"topic": topic, "asset": f["asset"], "who": f["who"], "named": f["named"], "record": "yes" if f["record_or_history"] else "",
            "bignum": "yes" if f["big_number"] else "", "label": label.group(1).upper() if label else "",
            "length": "short" if words <= 8 else "medium" if words <= 14 else "long", "picture": _picture(ev),
            "lane": lane, "time": x_learning._slot(at.isoformat()) if at else "unknown", "hype": bool(f["hype"])}  # noqa: SLF001


def patterns(f: dict[str, Any]) -> list[tuple[str, str]]:
    out = []
    for k in ("topic", "asset", "who", "named", "record", "bignum", "label", "length", "picture", "lane", "time"):
        v = str(f.get(k) or "")
        if not v or v in ("other", "none", "unknown", "title only"):
            continue
        out.append((k, v))
    return out


def measured(db: Session, now: datetime) -> dict[str, Any]:
    """Every post of the last DAYS with a usable reading, scored at equal age against its week."""
    from app.models.newsdesk import NdEvent, NdReaderReading

    posts = _posts(db, now - timedelta(days=DAYS))
    if not posts:
        return {"rows": [], "k": DEFAULT_K, "pairs": 0, "readings": 0}
    reads = list(db.scalars(select(NdReaderReading).where(NdReaderReading.message_id.in_(list(posts)))))
    series: dict[int, list[tuple[float, int]]] = {}
    latest: dict[int, Any] = {}
    for r in reads:
        p = posts[int(r.message_id)]
        age = (_aware(r.read_at) - _aware(p.delivered_at)).total_seconds() / 3600  # type: ignore[operator]
        if age < MIN_AGE_H:
            continue
        series.setdefault(int(r.message_id), []).append((age, int(r.views)))
        if int(r.message_id) not in latest or _aware(r.read_at) > _aware(latest[int(r.message_id)][1].read_at):  # type: ignore[operator]
            latest[int(r.message_id)] = (age, r)
    k, pairs = fit_k(series)
    evs = {int(e.tg_message_id): e for e in db.scalars(select(NdEvent).where(NdEvent.tg_message_id.in_(list(latest))))} if latest else {}
    rows = []
    for mid, (age, r) in latest.items():
        p, ev = posts[mid], evs.get(mid)
        fr = frac(age, k)
        inter = None if r.reactions is None and r.forwards is None else (r.reactions or 0) + 2 * (r.forwards or 0)
        at = _aware(p.delivered_at)
        iso = at.isocalendar()  # type: ignore[union-attr]
        rows.append({"message_id": mid, "headline": (p.headline or p.title or "")[:160], "at": at, "week": f"{iso[0]}-{iso[1]:02d}",
                     "age_h": round(age, 1), "views": int(r.views), "views72": r.views / fr, "inter72": None if inter is None else inter / fr,
                     "f": features(p.headline or p.title or "", p.text or "", kind=(ev.kind if ev is not None else "news"), ev=ev, at=at)})
    if not rows:
        return {"rows": [], "k": k, "pairs": pairs, "readings": len(reads)}
    all_v = median(r["views72"] for r in rows)
    all_i = [r["inter72"] for r in rows if r["inter72"] is not None]
    all_i_med = median(all_i) if all_i else None
    by_week: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_week.setdefault(r["week"], []).append(r)
    for r in rows:
        peers = by_week[r["week"]]
        base_v = median(x["views72"] for x in peers) if len(peers) >= 3 else all_v
        r["views_rel"] = r["views72"] / (base_v or 1.0)
        perf = r["views_rel"]
        if r["inter72"] is not None:
            pi = [x["inter72"] for x in peers if x["inter72"] is not None]
            base_i = median(pi) if len(pi) >= 3 else all_i_med
            r["inter_rel"] = (r["inter72"] + 1) / ((base_i or 0) + 1)
            perf = max(r["views_rel"], 1e-3) ** 0.6 * max(r["inter_rel"], 1e-3) ** 0.4
        r["perf"] = round(perf, 3)
    return {"rows": rows, "k": k, "pairs": pairs, "readings": len(reads)}


# ------------------------------------------------------------------------------------------------------------------------ learning

def _auc(withp: list[float], without: list[float]) -> float | None:
    """How often a post with the pattern did better than one without (0.5 = no better than chance)."""
    if not withp or not without:
        return None
    s = sum(1.0 if a > b else 0.5 if a == b else 0.0 for a in withp for b in without)
    return s / (len(withp) * len(without))


def _lift(rows: list[dict[str, Any]], pat: tuple[str, str]) -> tuple[float | None, int]:
    """(median performance of posts with the pattern / median of the posts without it, posts with it)."""
    w = [r["perf"] for r in rows if (r["f"].get(pat[0]) or "") == pat[1]]
    wo = [r["perf"] for r in rows if (r["f"].get(pat[0]) or "") != pat[1]]
    if not w or not wo:
        return None, len(w)
    return median(w) / (median(wo) or 1e-9), len(w)


def evaluate(rows: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    """Every pattern with enough posts: its lift over the window, top/bottom counts, and the holdout check (learn on the older half, rank
    the newer half). A pattern 'holds' when the older half's direction ranks the newer half's better posts higher >= KEEP_ACC of the time."""
    rows = [r for r in rows if not r["f"].get("hype")]
    if len(rows) < MIN_POSTS:
        return {}
    ranked = sorted(rows, key=lambda r: -r["perf"])
    k = min(TOP, len(ranked) // 2)
    top_ids = {r["message_id"] for r in ranked[:k]}
    bottom_ids = {r["message_id"] for r in ranked[-k:]} if k else set()
    by_time = sorted(rows, key=lambda r: r["at"])
    half = len(by_time) // 2
    train, test = by_time[:half], by_time[half:]
    pats = sorted({p for r in rows for p in patterns(r["f"])})
    out = {}
    for pat in pats:
        lift, n = _lift(rows, pat)
        if lift is None or n < MIN_WITH:
            continue
        tl, tn = _lift(train, pat)
        with_t = [r["perf"] for r in test if (r["f"].get(pat[0]) or "") == pat[1]]
        without_t = [r["perf"] for r in test if (r["f"].get(pat[0]) or "") != pat[1]]
        auc = _auc(with_t, without_t)
        sign = 0
        if tl is not None and tn >= MIN_TRAIN:
            sign = 1 if tl >= LIFT else -1 if tl <= 1 / LIFT else 0
        acc = None if auc is None or not sign else (auc if sign > 0 else 1 - auc)
        enough = len(with_t) >= MIN_TEST and len(without_t) >= MIN_TEST
        agrees = sign != 0 and ((lift >= 1.0) if sign > 0 else (lift <= 1.0))
        ids = {r["message_id"] for r in rows if (r["f"].get(pat[0]) or "") == pat[1]}
        out[pat] = {"sign": sign, "lift": round(lift, 2), "n": n, "train_lift": None if tl is None else round(tl, 2), "train_n": tn,
                    "test_with": len(with_t), "test_without": len(without_t), "acc": None if acc is None else round(acc, 3),
                    "enough": enough, "agrees": agrees, "top": len(ids & top_ids), "bottom": len(ids & bottom_ids), "k": k}
    return out


DESCRIBE = {"topic": lambda v: f"{v} stories", "asset": lambda v: f"stories about {v}",
            "who": lambda v: f"stories naming {v.upper() if len(v) <= 3 else v.title()}",
            "named": lambda v: "stories led by a named person" if v == "person" else "stories about a named company",
            "record": lambda v: "stories with a record or a 'first since'", "bignum": lambda v: "stories with a big dollar figure",
            "label": lambda v: f"headlines labelled {v}",
            "length": lambda v: {"short": "short headlines (8 words or fewer)", "medium": "headlines of 9-14 words", "long": "long headlines (15 words or more)"}[v],
            "picture": lambda v: {"photo": "posts with a photograph", "chart": "posts with a chart", "graphic": "posts with a graphic card",
                                  "text only": "text-only posts"}.get(v, f"{v} posts"),
            "lane": lambda v: "breaking posts (sent at once)" if v == "breaking" else "scheduled slot posts",
            "time": lambda v: f"posts sent in the {v} (Dubai) window"}


def _advice(feat: str, value: str, sign: int) -> str:
    if feat in RANKING:
        return "Among equally solid stories, give these a little priority." if sign > 0 else "Among equally solid stories, these can wait."
    if feat == "label":
        return ("Keep the label for genuinely breaking news, never as bait." if sign > 0 else
                "Readers don't reward the label: use it only when the news truly breaks.")
    if feat == "length":
        return "Write headlines like these where the facts allow." if sign > 0 else "Avoid headlines like these where the facts allow."
    if feat == "picture":
        if value == "text only":
            return "Text alone does well: never force a weak picture." if sign > 0 else "When a verified, relevant photo exists, use it."
        return ("Prefer this when a verified, relevant one exists (relevance first)." if sign > 0 else
                "Readers respond less to these: prefer a verified photo of the subject when one exists.")
    if feat == "lane":
        return "Timing: speed pays for verified majors." if sign > 0 else "Timing: these did not earn more readers."
    return "Timing: worth weighing when the slot plan is reviewed (slot times stay the owner's call)."


def lesson_text(pat: tuple[str, str], ev: dict[str, Any]) -> str:
    feat, value = pat
    sign = ev["sign"]
    what = DESCRIBE[feat](value)
    acc = f"{round(100 * ev['acc'])}%" if ev.get("acc") is not None else "—"
    return (f"Readers {'favour' if sign > 0 else 'skip'} {what}: {ev['lift']:.1f}x the other posts' readership at equal age ({ev['n']} posts; {ev['top']} in "
            f"the top {ev['k']}, {ev['bottom']} in the bottom {ev['k']}). Learnt on the older half of 30 days, it ranked the newer half's better "
            f"posts higher {acc} of the time. {_advice(feat, value, sign)}")


def learn(db: Session, now: datetime, settings: Any) -> dict[str, Any]:
    """The daily pass: measure, evaluate, keep / drop lessons in ed_lessons (kind 'readers'), store the summary."""
    from app.models.benchmark import EdLesson
    from app.models.exchange import ExSetting

    m = mode(settings)
    data = measured(db, now)
    evals = evaluate(data["rows"])
    have = {lz.key: lz for lz in db.scalars(select(EdLesson).where(EdLesson.kind == "readers"))}
    kept_status = "active" if m == "live" else "shadow"
    learnt, dropped, kept = [], [], []
    seen = set()
    for pat, ev in evals.items():
        key = f"readers:{pat[0]}:{pat[1]}"[:120]
        seen.add(key)
        lz = have.get(key)
        was_kept = lz is not None and lz.status in ("active", "shadow")
        holds = ev["enough"] and ev["agrees"] and ev["acc"] is not None and ev["acc"] >= (DROP_ACC if was_kept else KEEP_ACC)
        if lz is None:
            if not (ev["sign"] and ev["enough"]):
                continue
            lz = EdLesson(key=key, kind="readers", scope={"readers": f"{pat[0]}={pat[1]}"}, text="", status="candidate", evidence_n=0, errors_n=0,
                          confidence=0.0, shown=0, stats={})
            db.add(lz)
            have[key] = lz
        if ev["sign"]:
            lz.text = lesson_text(pat, ev)
        lz.evidence_n = ev["n"]
        lz.errors_n = ev["top"] if ev["sign"] >= 0 else ev["bottom"]
        lz.confidence = round(max(0.0, min(1.0, 2 * ((ev["acc"] or 0.5) - 0.5))), 3)
        verdict = "holds" if holds else ("not enough newer posts" if not ev["enough"] else "did not hold on the newer half")
        lz.stats = {**{k: v for k, v in ev.items()}, "feature": pat[0], "value": pat[1], "applies": "ranking" if pat[0] in RANKING else "guidance",
                    "verdict": verdict, "measured_at": now.isoformat()}
        if holds and not was_kept:
            lz.status, lz.activated_at, lz.retired_at, lz.retire_reason = kept_status, now, None, None
            learnt.append(lz.text)
        elif holds:
            lz.status = kept_status
        elif was_kept:
            lz.status, lz.retired_at = "retired", now
            lz.retire_reason = (f"stopped holding: {verdict} (ranking accuracy {ev['acc']}, lift {ev['lift']})")[:200]
            dropped.append(f"{DESCRIBE[pat[0]](pat[1])}: {verdict}")
        if lz.status in ("active", "shadow"):
            kept.append(key)
    for key, lz in have.items():
        if key not in seen and lz.status in ("active", "shadow"):
            lz.status, lz.retired_at = "retired", now
            lz.retire_reason = "stopped holding: too few posts with it in the last 30 days"
            sc = (lz.scope or {}).get("readers", "")
            dropped.append(f"{sc}: too few posts")
    ranked = sorted(data["rows"], key=lambda r: -r["perf"])
    summary = {"at": now.isoformat(), "mode": m, "readings": data["readings"], "posts": len(data["rows"]), "k": data["k"], "pairs": data["pairs"],
               "kept": len(kept), "learnt": [t[:200] for t in learnt], "dropped": dropped[:10],
               "top": [_row_out(r) for r in ranked[:5]], "bottom": [_row_out(r) for r in ranked[-5:][::-1]] if len(ranked) > 5 else [],
               "note": "" if len(data["rows"]) >= MIN_POSTS else f"{len(data['rows'])} posts with readings in the last {DAYS} days: lessons start at {MIN_POSTS}."}
    row = db.get(ExSetting, KEY)
    if row is None:
        db.add(ExSetting(key=KEY, value=summary, updated_at=now))
    else:
        row.value, row.updated_at = summary, now
    db.flush()
    _CACHE.clear()
    return {k: summary[k] for k in ("posts", "kept", "learnt", "dropped", "note")}


def _row_out(r: dict[str, Any]) -> dict[str, Any]:
    return {"message_id": r["message_id"], "headline": r["headline"], "at": r["at"].isoformat(), "views": r["views"], "age_h": r["age_h"],
            "views72": int(round(r["views72"])), "perf": r["perf"]}


# ------------------------------------------------------------------------------------------------------------------------ applying

_CACHE: dict[str, Any] = {}
CACHE_S = 600


def _live_lessons(db: Session) -> list[tuple[str, str, int, int]]:
    from app.models.benchmark import EdLesson

    if _CACHE.get("at") and time.monotonic() - _CACHE["at"] < CACHE_S:
        return _CACHE["lessons"]
    out = []
    for lz in db.scalars(select(EdLesson).where(EdLesson.kind == "readers", EdLesson.status == "active")):
        st = lz.stats or {}
        if st.get("applies") == "ranking" and st.get("sign"):
            out.append((str(st.get("feature")), str(st.get("value")), int(st["sign"]), lz.id))
    _CACHE.update(at=time.monotonic(), lessons=out)
    return out


def rank_bonus(db: Session, ev: Any) -> float:
    """A small preference (at most +/- MAX_BONUS score points) for a story that ALREADY passed every gate, from the kept content lessons.
    0 unless EDITOR_READER_LEARNING=live. Never raises. Records what it added on the event (facts.readers) so the choice can be read."""
    try:
        from app.config.settings import get_settings

        if mode(get_settings()) != "live":
            return 0.0
        lessons = _live_lessons(db)
        if not lessons:
            return 0.0
        f = features(ev.headline or ev.title or "", kind=ev.kind or "news")
        hits = [(feat, val, sign, lid) for feat, val, sign, lid in lessons if (f.get(feat) or "") == val]
        bonus = max(-MAX_BONUS, min(MAX_BONUS, sum(BONUS_PER * s for _, _, s, _ in hits)))
        if hits:
            note = {"bonus": bonus, "lessons": [lid for *_, lid in hits]}
            if (ev.facts or {}).get("readers") != note:
                ev.facts = {**(ev.facts or {}), "readers": note}
        return float(bonus)
    except Exception:  # noqa: BLE001 - a preference never stops a slot
        logger.info("readers: rank bonus failed", exc_info=True)
        return 0.0


# ------------------------------------------------------------------------------------------------------------------------ views

def summary(db: Session) -> dict[str, Any]:
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, KEY)
    return dict(row.value or {}) if row is not None else {}


def view(db: Session, settings: Any) -> dict[str, Any]:
    """Terminal › AI Editor › Readers: the last pass, the lessons with their evidence, recent imports."""
    from sqlalchemy import func

    from app.models.benchmark import EdLesson
    from app.models.newsdesk import NdReaderImport, NdReaderReading

    lessons = list(db.scalars(select(EdLesson).where(EdLesson.kind == "readers").order_by(EdLesson.confidence.desc())))
    imports = list(db.scalars(select(NdReaderImport).order_by(NdReaderImport.id.desc()).limit(5)))
    return {"mode": mode(settings), "readings": int(db.scalar(select(func.count()).select_from(NdReaderReading)) or 0), "last": summary(db),
            "lessons": [{"id": lz.id, "text": lz.text, "status": lz.status, "applies": (lz.stats or {}).get("applies"),
                         "verdict": (lz.stats or {}).get("verdict"), "accuracy": (lz.stats or {}).get("acc"), "lift": (lz.stats or {}).get("lift"),
                         "posts": lz.evidence_n, "retire_reason": lz.retire_reason} for lz in lessons if lz.text],
            "imports": [{"id": i.id, "at": _aware(i.created_at).isoformat(), "stored": i.stored, "problems": len(i.problems or []),  # type: ignore[union-attr]
                         "shot": bool(i.shot)} for i in imports]}


def shot(db: Session, import_id: int) -> tuple[bytes, str] | None:
    from app.models.newsdesk import NdReaderImport

    imp = db.get(NdReaderImport, import_id)
    if imp is None or not imp.shot:
        return None
    return imp.shot, imp.shot_type or "image/png"


def report_lines(db: Session, now: datetime, settings: Any) -> list[str]:
    """The daily report's line: what was learnt from the readers' numbers and what was dropped."""
    m = mode(settings)
    s = summary(db)
    L = [f"👥 Readers ({m}; Telegram Statistics you imported)"]
    if m == "off":
        return L + ["• off (EDITOR_READER_LEARNING)"]
    if not s:
        return L + ["• no numbers imported yet: Terminal › Settings › AI Editor › Readers"]
    fresh = s.get("at", "") >= (now - timedelta(hours=36)).isoformat()
    L.append(f"• {s.get('posts', 0)} posts measured at equal age, {s.get('kept', 0)} lessons kept"
             + ("" if fresh else f" (last pass {str(s.get('at', ''))[:16]})") + (f" — {s['note']}" if s.get("note") else ""))
    L += [f"• learnt: {_cut(t)}" for t in (s.get("learnt") or [])[:3]]
    L += [f"• dropped: {_cut(t)}" for t in (s.get("dropped") or [])[:3]]
    if s.get("top"):
        t = s["top"][0]
        L.append(f"• best: #{t['message_id']} {_cut(t['headline'], 80)} ({t['perf']}x its week)")
    return L


def _cut(s: Any, n: int = 150) -> str:
    t = re.sub(r"\s+", " ", str(s or "")).strip()
    return t if len(t) <= n else t[: n - 1] + "…"
