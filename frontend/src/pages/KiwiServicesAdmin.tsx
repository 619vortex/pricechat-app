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
  statuses: Record<string, "available" | "preview" | "soon">;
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
  jobs: JobStats[];
  worker: WorkerView;
};
export type JobStats = { service: string; kind: string; name: string; today: number; d7: number; ok_7d: number; failed_7d: number; expired_7d: number;
  open: number; success_rate: number | null; p50_ms: number | null; p95_ms: number | null; queue_p50_ms: number | null; total_p50_ms: number | null;
  gpu_seconds_7d: number; tokens_7d: number; cost_7d: number | null; unpriced_7d: number; price_set: boolean; limit_hits_7d: number;
  blocked_7d: number; model: string | null };
export type Check = "pass" | "warn" | "fail";
export type WorkerHeartbeat = { worker_id: string; version: string; at: string; age_s: number; online: boolean; secure: boolean; kinds: string[];
  models: Record<string, string>; gpu: Record<string, string | number | boolean>;
  security: { passed: boolean; checked_at: string; checks: Record<string, Check>; summary: string } };
export type WorkerView = { online: boolean; online_kinds: string[]; accept_kinds: string[]; workers: WorkerHeartbeat[];
  price_chat_checks: Record<string, Check> };

const AI = ["ai", "sec", "images", "audio"];
const STATUS_LABEL: Record<string, string> = { available: "Available", preview: "Preview", soon: "Coming soon" };
const words = (k: string) => k.split("_").join(" ");

/** "1.2 s" from milliseconds; "—" when there is nothing yet. */
export function secs(ms: number | null | undefined): string {
  return ms == null ? "—" : `${(ms / 1000).toFixed(1)} s`;
}

/** The cost cell: a real amount, or why there is none (never a guess). */
export function costText(j: JobStats): string {
  if (!j.price_set) return "no price set";
  return j.cost_7d == null ? "—" : `$${j.cost_7d.toFixed(4)}`;
}

function CheckBadge({ v }: { v: Check }) {
  return <Badge tone={v === "pass" ? "good" : v === "warn" ? "warn" : "bad"}>{v}</Badge>;
}

export function WorkerPanel({ w }: { w: WorkerView }) {
  return (
    <Card title="Spark customer worker" actions={<Badge tone={w.online ? "good" : "bad"}>{w.online ? "Online" : "Offline"}</Badge>}>
      <p className="muted small">The worker on the Spark pulls jobs from Price Chat over HTTPS; nothing connects to the Spark. A service only takes
        requests while a heartbeat under 90 s lists it and its security check passed.</p>
      <p>Online now: {w.online_kinds.length ? w.online_kinds.join(", ") : "nothing"} · Price Chat wants: {w.accept_kinds.length ? w.accept_kinds.join(", ") : "nothing (no service in preview)"}</p>
      <h4>Price Chat's checks</h4>
      <ul aria-label="Price Chat checks">{Object.entries(w.price_chat_checks).map(([k, v]) => <li key={k}>{words(k)} <CheckBadge v={v} /></li>)}</ul>
      {w.workers.length === 0 ? <Empty>No heartbeat yet: the worker hasn't been started.</Empty> : w.workers.map((x) => (
        <div key={x.worker_id} className="stack" aria-label={`Worker ${x.worker_id}`}>
          <h4>{x.worker_id} <Badge tone={x.online ? "good" : "bad"}>{x.online ? "online" : "offline"}</Badge>{" "}
            <Badge tone={x.secure ? "good" : "bad"}>{x.secure ? "security passed" : "security FAILED"}</Badge></h4>
          <p className="small">v{x.version || "?"} · last heartbeat {Math.round(x.age_s)} s ago · kinds: {x.kinds.join(", ") || "none"}</p>
          <p className="small">Models: {Object.entries(x.models).map(([k, v]) => `${k} ${v}`).join(" · ") || "—"}</p>
          <p className="small">GPU: {String(x.gpu.name ?? "—")}{x.gpu.util_pct != null ? ` · ${x.gpu.util_pct}% busy` : ""}{x.gpu.mem_used_mb != null ? ` · ${x.gpu.mem_used_mb} MB used` : ""}</p>
          <p className="small">Security: {x.security.summary || "—"}{x.security.checked_at ? ` (checked ${x.security.checked_at})` : ""}</p>
          <ul aria-label={`Security checks of ${x.worker_id}`}>{Object.entries(x.security.checks).map(([k, v]) => <li key={k}>{words(k)} <CheckBadge v={v} /></li>)}</ul>
        </div>
      ))}
    </Card>
  );
}

