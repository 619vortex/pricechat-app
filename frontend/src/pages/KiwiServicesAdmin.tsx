import { useState } from "react";
import { request } from "../api/client";
import { useApi } from "../api/useApi";
import { ApiErrorBanner, Badge, Card, Empty, Loading, PageHeader, Stat } from "../components/ui";

/* Kiwi Services (OWNER ONLY, 2026-12-17): one Telegram account for every Kiwi service. Real numbers only (backend app/kiwi/admin.py):
   registered = Kiwi accounts, active = genuine use (opening a menu never counts), costs from the ledger with your prices. */

type Period = "day" | "week" | "month";
type Allowance = { limit: number; period: Period };
export type KiwiSettings = {
  mode: "off" | "preview" | "live";
  statuses: Record<string, "available" | "soon">;
  handlers: string[];
  allowances: Record<string, Record<string, Allowance>>;
  tiers: Record<string, { name: string; active: boolean; entitlement: string | null }>;
  costs: Record<string, number | null>;
  vpn_cost_per_gb: number | null;
  rest_days: number[];
};
export type KiwiReport = {
  settings: KiwiSettings;
  registered: { total: number; in_group: number; per_day: { day: string; new: number; active: number }[] };
  active: { dau: number; wau: number; mau: number };
  services: { service: string; name: string; users_30d: number; jobs_month: number; units_month: number; cost_month: number; unpriced_jobs: number;
    gpu_seconds_month: number; limited_14d: number; failed_month: number }[];
  vpn: { month_gb: number; servers: { name?: string; bytes?: number }[]; cap_gb: number; cost_per_gb: number | null; connected_now: number };
  cost: { days: Record<string, number | string>[]; gpu_seconds_14d: number; has_data: boolean };
  limits: Record<string, Record<string, number>>;
  promo: { funnel: { slot: string; posts: number; clicks: number; people: number; registered: number; first_use: number }[]; plus_interest: number };
  notify: Record<string, { waiting: number; sent: number }>;
  health: { service: string; name: string; status: string; built: boolean; state: string; up?: number; servers?: number }[];
  vortex: { customer_token_set: boolean; customer_online: boolean; public_on_owner_token: boolean };
};

const MODE: Record<KiwiSettings["mode"], string> = { off: "Off", preview: "Preview: you and VPN testers", live: "Live" };
const COSTS: [string, string][] = [["gpu_usd_per_hour", "$ per GPU-hour"], ["usd_per_mtok_in", "$ per million tokens in"],
  ["usd_per_mtok_out", "$ per million tokens out"], ["vpn_server_usd_month", "VPN server $ a month"], ["vpn_included_tb", "VPN TB included"]];
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

/** "posts → clicks → sign-ups → first use" for one promo slot. */
export function funnelText(f: KiwiReport["promo"]["funnel"][number]): string {
  return `${f.posts} posts → ${f.clicks} clicks → ${f.registered} sign-ups → ${f.first_use} first use`;
}

function Settings({ s, onSaved }: { s: KiwiSettings; onSaved: () => void }) {
  const [err, setErr] = useState<unknown>(null);
  const [msg, setMsg] = useState("");
  const save = async (body: unknown, done: string) => {
    setErr(null); setMsg("");
    try {
      await request("/kiwi/admin/settings", { method: "PUT", body: JSON.stringify(body) });
      setMsg(done); onSaved();
    } catch (e) { setErr(e); }
  };
  const member = s.allowances.member ?? {};
  return (
    <Card title="Settings">
      <ApiErrorBanner error={err} />
      {msg && <p className="muted small" role="status">{msg}</p>}
      <h4>Allowances (Member)</h4>
      <p className="muted small">KiwiVPN's is its monthly cap in Admin › Kiwi VPN. Plus and Pro are defined but not active; nothing is sold.</p>
      <table className="table">
        <thead><tr><th>Service</th><th>Limit</th><th>Per</th><th /></tr></thead>
        <tbody>
          {Object.entries(member).map(([svc, a]) => (
            <AllowanceRow key={svc} svc={svc} a={a} onSave={(v) => save({ allowances: { member: { [svc]: v } } }, `${svc}: ${v.limit} a ${v.period}`)} />
          ))}
        </tbody>
      </table>
      <h4>Costs</h4>
      <p className="muted small">Used for the cost columns. Empty = not priced yet (nothing is guessed).</p>
      <CostForm costs={s.costs} onSave={(c) => save({ costs: c }, "Costs saved")} />
      <h4>Promo rest days</h4>
      <div className="row">
        {DAYS.map((d, i) => (
          <label key={d} className="check">
            <input type="checkbox" aria-label={`Rest on ${d}`} checked={s.rest_days.includes(i)}
              onChange={(e) => save({ rest_days: e.target.checked ? [...s.rest_days, i] : s.rest_days.filter((x) => x !== i) }, "Rest days saved")} /> {d}
          </label>
        ))}
      </div>
    </Card>
  );
}

function AllowanceRow({ svc, a, onSave }: { svc: string; a: Allowance; onSave: (a: Allowance) => void }) {
  const [limit, setLimit] = useState(String(a.limit));
  const [period, setPeriod] = useState<Period>(a.period);
  return (
    <tr>
      <td>{svc}</td>
      <td><input aria-label={`${svc} limit`} type="number" min={0} value={limit} onChange={(e) => setLimit(e.target.value)} /></td>
      <td>
        <select aria-label={`${svc} period`} value={period} onChange={(e) => setPeriod(e.target.value as Period)}>
          <option value="day">day</option><option value="week">week</option><option value="month">month</option>
        </select>
      </td>
      <td><button type="button" onClick={() => onSave({ limit: Number(limit), period })}>Save</button></td>
    </tr>
  );
}

