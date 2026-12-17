# KiwiVPN go-live in the Telegram bot (2026-12-18)

Branch `owner/feat/kiwi-vpn-live` (from production c8a289f). Nothing here changes a server, a Railway variable or the database
schema (no migration). Production runs VPN_TELEGRAM_MODE=preview and KIWI_SERVICES_MODE=preview today.

## 0. Before the phone test: deploy this branch (owner)

This branch is what makes the numbers trustworthy (your own phone, testers and review seats are left out of every number) and
adds the Live readiness checklist, the funnel, retention and the per-server panel. Deploy it first, still in preview, so your
test is recorded correctly.

1. Commit the branch, then deploy the usual way: `scripts/deploy-production.sh` (preflight, upload, wait).
2. **Admin › Settings › Owner alerts: "Link my Telegram" must be set.** It is how the system knows which Telegram account is yours,
   so your phone isn't counted as a member. The readiness panel says so if it isn't.
3. Admin › System › Kiwi VPN › Telegram: the **Live readiness** panel. Fix every red "Fix" line before going live.

## 1. Settings the launch needs (Admin › System › Kiwi VPN), as of the 12-17 database copy

| Setting | 12-17 copy | Needed | Why |
|---|---|---|---|
| Access open | on | on | |
| Free trial | ON | either | Since this branch it no longer matters for members: while payments aren't live, a verified @thepricechat member gets the allowance with no trial, no payment and no end date (`members_free`). The switch only affects people outside the group on the website; turn it off if you don't want those trials either. |
| Payments | off | off | |
| Monthly data cap | **0 (unlimited)** | **50 GB** | The bot and the promo promise 50 GB. |
| Max devices | 3 | 3 | |
| Germany capacity | 50 | 150 | see section 5 |
| Helsinki 1 capacity | 250 | 120 | shares the box with your wg0 and the browser proxy |
| United States (Ashburn) | public, capacity 250 | public, 150 | Part of the launch (Spark confirmed it online 12-18): it shows in the bot's Location list, the promo ("Germany · Finland · United States") and every Admin panel. Nothing is hard-coded to DE/FI. |
| Traffic included (each server) | 0 | 20000 GB | so the bandwidth alert works |

(The settings may have changed since the copy; the readiness panel shows the live values.)

## 2. Your real-phone test (preview)

Do it on your own phone, on mobile data or a Wi-Fi that isn't Helsinki-routed (your PC exits through client1 on Helsinki, so an IP
check from the PC proves nothing).

**Germany**
1. Telegram on your phone → @CryptoPriceChatBot → send `/vpn`.
2. If it asks: tap **Activate KiwiVPN**. You should see "✅ Active", "📊 This month: 0.0 of 50 GB" and "Devices: 0 of 3".
3. Tap **📍 Location** → **🇩🇪 Germany** → "New setups use Germany."
4. **‹ Back** → **📲 Set up a device** → **🍎 iPhone** (or **🤖 Android**).
5. Tap **⬇️ WireGuard** and install it if it isn't installed.
6. Tap **🔐 Get my config**. On iPhone, if the page opened inside Telegram, tap the Safari icon first (Telegram's own browser may
   not save files; the page says this too). Then press **Get my config** on the page.
7. iPhone: **Download** → open the file → **WireGuard** → Allow the VPN. Android: **Download** → WireGuard **+** → **Import from file**.
8. Switch the tunnel on. Open **https://ifconfig.co** (or https://ipinfo.io): it must show a German address (2.31.133.78), not your own.
9. Back in the bot: **‹ Back**. The dashboard should say "last connected just now" within ~5 minutes (the sync runs every 5 min).
10. In Telegram, the config link you used must now say "Link not available" if opened again (works once).

**Finland**: switch the Germany tunnel off, repeat steps 3-9 choosing **🇫🇮 Finland**. ifconfig.co must show **65.109.255.206**
(Helsinki's customer address), **not 2.29.149.29** (that is your personal wg0/server address: if you see it, stop and tell me).

**United States**: the same with **🇺🇸 United States**; ifconfig.co must show 178.156.252.184.

**Windows (optional)**: on a PC that isn't this one, `/vpn` → Set up a device → 🪟 Windows → **KiwiVPN for Windows** (the signed 2.1
installer, publisher shown as verified) → sign in with Telegram → Connect.

