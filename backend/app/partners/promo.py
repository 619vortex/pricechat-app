"""partners.promo (every 10 minutes): a short "support Price Chat" message in the COMMUNITY GROUP every 12 hours, pinned silently.

Owner, 2026-12-27: Surfshark VPN and Anti-Scam first, Hyperliquid second; say plainly that Price Chat is independently funded, pays its
team, builds free tools and has earned nothing from members; suggest switching to Surfshark when an existing VPN runs out; disclose the
affiliate relationship; rotate so it never feels robotic. In the group only, never the Price Chat Updates news channel.

  - posts when at least interval_hours (default 12) passed since the last post of this mode, and not within blocked_margin_min
    (default 30) of a blocked UTC time (default 07:00 and 19:00, the news peaks);
  - the variant is the least recently used enabled one, never the same as the last post;
  - the links are /api/go tracked links with p=promo_<post id>, so clicks (and sign-ups, on offers that pass aff_sub) are credited to
    the post and its variant;
  - live: pinned with disable_notification, then the PREVIOUS PROMO pin is unpinned (unpinChatMessage with its message id). No other
    pin is ever touched;
  - saved before sending (pt_promo_posts); a failed send removes the row, so the next run tries again.

PARTNERS_TELEGRAM_MODE: off nothing; preview the owner's private chat (not pinned); live the community group.
"""

from __future__ import annotations

import html
import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.partners import PtPromoPost
from app.partners import registry
from app.partners.announce import target_chat

log = logging.getLogger(__name__)

DISCLOSE = "<i>Affiliate links: we earn a commission at no extra cost to you.</i>"
HL_LINE = "📈 Trading perps? {hl} with our code: 4% off fees."

VARIANTS: dict[str, str] = {
    "keep_free": (
        "💚 <b>Keep Price Chat free</b>\n"
        "No ads, no paywalls, and we've never charged you a cent. We pay our team and keep building free tools ourselves.\n\n"
        "Want to help? Pick up something you'd buy anyway through our partner links:\n"
        "🛡 {vpn}\n🔒 {antiscam}\n\n"
        "Already have a VPN? Try Surfshark when yours runs out.\n{hl_line}\n"
        + DISCLOSE + " Thank you 🙏"),
    "switch": (
        "🔁 <b>VPN renewal coming up?</b>\n"
        "When yours ends, consider switching to Surfshark through our link. It costs you nothing extra, and the commission helps fund "
        "Price Chat.\n\n"
        "🛡 {vpn}\n🔒 {antiscam}: helps flag scam websites before you open them\n{hl_line}\n"
        + DISCLOSE),
    "who_pays": (
        "🧾 <b>Who pays for Price Chat?</b>\n"
        "Honestly: we do. The team, the servers and every free tool here are paid for by us, and we haven't earned anything from this "
        "community.\n\n"
        "If you need a VPN or scam protection anyway, getting it through our links is the easiest way to give back:\n"
        "🛡 {vpn}\n🔒 {antiscam}\n{hl_line}\n"
        + DISCLOSE + " 💚"),
    "scam_links": (
        "🔒 <b>Crypto is full of scam links</b>\n"
        "Surfshark Anti-Scam helps flag scam websites before you open them, and Surfshark VPN keeps your browsing private on public "
        "Wi-Fi.\n\n"
        "Get them through our links and you help keep Price Chat independent:\n"
        "🔒 {antiscam}\n🛡 {vpn}\n{hl_line}\n"
        + DISCLOSE),
    "one_tap": (
        "💚 <b>Support Price Chat in one tap</b>\n"
        "Free news, /price, /chart and Predictions, built by a team we pay ourselves. If Surfshark suits you, our link helps us keep "
        "going:\n"
        "🛡 {vpn} · 🔒 {antiscam}\n{hl_line}\n"
        + DISCLOSE),
    "small_favour": (
        "🙏 <b>A small favour</b>\n"
        "Price Chat has never charged its members, and we'd like to keep it that way. Partner commissions are how we fund the team and "
        "new free tools.\n\n"
        "Already paying for a VPN? When it runs out, give Surfshark a try through our link:\n"
        "🛡 {vpn}\n🔒 {antiscam}\n{hl_line}\n"
        + DISCLOSE + " Thank you 💚"),
}
NAMES = {"vpn": ("surfshark-vpn", "Surfshark VPN"), "antiscam": ("surfshark-antiscam", "Surfshark Anti-Scam"),
         "hl": ("hyperliquid", "Hyperliquid")}


def variants(db: Session) -> dict[str, str]:
    """Every enabled variant: the built-in ones the owner didn't switch off, plus the owner's own (Admin › Partners)."""
    cfg = registry.config(db, "partners.promo")
    off = set(cfg.get("disabled_variants") or [])
    custom = {f"custom_{k}"[:32]: str(v) for k, v in (cfg.get("custom_variants") or {}).items() if str(v).strip()}
    return {k: v for k, v in {**VARIANTS, **custom}.items() if k not in off}


