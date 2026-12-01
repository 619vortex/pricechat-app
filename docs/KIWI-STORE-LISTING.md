# Kiwi VPN store listing text (draft, 2026-12-01)

**Draft for the owner to review. Nothing has been entered in Play Console or App Store Connect.** Every claim below is backed by
the code and docs named in brackets. Keep the rules from `android-client/docs/PLAY-SUBMISSION.md` section 9: **no kill-switch,
"leak-proof", "no-logs guaranteed" or "military-grade" wording** until the physical phone tests (DNS, IPv6, lockdown) pass, and
no other companies' logos in screenshots. Messaging-app names (WhatsApp, Telegram, Signal) are used only as plain words to say
what a user can choose, never as logos or as a claim of partnership.

Fill `<OÜ name>` once the company exists. Google and Apple both show the developer's legal name on the store page, so it must be
exactly the name in the Estonian register and in the D-U-N-S record.

## Google Play

**App name (30 max):** `Kiwi VPN` (8)

**Short description (80 max):**
`Private WireGuard VPN by Price Chat. Protect all apps or just the ones you pick.` (80)

**Full description (4000 max):**

> Kiwi VPN is a simple, private VPN for members of Price Chat.
>
> It uses WireGuard, a modern, open-source VPN protocol, to send your phone's traffic through an encrypted tunnel to Kiwi VPN's
> own servers.
>
> **Choose what uses Kiwi VPN**
> - All apps: everything on your phone goes through the tunnel.
> - Only apps you choose: for example just your messaging apps.
> - All apps except the ones you choose.
> Your choice of apps is stored only on your phone, encrypted, and is never sent to us.
>
> **How Kiwi VPN uses Android's VpnService**
> Kiwi VPN uses Android's VpnService to create an encrypted WireGuard tunnel from your phone to Kiwi VPN servers. VPN is the
> app's only function. The app doesn't read, log or change your traffic, and it never sees which sites you visit.
>
> **Your keys stay on your phone**
> Your WireGuard private key is made on your phone and never leaves it. Only the public key is registered with the server.
>
> **What we keep, and what we don't**
> We keep what's needed to run your account and devices: your Price Chat username, each device's name and public key, its tunnel
> address, its last connection time and the data it used this month. We don't keep a history of the sites you visit. Full
> details: https://pricechat.live/vpn/privacy
>
> **Delete your account any time**
> In the app (Settings > Account > Delete account) or at https://pricechat.live/vpn/delete-account.
>
> Kiwi VPN needs a free Price Chat account (pricechat.live). The app has no ads and sells nothing.
>
> Kiwi VPN is provided by `<OÜ name>`, Estonia.

Sources: per-app modes `addAllowedApplication` / `addDisallowedApplication` (PLAY-SUBMISSION section 2); app list read on the
phone with no `QUERY_ALL_PACKAGES` (section 4); key made on the phone (KIWI-STORE-REVIEW-ACCOUNT.md); deletion (section 5).
Check "no ads and sells nothing" is still true on submission day (payments are off: section 9).

**Category:** Tools. **Tags:** VPN, Privacy, Security. **Contact email:** the OÜ's support address on pricechat.live (it is
public). **Website:** https://pricechat.live/vpn. **Privacy policy:** https://pricechat.live/vpn/privacy.

## App Store

**Name (30 max):** `Kiwi VPN` (8)

**Subtitle (30 max):** `Private WireGuard VPN` (21)

**Promotional text (170 max):**
`A simple, private WireGuard VPN for Price Chat members. Your keys are made on your iPhone and never leave it. Delete your account any time.` (139)

**Keywords (100 max, comma-separated, no spaces needed; don't repeat the name):**
`wireguard,privacy,secure,encrypted,tunnel,wifi,public wifi,price chat,europe,private` (84)

**Description (4000 max):**

> Kiwi VPN is a simple, private VPN for members of Price Chat.
>
> It uses WireGuard, a modern, open-source VPN protocol, to send your iPhone's traffic through an encrypted tunnel to Kiwi VPN's
> own servers.
>
> **Before you sign in, the app shows exactly what it collects.** We keep what's needed to run your account and devices: your
> Price Chat username, each device's name and public key, its tunnel address, its last connection time and the data it used this
> month. We don't keep a history of the sites you visit, and we don't sell, use or disclose your data for any purpose other than
> providing and securing Kiwi VPN.
>
> **Your keys stay on your iPhone.** Your WireGuard private key is made on the iPhone and never leaves it.
>
> **Every app is protected.** On iPhone, Kiwi VPN covers all apps while it's connected.
>
> **Delete your account any time** in Settings > Delete account, or at https://pricechat.live/vpn/delete-account.
>
> Kiwi VPN needs a free Price Chat account (pricechat.live). The app has no ads and no in-app purchases.

Sources: data declaration screen and 5.4 commitment (`ios-client/docs/APP-STORE-SUBMISSION.md` sections 3 and 5); all apps only
on iPhone (`ios-client/docs/SELECTIVE-VPN-IOS.md`).

**Primary category:** Utilities. **Secondary:** Productivity (optional). **Age rating:** 4+ in the questionnaire (no
objectionable content); Apple may still raise it for unrestricted web access, which a VPN does not provide by itself.
**Support URL:** https://pricechat.live/vpn (it must show a way to contact the OÜ). **Marketing URL:** optional.
**Privacy policy URL:** https://pricechat.live/vpn/privacy. **Copyright:** `2026 <OÜ name>`.