**Then check Admin › System › Kiwi VPN › Telegram**
- Live readiness: "Your real-phone test" = OK (a phone you set up through /vpn connected in every public location).
- Genuine active users: still **0** (your phone isn't a member) and the note "Not counted: N internal accounts … used it today".
- Servers: Germany and Helsinki "Tunnels now" went up while you were connected; "Today" bytes appear after the next sync.
- Funnel stays empty in preview (you aren't counted). That is right.
- Remove the test devices afterwards if you like (/vpn → My devices → Remove).

## 3. Go live (after the test passes and you say so)

Before: Admin › Kiwi Services: KiwiVPN "available" (its default) and every AI service "Coming Soon" or "Preview", never "available"
until its own Spark test passes. An AI service stored as "available" reads as Coming Soon by itself whenever the customer worker
isn't online for it, and it can't be set "available" without your confirmation and an online worker.

```
# 1. KiwiVPN for everyone: /vpn and "Get VPN" buttons; the daily promo moves from your private chat to @thepricechat
python scripts/railway_api.py set VPN_TELEGRAM_MODE=live
# 2. The Kiwi Services menu for everyone: KiwiVPN + My Account open, every AI service "Coming Soon" with Notify me
python scripts/railway_api.py set KIWI_SERVICES_MODE=live
# each set redeploys; follow the newest one
python scripts/railway_api.py deployments 1
python scripts/railway_api.py wait <that deployment id>
```

Nothing else is needed for the promo: `vpn.promo`, `vpn.sync` and `vpn.community` already run in production (they are not in the
jobs-off list at startup; the readiness "Background jobs" line confirms it). The promo posts once a day from 14:00 UTC
(VPN_PROMO_UTC_HOUR=14), no post on Sundays, to the community group (VPN_COMMUNITY_GROUP, else PREDICTIONS_GROUP = @thepricechat).
With KIWI_SERVICES_MODE=live the days alternate: a KiwiVPN card, then an "Explore Kiwi Services" card (KiwiVPN open, the rest coming).
The AI card replaces the services card only once an AI service is really public.

Public numbers on the promo card: none until **10 genuine registered members** (VPN_PROMO_MIN_USERS, default 10); "used today"
only from **5** genuine users that day (VPN_PROMO_MIN_ACTIVE, default 5). Never a zero, never an estimate.

## 4. Rollback

- Hide it again (members' devices keep working): set VPN_TELEGRAM_MODE=preview and KIWI_SERVICES_MODE=preview the same way.
- Stop all member access now (devices are kept, switched off): Admin › Kiwi VPN › Access → closed.
- Code: `python scripts/railway_api.py last-good`, then `python scripts/railway_api.py rollback <deployment id>` (no migration in this
  branch, so the previous deployment runs on the same database).

## 5. Capacity and the sign-up cap

The servers are 1 shared vCPU each (hel1 2 GB, fsn1 1 GB; confirm ash1's size), 20 TB/month included each. WireGuard runs in the
kernel and needs little memory per peer; the limit is the CPU when many tunnels move data at once. A conservative planning figure for
one shared vCPU is ~300 Mbit/s of WireGuard; at 2-5 Mbit/s per busy tunnel that is **about 60 tunnels in use at once**
(SAFE_CONCURRENT). Typically 25-35 % of members' devices are connected at the evening peak, and members average ~1.5 devices, so:

| Server | Suggested capacity (devices) | ≈ members | ≈ peak tunnels | Traffic at 50 GB cap |
|---|---|---|---|---|
| Germany fsn1 | 150 | ~100 | ~45 | ≤ 5 TB of 20 TB |
| Helsinki hel1 | 120 (wg0 + the browser proxy share it) | ~80 | ~35 | ≤ 4 TB of 20 TB |
| Ashburn ash1 | 150 (assumes 1 vCPU) | ~100 | ~45 | ≤ 5 TB of 20 TB |

**Sign-up cap: the device capacity per server is the cap** (a full server refuses new devices with "This server is full. Pick
another one."; Location shows "Full"). Start at 150 / 120 / 150 (≈ 280 members), watch Admin › Servers (tunnels now vs 60, the
7-day live peak) and raise in steps of 50 while the peak stays under half. The agents don't report CPU yet; adding load to the
agent status is a server change for later, with your approval.

Abuse limits already in place: one Passport per Telegram account; group membership checked live on Activate and every 6 h after;
3 devices per member; 6 setup links per 5 min and 3 open at once per member; 8 new devices per 10 min per member; 50 GB a month,
then paused until the 1st.

**Leaving the group (the grace period):** a "yes" is re-checked every 6 hours (vpn.community), so access ends 0-6 h after someone
leaves. Their devices are switched off and kept 30 days, so rejoining turns them back on within minutes.

**No trial, no payment, no end date for members:** while payments aren't live, a verified member's access has no end date; the
50 GB resets on the 1st. Old trials that ended don't matter. Nobody in the bot ever reaches a payment screen. The payment code is
kept, switched off.

## 6. Community announcement (after go-live; no "Free VPN"; numbers only once the card shows them)

> 🥝 **KiwiVPN is open for Price Chat members**
> 50 GB every month · 🇩🇪 Germany · 🇫🇮 Finland · 🇺🇸 United States · iPhone, Android and Windows
> Your Telegram account is your sign-in: no new password.
> Tap below, pick your device, and you're connected in about a minute.
> [🥝 Get VPN] → `https://t.me/cryptopricechatbot?start=vpn_announce`

Short version for a reply or a pin:

> 🥝 KiwiVPN for members: send /vpn to @CryptoPriceChatBot. 50 GB a month, Germany, Finland and the US, set up in a minute.

(`vpn_announce` shows up as its own source in the funnel. A figure such as "N members registered" only once the Admin panel shows
at least 10 genuine members, copied from it, never rounded up.)
