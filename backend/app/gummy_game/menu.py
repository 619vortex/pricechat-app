"""The private menu of both bears (owner, 2026-12-02: "better menus / buttons"). The ☰ button under the game opens it in the private chat with
the bot (the person presses it themselves; nothing is sent to anybody else). One message: his picture, a page, buttons. It shows what the game
already knows; the only thing it changes is what the same buttons change in the group (care, outfits)."""

from __future__ import annotations

import math
import time
from typing import Any

from sqlalchemy.orm import Session

from app.gummy_game import characters, engine, home, pet
from app.gummy_game import pet_words as W

PAGES = ("home", "room", "care", "wear", "food", "album", "us", "top", "how", "x")
SIMPLE_PAGES = ("home", "wear", "album", "gift")  # simple mode (GAME_SIMPLE): any other page lands on home


def start_word() -> str:
    return "ggmenu" if characters.current().key == "gummy" else "bkmenu"


def open_url(db: Session) -> str:
    from app.telegram.ingestion import get_bot_state

    return f"https://t.me/{get_bot_state(db).bot_username or 'cryptopricechatbot'}?start={start_word()}"


def _b(text: str, data: str, style: str = "") -> dict[str, str]:
    return {"text": text, "callback_data": characters.current().prefix + data, **({"style": style} if style else {})}


def _bar(v: float, full: float) -> str:
    n = max(0, min(10, engine.r0(v / full * 10))) if full else 10
    return "▰" * n + "▱" * (10 - n)


