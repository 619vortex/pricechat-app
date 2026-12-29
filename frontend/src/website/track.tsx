import { useEffect } from "react";
import { useLocation } from "react-router-dom";

/**
 * Growth Center: one first-party page view per page, counted on Price Chat's own server (POST /api/members/v).
 * No cookie is set and no third-party script loads. Do Not Track and Global Privacy Control are honoured here and again on the
 * server. The server answers 204 whether counting is on or off, so this never shows an error or slows a page.
 */
const SRC_KEY = "pc_src";

function firstSource(params: URLSearchParams): string {
  const fromUrl = (params.get("src") || "").slice(0, 40);
  try {
    if (fromUrl) sessionStorage.setItem(SRC_KEY, fromUrl);
    return fromUrl || sessionStorage.getItem(SRC_KEY) || "";
  } catch {
    return fromUrl;
  }
}

function optedOut(): boolean {
  const nav = navigator as Navigator & { globalPrivacyControl?: boolean };
  return nav.doNotTrack === "1" || nav.globalPrivacyControl === true;
}

export function sendView(path: string, search: string, referrer: string): void {
  if (optedOut()) return;
  const params = new URLSearchParams(search);
  const body = JSON.stringify({ p: path, r: referrer.slice(0, 300), us: (params.get("utm_source") || "").slice(0, 60),
    uc: (params.get("utm_campaign") || "").slice(0, 60), src: firstSource(params) });
  try {
    if (navigator.sendBeacon?.("/api/members/v", new Blob([body], { type: "application/json" }))) return;
  } catch {
    /* fall through to fetch */
  }
  void fetch("/api/members/v", { method: "POST", body, headers: { "Content-Type": "application/json" }, keepalive: true, credentials: "same-origin" }).catch(() => {});
}

/** Mount once inside the public site's router: counts the landing page and every page change after it. */
export function PageViews() {
  const { pathname, search } = useLocation();
  useEffect(() => {
    // the first view carries where the visitor came from; later views are inside the site
    const ref = (window as Window & { __pcSeen?: boolean }).__pcSeen ? window.location.origin + "/" : document.referrer;
    (window as Window & { __pcSeen?: boolean }).__pcSeen = true;
    sendView(pathname, search, ref);
  }, [pathname, search]);
  return null;
}