function CostForm({ costs, onSave }: { costs: Record<string, number | null>; onSave: (c: Record<string, number | null>) => void }) {
  const [v, setV] = useState<Record<string, string>>(Object.fromEntries(COSTS.map(([k]) => [k, costs[k] == null ? "" : String(costs[k])])));
  return (
    <form onSubmit={(e) => { e.preventDefault(); onSave(Object.fromEntries(COSTS.map(([k]) => [k, v[k].trim() === "" ? null : Number(v[k])]))); }}>
      {COSTS.map(([k, label]) => (
        <label key={k} className="field"><span>{label}</span>
          <input aria-label={label} inputMode="decimal" value={v[k]} onChange={(e) => setV({ ...v, [k]: e.target.value })} />
        </label>
      ))}
      <button type="submit">Save costs</button>
    </form>
  );
}

export function KiwiServicesAdminPage() {
  const r = useApi(() => request<KiwiReport>("/kiwi/admin"), 60_000);
  const [err, setErr] = useState<unknown>(null);
  const d = r.data;
  const setStatus = async (svc: string, status: string) => {
    setErr(null);
    try { await request("/kiwi/admin/settings", { method: "PUT", body: JSON.stringify({ status: { [svc]: status } }) }); r.reload(); } catch (e) { setErr(e); }
  };
  return (
    <div className="stack">
      <PageHeader title="Kiwi Services" subtitle="One Telegram account for every Kiwi service: real sign-ups, genuine use, costs and the daily promo." />
      {r.failure ? <ApiErrorBanner error={r.failure} /> : null}
      {!d && !r.failure ? <Loading /> : null}
      {d && <>
        <Card title="Overview" actions={<Badge tone={d.settings.mode === "live" ? "good" : d.settings.mode === "preview" ? "warn" : "neutral"}>{MODE[d.settings.mode]}</Badge>}>
          <div className="stats">
            <Stat label="Registered" value={d.registered.total} hint={`${d.registered.in_group} in the group`} />
            <Stat label="Used Kiwi today" value={d.active.dau} tone={d.active.dau > 0 ? "good" : "neutral"} />
            <Stat label="7 days" value={d.active.wau} />
            <Stat label="30 days" value={d.active.mau} />
            <Stat label="VPN this month" value={`${d.vpn.month_gb} GB`} hint={d.vpn.cost_per_gb == null ? "cost per GB not set" : `$${d.vpn.cost_per_gb.toFixed(4)} per GB`} />
            <Stat label="Kiwi Plus interest" value={d.promo.plus_interest} />
          </div>
          <table className="table" aria-label="New per day">
            <thead><tr><th>Day</th><th>New</th><th>Active</th></tr></thead>
            <tbody>{d.registered.per_day.map((x) => <tr key={x.day}><td>{x.day}</td><td>{x.new}</td><td>{x.active}</td></tr>)}</tbody>
          </table>
        </Card>
        <Card title="Services">
          <ApiErrorBanner error={err} />
          <table className="table">
            <thead><tr><th>Service</th><th>Status</th><th>Users (30 d)</th><th>Jobs this month</th><th>Limit hits (14 d)</th><th>Notify me</th><th>Health</th><th /></tr></thead>
            <tbody>
              {d.services.map((s) => {
                const h = d.health.find((x) => x.service === s.service);
                const st = d.settings.statuses[s.service];
                const n = d.notify[s.service] ?? { waiting: 0, sent: 0 };
                return (
                  <tr key={s.service}>
                    <td>{s.name}</td>
                    <td><Badge tone={st === "available" ? "good" : "neutral"}>{st === "available" ? "Available" : "Coming soon"}</Badge></td>
                    <td>{s.users_30d}</td>
                    <td>{s.jobs_month}</td>
                    <td>{s.limited_14d}</td>
                    <td>{n.waiting} waiting · {n.sent} sent</td>
                    <td>{h?.state === "up" ? `up (${h.up}/${h.servers})` : h?.state ?? "—"}</td>
                    <td>
                      {st === "available"
                        ? <button type="button" onClick={() => setStatus(s.service, "soon")}>Close</button>
                        : <button type="button" disabled={!d.settings.handlers.includes(s.service)} title={d.settings.handlers.includes(s.service) ? undefined : "Not built yet"}
                            onClick={() => setStatus(s.service, "available")}>Open</button>}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Card>
        <Card title="AI cost and GPU">
          {d.cost.has_data
            ? <>
                <p>GPU seconds (14 days): {d.cost.gpu_seconds_14d}</p>
                <table className="table"><tbody>{d.cost.days.map((x) => <tr key={String(x.day)}><td>{String(x.day)}</td><td>{Object.entries(x).filter(([k]) => k !== "day").map(([k, v]) => `${k} $${v}`).join(" · ")}</td></tr>)}</tbody></table>
              </>
            : <Empty>No data yet: no AI service is open.</Empty>}
        </Card>
        <Card title="Daily promo">
          <ul>{d.promo.funnel.map((f) => <li key={f.slot}><b>{f.slot === "vpn" ? "KiwiVPN" : "Explore Kiwi Services"}</b>: {funnelText(f)}</li>)}</ul>
        </Card>
        <Card title="Vortex customer channel">
          <p>Customer token: {d.vortex.customer_token_set ? "set" : "not set"} · worker {d.vortex.customer_online ? "online" : "not seen"} ·
            your Vortex {d.vortex.public_on_owner_token ? "also takes public jobs (transition)" : "takes only your own jobs"}</p>
        </Card>
        <Settings s={d.settings} onSaved={r.reload} />
      </>}
    </div>
  );
}
