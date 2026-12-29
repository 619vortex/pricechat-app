"""GUMMY on X (owner, 2026-12-02: "integrate Twitter and automate GUMMY Twitter, make him troll, and survivor ... community can help via the
Telegram bot"). GUMMY only, behind GUMMY_X_MODE (off | shadow | live) and Admin's own switch.

A separate account with its own sign-in (OAuth 2.0, the owner presses Connect in Admin) and its own budget. It never touches Price Chat's X:
no shared keys, client, queue or limits. Only the account named in GUMMY_X_USERNAME can be connected.

What it posts: at most three a day, daytime Dubai, never a link (a post with a link costs $0.20):
  11:30 survivor   his bulletin from life support, with his picture as he really is now
  16:30 troll      a roast of BAKED, himself or the furniture; or a line the Telegram community wrote, voted for and the owner approved
  20:30 poll       X decides what happens to him tonight; the answer happens in the game
The PC writes everything (a pc_only job: no paid AI) and comedy.check refuses figures, names, links, mentions, markets and insults. No
acceptable piece = no post. Nobody is ever mentioned, replied to, liked or followed.

What comes back: the post's public totals (owned reads). Every few reactions from X is a moment in the game (a cheer and a line in his ticker).
It changes nothing that scores: BAKED has no X, so the League must not see it. Nobody is paid or rewarded for liking anything.

A write that may or may not have reached X is marked unknown and never repeated."""

from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import io
import json
import logging
import re
import secrets
import time
from typing import Any
from urllib.parse import urlencode

import httpx
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.gummy_game import characters, comedy, engine, story

log = logging.getLogger(__name__)
KEY = "gummy_x"
SCOPES = "tweet.read tweet.write users.read media.write offline.access"
SLOTS = {"survivor": 11.5, "troll": 16.5, "poll": 20.5}  # Dubai hours
ASK_BEFORE, GIVE_UP_AFTER = 1.5, 1.0
CANDIDATES, MAX_ASKS = 2, 2
COST_POST, COST_READ, DAY_USD = 0.015, 0.001, 0.15
READ_EVERY, READ_FOR = 3600, 26 * 3600
POLL_MINUTES = 600  # ten hours: it closes before he gets up
REACTIONS_PER_MOMENT, MOMENTS_PER_POST = 10, 5
VOTES_NEEDED, OPEN_LINES, LINE_MIN, LINE_MAX = 3, 12, 12, 200

SHAPE = {"survivor": "confession", "troll": "confession", "poll": "poll"}  # comedy's shapes: one to three lines, or a question with options
HOW = {
    "survivor": "Write GUMMY's survival bulletin for his followers, in his own voice: one or two very short lines. He has survived something absurdly "
                "small (a draught, a spoon, a Tuesday) and reports it like a legend. End with a short line that people can't help answering.",
    "troll": "Write GUMMY's post for his followers, in his own voice: one or two very short lines that gently roast BAKED, himself, his nurse's clipboard or "
             "the furniture. Never the reader. Deadpan. End with a short dare or question that people can't help answering.",
    "poll": "GUMMY lets his followers decide what happens to him tonight. First line: the question, under fifteen words. Then exactly three lines, each "
            "starting with '- ': one harmless, silly fate, at most four words and at most twenty-four letters.",
}
EXAMPLES = {
    "survivor": "I survived the window being open. Historians are on their way.\nWhat have you lived through today?",
    "troll": "BAKED sat up this morning. Witnesses are being counselled.\nWho here has ever seen him stand?",
    "poll": "I can't sleep. What should the nurse read me?\n- The soup menu\n- My own chart\n- BAKED's poetry",
}


def mode(settings: Any = None) -> str:
    if characters.current().key != "gummy":
        return "off"  # BAKED has no X of ours
    return str(characters.setting(settings, "x_mode", "off") or "off")


def username(settings: Any) -> str:
    return str(characters.setting(settings, "x_username", "gummyonsolana")).lstrip("@").lower()


# --- stored state ------------------------------------------------------------------------------------------------------------------------


