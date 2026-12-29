import { useState } from "react";
import { request } from "../api/client";
import { useApi } from "../api/useApi";
import { ApiErrorBanner, Badge, Card, Empty, Loading, PageHeader, Stat, relativeTime } from "../components/ui";

/* Admin › Partners (owner, 2026-12-27): Surfshark (VPN, Anti-Scam) and Hyperliquid. Clicks are ours (/api/go, nothing personal kept);
   conversions and commissions are what the partner's API reports. "Not connected" / "not reported" is never shown as 0. */

type Win = { "24h": number; "7d": number; "30d": number };
type Offer = { slug: string; name: string; enabled: boolean; tracking: string; url: string; use_referral_setting: boolean; provider_offer_id: string | null;
  working_link: boolean; clicks: Win; conversions: Win | null; conversion_rate_30d: number | null };
type Money = { pending: number | null; approved: number | null; reversed: number | null };
type HLChange = { referrals: number | null; volume: number | null; rewarded: number | null } | null;
type HL = { at: string; referrals: number | null; volume: number | null; rewarded: number | null; unclaimed: number | null;
  d1: HLChange; d7: HLChange } | null;
type Partner = { slug: string; name: string; provider: string; enabled: boolean; connected: boolean;
  sync: { last_try?: string; last_ok?: string; error?: string | null } | null; offers: Offer[];
  conversions_by_status?: Record<string, number> | null; commission?: Money | null; sales_amount?: number | null; currency?: string | null;
  unmatched_offer?: number; hyperliquid?: HL };
type Revenue = { daily: { day: string; pending: number; approved: number }[]; totals: Record<"day" | "week" | "month", { approved: number; pending: number }>; payout_not_reported: number } | null;
type Promo = { variant: string; posts: number; clicks: number; conversions: number; clicks_per_post: number | null; last: string | null };
type Overview = { at: string; modes: { telegram: string; welcome: string }; partners: Partner[];
  clicks: { placements: ({ placement: string } & Win)[]; totals: Win }; revenue: Revenue; promo: Promo[] };
type Variant = { id: string; key?: string; builtin: boolean; enabled: boolean; text: string };
type Settings = {
  modes: { telegram: string; welcome: string };
  promo: { enabled: boolean; interval_hours: number; blocked_utc: string[]; blocked_margin_min: number; pin: boolean; disabled_variants: string[]; custom_variants: Record<string, string> };
  welcome: { enabled: boolean; text: string; delete_after_min: number; gap_seconds: number; default_text: string };
  announce: { enabled: boolean; trigger: "approved" | "pending"; max_per_day: number };
  variants: Variant[]; next_promo_after: string | null;
  recent_posts: { id: number; variant: string; mode: string; sent_at: string; pinned: boolean; unpinned_at: string | null }[];
};

const usd = (x: number | null | undefined) => (x == null ? "not reported" : `$${x.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);
const MODE_TONE: Record<string, "good" | "warn" | "neutral"> = { live: "good", preview: "warn", off: "neutral" };
const place = (p: string) => (p.startsWith("promo_") ? `Promo post #${p.slice(6)}` : p.startsWith("site_") ? `Website · ${p.slice(5)}` : p === "welcome" ? "Welcome message" : p);

function RevenueChart({ r }: { r: NonNullable<Revenue> }) {
  const W = 600, H = 120, max = Math.max(1, ...r.daily.map((d) => d.pending + d.approved));
  const bw = W / r.daily.length;
  return (
    <figure style={{ margin: 0 }}>
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: 120 }} role="img" aria-label="Commission per day, last 30 days">
        {r.daily.map((d, i) => {
          const a = (d.approved / max) * (H - 6), p = (d.pending / max) * (H - 6);
          return (
            <g key={d.day}>
              <title>{`${d.day}: ${usd(d.approved)} confirmed, ${usd(d.pending)} pending`}</title>
              <rect x={i * bw + 1} width={bw - 2} y={H - a} height={a} fill="#00b373" />
              <rect x={i * bw + 1} width={bw - 2} y={H - a - p} height={p} fill="#00b373" opacity={0.35} />
            </g>
          );
        })}
      </svg>
      <figcaption className="muted small">Commission per day by conversion date (solid: confirmed, light: pending). Last 30 days.</figcaption>
    </figure>
  );
}

