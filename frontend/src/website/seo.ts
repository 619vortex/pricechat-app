/**
 * Search and share heads for every public page: title, description, picture, robots and JSON-LD.
 *
 * ONE set of strings, written twice: link-preview bots (Telegram, X, WhatsApp, Discord...) never run this app; vercel.json
 * sends them to the backend's /api/website/seo/og/... which builds the same heads in backend/app/seo/heads.py. Both test
 * suites check their builders against seoHeads.golden.json (this folder), so a title changed here and not there fails
 * a test. Change the three together.
 *
 * Rules shared with the backend: titles end in "Price Chat"; private or owner-only pages are noindex and never get a share
 * card of their own.
 */

export interface Head { title: string; description: string }
export type JsonLd = Record<string, unknown>;

/** The fixed public pages, by path without the leading "/". Titles are complete (SitePage adds nothing to them). */
export const PAGE_HEADS = {
  "": { title: "Price Chat · Everything has a price.", description: "Markets. Money. Culture. Everything has a price. Short stories and conversations from Price Chat." },
  content: { title: "All content · Price Chat", description: "Every Price Chat video and Short, newest first." },
  join: { title: "Join Price Chat", description: "Sign in with Telegram, X or Google. Earn XP. Level up." },
  leaderboard: { title: "Price Chat Leaderboard · Price Chat", description: "Price Chat members ranked by XP and invites." },
  earn: { title: "Earn: Price Chat Trading Bot · Price Chat", description: "Free for every Price Chat Passport member: connect Hyperliquid and start in paper trading." },
  "earn/brain": { title: "Trading Lab · Price Chat", description: "How the Price Chat trading bot reads the market, signal by signal, live." },
  "earn/lunch": { title: "Earn: Lunch Bot · Price Chat", description: "Lunch Bot paper-trades pump.fun launches at real on-chain prices." },
  "earn/funding": { title: "Earn: Funding Arb · Price Chat", description: "Live perp funding rates across Hyperliquid, Lighter, Orderly and Backpack, and the biggest gaps between them." },
  "earn/kalshi": { title: "Earn: Kalshi · Price Chat", description: "Watch the Kalshi bot scan every market against Kalshi's fees, and follow your own Kalshi positions marked at the current bid after Kalshi's fees." },
  learn: { title: "Beginner content · Price Chat", description: "Exclusive beginner lessons for Newcomers and above." },
  vpn: { title: "Vortex VPN · Price Chat", description: "A WireGuard VPN from Price Chat. We don't keep a history of the sites you visit, and we name who resolves your DNS. Start with a 30-day free trial." },
  "vpn/privacy": { title: "Vortex VPN Privacy · Price Chat", description: "What Vortex VPN, its Android, iPhone and Windows apps and its browser extension store, what they don't, and why they need their permissions." },
  "vpn/terms": { title: "Vortex VPN Terms · Price Chat", description: "What you get with Vortex VPN, what it costs, how renewal works and when access ends." },
  "vpn/refunds": { title: "Vortex VPN Refund Policy · Price Chat", description: "When a Vortex VPN payment can be corrected or refunded, and what to do if a payment goes wrong." },
  "vpn/delete-account": { title: "Delete your Vortex VPN account · Price Chat", description: "How to delete your Vortex VPN and Price Chat account in the Android and iPhone apps or on the web, and what's deleted and kept." },
  "vpn/acceptable-use": { title: "Vortex VPN Acceptable Use · Price Chat", description: "What you can't use Vortex VPN for, what happens after an abuse report, and what we can and can't see." },
  services: { title: "Vortex AI Services · Price Chat", description: "Useful tools for Price Chat members in Telegram: what each one does, its free limit and an example." },
  privacy: { title: "Privacy · Price Chat", description: "How Price Chat handles member data, connected accounts and Price Chat XP." },
  terms: { title: "Terms · Price Chat", description: "The rules of the Price Chat community and Price Chat XP." },
  disclaimer: { title: "Disclaimer · Price Chat", description: "Price Chat content is for information and entertainment." },
  contact: { title: "Contact · Price Chat", description: "How to reach Price Chat." },
} satisfies Record<string, Head>;
export type PagePath = keyof typeof PAGE_HEADS;

/** SitePage props for a fixed page: `<SitePage {...pageHead("vpn")}>`. */
export function pageHead(p: PagePath): Head & { path: string } {
  return { ...PAGE_HEADS[p], path: `/${p}` };
}

/** Owner-only or personal addresses: noindex, and the link-preview server gives them no card of their own. */
export const NOINDEX_PATHS = [/^\/passport\/?$/, /^\/website\/profile\/?$/, /^\/website\/preview\/?$/];
export function isNoindexPath(pathname: string): boolean {
  return NOINDEX_PATHS.some((r) => r.test(pathname));
}

const SITE = "Price Chat";

// --- Kiwi Passport (/u/:username) --------------------------------------------------------------------------------------

export function profileHead(p: { username: string; joined_at: string; rank: { name: string; level: number }; badges: unknown[] }): Head {
  return { title: `${p.username} · Price Chat Passport · ${SITE}`,
           description: `${p.rank.name} · Price Chat Rank ${p.rank.level}${p.badges.length ? ` · ${p.badges.length} badges` : ""} · in Price Chat since ${p.joined_at.slice(0, 7)}.` };
}
