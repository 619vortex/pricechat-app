import { StrictMode, Suspense, lazy, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";

// After a deploy, an open tab may ask for a page chunk that no longer exists: reload once to get the new build
// (guarded, so a genuinely broken chunk can't cause a reload loop).
window.addEventListener("vite:preloadError", (event) => {
  try {
    const last = Number(sessionStorage.getItem("pc-chunk-reload") ?? 0);
    if (Date.now() - last < 60_000) return;
    sessionStorage.setItem("pc-chunk-reload", String(Date.now()));
  } catch {
    /* storage blocked: still reload once */
  }
  event.preventDefault();
  location.reload();
});
// A search crawler's copy of this page carries the page's head from the server (api/seo-shell.ts, marked data-seo-shell):
// once the app runs, its own head (useHead) replaces it, so nothing is left twice.
document.querySelectorAll("head [data-seo-shell]").forEach((el) => el.remove());
import "./styles.css";
import { PageViews } from "./website/track";

// The public website is loaded on demand so its fonts and styles never weigh on the dashboard.
const Website = lazy(() => import("./website/Website").then((m) => ({ default: m.Website })));
const ContentArchive = lazy(() => import("./website/Website").then((m) => ({ default: m.ContentArchive })));
const community = () => import("./website/community");
const JoinPage = lazy(() => community().then((m) => ({ default: m.JoinPage })));
const passport = () => import("./website/passport");
const ProfilePage = lazy(() => passport().then((m) => ({ default: m.ProfilePage })));
const PublicProfilePage = lazy(() => passport().then((m) => ({ default: m.PublicProfilePage })));
const LeaderboardPage = lazy(() => community().then((m) => ({ default: m.LeaderboardPage })));
const LegalPage = lazy(() => community().then((m) => ({ default: m.LegalPage })));
const TradingBotPage = lazy(() => import("./website/tradingbot").then((m) => ({ default: m.TradingBotPage })));
const KiwiBrainPage = lazy(() => import("./website/kiwibrain").then((m) => ({ default: m.KiwiBrainPage })));
const LunchPage = lazy(() => import("./website/arbitrage").then((m) => ({ default: m.LunchPage })));
const FundingPage = lazy(() => import("./website/arbitrage").then((m) => ({ default: m.FundingPage })));
const KalshiPage = lazy(() => import("./website/kalshi").then((m) => ({ default: m.KalshiPage })));
// GUMMY on life support (/earn/gummy): its own retro look, live DEX figures, the Kiwi Passport
const EarnBakedPage = lazy(() => import("./gummy/EarnGummyPage").then((m) => ({ default: m.EarnBakedPage })));
const EarnGummyPage = lazy(() => import("./gummy/EarnGummyPage").then((m) => ({ default: m.EarnGummyPage })));
const PredictionsPage = lazy(() => import("./website/predictions").then((m) => ({ default: m.PredictionsPage })));
const LearnPage = lazy(() => import("./website/rewards").then((m) => ({ default: m.LearnPage })));
const ServicesPage = lazy(() => import("./website/services").then((m) => ({ default: m.ServicesPage })));
const VpnPage = lazy(() => import("./website/vpn").then((m) => ({ default: m.VpnPage })));
const VpnDesktopPage = lazy(() => import("./website/vpnDesktop").then((m) => ({ default: m.VpnDesktopPage })));
const VpnDevicesPage = lazy(() => import("./website/vpn").then((m) => ({ default: m.VpnDevicesPage })));
const VpnReviewerPage = lazy(() => import("./website/vpn").then((m) => ({ default: m.VpnReviewerPage })));
const VpnDeleteAccountPage = lazy(() => import("./website/vpnDelete").then((m) => ({ default: m.VpnDeleteAccountPage })));

const page = (el: React.ReactNode) => <Suspense fallback={null}>{el}</Suspense>;

/** The public site: the website at "/", the Kiwi Passport at "/passport". The old /website/... addresses still work. */
function PublicSite() {
  return (
    <BrowserRouter>
      <PageViews />
      <Routes>
        <Route index element={page(<Website />)} />
        <Route path="content" element={page(<ContentArchive />)} />
        <Route path="passport" element={page(<ProfilePage />)} />
        <Route path="join" element={page(<JoinPage />)} />
        {/* the short link to pin in the Price Chat Telegram: sign in with Telegram so your chat starts earning XP */}
        <Route path="tg" element={<Navigate to="/join?via=telegram" replace />} />
        <Route path="join/:code" element={page(<JoinPage />)} />
        <Route path="leaderboard" element={page(<LeaderboardPage />)} />
        <Route path="predictions" element={page(<PredictionsPage />)} />
        <Route path="earn" element={page(<TradingBotPage />)} />
        <Route path="earn/brain" element={page(<KiwiBrainPage />)} />
        <Route path="earn/lunch" element={page(<LunchPage />)} />
        <Route path="earn/funding" element={page(<FundingPage />)} />
        <Route path="earn/kalshi" element={page(<KalshiPage />)} />
        <Route path="earn/baked" element={page(<EarnBakedPage />)} />
        <Route path="earn/gummy" element={page(<EarnGummyPage />)} />
        <Route path="earn/arbitrage" element={<Navigate to="/earn/lunch" replace />} />
        <Route path="earn/committee" element={<Navigate to="/earn" replace />} />
        <Route path="trading-bot" element={page(<TradingBotPage />)} />
        <Route path="learn" element={page(<LearnPage />)} />
        <Route path="services" element={page(<ServicesPage />)} />
        <Route path="vpn" element={page(<VpnPage />)} />
        <Route path="vpn/privacy" element={page(<LegalPage kind="vpnprivacy" />)} />
        <Route path="vpn/terms" element={page(<LegalPage kind="vpnterms" />)} />
        <Route path="vpn/refunds" element={page(<LegalPage kind="vpnrefunds" />)} />
        <Route path="vpn/acceptable-use" element={page(<LegalPage kind="vpnaup" />)} />
        <Route path="vpn/desktop" element={page(<VpnDesktopPage />)} />
        <Route path="vpn/devices" element={page(<VpnDevicesPage />)} />
        <Route path="vpn/reviewer" element={page(<VpnReviewerPage />)} />
        <Route path="vpn/delete-account" element={page(<VpnDeleteAccountPage />)} />
        <Route path="arena" element={<Navigate to="/passport#realm" replace />} />
        <Route path="realm" element={<Navigate to="/passport#realm" replace />} />
        <Route path="u/:username" element={page(<PublicProfilePage />)} />
        {/* earlier addresses (links already shared, OAuth return pages) */}
        <Route path="website/preview" element={page(<Website />)} />
        <Route path="website/content" element={page(<ContentArchive />)} />
        <Route path="website/join" element={page(<JoinPage />)} />
        <Route path="website/join/:code" element={page(<JoinPage />)} />
        <Route path="website/profile" element={page(<ProfilePage />)} />
        <Route path="website/leaderboard" element={page(<LeaderboardPage />)} />
        <Route path="website/u/:username" element={page(<PublicProfilePage />)} />
        {(["privacy", "terms", "disclaimer", "contact"] as const).map((k) => (
          <Route key={k} path={`website/${k}`} element={page(<LegalPage kind={k} />)} />
        ))}
        {/* the legal pages' own addresses (audit UX-17); vercel.json sends /website/<page> here with a 301 */}
        {(["privacy", "terms", "disclaimer", "contact"] as const).map((k) => (
          <Route key={`clean-${k}`} path={k} element={page(<LegalPage kind={k} />)} />
        ))}
        {/* the dashboard used to live at the root: send those addresses to /admin */}
        {ADMIN_PAGES.map((p) => (
          <Route key={p} path={p === "telegram" ? "telegram/*" : p} element={<ToAdmin />} />
        ))}
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </BrowserRouter>
  );
}

const ADMIN_PAGES = ["brain", "knowledge", "x", "approvals", "website", "youtube", "members", "telegram", "analytics", "activity", "settings", "api-keys"];

function ToAdmin() {
  const { pathname, search } = useLocation();
  // a full page load: the dashboard is a separate app (chosen when the page loads), behind the owner login
  useEffect(() => location.replace(`/admin${pathname}${search}`), [pathname, search]);
  return null;
}

/** The internal dashboard (its own chunk: public visitors never download it). */
const AdminApp = lazy(() => import("./AdminApp").then((m) => ({ default: m.AdminApp })));

const isAdmin = location.pathname === "/admin" || location.pathname.startsWith("/admin/");

createRoot(document.getElementById("root")!).render(<StrictMode>{isAdmin ? page(<AdminApp />) : <PublicSite />}</StrictMode>);