function PartnerCard({ p }: { p: Partner }) {
  const tune = p.provider === "tune";
  return (
    <Card title={<>{p.name} {tune ? (p.connected ? <Badge tone="good">API connected</Badge> : <Badge tone="warn">not connected</Badge>) : <Badge>snapshots</Badge>}</>}>
      {tune && !p.connected && <p className="muted small">Paste the Surfshark TUNE Network ID and Affiliate API key in System › API keys to see conversions and commissions. Clicks are counted either way.</p>}
      {tune && p.sync && <p className="muted small">Last read {relativeTime(p.sync.last_ok ?? null) || "never"}{p.sync.error ? ` · last error: ${p.sync.error}` : ""}</p>}
      {tune && p.connected && p.commission && (
        <div className="stat-grid">
          <Stat label="Confirmed commission" value={usd(p.commission.approved)} tone="good" />
          <Stat label="Pending commission" value={usd(p.commission.pending)} />
          <Stat label="Reversed (refunds)" value={usd(p.commission.reversed)} tone={p.commission.reversed ? "warn" : "neutral"} />
          <Stat label="Conversions" value={p.conversions_by_status ? Object.entries(p.conversions_by_status).map(([k, v]) => `${v} ${k}`).join(" · ") : "—"} />
        </div>
      )}
      {p.hyperliquid !== undefined && (p.hyperliquid ? (
        <div className="stat-grid">
          <Stat label="Referred accounts" value={p.hyperliquid.referrals ?? "—"} hint={p.hyperliquid.d7?.referrals != null ? `+${p.hyperliquid.d7.referrals} in 7d` : undefined} />
          <Stat label="Referred volume" value={p.hyperliquid.volume != null ? `$${Math.round(p.hyperliquid.volume).toLocaleString()}` : "—"} />
          <Stat label="Rewarded to us" value={usd(p.hyperliquid.rewarded)} />
          <Stat label="Unclaimed" value={usd(p.hyperliquid.unclaimed)} />
        </div>
      ) : <Empty>No Hyperliquid snapshot yet (the hourly tradingbot.affiliate job stores them). Details: Overview › Affiliate.</Empty>)}
      <div className="table-wrap"><table className="table">
        <thead><tr><th>Offer</th><th>Clicks 24h / 7d / 30d</th><th>Conversions 30d</th><th>Conversion rate</th><th>Link</th></tr></thead>
        <tbody>{p.offers.map((o) => (
          <tr key={o.slug}>
            <td>{o.name}{!o.enabled && <> <Badge>off</Badge></>}</td>
            <td>{o.clicks["24h"]} / {o.clicks["7d"]} / {o.clicks["30d"]}</td>
            <td>{o.conversions ? o.conversions["30d"] : <span className="muted">{tune ? (p.connected ? "set the TUNE offer id" : "not connected") : "not reported"}</span>}</td>
            <td>{o.conversion_rate_30d != null ? `${o.conversion_rate_30d}%` : <span className="muted">—</span>}</td>
            <td>{o.working_link ? <Badge tone="good">ok</Badge> : <Badge tone="bad">no link</Badge>} <span className="muted small">{o.use_referral_setting ? "referral link from Trading Bot Access" : o.tracking === "tune" ? "tracked (aff_sub)" : "short link"}</span></td>
          </tr>))}</tbody></table></div>
      {tune && p.connected && !!p.unmatched_offer && <p className="muted small">{p.unmatched_offer} conversions aren't matched to an offer yet: set the TUNE offer id below.</p>}
    </Card>
  );
}

function OfferEditor({ p, reload }: { p: Partner; reload: () => void }) {
  const [err, setErr] = useState<unknown>(null);
  async function save(slug: string, body: Record<string, unknown>) {
    setErr(null);
    try { await request(`/partners/admin/offers/${slug}`, { method: "PUT", body: JSON.stringify(body) }); reload(); } catch (e) { setErr(e); }
  }
  return (
    <>
      {err ? <ApiErrorBanner error={err} /> : null}
      {p.offers.filter((o) => !o.use_referral_setting).map((o) => (
        <form key={o.slug} className="form-row" onSubmit={(e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          void save(o.slug, { url: String(f.get("url")), tracking: String(f.get("tracking")), provider_offer_id: String(f.get("oid") ?? ""), enabled: f.get("enabled") === "on" });
        }}>
          <b>{o.name}</b>
          <input name="url" defaultValue={o.url} size={48} aria-label={`${o.name} link`} />
          <select name="tracking" defaultValue={o.tracking} aria-label="Tracking"><option value="none">no parameters (short link)</option><option value="tune">TUNE aff_c (aff_sub, click id)</option></select>
          <input name="oid" defaultValue={o.provider_offer_id ?? ""} placeholder="TUNE offer id" size={10} aria-label="TUNE offer id" />
          <label><input type="checkbox" name="enabled" defaultChecked={o.enabled} /> shown</label>
          <button className="button" type="submit">Save</button>
        </form>
      ))}
    </>
  );
}

function Controls({ s, reload }: { s: Settings; reload: () => void }) {
  const [err, setErr] = useState<unknown>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [draft, setDraft] = useState<string>(s.welcome.text || "");
  async function put(body: Record<string, unknown>) {
    setErr(null);
    try { await request("/partners/admin/settings", { method: "PUT", body: JSON.stringify(body) }); reload(); } catch (e) { setErr(e); }
  }
  async function show(body: Record<string, unknown>) {
    setErr(null);
    try { setPreview((await request<{ html: string }>("/partners/admin/preview", { method: "POST", body: JSON.stringify(body) })).html); } catch (e) { setErr(e); }
  }
  const off = new Set(s.promo.disabled_variants);
  return (
    <>
      {err ? <ApiErrorBanner error={err} /> : null}
      <Card title="Promotion schedule">
        <p className="muted small">Mode (PARTNERS_TELEGRAM_MODE): <Badge tone={MODE_TONE[s.modes.telegram]}>{s.modes.telegram}</Badge> · live posts in the community group only, never the news channel; preview goes to your private chat. Changed on the server, not here.</p>
        <form className="form-row" onSubmit={(e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          void put({ promo: { enabled: f.get("enabled") === "on", pin: f.get("pin") === "on", interval_hours: Number(f.get("interval")),
            blocked_utc: String(f.get("blocked")).split(",").map((x) => x.trim()).filter(Boolean), blocked_margin_min: Number(f.get("margin")) } });
        }}>
          <label><input type="checkbox" name="enabled" defaultChecked={s.promo.enabled} /> post</label>
          <label><input type="checkbox" name="pin" defaultChecked={s.promo.pin} /> pin silently (replaces the previous promo pin only)</label>
          <label>every <input name="interval" type="number" min={6} max={168} defaultValue={s.promo.interval_hours} style={{ width: 60 }} /> hours</label>
          <label>not near (UTC) <input name="blocked" defaultValue={s.promo.blocked_utc.join(", ")} size={12} /></label>
          <label>± <input name="margin" type="number" min={0} max={180} defaultValue={s.promo.blocked_margin_min} style={{ width: 60 }} /> min</label>
          <button className="button" type="submit">Save</button>
        </form>
        <p className="muted small">{s.next_promo_after ? `Next post after ${new Date(s.next_promo_after).toLocaleString()}.` : "The first post goes out on the next run once the mode is on."}</p>
        <div className="table-wrap"><table className="table">
          <thead><tr><th>Variant</th><th>Shown</th><th></th></tr></thead>
          <tbody>{s.variants.map((v) => (
            <tr key={v.id}>
              <td><code>{v.id}</code> <span className="muted small">{v.text.split("\n")[0].replace(/<[^>]+>/g, "")}</span></td>
              <td><input type="checkbox" checked={v.enabled} aria-label={`Use ${v.id}`} onChange={(e) => {
                const next = new Set(off); if (e.target.checked) next.delete(v.id); else next.add(v.id);
                void put({ promo: { disabled_variants: [...next] } });
              }} /></td>
              <td><button className="button" type="button" onClick={() => void show({ kind: "promo", variant: v.id })}>Preview</button></td>
            </tr>))}</tbody></table></div>
      </Card>
      <Card title="Welcome message">
        <p className="muted small">Mode (PARTNERS_WELCOME_MODE): <Badge tone={MODE_TONE[s.modes.welcome]}>{s.modes.welcome}</Badge> · sent after the captcha, at most one per {s.welcome.gap_seconds}s (several joiners share one), deleted after {s.welcome.delete_after_min} min. Placeholders: {"{name}"}, {"{links}"}.</p>
        <textarea rows={7} style={{ width: "100%" }} value={draft} placeholder={s.welcome.default_text} onChange={(e) => setDraft(e.target.value)} aria-label="Welcome text" />
        <div className="form-row">
          <button className="button" type="button" onClick={() => void show({ kind: "welcome", text: draft })}>Preview</button>
          <button className="button" type="button" onClick={() => void put({ welcome: { text: draft } })}>Save text</button>
          <button className="button" type="button" onClick={() => { setDraft(""); void put({ welcome: { text: "" } }); }}>Use the default</button>
        </div>
      </Card>
      <Card title="Thank-you for a confirmed sign-up">
        <form className="form-row" onSubmit={(e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          void put({ announce: { enabled: f.get("enabled") === "on", trigger: String(f.get("trigger")), max_per_day: Number(f.get("max")) } });
        }}>
          <label><input type="checkbox" name="enabled" defaultChecked={s.announce.enabled} /> thank in the group</label>
          <label>when <select name="trigger" defaultValue={s.announce.trigger}><option value="approved">approved by the partner</option><option value="pending">first reported (pending)</option></select></label>
          <label>at most <input name="max" type="number" min={0} max={50} defaultValue={s.announce.max_per_day} style={{ width: 60 }} /> a day</label>
          <button className="button" type="submit">Save</button>
        </form>
        <p className="muted small">Anonymous unless the member turned on "thank me by name" on their Passport and the partner reported their link token. Never twice for one sign-up.</p>
      </Card>
      {preview != null && (
        <Card title="Preview (not sent)" actions={<button className="button" type="button" onClick={() => setPreview(null)}>Close</button>}>
          <div style={{ whiteSpace: "pre-wrap" }} dangerouslySetInnerHTML={{ __html: sanitize(preview) }} />
        </Card>
      )}
    </>
  );
}

/** Telegram HTML subset only (b, i, a href): everything else is shown as text. */
function sanitize(html: string): string {
  const esc = html.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  return esc.replace(/&lt;(\/?)(b|i)&gt;/g, "<$1$2>")
    .replace(/&lt;a href="([^"<>]*)"&gt;/g, (_m, u: string) => (/^(https:\/\/|\/)/.test(u.replace(/&amp;/g, "&")) ? `<a href="${u}" target="_blank" rel="noopener noreferrer">` : ""))
    .replace(/&lt;\/a&gt;/g, "</a>");
}