def render(db: Session, template: str, placement: str, src: str = "tg") -> str | None:
    """The message with tracked links. None when a Surfshark offer has no working link (nothing half-promoted)."""
    out: dict[str, str] = {}
    for key, (slug, label) in NAMES.items():
        o = registry.offer(db, slug)
        if o is None or not o.enabled or not registry.target(db, o):
            if key != "hl":
                return None
            out[key] = ""
            continue
        out[key] = f'<a href="{html.escape(registry.link(db, o, placement, src), quote=True)}">{label}</a>'
    hl_line = HL_LINE.format(hl=out["hl"]) if out["hl"] else ""
    try:
        text = template.format(vpn=out["vpn"], antiscam=out["antiscam"], hl=out["hl"], hl_line=hl_line)
    except (KeyError, IndexError, ValueError):
        return None
    return _tidy(text)


def _tidy(text: str) -> str:
    lines = text.split("\n")
    out: list[str] = []
    for line in lines:
        if not line.strip() and out and not out[-1].strip():
            continue  # never two blank lines (e.g. where the Hyperliquid line was left out)
        out.append(line)
    return "\n".join(out).strip()


def _blocked(cfg: dict[str, Any], now: datetime) -> str | None:
    margin = int(cfg.get("blocked_margin_min", 30) or 0)
    minute = now.hour * 60 + now.minute
    for t in cfg.get("blocked_utc") or []:
        try:
            h, m = (int(x) for x in str(t).split(":", 1))
        except ValueError:
            continue
        d = abs(minute - (h * 60 + m))
        if min(d, 1440 - d) <= margin:
            return str(t)
    return None


def choose(db: Session, mode: str) -> str | None:
    """The least recently used enabled variant, never the one posted last (when there is another)."""
    vs = variants(db)
    if not vs:
        return None
    posts = list(db.scalars(select(PtPromoPost).where(PtPromoPost.mode == mode).order_by(PtPromoPost.sent_at.desc(), PtPromoPost.id.desc())))
    last = posts[0].variant if posts else None
    used: dict[str, datetime] = {}
    for p in posts:
        used.setdefault(p.variant, p.sent_at)
    keys = [k for k in vs if k != last] or list(vs)
    return sorted(keys, key=lambda k: (used.get(k) is not None, used.get(k) or datetime.min, list(vs).index(k)))[0]


def next_due(db: Session, mode: str, now: datetime) -> datetime | None:
    cfg = registry.config(db, "partners.promo")
    last = db.scalar(select(PtPromoPost).where(PtPromoPost.mode == mode).order_by(PtPromoPost.sent_at.desc()).limit(1))
    return last.sent_at + timedelta(hours=float(cfg.get("interval_hours", 12) or 12)) if last else None


async def run(db: Session, client: Any, now: datetime) -> str:
    mode = registry.telegram_mode()
    if mode == "off":
        return "off"
    cfg = registry.config(db, "partners.promo")
    if not cfg.get("enabled", True):
        return "paused in Admin"
    due = next_due(db, mode, now)
    if due is not None and now < due:
        return f"next after {due.isoformat(timespec='minutes')}"
    b = _blocked(cfg, now)
    if b:
        return f"skipped: near {b} UTC"
    chat = target_chat(db, mode)
    if not chat:
        return "no chat (community group / owner chat not set)"
    key = choose(db, mode)
    if key is None:
        return "no variant enabled"
    post = PtPromoPost(variant=key, mode=mode, chat_id=chat, sent_at=now)
    db.add(post)
    db.flush()
    text = render(db, variants(db)[key], f"promo_{post.id}")
    if text is None:
        db.rollback()
        return "a Surfshark offer has no working link"
    post.text = text
    db.commit()  # saved before sending
    try:
        sent = await client.send_message(chat, text, html=True, silent=True)
    except Exception:
        db.delete(post)
        db.commit()
        raise
    post.message_id = int((sent or {}).get("message_id") or 0) or None
    db.commit()
    if mode == "live" and cfg.get("pin", True) and post.message_id:
        await _pin(db, client, post, now)
    return f"posted {key} ({mode})"


async def _pin(db: Session, client: Any, post: PtPromoPost, now: datetime) -> None:
    """Pin the new promo silently, then unpin only the promo pins before it (each by its own message id)."""
    try:
        await client.pin_message(post.chat_id, post.message_id, silent=True)
    except Exception as exc:  # noqa: BLE001 - e.g. no pin right: the post stays, unpinned; the old pin stays too
        log.warning("partners promo: not pinned (%s)", type(exc).__name__)
        return
    post.pinned = True
    db.commit()
    old = db.scalars(select(PtPromoPost).where(PtPromoPost.mode == "live", PtPromoPost.pinned.is_(True), PtPromoPost.unpinned_at.is_(None),
                                               PtPromoPost.id != post.id, PtPromoPost.chat_id == post.chat_id))
    for p in list(old):
        try:
            await client.unpin_message(p.chat_id, p.message_id)
        except Exception as exc:  # noqa: BLE001 - already unpinned by an admin, or deleted: marked done either way
            log.info("partners promo: old pin not removed (%s)", type(exc).__name__)
        p.unpinned_at = now
        db.commit()
