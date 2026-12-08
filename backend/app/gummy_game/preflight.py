"""The launch check for a character (owner, 2026-12-02: "Verify the official BAKED token contract, Telegram group permissions and market data
before activation"). Read only. Three things, all checked again before the first message may be posted:
- contract: the mint account on Solana is an SPL token with no mint authority and no freeze authority;
- market: DEX Screener lists that mint with a price, and the listing's own links name the project's X or Telegram;
- telegram: the group exists, is a group, and the bot is in it and may post. Pinning, deleting and reactions (admin rights) are reported too,
  but the game runs without them.
Kept in ex_settings "<character>_preflight", shown in Admin, logged without any secret."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.gummy_game import characters

log = logging.getLogger(__name__)
RETRY = 600  # seconds between checks until it passes
FRESH = 6 * 3600
TOKEN_PROGRAMS = {"spl-token", "spl-token-2022"}


def _key() -> str:
    return f"{characters.current().key}_preflight"


def last(db: Session) -> dict[str, Any]:
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, _key())
    return dict(row.value or {}) if row is not None else {}


def _contract(rpc: Any, mint: str) -> dict[str, Any]:
    info = (rpc.call("getAccountInfo", [mint, {"encoding": "jsonParsed"}]) or {}).get("value") or {}
    data = info.get("data") or {}
    parsed = (data.get("parsed") or {}) if isinstance(data, dict) else {}
    i = parsed.get("info") or {}
    ok = data.get("program") in TOKEN_PROGRAMS if isinstance(data, dict) else False
    ok = bool(ok and parsed.get("type") == "mint" and i.get("mintAuthority") is None and i.get("freezeAuthority") is None)
    return {"ok": ok, "mint": mint, "decimals": i.get("decimals"), "mint_authority": i.get("mintAuthority"), "freeze_authority": i.get("freezeAuthority")}


async def _market(transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    from app.earn import gummy_market

    c = characters.current()
    pairs = [p for p in await gummy_market.fetch(transport) if str((p.get("baseToken") or {}).get("address")) == c.mint]
    main = max(pairs, key=lambda p: float((p.get("liquidity") or {}).get("usd") or 0), default=None)
    if main is None:
        return {"ok": False, "why": "not listed"}
    links = " ".join(str(s.get("url") or "") for s in ((main.get("info") or {}).get("socials") or [])).lower()
    handle = c.links.get("x", "").rstrip("/").rsplit("/", 1)[-1].lower()
    linked = bool(handle) and handle in links
    return {"ok": bool(main.get("priceUsd")) and linked, "price_usd": main.get("priceUsd"), "pair": main.get("pairAddress"), "official_x_linked": linked,
            "liquidity_usd": (main.get("liquidity") or {}).get("usd")}


async def _telegram(client: Any, chat: Any) -> dict[str, Any]:
    info = await client.get_chat(chat)
    me = await client.get_me()
    m = await client.get_chat_member(info["id"], me["id"])
    admin = m.get("status") in ("administrator", "creator")
    perms = info.get("permissions") or {}
    can_post = admin or (m.get("status") == "member" and perms.get("can_send_messages", True)) or bool(m.get("can_send_messages"))
    return {"ok": info.get("type") in ("group", "supergroup") and bool(can_post), "chat_id": info.get("id"), "title": info.get("title"),
            "type": info.get("type"), "status": m.get("status"), "can_post": bool(can_post),
            "media": admin or bool(perms.get("can_send_other_messages", True)),
            "can_pin": bool(admin and m.get("can_pin_messages")), "can_delete": bool(admin and m.get("can_delete_messages")), "reactions": admin}


async def check(db: Session, client: Any, settings: Any, rpc: Any = None, transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    from app.gummy_game import service
    from app.models.exchange import ExSetting

    c = characters.current()
    chat = service.target_chat(db, settings)
    out: dict[str, Any] = {"at": time.time(), "chat": chat}

    async def step(name: str, coro: Any) -> None:
        try:
            out[name] = await coro
        except Exception as exc:  # noqa: BLE001 - a failed check is a "no", with the reason
            out[name] = {"ok": False, "why": f"{type(exc).__name__}: {str(exc)[:160]}"}

    if rpc is None:
        from app.members.gummy_welcome import rpc as make_rpc

        rpc = make_rpc()
    await step("contract", asyncio.to_thread(_contract, rpc, c.mint))
    await step("market", _market(transport))
    if chat and client is not None:
        await step("telegram", _telegram(client, chat))
    else:
        out["telegram"] = {"ok": False, "why": "no group is set"}
    out["ok"] = all(out[k].get("ok") for k in ("contract", "market", "telegram"))
    row = db.get(ExSetting, _key())
    if row is None:
        row = ExSetting(key=_key(), value={}, updated_at=utcnow())
        db.add(row)
    row.value, row.updated_at = out, utcnow()
    db.commit()
    log.warning("%s launch check: %s", c.key, {k: out[k] for k in ("ok", "contract", "market", "telegram")})
    return out


async def ensure(db: Session, client: Any, settings: Any) -> dict[str, Any]:
    st = last(db)
    age = time.time() - float(st.get("at") or 0)
    if st and age < (FRESH if st.get("ok") else RETRY):
        return st
    return await check(db, client, settings)
