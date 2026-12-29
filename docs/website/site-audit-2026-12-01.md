# Price Chat website and Kiwi Passport audit (2026-12-01)

Branch `owner/feat/site-polish` (on `owner/feat/earn-gummy`). Frontend only. Not deployed.

How it was measured: `npx vite build`, then the build served locally with the public site's own read-only API answers saved
from pricechat.live (`/api/website/home`, providers, ranks, rules, leaderboard); every other API call fails on purpose. Pages
were rendered in headless Edge through its DevTools protocol at 390 px (iPhone, touch) and 1280 px: full-page screenshots plus
per-page numbers (horizontal overflow as `scrollWidth` vs `clientWidth`, words in `<main>`, visible links and buttons, targets
smaller than 32 px, text under 12 px). The signed-in Passport was rendered with a fixture of a typical new member (Google
sign-in, 42 XP, no Telegram). Route weight = gzip of the route's chunk plus its static-import closure and CSS, plus the shared
entry (92 kB gz).

## 1. Why community members don't become active Passport users

Production numbers (10:52 UTC backup, read-only) and public data:

| Fact | Number |
|---|---|
| People who posted in the Price Chat Telegram, last 30 days | 411 (210 in the last 7) |
| ...of those with a Passport that has Telegram linked | **13 (3%)** |
| Passports | 79; first identity Google 56, Telegram 19, X 1 |
| Active Telegram links | 23 |
| Members with any XP in 7 / 30 days | 23 / 65 |
| Still rank 1 (The Egg) | 42 of 79 |
| Public leaderboard rows at exactly 42 XP (20 joined + 20 Google linked + 2 visit: signed up once, never back) | about 45 of 80 |
| XP events in 7 days | telegram.message 274, pack.open 100, telegram.discussion 74 ... mission.complete **4** |
| Referrals | 17 codes, 2 member referrals ever; 0 rows on the public referral board |
| Predictions Telegram players linked to a Passport | 0 of 11 |

What the code says happens:

1. **A chatter without a Passport earns nothing and is never told.** Telegram XP (`telegram.message` +1 per message up to 50 a
   day, `telegram.first_participation`, `telegram.discussion`, `telegram.active_day`) is paid only to a *linked* Telegram identity
   (`backend/app/members/verified.py`, `_identities(db, "telegram")`), and only for messages sent **after** linking
   (`telegram_messages`: `sent_at >= max(since, ident.verified_at)`). The bot reacts to `/start` only with a payload (sign-in
   code, crew invite, worker invite, owner link: `telegram/ingestion.py` `_member_sign_in`); a plain `/start` or any group
   message gets no Passport prompt. So the ~398 chatters without a linked Passport are invisible to the reward system and lose
   every message they send.
2. **Sign-in is website-initiated only.** Path today: find the site, Login, Continue with Telegram, the bot opens, Start,
   "Yes, sign me in", switch back to the browser (which polls until done). 5 taps and two app switches, and nothing inside
   Telegram starts it.
3. **Google sign-ups never connect Telegram.** 56 of 79 Passports began with Google. The Passport's main card deliberately
   leaves out "connect" missions (`play.tsx` `NOT_IN_PLAY`), and the only Telegram prompt was a small row at the bottom of
   "Keep earning XP", which on phones was broken (its Connect button's wrapper took the full width, so the text ran one word per
   line: `before/member/passport-390.png`). Once linked, that row had no way to open the chat (a dead end).
4. **The sign-in window made the wallet the loudest choice.** The purple filled "Sign in with wallet" outshone the outlined
   Telegram button, the one that matters for the community.
