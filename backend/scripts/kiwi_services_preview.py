"""Preview material for the owner (Kiwi Services step 1, 2026-12-17), next to scripts/vpn_tg_preview.py. Runs the REAL code against a
throwaway test database with fakes (no Telegram, no VPN server, no production anything) and writes into <out dir>:

  screens.json         every Kiwi Services screen: the menu, each Coming Soon card (+ the Notify toast), My Account (linked and
                       not), Usage history, the limit screen (a simulated AI Assistant allowance), the one Notify message
  menu_card.png        the menu's photo card; card_<screen>.png for the other screens
  promo_vpn.png        the KiwiVPN promo slot's card; promo_services.png the "Explore Kiwi Services" card
  promo.json           every caption variant of both slots with today's (seeded) numbers, the buttons and the rotation
  admin.json           GET /api/kiwi/admin on the seeded database

Usage (from backend/):  python scripts/kiwi_services_preview.py <out dir>
"""

import asyncio
import datetime as dt
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import tests.conftest as conftest  # noqa: E402  (test environment: throwaway database, no real tokens)

conftest.reset_database()

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.config.settings import get_settings  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.kiwi import cards, ledger, notify, registry  # noqa: E402
from app.kiwi import tg as ktg  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models.vpn import VpnAccount, VpnActiveDay  # noqa: E402
from app.vpn import node, promo  # noqa: E402
from app.vpn import service as vpn  # noqa: E402
from app.vpn import tg as vtg  # noqa: E402
from tests.test_kiwi_services_20261217 import KTG, scq  # noqa: E402
from tests.test_vpn import FakeNode, add_server  # noqa: E402
from tests.test_vpn_telegram_20261217 import cq, owner_chat  # noqa: E402

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "out2")
OUT.mkdir(parents=True, exist_ok=True)
s = get_settings()
s.vpn_telegram_mode = "live"
s.kiwi_services_mode = "live"
s.vpn_free_scope = "community"
s.members_public_url = "https://pricechat.live"
fake = FakeNode()
node.connect = lambda url, token, fp: node.NodeClient(url, token, fp, transport=httpx.MockTransport(fake.handler))  # type: ignore[assignment]
UID, NEWBIE, SECOND, HEAVY = 7001, 7002, 7003, 7004
screens: dict[str, dict] = {}


def run(c):  # noqa: ANN001, ANN201
    return asyncio.run(c)


def keep(name: str, shot: tuple, toast: str | None = None) -> None:
    screens[name] = {"caption": shot[2], "buttons": shot[3], **({"toast": toast} if toast is not None else {})}
    if len(shot) > 4 and isinstance(shot[4], bytes):
        (OUT / ("menu_card.png" if name == "menu" else f"card_{name}.png")).write_bytes(shot[4])


with SessionLocal() as db:
    de = add_server(db, fake, "Nuremberg")
    fi = add_server(db, fake, "Helsinki")
    fi.country_code = "FI"
    db.commit()
    vpn.update_settings(db, {"enabled": True, "trial_enabled": False, "payments_enabled": False, "monthly_cap_gb": 50})
    owner_chat(db)
    t = KTG({UID: "member", SECOND: "member", HEAVY: "member"})

    # the menu (from /services), every Coming Soon card, the Notify toast
    run(ktg.open_menu(db, t, UID, UID, "command"))
    keep("menu", t.last)
    for key in registry.TOOLS[1:]:
        run(ktg.handle_callback(db, t, scq(UID, f"svc:o:{key}")))
        keep(f"soon_{key}", t.last)
    run(ktg.handle_callback(db, t, scq(UID, "svc:n:ai")))
    keep("soon_ai_after_notify", t.last, t.toasts[-1])

    # My Account: not linked, then activated (group check + Passport); then with KiwiVPN and a week of genuine use
    run(ktg.handle_callback(db, t, scq(NEWBIE, "svc:acct")))
    keep("account_not_linked", t.last)
    run(vtg.handle_callback(db, t, cq(UID, "vpn:activate")))  # UID gets KiwiVPN through the VPN path
    member = vtg.member_of(db, UID)
    acct = db.scalar(__import__("sqlalchemy").select(VpnAccount).where(VpnAccount.member_id == member.id))
    today = dt.datetime.now(dt.timezone.utc).date()
    for i in (0, 1, 2, 4):
        db.add(VpnActiveDay(day=today - dt.timedelta(days=i), account_id=acct.id))
    db.commit()
    run(ktg.handle_callback(db, t, scq(UID, "svc:acct")))
    keep("account_linked", t.last)
    run(ktg.handle_callback(db, t, scq(UID, "svc:hist")))
    keep("usage_history", t.last)
    run(ktg.handle_callback(db, t, scq(SECOND, "svc:act")))  # a member who activated in the menu only (no VPN yet)
    keep("account_activated_in_menu", t.last, t.toasts[-1])

    # the promo: both slots, every caption variant, with the seeded numbers
    numbers = promo.kiwi_numbers(db)
    out_promo: dict = {"numbers": numbers, "slots": {}}
    for key in ("vpn", "services"):
        slot = promo.SLOTS[key]
        png, _, buttons, _, _ = promo.build(db, slot, "", numbers)
        (OUT / f"promo_{key}.png").write_bytes(png)
        out_promo["slots"][key] = {"button": buttons, "captions": [c(db) + promo._numbers_line(numbers) for c in promo.CAPTIONS[key]],
                                   "card_lines": promo.services_rows(db) if key == "services" else slot.lines(db)}
    p = KTG()
    monday = dt.datetime.combine(today - dt.timedelta(days=today.weekday()), dt.time(14, 5), tzinfo=dt.timezone.utc)
    out_promo["rotation_one_week"] = [run(promo.run(db, p, monday + dt.timedelta(days=i))) for i in range(7)]
    (OUT / "promo.json").write_text(json.dumps(out_promo, indent=2, ensure_ascii=False), encoding="utf-8")

    # the one Notify message (what a subscriber gets when a service opens)
    text, kb = notify.message("ai")
    screens["notify_message_example"] = {"caption": text, "buttons": kb, "note": "sent once, by job kiwi.notify, when AI Assistant opens"}

    # admin
    client = TestClient(create_app())
    (OUT / "admin.json").write_text(json.dumps(client.get("/api/kiwi/admin").json(), indent=2, ensure_ascii=False), encoding="utf-8")

    # the limit screen: a simulated AI Assistant allowance used up at 18:00 UTC (no AI service is open; this only shows the screen)
    heavy = (run(vtg.passport_for(db, t, HEAVY, {"first_name": "Sim"})), db.commit())[0]
    at = dt.datetime.combine(today, dt.time(18, 0), tzinfo=dt.timezone.utc)
    for _ in range(10):
        ledger.consume(db, heavy, "ai", 1, "message", now=at)
    db.commit()
    shot = ktg.limit_screen(db, "ai", ledger.check(db, heavy, "ai", 1, at), at)
    screens["limit_ai_simulated"] = {"caption": shot[2], "buttons": shot[3]}
    (OUT / "card_limit_ai_simulated.png").write_bytes(cards.screen_card(shot[0], shot[1]))
    run(ktg.handle_callback(db, t, scq(HEAVY, "svc:plus")))
    screens["limit_ai_simulated"]["toast_after_tell_me"] = t.toasts[-1]

(OUT / "screens.json").write_text(json.dumps(screens, indent=2, ensure_ascii=False), encoding="utf-8")
print(f"wrote {len(screens)} screens and the cards to {OUT}")