export function PartnersAdminPage() {
  const ov = useApi(() => request<Overview>("/partners/admin/overview"), 120_000);
  const st = useApi(() => request<Settings>("/partners/admin/settings"), 300_000);
  const d = ov.data;
  const reload = () => { void ov.reload(); void st.reload(); };
  return (
    <>
      <PageHeader title="Partners" subtitle="Surfshark and Hyperliquid: clicks, sign-ups, commissions, and the promotions in the community group." />
      {ov.failure ? <ApiErrorBanner error={ov.failure} /> : null}
      {!d ? (ov.loading ? <Loading /> : null) : (
        <>
          <div className="stat-grid">
            <Stat label="Clicks 24h" value={d.clicks.totals["24h"]} />
            <Stat label="Clicks 7d" value={d.clicks.totals["7d"]} />
            <Stat label="Clicks 30d" value={d.clicks.totals["30d"]} />
            <Stat label="Commission this month" value={d.revenue ? usd(d.revenue.totals.month.approved + d.revenue.totals.month.pending) : "not connected"}
              hint={d.revenue ? `${usd(d.revenue.totals.month.approved)} confirmed` : undefined} />
          </div>
          {d.partners.map((p) => <PartnerCard key={p.slug} p={p} />)}
          <Card title="Revenue">
            {!d.revenue ? <Empty>Not connected: no partner API key saved yet.</Empty> : (
              <>
                <div className="stat-grid">
                  {(["day", "week", "month"] as const).map((k) => <Stat key={k} label={`Last ${k}`} value={usd(d.revenue!.totals[k].approved)} hint={`${usd(d.revenue!.totals[k].pending)} pending`} />)}
                </div>
                <RevenueChart r={d.revenue} />
                {d.revenue.payout_not_reported > 0 && <p className="muted small">{d.revenue.payout_not_reported} conversions came without a commission amount (not counted as $0).</p>}
              </>
            )}
          </Card>
          <Card title="Clicks by placement">
            {!d.clicks.placements.length ? <Empty>No partner clicks yet.</Empty> : (
              <div className="table-wrap"><table className="table">
                <thead><tr><th>Placement</th><th>24h</th><th>7d</th><th>30d</th></tr></thead>
                <tbody>{d.clicks.placements.map((r) => <tr key={r.placement}><td>{place(r.placement)}</td><td>{r["24h"]}</td><td>{r["7d"]}</td><td>{r["30d"]}</td></tr>)}</tbody></table></div>)}
            <p className="muted small">Counted on /api/go (bots and link previews skipped). No IP, browser or member is stored.</p>
          </Card>
          <Card title="Promotion performance">
            {!d.promo.length ? <Empty>No promotion posted in the group yet.</Empty> : (
              <div className="table-wrap"><table className="table">
                <thead><tr><th>Variant</th><th>Posts</th><th>Clicks</th><th>Clicks per post</th><th>Sign-ups</th><th>Last</th></tr></thead>
                <tbody>{d.promo.map((r) => <tr key={r.variant}><td><code>{r.variant}</code></td><td>{r.posts}</td><td>{r.clicks}</td><td>{r.clicks_per_post ?? "—"}</td><td>{r.conversions}</td><td>{relativeTime(r.last)}</td></tr>)}</tbody></table></div>)}
            <p className="muted small">Sign-ups are credited only on offers whose link passes our placement (Anti-Scam's aff_c link; the short VPN link doesn't).</p>
          </Card>
          <Card title="Offer links">{d.partners.filter((p) => p.provider === "tune").map((p) => <OfferEditor key={p.slug} p={p} reload={reload} />)}</Card>
        </>
      )}
      {st.failure ? <ApiErrorBanner error={st.failure} /> : null}
      {st.data && <Controls s={st.data} reload={reload} />}
      {st.data && st.data.recent_posts.length > 0 && (
        <Card title="Recent promotion posts">
          <ul className="plain">{st.data.recent_posts.map((p) => <li key={p.id}>#{p.id} <code>{p.variant}</code> · {p.mode} · {relativeTime(p.sent_at)}{p.pinned ? (p.unpinned_at ? " · was pinned" : " · pinned") : ""}</li>)}</ul>
        </Card>
      )}
    </>
  );
}
