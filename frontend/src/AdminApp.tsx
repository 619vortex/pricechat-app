import { lazy } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AdminGate } from "./components/AdminGate";
import { Layout } from "./components/Layout";
import { Overview } from "./pages/Overview";
import { XPage } from "./pages/XPage";  // the overview uses it too

// every page but the overview is its own chunk, so the dashboard opens without downloading all of them (Layout's <Suspense>)
// Admin redesign (owner, 2026-11-22): a section is one page (a hub); old addresses open it with the right panel open
const ContentHub = lazy(() => import("./pages/hubs/ContentHub").then((m) => ({ default: m.ContentHub })));
const CommunityPage = lazy(() => import("./pages/Community").then((m) => ({ default: m.CommunityPage })));
const TopicDetailPage = lazy(() => import("./pages/TopicDetail").then((m) => ({ default: m.TopicDetailPage })));
const InviteManagerPage = lazy(() => import("./pages/InviteManager").then((m) => ({ default: m.InviteManagerPage })));
const CommunityHub = lazy(() => import("./pages/hubs/CommunityHub").then((m) => ({ default: m.CommunityHub })));
const SystemHub = lazy(() => import("./pages/hubs/SystemHub").then((m) => ({ default: m.SystemHub })));
const PublishingHub = lazy(() => import("./pages/hubs/PublishingHub").then((m) => ({ default: m.PublishingHub })));
const MembersPage = lazy(() => import("./pages/Members").then((m) => ({ default: m.MembersPage })));
const ReconnectAdminPage = lazy(() => import("./pages/ReconnectAdmin").then((m) => ({ default: m.ReconnectAdminPage })));
const GrowthCenterPage = lazy(() => import("./pages/GrowthCenter").then((m) => ({ default: m.GrowthCenterPage })));
const PredictionsAdminPage = lazy(() => import("./pages/PredictionsAdmin").then((m) => ({ default: m.PredictionsAdminPage })));
const BrandManagerPage = lazy(() => import("./pages/brand/BrandManager").then((m) => ({ default: m.BrandManagerPage })));
const ShortMarketPage = lazy(() => import("./pages/shortmarket/ShortMarket").then((m) => ({ default: m.ShortMarketPage })));
const RealmAdminPage = lazy(() => import("./pages/RealmAdmin").then((m) => ({ default: m.RealmAdminPage })));
const VpnAdminPage = lazy(() => import("./pages/VpnAdmin").then((m) => ({ default: m.VpnAdminPage })));
const KiwiServicesAdminPage = lazy(() => import("./pages/KiwiServicesAdmin").then((m) => ({ default: m.KiwiServicesAdminPage })));
const TelegramTradingPage = lazy(() => import("./pages/TelegramTradingPage").then((m) => ({ default: m.TelegramTradingPage })));
const TerminalPage = lazy(() => import("./pages/terminal/TerminalPage").then((m) => ({ default: m.TerminalPage })));
const XIntelPage = lazy(() => import("./pages/terminal/XIntelPage").then((m) => ({ default: m.XIntelPage })));
const TerminalNewsDesk = lazy(() => import("./pages/x/NewsDesk").then((m) => ({ default: m.NewsDesk })));
const TerminalTrending = lazy(() => import("./pages/x/TrendingTopics").then((m) => ({ default: m.TrendingTopics })));
const WorldMonitorPage = lazy(() => import("./pages/WorldMonitorPage").then((m) => ({ default: m.WorldMonitorPage })));
const IntelShadowPage = lazy(() => import("./pages/IntelShadowPage").then((m) => ({ default: m.IntelShadowPage })));
const DataSourcesAdminPage = lazy(() => import("./pages/DataSourcesAdmin").then((m) => ({ default: m.DataSourcesAdminPage })));
const InvestigationsAdminPage = lazy(() => import("./pages/InvestigationsAdmin").then((m) => ({ default: m.InvestigationsAdminPage })));
const VortexPage = lazy(() => import("./pages/VortexPage").then((m) => ({ default: m.VortexPage })));
const OriginalsPage = lazy(() => import("./pages/x/OriginalsPage").then((m) => ({ default: m.OriginalsPage })));
const FinanceAdminPage = lazy(() => import("./pages/FinanceAdmin").then((m) => ({ default: m.FinanceAdminPage })));
const TelegramPulsePage = lazy(() => import("./pages/TelegramPulse").then((m) => ({ default: m.TelegramPulsePage })));
const BakedBrainPage = lazy(() => import("./pages/GummyBrain").then((m) => ({ default: m.BakedBrainPage })));
const TelegramAdsPage = lazy(() => import("./pages/TelegramAds").then((m) => ({ default: m.TelegramAdsPage })));
const GummyBrainPage = lazy(() => import("./pages/GummyBrain").then((m) => ({ default: m.GummyBrainPage })));
const PartnersAdminPage = lazy(() => import("./pages/PartnersAdmin").then((m) => ({ default: m.PartnersAdminPage })));
const TradingOSPage = lazy(() => import("./pages/TradingOS").then((m) => ({ default: m.TradingOSPage })));
/** The internal dashboard, under /admin, behind the owner login (the server protects every admin API either way). */
export function AdminApp() {
  return (
    <BrowserRouter basename="/admin">
      <AdminGate>
        <Routes>
          <Route element={<Layout />}>
            <Route index element={<Overview />} />
            <Route path="content" element={<ContentHub />} />
            <Route path="brain" element={<ContentHub />} />
            <Route path="knowledge" element={<ContentHub />} />
            <Route path="x" element={<XPage />} />
            <Route path="x/originals" element={<OriginalsPage />} />
            <Route path="world-monitor" element={<WorldMonitorPage />} />
            <Route path="terminal" element={<TerminalPage />} />
            <Route path="terminal/x" element={<XIntelPage />} />
            <Route path="terminal/newsdesk" element={<TerminalNewsDesk />} />
            <Route path="terminal/trending" element={<TerminalTrending />} />
            <Route path="brand-manager/*" element={<BrandManagerPage />} />
            <Route path="short-market/*" element={<ShortMarketPage />} />
            <Route path="approvals" element={<Overview />} />
            <Route path="publishing" element={<PublishingHub />} />
            <Route path="website" element={<PublishingHub />} />
            <Route path="youtube" element={<PublishingHub />} />
            <Route path="members" element={<MembersPage />} />
            <Route path="predictions" element={<PredictionsAdminPage />} />
            <Route path="reconnect" element={<ReconnectAdminPage />} />
            <Route path="growth-center" element={<GrowthCenterPage />} />
            <Route path="community" element={<CommunityHub />} />
            <Route path="trading-bot" element={<CommunityHub />} />
            <Route path="affiliate" element={<Overview />} />
            <Route path="partners" element={<PartnersAdminPage />} />
            <Route path="workers" element={<CommunityHub />} />
            <Route path="rank-rewards" element={<CommunityHub />} />
            <Route path="realm" element={<RealmAdminPage />} />
            <Route path="vpn" element={<VpnAdminPage />} />
            <Route path="kiwi-services" element={<KiwiServicesAdminPage />} />
            <Route path="intelligence" element={<IntelShadowPage />} />
            <Route path="data-sources" element={<DataSourcesAdminPage />} />
            <Route path="intelligence/investigations" element={<InvestigationsAdminPage />} />
            <Route path="vortex" element={<VortexPage />} />
            <Route path="finance" element={<FinanceAdminPage />} />
            <Route path="telegram-pulse" element={<TelegramPulsePage />} />
            <Route path="baked-brain" element={<BakedBrainPage />} />
            <Route path="telegram-ads" element={<TelegramAdsPage />} />
            <Route path="gummy-brain" element={<GummyBrainPage />} />
            <Route path="kalshi" element={<SystemHub />} />
            <Route path="arena" element={<Navigate to="/realm" replace />} />
            <Route path="trading-os" element={<TradingOSPage />} />
            <Route path="telegram-trading" element={<TelegramTradingPage />} />
            <Route path="telegram" element={<CommunityPage />} />
            <Route path="growth" element={<InviteManagerPage />} />
            <Route path="invite-manager" element={<Navigate to="/growth" replace />} />
            <Route path="invite-bot" element={<Navigate to="/growth" replace />} />
            <Route path="invite-bot/send" element={<Navigate to="/growth" replace />} />
            <Route path="telegram/topics/:id" element={<TopicDetailPage />} />
            <Route path="analytics" element={<Overview />} />
            <Route path="activity" element={<SystemHub />} />
            <Route path="system" element={<SystemHub />} />
            <Route path="settings" element={<SystemHub />} />
            <Route path="api-keys" element={<SystemHub />} />
            <Route path="*" element={<Overview />} />
          </Route>
        </Routes>
      </AdminGate>
    </BrowserRouter>
  );
}