def page(db: Session, settings: Any, name: str, g: dict[str, Any], ps: dict[str, dict[str, Any]], uid: str, now: float) -> tuple[str, list[list[dict[str, str]]]]:
    """(text, buttons): Telegram HTML, under 1024 characters (it's a picture's caption)."""
    if g.get("simple"):
        return simple_page(db, settings, name, g, ps, uid, now)
    who, p, esc = characters.current(), g["pet"], engine._esc
    me = ps.get(uid) or engine.new_player("")
    back = [_b("‹ Back", "m:home")]
    if name == "care":
        want = pet.need(g, now)[0]
        kb = [pet.button(g, a, now, who.prefix + "m:do:", want, me) for a in pet.CARE]
        st = g["stats"]
        text = f"🤲 <b>Look after {who.name}</b>\n💭 “{esc(pet.need(g, now)[1])}”\n\n" + pet.bars(st)
        if g["dead"]:
            return f"{engine.text('dead', '💀 <b>DEAD</b>')}\nIt takes a few of you to bring him back.", [[_b(f"{engine.RULES['actions']['revive']['emoji']} Revive", "m:do:revive", "danger")], back]
        rest = [a for a in pet.CARE if engine.waiting(me, a, now)]
        text += f"\n\n⏳ {len(rest)} of {len(pet.CARE)} resting for you. Next: {engine.left(min(engine.waiting(me, a, now) for a in rest))}" if rest else "\n\n✅ Everything is ready."
        return text, [kb[:3], kb[3:6], kb[6:], back]
    if name == "room" and home.on(g):
        kb = home.buttons(g, who.prefix + "m:do:")
        return home.page(g, who.name), [*([kb] if kb and not g["dead"] else []), back]
    if name == "wear":
        own = [k for k in W.OUTFITS if k in p["wardrobe"]]
        lines = [f"👗 <b>{who.name}'s wardrobe</b> · {len(own)} of {len(W.OUTFITS)}",
                 f"Wearing: {W.OUTFITS[p['worn']]['name']}" if p["worn"] else "Wearing: nothing. He's a bear.", ""]
        for k, o in W.OUTFITS.items():
            if k not in own:
                if o.get("need"):
                    a, n = next(iter(o["need"].items()))
                    icon = engine.RULES["actions"][a]["emoji"] if a in pet.CARE else {"cures": "🩹", "bosses": "👹"}.get(a, "•")
                    lines.append(f"🔒 {o['name']} · {icon} {min(n, pet._tally(p, a))}/{n}")
                else:
                    lines.append(f"🔒 {o['name']} · " + ("League champions only" if k.startswith("champ_") else "a surprise"))
        b = [_b(("✓ " if k == p["worn"] else "") + W.OUTFITS[k]["name"].removeprefix("a ").removeprefix("an ").removeprefix("the ").capitalize(), "m:wear:" + k) for k in own]
        kb = [b[i:i + 2] for i in range(0, len(b), 2)]
        if p["worn"]:
            kb.append([_b("Take it off", "m:wear:")])
        return "\n".join(lines), [*kb, back]
    if name == "food":
        now_food, nxt = pet.snack(now), math.ceil((pet.SNACK_SECONDS - now % pet.SNACK_SECONDS) / 60)
        lines = [f"📖 <b>{who.name}'s food diary</b>", f"On the table: {W.FOODS[now_food][0]} {W.FOODS[now_food][1]} (changes in {nxt} min)", ""]
        for k, (e, label) in W.FOODS.items():
            x = p["known"].get(k)
            lines.append(f"{e} {label}: " + (f"{'😍 loves it' if x['feel'] == 'love' else '🤢 cannot stand it'} (found by {esc(str(x['by']))[:24]})" if x else "nothing special yet"))
        return "\n".join(lines), [[pet.button(g, "feed", now, who.prefix + "m:do:", "feed")], back]
    if name == "album":
        c = p["care"]
        fav = max(c, key=lambda a: c[a])
        lines = [f"🖼 <b>{who.name}'s album</b>", f"{pet.stage_name(g)} · age {pet.age_years(g, now)} · generation {p['gen']}",
                 f"He's {', '.join(pet.personality(p))}.", "",
                 f"Care so far: {sum(c.values())}, mostly {engine.RULES['actions'][fav]['emoji']} {engine.RULES['actions'][fav]['label'].lower()}",
                 f"Illnesses cured together: {p['cures']} · bosses beaten: {p['bosses']}", f"Outfits: {len(p['wardrobe'])} of {len(W.OUTFITS)}"]
        from app.gummy_game import league

        won = league.trophies(db, who.key) if league.mode(settings) == "live" else []
        if won:
            lines.append(f"🏆 League titles: {len(won)}")
        from app.gummy_game import levels

        if levels.on(g):  # the shared levels (levels.py): his level, and what the next one gives
            lv, into, need = levels.level_of(float(g["evo_xp"]))
            lines += ["", f"⭐ Level {lv} {_bar(into, need)} {math.floor(into)}/{need} XP", f"Next: {levels.unlock_name(lv + 1)}"]
            nxt = None if g["stage"] >= 4 else {"stage": g["stage"] + 1}
        else:
            nxt = next((e for e in engine.RULES["evolutions"] if e["xp"] > g["evo_xp"]), None)
            lines += ["", f"✨ Next form {_bar(g['evo_xp'], nxt['xp'])} {math.floor(g['evo_xp'])}/{nxt['xp']}" if nxt else "✨ Fully grown"]
        if nxt and nxt["stage"] >= 2 and any(p["since"].values()):
            lines.append(f"The way you're all treating him, he'll be a {W.BRANCH_WORD[pet.leaning(p)]}.")
        for h in p["hall"][-3:]:
            lines.append(f"🥚 Generation {h['gen']}: {esc(h['name'])}")
        return "\n".join(lines), [back]
    if name == "us":
        n = int((me.get("bond") or {}).get("n") or 0)
        nxt = next(((f, lv) for f, lv in pet.BOND_LEVELS if f > n), None)
        lines = [f"💗 <b>You and {who.name}</b>", f"You're {pet.bond_level(n)}.", f"“{esc(pet.thinks(me))}”", ""]
        lines.append(f"{_bar(n, nxt[0])} {n}/{nxt[0]}: {nxt[1]}" if nxt else f"💗 {n}. There's nothing closer than this.")
        counts = {a: int(x) for a, x in (me.get("counts") or {}).items() if a in pet.CARE and x}
        if counts:
            lines += ["", " ".join(f"{engine.RULES['actions'][a]['emoji']}{counts[a]}" for a in pet.CARE if a in counts)]
        lines += ["", "It never goes down, however long you're away."]
        return "\n".join(lines), [[_b("🤲 Look after him", "m:care")], back]
    if name == "top":
        return f"🏆 <b>{who.name}'s caretakers</b>\n\n{esc(engine.leaderboard(ps, now, uid))}", [back]
    from app.gummy_game import x_life

    if name == "x" and x_life.mode(settings) != "off":
        return x_life.page(db, settings, uid)
    if name == "how":
        return (f"❓ <b>How it works</b>\n\nEverybody looks after the same {who.name}. What you do here happens in his group too.\n\n"
                "🟢 A green button is what he wants most right now.\n🍽 His food changes every half hour. He has favourites: find them.\n"
                "🧬 How you all treat him decides who he grows into.\n🩹 When he's ill, the cure takes more than one kind of care.\n"
                + ("🏠 Keep his room tidy: sweep, water the plant, mend things together.\n" if home.on(g) else "") +
                "⏳ Each kind of care rests a few minutes for you after you use it. Others can do it meanwhile.\n🎭 Try different things. He has opinions about all of them.\n\nNothing falls at night, and being away never hurts him for good.", [back])
    from app.gummy_game import goals, league

    lines = [f"{who.emoji} <b>{who.name}</b> · {pet.stage_name(g)}"]
    if g["dead"]:
        lines.append(engine.text("dead", "💀 <b>DEAD</b>"))
    elif engine.is_night(now) or pet.napping(g, now):
        lines.append("💤 " + W.ASLEEP[who.key])
    else:
        lines.append(f"💭 “{esc(pet.need(g, now)[1])}”")
    lines += ["", pet.bars(g["stats"]), "", f"💗 You're {pet.bond_level(int((me.get('bond') or {}).get('n') or 0))}"]
    row = []
    if goals.mode(settings) != "off" and not g["dead"]:
        q = goals.ensure(g, me, uid, now)
        done, total = goals.tally(q)
        lines.append(f"🎯 Goals today {done}/{total}")
        row.append(_b("🎯 My goals", "goalsnew"))
    if league.mode(settings) == "live":
        lines.append(league.short(db, now))
        row.append(_b("⚔️ League", "m:league"))
    return "\n".join(lines), [[_b("🤲 Look after him", "m:care", "success")], *([[_b("🏠 His room", "m:room")]] if home.on(g) else []), *([row] if row else []), [_b("👗 Wardrobe", "m:wear"), _b("📖 Food diary", "m:food")],
                              [_b("🖼 Album", "m:album"), _b("💗 You & him", "m:us")], [_b("🏆 Caretakers", "m:top"), _b("❓ How", "m:how")],
                              *([[_b("🐦 GUMMY's X", "m:x")]] if x_life.mode(settings) != "off" else [])]