def _row(db: Session) -> Any:
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, KEY, populate_existing=True)
    if row is None:
        row = ExSetting(key=KEY, value={}, updated_at=utcnow())
        db.add(row)
        db.flush()
    return row


def state(db: Session) -> dict[str, Any]:
    v = copy.deepcopy(dict(_row(db).value or {}))
    for k, d in (("posts", []), ("lines", []), ("done", []), ("day", None), ("job", None), ("spend", {}), ("paused", False), ("account", None), ("error", None)):
        v.setdefault(k, copy.deepcopy(d))
    return v


def _save(db: Session, st: dict[str, Any]) -> None:
    st["posts"], st["lines"] = st["posts"][-200:], st["lines"][-100:]
    row = _row(db)
    row.value, row.updated_at = {**st}, utcnow()
    db.commit()


# --- the account (OAuth 2.0 with PKCE) -------------------------------------------------------------------------------------------------------


class XError(Exception):
    pass


class XUnknown(XError):
    """The request may have reached X."""


_pending: dict[str, tuple[str, str, float]] = {}  # state -> (verifier, the admin session it belongs to, when)
_lock: dict[int, asyncio.Lock] = {}


def _store(settings: Any) -> Any:
    from app.security.credentials import secret_store

    return secret_store(settings)


def _h(t: str | None) -> str:
    return hashlib.sha256((t or "").encode()).hexdigest()


def redirect_uri(settings: Any) -> str:
    return f"{settings.members_public_url.rstrip('/')}/api/gummy-brain/x/callback"


def save_keys(settings: Any, client_id: str, client_secret: str) -> None:
    st = _store(settings)
    st.set("gummy_x_client_id", client_id)
    st.set("gummy_x_client_secret", client_secret)


def connected(settings: Any) -> bool:
    return bool(_store(settings).get("gummy_x_tokens"))


def authorize_url(settings: Any, session: str | None) -> str:
    cid = _store(settings).get("gummy_x_client_id")
    if not cid:
        raise XError("Add the X app's Client ID and Client Secret first.")
    for s, p in list(_pending.items()):
        if time.monotonic() - p[2] > 900:
            _pending.pop(s, None)
    st, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    _pending[st] = (verifier, _h(session), time.monotonic())
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return f"{settings.x_oauth2_authorize_url}?" + urlencode({"response_type": "code", "client_id": cid, "redirect_uri": redirect_uri(settings), "scope": SCOPES,
                                                               "state": st, "code_challenge": challenge, "code_challenge_method": "S256"})


async def _token(settings: Any, data: dict[str, str], transport: Any = None) -> dict[str, Any]:
    st = _store(settings)
    cid, sec = st.get("gummy_x_client_id") or "", st.get("gummy_x_client_secret") or ""
    try:
        async with httpx.AsyncClient(timeout=20, transport=transport) as c:
            r = await c.post(settings.x_oauth2_token_url, data={**data, "client_id": cid}, auth=(cid, sec))
    except httpx.HTTPError as exc:
        raise XUnknown(f"X didn't answer the sign-in ({type(exc).__name__}).") from None
    if r.status_code >= 500:
        raise XUnknown(f"X had a problem ({r.status_code}).")
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code >= 400 or not body.get("access_token"):
        raise XError(f"X refused the sign-in: {str(body.get('error_description') or body.get('error') or r.status_code)[:160]}")
    return body


def _keep(settings: Any, body: dict[str, Any]) -> None:
    old = json.loads(_store(settings).get("gummy_x_tokens") or "{}")
    _store(settings).set("gummy_x_tokens", json.dumps({"access": body["access_token"], "refresh": body.get("refresh_token") or old.get("refresh"),
                                                       "until": time.time() + int(body.get("expires_in") or 7200)}))


