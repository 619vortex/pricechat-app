"""Preview material for the owner (Kiwi VPN in the Telegram bot, 2026-12-17). Runs the REAL code against a throwaway test database
with fakes (no Telegram, no VPN server, no production anything) and writes:

  out/screens.json          every Telegram screen (text + buttons) in each state
  out/promo_card.png        the daily promo card, numbers from the seeded test database
  out/promo.json            its caption, button and where it would go
  out/setup_get.html        the setup page as opened (GET: nothing spent)
  out/setup_post.html       the page after pressing the button (POST): a dummy config from the fake server, QR + download
  out/admin_telegram.json   GET /api/vpn/admin/telegram on the seeded database

Usage (from backend/):  python scripts/vpn_tg_preview.py <out dir>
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
from app.db.base import utcnow  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.main import create_app  # noqa: E402
from app.vpn import launch, node, promo, tg  # noqa: E402
from app.vpn import service as vpn  # noqa: E402
from tests.test_vpn import FakeNode, add_server  # noqa: E402
from tests.test_vpn_telegram_20261217 import TG, cq, owner_chat  # noqa: E402

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "out")
OUT.mkdir(parents=True, exist_ok=True)
s = get_settings()
s.vpn_telegram_mode = "live"
s.vpn_free_scope = "community"
s.members_public_url = "https://pricechat.live"
fake = FakeNode()
node.connect = lambda url, token, fp: node.NodeClient(url, token, fp, transport=httpx.MockTransport(fake.handler))  # type: ignore[assignment]
UID, NEWBIE = 7001, 7002
screens: dict[str, dict] = {}


def keep(name: str, shot: tuple) -> None:
    screens[name] = {"text": shot[2], "buttons": shot[3]}


def redact(page: str) -> str:
    """Preview copy only: the private key in the download and the QR becomes "(shown only to the user)"."""
    import base64
    import re

    import segno

    m = re.search(r"data:application/octet-stream;base64,([A-Za-z0-9+/=]+)", page)
    if not m:
        return page
    conf = base64.b64decode(m.group(1)).decode()
    safe = re.sub(r"(?m)^PrivateKey = .*$", "PrivateKey = (shown only to the user)", conf)
    page = page.replace(m.group(1), base64.b64encode(safe.encode()).decode())
    qr = segno.make(conf, error="m").png_data_uri(scale=5, border=2)  # the same QR the page made
    assert qr in page
    page = page.replace(qr, segno.make(safe, error="m").png_data_uri(scale=5, border=2))
    assert "PrivateKey = (shown only to the user)" in safe and conf.count("PrivateKey") == 1
    return page


def run(c):  # noqa: ANN001, ANN201
    return asyncio.run(c)


with SessionLocal() as db:
    de = add_server(db, fake, "Nuremberg")
    de.traffic_included_gb = 20000
    fi = add_server(db, fake, "Helsinki")
    fi.country_code, fi.traffic_included_gb = "FI", 20000
    db.commit()
    vpn.update_settings(db, {"enabled": True, "trial_enabled": False, "payments_enabled": False, "monthly_cap_gb": 50})
    owner_chat(db)
    t = TG()
    # 1. not in the group
    run(tg.open_dashboard(db, t, UID, UID, "promo"))
    keep("1_not_in_group", t.last)
    # 2. member, no VPN yet
    t.members[UID] = "member"
    run(tg.handle_callback(db, t, cq(UID, "vpn:check")))
    keep("2_member_pitch", t.last)
    # 3. activate -> dashboard
    run(tg.handle_callback(db, t, cq(UID, "vpn:activate")))
    keep("3_dashboard_new", t.last)
    for name, data in [("4_setup_menu", "vpn:setup"), ("5_setup_android", "vpn:setup:android"), ("6_setup_iphone", "vpn:setup:ios"),
                       ("7_setup_windows", "vpn:setup:windows"), ("8_location", "vpn:loc")]:
        run(tg.handle_callback(db, t, cq(UID, data)))
        keep(name, t.last)
    link = next(b["url"] for row in screens["6_setup_iphone"]["buttons"] for b in row if b.get("url") and "setup" in b["url"])
    client = TestClient(create_app(background_jobs=False))
    with client:
        p = link[link.index("/api/"):]
        get = client.get(p)
        (OUT / "setup_get.html").write_text(get.text, encoding="utf-8")
        post = client.post(p)
        (OUT / "setup_post.html").write_text(redact(post.text), encoding="utf-8")  # the preview copy never holds a key
        (OUT / "setup_headers.json").write_text(json.dumps({"GET": dict(get.headers), "POST": dict(post.headers), "status": [get.status_code, post.status_code]}, indent=2), encoding="utf-8")
        # some real use on the fake server, then a second member, more devices, the sync
        dev = db.scalars(vpn.select(vpn.VpnDevice)).first()
        now = utcnow()
        fi.enabled = False  # one fake agent stands behind both servers here: sync one
        db.commit()
        fake.peers[dev.public_key].update({"rx_bytes": int(2.6 * vpn.GB), "tx_bytes": int(0.6 * vpn.GB), "latest_handshake": int(now.timestamp()) - 300})
        vpn.sync_all(db, now)
        fi.enabled = True
        db.commit()
        run(tg.handle_callback(db, t, cq(UID, "vpn:home")))
        keep("9_dashboard_in_use", t.last)
        run(tg.handle_callback(db, t, cq(UID, "vpn:devs")))
        keep("10_my_devices", t.last)
        run(tg.handle_callback(db, t, cq(UID, f"vpn:rm:{dev.id}")))
        keep("11_remove_confirm", t.last)
        run(tg.handle_callback(db, t, cq(UID, "vpn:help")))
        keep("12_help", t.last)
        t2 = TG({NEWBIE: "member"})
        run(tg.open_dashboard(db, t2, NEWBIE, NEWBIE, "group"))
        run(tg.handle_callback(db, t2, cq(NEWBIE, "vpn:activate")))
        g = TG()
        from app.tradingos import bot

        run(bot.handle_command(db, g, -100123, NEWBIE, "/vpn", group=True, reply_to=1))
        keep("13_group_vpn", g.last)
        run(bot.handle_command(db, g, NEWBIE, NEWBIE, "/start"))
        keep("14_start_welcome_with_get_vpn", g.last)
        # over the cap
        vpn.update_settings(db, {"monthly_cap_gb": 3})
        vpn.enforce_caps(db)
        run(tg.handle_callback(db, t, cq(UID, "vpn:home")))
        keep("15_dashboard_paused_over_cap", t.last)
        vpn.update_settings(db, {"monthly_cap_gb": 50})
        # the promo (live: the group)
        png, caption, buttons, slot, numbers = promo.build(db)
        (OUT / "promo_card.png").write_bytes(png)
        (OUT / "promo.json").write_text(json.dumps({"slot": slot.key, "chat_live": "@thepricechat", "chat_preview": "the owner's private chat",
                                                    "caption_html": caption, "buttons": buttons, "numbers": numbers,
                                                    "numbers_from": "the seeded test database: 2 registered members, 1 used Kiwi VPN today"}, indent=2, ensure_ascii=False), encoding="utf-8")
        launch.record(db, "promo_post", src="vpn:live")
        db.commit()
        rep = client.get("/api/vpn/admin/telegram").json()
        (OUT / "admin_telegram.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
    (OUT / "screens.json").write_text(json.dumps(screens, indent=2, ensure_ascii=False), encoding="utf-8")
    sent = "\n".join(str(x) for x in t.out + t2.out + g.out)
    assert "PrivateKey" not in sent and not any(x[0] == "doc" for x in t.out + t2.out + g.out)
    print(f"wrote {len(screens)} screens and the promo, setup and admin previews to {OUT}  ({dt.datetime.now():%H:%M:%S})")
