/**
 * Every Telegram destination the website links to, in one place (the backend's twin is backend/app/telegram/destinations.py).
 * The community group was renamed @cryptopricechat -> @thepricechat in October 2026, and @cryptopricechat now belongs to an
 * unrelated channel: never link to it.
 */
export const COMMUNITY = "@thepricechat";
export const SIGNALS = "@botpricechat";
export const NEWS = "@Pricechatupdates";

export const tme = (handle: string) => `https://t.me/${handle.replace(/^@/, "")}`;

export const COMMUNITY_URL = tme(COMMUNITY);
export const SIGNALS_URL = tme(SIGNALS);
export const NEWS_URL = tme(NEWS);