async def finish(db: Session, settings: Any, code: str, st_: str, session: str | None, transport: Any = None) -> str:
    """The owner came back from X. Only GUMMY's own account is kept."""
    p = _pending.pop(st_, None)
    if p is None or time.monotonic() - p[2] > 900 or not secrets.compare_digest(p[1], _h(session)):
        raise XError("This sign-in expired or belongs to another session. Press Connect again.")
    body = await _token(settings, {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(settings), "code_verifier": p[0]}, transport)
    me = (await _call(settings, "GET", "/2/users/me", body["access_token"], transport=transport)).get("data") or {}
    if str(me.get("username") or "").lower() != username(settings):
        raise XError(f"That was @{me.get('username')}, not @{username(settings)}. Sign in to X as GUMMY and press Connect again.")
    _keep(settings, body)
    st = state(db)
    st["account"], st["error"] = {"id": str(me["id"]), "username": me["username"]}, None
    _save(db, st)
    log.warning("GUMMY's X connected: @%s", me["username"])
    return str(me["username"])


def disconnect(db: Session, settings: Any) -> None:
    _store(settings).delete("gummy_x_tokens")
    st = state(db)
    st["account"] = None
    _save(db, st)


async def _access(settings: Any, transport: Any = None) -> str:
    async with _lock.setdefault(id(asyncio.get_running_loop()), asyncio.Lock()):
        t = json.loads(_store(settings).get("gummy_x_tokens") or "{}")
        if not t:
            raise XError("GUMMY's X isn't connected.")
        if time.time() > float(t["until"]) - 120:
            if not t.get("refresh"):
                raise XError("X needs connecting again.")
            body = await _token(settings, {"grant_type": "refresh_token", "refresh_token": t["refresh"]}, transport)
            _keep(settings, body)
            return str(body["access_token"])
        return str(t["access"])


async def _call(settings: Any, method: str, path: str, token: str, *, body: Any = None, params: Any = None, files: Any = None, data: Any = None,
                transport: Any = None) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=15, transport=transport) as c:
            r = await c.request(method, settings.x_api_base.rstrip("/") + path, headers={"Authorization": f"Bearer {token}"}, json=body, params=params, files=files, data=data)
    except httpx.HTTPError as exc:
        raise XUnknown(f"X didn't answer ({type(exc).__name__})") from None
    if r.status_code >= 500:
        raise XUnknown(f"X had a problem ({r.status_code})")
    try:
        out = r.json()
    except ValueError:
        out = {}
    if r.status_code >= 400:
        raise XError(f"X refused ({r.status_code}): {str(out.get('detail') or out.get('title') or '')[:160]}")
    return out if isinstance(out, dict) else {}


# --- writing -------------------------------------------------------------------------------------------------------------------------------


def check(fmt: str, raw: Any, used: list[str]) -> tuple[dict[str, Any] | None, str]:
    piece, why = comedy.check(SHAPE[fmt], raw, {}, [*used, *EXAMPLES.values()])
    if piece is None:
        return None, why
    if fmt == "poll" and (len(piece["options"]) != 3 or any(len(o) > 25 for o in piece["options"])):
        return None, "the options are too long"
    if len("\n".join(piece["lines"])) > 230:
        return None, "too long"
    return piece, ""


def build(fmt: str, mood: list[str], used: list[str], n: int) -> dict[str, Any]:
    parts = [HOW[fmt], "The bar to beat (an example of the shape and the tone; never reuse its idea):\n" + EXAMPLES[fmt],
             f"Angle to play with: {comedy.ANGLES[n % len(comedy.ANGLES)]}."]
    if mood:
        parts.append("How he really is right now: " + "; ".join(mood))
    if used:
        parts += ["Already used, do not repeat these ideas:", *[f"- {u[:110]}" for u in used[-18:]]]
    user = "\n".join(parts)
    return {"system": comedy.SYSTEM + "\nTonight you are GUMMY, posting for his followers.", "user": user, "schema": story.SCHEMA,
            "text": user, "pc_only": True, "comedy": SHAPE[fmt], "names": {}}


def _ask(db: Session, st: dict[str, Any], job: dict[str, Any], g: dict[str, Any], now: float) -> None:
    from app.intel import router

    used = [p["raw"] for p in st["posts"]][-60:]
    for i in range(CANDIDATES):
        try:
            j = router.enqueue(db, story.PC_KIND, build(job["fmt"], [f"he is {engine.condition(g, now)}"], used, len(st["posts"]) * 3 + job["asks"] * 2 + i), priority="bulk",
                               key=f"gx:{st['day']}:{job['fmt']}:{job['asks']}:{i}")
            if j is not None:
                job["jobs"].append(j.id)
        except Exception as exc:  # noqa: BLE001 - no PC: no post
            log.info("GUMMY's X not asked of the PC (%s)", type(exc).__name__)
    job["asks"] += 1
    job["asked_at"] = now