def simple_page(db: Session, settings: Any, name: str, g: dict[str, Any], ps: dict[str, dict[str, Any]], uid: str, now: float) -> tuple[str, list[list[dict[str, str]]]]:
    """Simple mode's ☰ menu: home (picture, one thought, his level), 👗 Wardrobe, 🖼 Album, 🎁 Today's gift. Nothing else."""
    from app.gummy_game import goals, levels

    who, p, esc = characters.current(), g["pet"], engine._esc
    me = ps.get(uid) or engine.new_player("")
    back = [_b("‹ Back", "m:home")]
    gifts = goals.mode(settings) != "off" and not g["dead"]
    if name not in SIMPLE_PAGES or (name == "gift" and not gifts):
        name = "home"
    level = ""
    if levels.on(g):
        lv, into, need = levels.level_of(float(g["evo_xp"]))
        level = f"level {lv} {_bar(into, need)}"
    if name == "wear":
        own = [k for k in W.OUTFITS if k in p["wardrobe"]]
        hidden = len(W.OUTFITS) - len(own)
        lines = [f"👗 <b>{who.name}'s wardrobe</b>", f"Wearing: {W.OUTFITS[p['worn']]['name']}" if p["worn"] else "Wearing: nothing. He's a bear.",
                 "", "Tap one and he wears it for everyone to see." if own else "Nothing yet. Keep looking after him: outfits turn up as surprises."]
        if hidden:
            lines += ["", "Still to discover: " + "❓" * min(hidden, 12)]
        b = [_b(("✓ " if k == p["worn"] else "") + W.OUTFITS[k]["name"].removeprefix("a ").removeprefix("an ").removeprefix("the ").capitalize(), "m:wear:" + k) for k in own]
        kb = [b[i:i + 2] for i in range(0, len(b), 2)]
        if p["worn"]:
            kb.append([_b("Take it off", "m:wear:")])
        return "\n".join(lines), [*kb, back]
    if name == "album":
        forms = [engine.RULES["evolutions"][k]["name"] for k in range(int(g["stage"]))] + [pet.stage_name(g)]
        lines = [f"🖼 <b>{who.name}'s album</b>", ""]
        if level:
            lines += [f"⭐ {level.capitalize()}", ""]
        lines.append("His forms: " + " → ".join(esc(x) for x in forms))
        lines.append(f"Generation {p['gen']}")
        for h in p["hall"][-3:]:
            lines.append(f"🥚 Generation {h['gen']}: {esc(h['name'])}")
        return "\n".join(lines), [back]
    if name == "gift":
        text, rows = goals.simple_panel(db, settings, g, me, uid, now)
        return text, [*rows, back]
    lines = [f"{who.emoji} <b>{who.name}</b>" + (f" · {level}" if level else "")]
    if g["dead"]:
        lines.append(engine.text("dead", "💀 <b>DEAD</b>"))
    elif engine.is_night(now) or pet.napping(g, now):
        lines.append("💤 " + W.ASLEEP[who.key])
    else:
        lines.append(f"💭 “{esc(pet.need(g, now)[1])}”")
    if gifts:
        q = goals.ensure(g, me, uid, now)
        total = sum(int(n) for n in q["need"].values())
        left = total - sum(min(int(n), int(q["done"].get(a, 0))) for a, n in q["need"].items())
        lines += ["", f"🎁 Today's gift: look after {who.name} {total} times" + (f" ({left} to go)" if left else " ✓")]
    return "\n".join(lines), [[_b("👗 Wardrobe", "m:wear"), _b("🖼 Album", "m:album")], *([[_b("🎁 Today's gift", "m:gift")]] if gifts else [])]