5. **Why missions complete only ~4 times a week.** The main card queue (`missionQueue`) excludes every Telegram mission
   (`telegram_participation`, `telegram_discussion`, `weekly_active_days`, `telegram_join_channel`), every connect mission,
   `open_short`, and every X mission (0 XP under X's policy, and they need X linked). What is left for most members is
   "Open 3 Price Chat videos" (weekly, 3 opens from the site) plus the automatic daily check-in. The Telegram missions that
   would complete by themselves for chatters only count for linked members (23). So missions are mostly invisible and mostly
   unreachable; the XP that is earned comes through `telegram.*` rules and packs, not missions.
6. **Referrals.** "Invite friends" is a small pill next to Leaderboard; the best-paying invite (+100 XP per friend who joins the
   Telegram, `referral.telegram`) is inside that modal. A website referral needs the friend to make a Passport *and* do a verified
   action, which (see 1) most chatters never reach.

## 2. Passport journey, step by step (new visitor from Telegram)

| # | Step | Taps / waits | Wording seen | Risk |
|---|---|---|---|---|
| 1 | Sees a pricechat.live link in Telegram (only if someone posts one; nothing pinned) | 1 | - | **No entry point in Telegram** |
| 2 | Home: hero "Get your free Kiwi Passport" (before: a second, different label "Join Price Chat" lower down) | 1 | "Free to join. Earn XP..." | Two names for one action |
| 3 | Sign-in window: Telegram / X / Google (outlined) + purple Wallet | 1 | "+100 XP the first time" under wallet | Wallet looked primary |
| 4 | Telegram: new tab opens the bot | app switch | "Waiting for Telegram..." + 3 numbered steps | |
| 5 | Start, then "Yes, sign me in" | 2 | the bot's question | |
| 6 | Back to the browser, detected by itself (polls every 2 s, and on return) | app switch, ~2 s | | Telegram in-app browser users may not come back |
| 7 | `/passport?welcome=telegram`: name editor at the top (+15 XP), then the play card | 1 form | "Pick your name just below" | Most never pick one (about 45 auto "Kiwi123456" names) |
| 8 | First XP shown (+20 joined, +20 linked, +2 visit) | - | toast "+42 XP" | |
| 9 | Main card: "Open 3 Price Chat videos" | 3 opens | | Not what a chatter came for |
| 10 | Rank: "8 XP to Kiwi Chick" | - | | One day of chatting would do it, but nothing said "go chat" |
| 11 | Referral: "Invite friends" pill | 1 + copy | | Easy to miss |

## 3. What changed (presentation and flow only)

Passport and joining:
- **"Start here" card** on the Passport (`firstSteps.tsx`): three steps, one button for the next one, XP taken from the server's
  rules: Pick your name (+15), Connect Telegram (+20; "after that, your messages there earn XP by themselves"), Say something in
  the Price Chat Telegram (+1 a message, up to 50 a day; the button opens t.me/thepricechat). Shows "1 / 3 done"; offers
  "Bring a friend too" once two are done; disappears when all three are done, so regulars never see it.
- **Telegram row fixed and no longer a dead end**: the Connect button keeps its own width (phone layout fixed); a linked row now
  has an "Open chat" button.
- **Sign-in window**: Continue with Telegram is the one filled (green) button, with "In the Price Chat Telegram? Use it here:
  your messages there start earning XP." The wallet button is outlined like X and Google (still there, same +100 XP note).
- **`/tg` short link** (Vercel redirect + app route) to `/join?via=telegram`: a Join page for people coming from the chat ("Your
  chat earns XP. Tap Continue with Telegram, then Start in the bot. No password, no form. From then on your messages in the Price
  Chat Telegram earn Kiwi XP by themselves. Messages from before you connect don't count."). For the owner to pin in the group.
- Join page copy: dropped "Earn XP. Level up." and "Connect your socials later for missions." (the latter suggested extra work);
  the first perk now leads with chatting in the Telegram.
- The Passport's "Trade on Hyperliquid" 3-step checklist is folded ("Show the 3 steps") until the member has started it (it
  duplicated Earn's onboarding on every new Passport). Nothing removed; it opens by itself once started.
- One CTA name on the home page: both buttons say "Get your free Kiwi Passport".

One ecosystem:
- **One shared list of places** (`siteChrome.tsx` `ecosystemLinks`) for the header, phone menu and footer: Videos, Passport,
  Predictions, Earn, VPN (members), Leaderboard (menu and footer). The page you are on is marked green. Before: the desktop nav had
  Latest and About (anchor links) and no Passport, emoji labels only in the phone menu, Leaderboard only in the phone menu, and the
  footer had no product links.
- **GUMMY** (`/earn/gummy`) keeps its Win98 world but gets a Win98-style taskbar (Price Chat, Passport, Earn, Predictions,
  Leaderboard) and is a 5th Earn tab (the Earn grid already had 5 columns). Its "Claim your Kiwi Passport" goes to `/join`
  (signed-in members go on to their Passport) instead of bouncing `/passport` to `/website/join`.
- "Terminal": the public trading terminal lives inside Earn (shown at `/earn` once connected; Kiwi Brain links back with
  "Terminal"), so Earn is the nav entry. There is no public route for the News Terminal.

Speed:
- Header, footer and brand pieces moved out of `Website.tsx` into `siteChrome.tsx` (Website.tsx re-exports them), so every page
  except home stops downloading the home page's sections.
- The Passport loads the Kiwi VPN page code only for its one-line VPN status, after the Passport shows (lazy), not up front.

## 4. Before / after numbers

Route weight (kB gzip, including the 92 kB shared entry):

| Route | Before | After | Change |
|---|---:|---:|---:|
| / | 143.4 | 145.1 | +1.7 (split overhead) |
| /join, /leaderboard, legal pages | 170.4 | 162.5 | -7.9 |
| **/passport** | **254.4** | **216.5** | **-37.9 (-15%)** |
| /predictions | 176.3 | 168.3 | -8.0 |
| /earn | 228.7 | 220.8 | -7.9 |
| /earn/brain | 235.8 | 225.3 | -10.5 |
| /earn/lunch, /earn/funding | 186.9 | 179.0 | -7.9 |
| /earn/kalshi | 202.3 | 194.4 | -7.9 |
| /earn/gummy | 103.3 | 103.6 | +0.3 |
| /learn | 175.3 | 167.3 | -8.0 |
| /vpn | 204.7 | 196.8 | -7.9 |

Pages:

| Measure | Before | After |
|---|---|---|
| Horizontal overflow, any public page, 390 and 1280 | none (a decorative glow on home reaches 421 px but is clipped) | none |
| New member's Passport height (390) | 3,181 px | 2,656 px (-17%), with the Start here card added |
| Telegram row on the Passport (390) | text one word per line | one line of text + button |
| Header links (1280, signed out) | Latest, About, Predictions, Earn | Videos, Passport, Predictions, Earn (+ VPN signed in) |
| Footer product links | 0 | 5 (6 signed in) |
| Links out of /earn/gummy | 3 | 8 |
| Join page words in main | 22 | 23 (one Telegram line replaced two) |
| Visible links per SitePage page (390) | 11-15 | 16-21 (the footer product row) |

Screenshots: `site-audit/before/` and `site-audit/after/` in the session scratchpad (`<route>-390.png`, `<route>-1280.png`,
`metrics.json`), the signed-in Passport in `member/`, and `after/join_via_telegram-*.png`.

## 5. Per-page audit

| Page | Purpose / primary action | Clutter, duplication | Mobile | Load (after) |
|---|---|---|---|---|
| `/` | Brand + videos; "Get your free Kiwi Passport" | Two CTA names (fixed); "Our story" is long (owner copy, kept) | OK; 21 text runs under 12 px (video meta, eyebrows: design) | 145 kB |
| `/content` | All videos | - | OK | 162 kB |
| `/join` | Sign in | Wallet looked primary (fixed); 3 lines + 3 perks said the same (trimmed) | OK | 162 kB |
| `/passport` | Your rank and next XP | Hyperliquid checklist on every Passport (folded); Telegram row broken (fixed); Invite small | Telegram row (fixed) | 216 kB |
| `/leaderboard` | Standings | Empty-state link goes to `/website/join` (works) | OK | 162 kB |
| `/predictions` | Daily picks (needs sign-in) | Heading only without the API | OK | 168 kB |
| `/earn` | Trading bot / terminal | Hero has no button when the API is unreachable (error line instead) | OK; 5 tabs, 2 columns | 221 kB |
| `/earn/brain` | Kiwi Brain (signed in) | Own layout, no site header; "Terminal" back link only | OK | 225 kB (chart library) |
| `/earn/lunch`, `/funding`, `/kalshi` | Live boards | - | OK | 179-194 kB |
| `/earn/gummy` | GUMMY ward | Was an orphan (taskbar + Earn tab now) | 20 runs under 12 px: Win98 look, intentional | 104 kB |
| `/learn` | Rewards / learning | Thin without data | OK | 167 kB |
| `/vpn` (+ devices, desktop, legal) | Kiwi VPN | Long legal pages (needed) | OK | 197 kB |
| Legal pages | - | - | OK | 162 kB |

Not changed, and why: home "Our story" copy (owner's words); the play card's mission queue rules (the owner took Telegram and
connect cards out of the main card earlier because they "came back round and round"); the X / Google / wallet sign-in options;
`/website/join` links (they work, and shared referral links use them).

## 6. Needs backend, data or an owner decision

1. **Telegram-first sign-in (biggest lever, backend).** Let the bot start it: a plain `/start`, a `/passport` command and a button
   under the bot's welcome reply with a one-time link to the site that is already confirmed (the person who tapped is the Telegram
   account). 2 taps from inside Telegram instead of 5 with two app switches.
2. **Tell chatters what they miss (backend + owner wording).** A first-message DM or a group pin: "Your messages here can earn Kiwi
   XP: pricechat.live/tg". At minimum the owner can pin `https://pricechat.live/tg` once this ships.
3. **Count recent messages on linking (backend, XP rules: owner only).** Messages before `verified_at` never count. Paying the last
   N days (capped) on linking would make the first visit a visible reward.
4. **Missions (owner decision).** Show the daily Telegram mission ("Be active in Price Chat today", completes by itself) in the main
   card for linked members, with an "Open chat" button; revisit now that the card can open the chat. Most other missions need X
   or YouTube, so few are reachable.
5. **Predictions players** (11 in Telegram, 0 linked): the predictions bot could add the same sign-in link to `/stats`.
6. Ship order: this branch sits on `owner/feat/earn-gummy`; deploy after it (`/tg` relies on the redirect in `vercel.json`).