def _pick(db: Session, st: dict[str, Any], job: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    from app.models.intel import IntelJob

    used, good, waiting = [p["raw"] for p in st["posts"]][-60:], [], False
    job["refused"] = []
    for jid in job["jobs"]:
        j = db.get(IntelJob, jid, populate_existing=True)
        if j is None:
            continue
        if j.status in ("queued", "leased"):
            waiting = True
        elif j.result_by != "pc" or not j.result:
            job["refused"].append("no answer from the PC")
        else:
            piece, why = check(job["fmt"], (j.result or {}).get("output"), used)
            if piece:
                good.append(piece)
            else:
                job["refused"].append(why)
    return (min(good, key=lambda p: p["likeness"]) if good else None), not waiting


def text_of(fmt: str, lines: list[str], g: dict[str, Any], now: float) -> str:
    if fmt != "survivor":
        return "\n".join(lines)
    return f"Day {engine.age_days(g, now) + 1} on life support.\n" + "\n".join(lines)


def picture(g: dict[str, Any], now: float) -> bytes:
    """His real look, as a still."""
    from PIL import Image

    from app.gummy_game import service

    im = Image.open(io.BytesIO(service._gif(service.look(g, now))))
    im.seek(min(2, getattr(im, "n_frames", 1) - 1))
    out = io.BytesIO()
    im.convert("RGB").resize((768, 768), Image.Resampling.LANCZOS).save(out, "PNG")
    return out.getvalue()


def spent(st: dict[str, Any], day: int) -> float:
    return float((st["spend"] or {}).get(str(day)) or 0)


def _spend(st: dict[str, Any], day: int, usd: float) -> None:
    st["spend"] = {**{k: v for k, v in (st["spend"] or {}).items() if int(k) > day - 35}, str(day): round(spent(st, day) + usd, 4)}


# --- the day ---------------------------------------------------------------------------------------------------------------------------------


async def tick(db: Session, settings: Any, g: dict[str, Any], now: float | None = None, transport: Any = None) -> list[dict[str, str]]:
    """One pass. Returns what happened on X for the game: [{"line", "react"}]. Never edits the game's document."""
    from app.gummy_game import service

    m = mode(settings)
    if m == "off" or service.mode(settings) != "live" or g.get("dead"):
        return []
    now = now or time.time()
    st = state(db)
    if st["paused"]:
        return []
    ready = m == "live" and connected(settings)
    moments = await _read(db, settings, now, transport) if ready else []
    st = state(db)
    day, h = engine.day_key(now), engine.hour_of(now)
    if st["day"] != day:
        st.update(day=day, done=[], job=None)
        _save(db, st)
    fmt = next((f for f, at in SLOTS.items() if f not in st["done"] and at - ASK_BEFORE <= h), None)
    if fmt is None:
        return moments
    if h > SLOTS[fmt] + GIVE_UP_AFTER:
        st["done"].append(fmt)  # silence is better than a bad joke
        st["job"] = None
        _save(db, st)
        return moments
    line = next((x for x in st["lines"] if x["status"] == "approved"), None) if fmt == "troll" else None
    piece: dict[str, Any] | None = None
    if line is not None:
        piece = {"raw": line["text"], "lines": [line["text"]], "options": []}
    else:
        job = st["job"] if (st["job"] or {}).get("fmt") == fmt else None
        if job is None:
            job = st["job"] = {"fmt": fmt, "jobs": [], "asks": 0, "refused": []}
        if not job["asks"]:
            _ask(db, st, job, g, now)
        else:
            piece, answered = _pick(db, st, job)
            if piece is None and answered and job["asks"] < MAX_ASKS and now - float(job.get("asked_at") or 0) > 60:
                _ask(db, st, job, g, now)
        _save(db, st)
    if piece is None or h < SLOTS[fmt]:
        return moments
    post: dict[str, Any] = {"id": f"x{day}{fmt}", "fmt": fmt, "raw": piece["raw"], "text": text_of(fmt, piece["lines"], g, now), "options": piece["options"], "at": now,
                            "status": "shadow", "line": line["id"] if line else None, "xid": None, "metrics": None, "given": 0, "read_at": now, "settled": False}
    if ready and spent(st, day) + COST_POST > DAY_USD:
        post["status"] = "budget"
    st["done"].append(fmt)
    st["job"] = None
    if not ready or post["status"] == "budget":
        st["posts"].append(post)
        _save(db, st)
        log.warning("GUMMY's X (%s) %s: %s", post["status"], fmt, post["text"].replace("\n", " / "))
        return moments
    post["status"] = "pending"
    st["posts"].append(post)
    _spend(st, day, COST_POST)
    _save(db, st)  # recorded before it is sent: a crash never posts it twice
    status, xid, err = "failed", None, None
    try:
        token = await _access(settings, transport)
        body: dict[str, Any] = {"text": post["text"]}
        if fmt == "poll":
            body["poll"] = {"options": post["options"], "duration_minutes": POLL_MINUTES}
        elif fmt == "survivor":
            try:
                up = await _call(settings, "POST", "/2/media/upload", token, files={"media": ("gummy.png", await asyncio.to_thread(picture, g, now), "image/png")},
                                 data={"media_category": "tweet_image", "media_type": "image/png"}, transport=transport)
                mid = str((up.get("data") or {}).get("id") or "")
                if mid:
                    body["media"] = {"media_ids": [mid]}
            except XError as exc:  # the words stand without the picture
                log.info("GUMMY's X picture not uploaded (%s)", str(exc)[:120])
        xid = str(((await _call(settings, "POST", "/2/tweets", token, body=body, transport=transport)).get("data") or {}).get("id") or "") or None
        status = "posted" if xid else "unknown"
    except XUnknown as exc:
        status, err = "unknown", str(exc)
    except XError as exc:
        err = str(exc)
    st = state(db)  # Admin or a voter may have written meanwhile
    next(p for p in st["posts"] if p["id"] == post["id"]).update(status=status, xid=xid)
    st["error"] = err
    for x in st["lines"]:
        if x["id"] == post["line"]:
            x["status"] = {"posted": "posted", "unknown": "unknown"}.get(status, "approved")
    _save(db, st)
    log.warning("GUMMY's X %s: %s%s", fmt, status, f" ({err})" if err else "")
    if status != "posted":
        return moments
    said = {"survivor": "🐦 GUMMY filed his survival bulletin on X. He's refreshing it.", "poll": "🐦 X is deciding GUMMY's fate tonight. He's pretending he isn't looking."}.get(fmt)
    return [*moments, {"line": said or (f"🐦 {line['name']}'s line went out on GUMMY's X!" if line else "🐦 GUMMY posted something on X and is hiding from the replies."), "react": "pose"}]


async def _read(db: Session, settings: Any, now: float, transport: Any) -> list[dict[str, str]]:
    """The public totals of his own recent posts, once an hour, and what they set off in the game."""
    st = state(db)
    due = [p for p in st["posts"] if p["status"] == "posted" and p["xid"] and not p["settled"] and now - p["read_at"] >= READ_EVERY]
    day = engine.day_key(now)
    if not due or spent(st, day) + COST_READ * len(due) > DAY_USD:
        return []
    for p in due:
        p["read_at"] = now
    _spend(st, day, COST_READ * len(due))
    _save(db, st)
    try:
        got = await _call(settings, "GET", "/2/tweets", await _access(settings, transport), params={
            "ids": ",".join(p["xid"] for p in due[:20]), "tweet.fields": "public_metrics", "expansions": "attachments.poll_ids", "poll.fields": "options,voting_status"}, transport=transport)
    except XError as exc:
        st = state(db)
        st["error"] = str(exc)
        _save(db, st)
        return []
    polls = {x["id"]: x for x in (got.get("includes") or {}).get("polls") or []}
    out: list[dict[str, str]] = []
    st = state(db)
    for t in got.get("data") or []:
        p = next((x for x in st["posts"] if x["xid"] == str(t["id"])), None)
        if p is None:
            continue
        k = t.get("public_metrics") or {}
        p["metrics"] = {"likes": int(k.get("like_count") or 0), "replies": int(k.get("reply_count") or 0), "reposts": int(k.get("retweet_count") or 0) + int(k.get("quote_count") or 0),
                        "seen": int(k.get("impression_count") or 0)}
        n = min(MOMENTS_PER_POST, sum(p["metrics"][x] for x in ("likes", "replies", "reposts")) // REACTIONS_PER_MOMENT)
        if n > p["given"]:
            p["given"] = n
            out.append({"line": f"🐦 X noticed GUMMY ({p['metrics']['likes']} likes, {p['metrics']['replies']} replies). He's become unbearable.", "react": "cheer"})
        poll = next((polls[i] for i in (t.get("attachments") or {}).get("poll_ids") or [] if i in polls), None)
        if poll and poll.get("voting_status") == "closed":
            p["settled"] = True
            opts = sorted(poll.get("options") or [], key=lambda o: -int(o.get("votes") or 0))
            p["votes"] = sum(int(o.get("votes") or 0) for o in opts)
            if p["votes"]:
                tie = len(opts) > 1 and opts[0].get("votes") == opts[1].get("votes")
                out.append({"line": "🐦 X couldn't agree on GUMMY's fate. He's taking it as freedom." if tie else f"🐦 X has spoken: “{opts[0]['label']}”. GUMMY accepts his fate, loudly.",
                            "react": "faint"})
        elif now - p["at"] > READ_FOR:
            p["settled"] = True
    _save(db, st)
    return out


def apply(g: dict[str, Any], moments: list[dict[str, str]], now: float) -> None:
    """Into the game's document: his ticker and a reaction. No need, score or point changes."""
    from app.gummy_game import pet

    for m in moments:
        engine._say(g, m["line"])
        if pet.on(g) and not g["dead"] and not engine.is_night(now):
            g["pet"]["react"] = {"k": m["react"], "until": now + pet.REACT_SECONDS}


# --- the community's lines (Telegram) ------------------------------------------------------------------------------------------------------------


def is_ours(text: str) -> bool:
    return bool(text.strip()) and text.strip().split()[0].split("@")[0].lower() == "/tweet"


def _plays(db: Session, uid: int) -> bool:
    from app.gummy_game import service

    from app.gummy_game import teams

    ps, _ = service.players(db)
    return bool((ps.get(str(uid)) or {}).get("counts")) and teams.team(db, uid) != "baked"


def submit(db: Session, settings: Any, uid: int, name: str, text: str, now: float) -> str:
    """/tweet <line> in the private chat: what the person is told."""
    if mode(settings) == "off":
        return ""
    text = " ".join(text.split())
    if not text:
        return ("Write it after the command, like this:\n/tweet I survived the soup. The soup did not.\n\nNo names, numbers, links or anything about prices. "
                "The group votes; the best go on GUMMY's X without your name.")
    if not _plays(db, uid):
        return "GUMMY only takes lines from people who've looked after him. Give him a tap first."
    st = state(db)
    day = engine.day_key(now)
    if any(x["uid"] == uid and x["day"] == day for x in st["lines"]):
        return "One line a day. GUMMY needs time to pretend he wrote it."
    if sum(x["status"] == "open" for x in st["lines"]) >= OPEN_LINES:
        return "There are plenty of lines to vote on right now. Try again tomorrow."
    if not LINE_MIN <= len(text) <= LINE_MAX:
        return f"Between {LINE_MIN} and {LINE_MAX} characters, please."
    piece, why = comedy.check("confession", text, {}, [p["raw"] for p in st["posts"]] + [x["text"] for x in st["lines"]])
    if piece is None:
        return f"GUMMY can't post that one ({why}). Try it without it."
    st["lines"].append({"id": secrets.token_hex(3), "uid": uid, "name": re.sub(r"[^\w .'-]", "", name)[:20] or "Somebody", "text": text, "day": day, "at": now, "status": "open",
                        "votes": []})
    _save(db, st)
    return f"✍️ It's in! At {VOTES_NEEDED} votes it goes to the owner, then on GUMMY's X. Others can vote in ☰ More › 🐦 GUMMY's X."


def vote(db: Session, settings: Any, uid: int, lid: str) -> str:
    st = state(db)
    x = next((x for x in st["lines"] if x["id"] == lid and x["status"] == "open"), None)
    if x is None or mode(settings) == "off":
        return "That one's no longer open."
    if x["uid"] == uid:
        return "You can't vote for your own. GUMMY tried that too."
    if uid in x["votes"]:
        return "You've voted for that one."
    if not _plays(db, uid):
        return "Give GUMMY a tap first, then vote."
    x["votes"].append(uid)
    if len(x["votes"]) >= VOTES_NEEDED:
        x["status"] = "chosen"
    _save(db, st)
    return "🗳 Chosen! It goes to the owner now." if x["status"] == "chosen" else f"🗳 {len(x['votes'])}/{VOTES_NEEDED}"


def decide(db: Session, lid: str, ok: bool) -> None:
    st = state(db)
    x = next((x for x in st["lines"] if x["id"] == lid and x["status"] in ("open", "chosen", "approved")), None)
    if x is None:
        raise ValueError("no such line")
    x["status"] = "approved" if ok else "rejected"
    _save(db, st)


def pause(db: Session, paused: bool) -> None:
    st = state(db)
    st["paused"] = bool(paused)
    _save(db, st)


def page(db: Session, settings: Any, uid: str) -> tuple[str, list[list[dict[str, str]]]]:
    """🐦 in the private menu."""
    st, esc, pre = state(db), engine._esc, characters.current().prefix
    last = next((p for p in reversed(st["posts"]) if p["status"] == "posted"), None)
    lines = ["🐦 <b>GUMMY's X</b>", f"@{username(settings)}", ""]
    if last:
        m = last["metrics"] or {}
        lines += [f"<blockquote>{esc(last['text'][:160])}</blockquote>", f"❤️ {m.get('likes', 0)} · 💬 {m.get('replies', 0)} · 🔁 {m.get('reposts', 0)}", ""]
    lines += ["Write his next line: send me /tweet and your words.", f"At {VOTES_NEEDED} votes the owner checks it, then it's posted, without your name.", ""]
    kb: list[list[dict[str, str]]] = []
    if last:
        kb.append([{"text": "See it on X", "url": f"https://x.com/{username(settings)}/status/{last['xid']}"}])
    shown = [x for x in st["lines"] if x["status"] == "open"][-3:]
    for i, x in enumerate(shown, 1):
        lines.append(f"{i}. {esc(x['text'][:150])} · {len(x['votes'])}/{VOTES_NEEDED}")
    if shown:
        kb.append([{"text": f"🗳 {i}", "callback_data": f"{pre}m:xv:{x['id']}"} for i, x in enumerate(shown, 1)])
    return "\n".join(lines), [*kb, [{"text": "‹ Back", "callback_data": pre + "m:home"}]]


def view(db: Session, settings: Any) -> dict[str, Any] | None:
    """Admin › GUMMY Brain."""
    if characters.current().key != "gummy":
        return None
    st = state(db)
    day = engine.day_key(time.time())
    return {"mode": mode(settings), "paused": st["paused"], "has_keys": bool(_store(settings).get("gummy_x_client_id")), "connected": connected(settings), "account": st["account"],
            "username": username(settings), "redirect": redirect_uri(settings), "error": st["error"], "spent_today": spent(st, day), "day_limit": DAY_USD,
            "slots": {k: f"{int(v):02d}:{int(v % 1 * 60):02d}" for k, v in SLOTS.items()},
            "posts": [{k: p.get(k) for k in ("id", "fmt", "text", "options", "status", "at", "xid", "metrics")} for p in reversed(st["posts"][-15:])],
            "lines": [{"id": x["id"], "name": x["name"], "text": x["text"], "votes": len(x["votes"]), "status": x["status"]} for x in reversed(st["lines"][-30:])
                      if x["status"] in ("open", "chosen", "approved")]}