async def refresh(db: Session, client: Any, settings: Any, cq: dict[str, Any], uid: int, show: str) -> None:
    """Show a page again on the menu message the button was on (after a claim)."""
    from app.gummy_game import service

    msg = cq.get("message") or {}
    chat = msg.get("chat") or {}
    _, v, _ = service.load(db)
    ps, _ = service.players(db)
    text, kb = page(db, settings, show, v["game"], ps, str(uid), time.time())
    try:
        await client.edit_caption(chat["id"], msg["message_id"], text, kb, html=True)
    except Exception:  # noqa: BLE001 - nothing new to show
        pass


async def open_menu(db: Session, client: Any, settings: Any, chat_id: int, uid: int) -> None:
    """/start ggmenu | bkmenu."""
    from app.gummy_game import service

    if service.mode(settings) == "off":
        return
    _, v, _ = service.load(db)
    if not pet.on(v["game"]):
        return
    ps, _ = service.players(db)
    now = time.time()
    text, kb = page(db, settings, "home", v["game"], ps, str(uid), now)
    await client.send_animation(chat_id, await service.gif(service.look(v["game"], now)), text, kb, html=True)


async def handle(db: Session, client: Any, settings: Any, cq: dict[str, Any], action: str, uid: int, name: str) -> None:
    """m:<page> | m:do:<care> | m:wear:<outfit>, in the private chat only."""
    from app.gummy_game import service

    msg = cq.get("message") or {}
    chat = msg.get("chat") or {}
    parts = action.split(":")
    _, v, _ = service.load(db)
    if chat.get("type") != "private" or not pet.on(v["game"]) or len(parts) < 2:
        await client.answer_callback(cq.get("id"), "")
        return
    show, now = parts[1], time.time()
    if v["game"].get("simple") and show not in (*SIMPLE_PAGES, "wear", "do"):
        show = "home"  # simple mode: an old button for a page that's gone lands on home
    if show == "league":  # the shared scoreboard is its own message
        from app.gummy_game import league

        await client.answer_callback(cq.get("id"), "")
        await league.command(db, client, settings, chat["id"], False)
        return
    old = service.look(v["game"], now)
    if show == "do" and len(parts) == 3 and parts[2] in (*pet.CARE, *home.CHORES, "revive", "cure"):
        await service.handle_callback(db, client, settings, {**cq, "data": characters.current().prefix + parts[2]})
        show = "home" if v["game"].get("simple") else "room" if parts[2] in home.CHORES else "care"
    elif show == "wear" and len(parts) == 3:
        if await service._not_your_team(db, client, settings, cq, uid, now):
            return
        row, v, rnd = service.load(db)
        ok, toast = pet.wear(v["game"], name, parts[2], now)
        if not ok and v["game"].get("simple") and "Again in" in toast:
            from app.gummy_game import simple

            toast = simple.DRESS_WAIT
        if ok:
            service.save(db, row, v, rnd)
            db.commit()
        await client.answer_callback(cq.get("id"), toast[:200])
        if not ok:
            return
        await service._to_chat(db, client, [toast], [], settings)
        await service.flush(db, client)
    elif show == "xv" and len(parts) == 3:
        from app.gummy_game import x_life

        await client.answer_callback(cq.get("id"), x_life.vote(db, settings, uid, parts[2])[:200])
        show = "x"
    elif show in PAGES or (show in SIMPLE_PAGES and v["game"].get("simple")):
        await client.answer_callback(cq.get("id"), "")
    else:
        await client.answer_callback(cq.get("id"), "")
        return
    _, v, _ = service.load(db)
    ps, _ = service.players(db)
    now = time.time()
    text, kb = page(db, settings, show, v["game"], ps, str(uid), now)
    lk = service.look(v["game"], now)
    try:
        if lk != old or show == "home":  # he moved: the picture too
            await client.edit_animation(chat["id"], msg["message_id"], await service.gif(lk), text, kb, html=True)
        else:
            await client.edit_caption(chat["id"], msg["message_id"], text, kb, html=True)
    except Exception:  # noqa: BLE001 - nothing new to show
        pass