export function JobsPanel({ jobs }: { jobs: JobStats[] }) {
  return (
    <Card title="AI services: jobs on the Spark">
      <table className="table" aria-label="AI jobs">
        <thead><tr><th>Service</th><th>Today</th><th>7 days</th><th>Success</th><th>p50</th><th>p95</th><th>Queue wait</th><th>GPU s (7 d)</th>
          <th>Cost (7 d)</th><th>Limit hits</th><th>Refused</th><th>Model</th></tr></thead>
        <tbody>{jobs.map((j) => (
          <tr key={j.service}>
            <td>{j.name}</td><td>{j.today}</td><td>{j.d7}</td>
            <td>{j.success_rate == null ? "—" : `${Math.round(j.success_rate * 100)}%`}</td>
            <td>{secs(j.p50_ms)}</td><td>{secs(j.p95_ms)}</td><td>{secs(j.queue_p50_ms)}</td>
            <td>{j.gpu_seconds_7d}</td><td>{costText(j)}</td><td>{j.limit_hits_7d}</td><td>{j.blocked_7d}</td><td>{j.model ?? "—"}</td>
          </tr>
        ))}</tbody>
      </table>
    </Card>
  );
}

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
  const setStatus = async (svc: string, status: string, confirmPublic = false) => {
    setErr(null);
    try {
      await request("/kiwi/admin/settings", { method: "PUT", body: JSON.stringify({ status: { [svc]: status }, ...(confirmPublic ? { confirm_public: true } : {}) }) });
      r.reload();
    } catch (e) { setErr(e); }
  };
  const makePublic = (svc: string, name: string) => {
    if (window.confirm(`Open ${name} to EVERY Price Chat member? Public AI access: only after you've tested it in preview.`)) void setStatus(svc, "available", true);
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
                    <td><Badge tone={st === "available" ? "good" : st === "preview" ? "warn" : "neutral"}>{STATUS_LABEL[st] ?? st}</Badge></td>
                    <td>{s.users_30d}</td>
                    <td>{s.jobs_month}</td>
                    <td>{s.limited_14d}</td>
                    <td>{n.waiting} waiting · {n.sent} sent</td>
                    <td>{h?.state === "up" ? `up (${h.up}/${h.servers})` : h?.state ?? "—"}</td>
                    <td>
                      {st !== "soon" && <button type="button" onClick={() => setStatus(s.service, "soon")}>Close</button>}
                      {st === "soon" && AI.includes(s.service) && d.settings.handlers.includes(s.service) &&
                        <button type="button" onClick={() => setStatus(s.service, "preview")}>Preview</button>}
                      {st === "preview" && <button type="button" onClick={() => makePublic(s.service, s.name)}>Make public</button>}
                      {st === "soon" && !(AI.includes(s.service) && d.settings.handlers.includes(s.service)) &&
                        <button type="button" disabled={!d.settings.handlers.includes(s.service)} title={d.settings.handlers.includes(s.service) ? undefined : "Not built yet"}
                          onClick={() => setStatus(s.service, "available")}>Open</button>}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Card>
        <WorkerPanel w={d.worker} />
        <JobsPanel jobs={d.jobs} />
        <Card title="AI cost and GPU">
          {d.cost.has_data
            ? <>
                <p>GPU seconds (14 days): {d.cost.gpu_seconds_14d}</p>
                <table className="table"><tbody>{d.cost.days.map((x) => <tr key={String(x.day)}><td>{String(x.day)}</td><td>{Object.entries(x).filter(([k]) => k !== "day").map(([k, v]) => `${k} $${v}`).join(" · ")}</td></tr>)}</tbody></table>
              </>
            : <Empty>No data yet: no AI job has run.</Empty>}
        </Card>
        <Card title="Daily promo">
          <ul>{d.promo.funnel.map((f) => <li key={f.slot}><b>{f.slot === "vpn" ? "KiwiVPN" : f.slot === "ai" ? "Kiwi AI" : "Explore Kiwi Services"}</b>: {funnelText(f)}</li>)}</ul>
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
