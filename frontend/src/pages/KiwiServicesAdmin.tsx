import { useState } from "react";
import { request } from "../api/client";
import { useApi } from "../api/useApi";
import { ApiErrorBanner, Badge, Card, Empty, formatTime, Loading, PageHeader, Stat } from "../components/ui";
import { BRAND } from "../brand";

/* Kiwi Services (OWNER ONLY, 2026-12-17): one Telegram account for every Kiwi service. Real numbers only (backend app/kiwi/admin.py):
   registered = Kiwi accounts, active = genuine use (opening a menu never counts), costs from the ledger with your prices. */

type Period = "day" | "week" | "month";
type Allowance = { limit: number; period: Period };
export type KiwiSettings = {
  mode: "off" | "preview" | "live";
  statuses: Record<string, "available" | "preview" | "soon">;
  handlers: string[];
  ai_services?: string[];
  allowances: Record<string, Record<string, Allowance>>;
  tiers: Record<string, { name: string; active: boolean; entitlement: string | null }>;
  costs: Record<string, number | null>;
  vpn_cost_per_gb: number | null;
  rest_days: number[];
  promo_every_days?: number;
  launch?: Record<string, { stage: string; detail?: string; at?: string }>;
  prices?: Record<string, number | null>;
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
  promo: { posts?: { at: string; slot: string; mode: string; opened: number; activated: number }[]; funnel: { slot: string; posts: number; clicks: number; people: number; registered: number; first_use: number }[]; plus_interest: number };
  notify: Record<string, { waiting: number; sent: number }>;
  health: { service: string; name: string; status: string; built: boolean; state: string; up?: number; servers?: number }[];
  vortex: { customer_token_set: boolean; customer_online: boolean; public_on_owner_token: boolean };
  jobs: JobStats[];
  worker: WorkerView;
  ops?: Ops;
};
type Windows<T> = { d1: T; d7: T; d30: T };
export type Ops = {
  generated_at: string; days: string[];
  active: Windows<{ any: number; ai: number; vpn: number }>;
  requests: { service: string; name: string; per_day: number[]; total: number; today: number; refused: number }[];
  queue: { queued: number; running: number; oldest_queued_s: number | null; oldest_running_s: number | null;
    jobs: { id: string; service: string; status: string; age_s: number; running_s: number | null; lease_left_s: number | null; attempts: number; worker_id: string }[] };
  failures: { days: number; done: number; failed: number; expired: number; canceled?: number; other: Record<string, number>; rate: number | null;
    reasons: { service: string; status: string; error: string; count: number }[];
    recent: { at: string; service: string; status: string; error: string; attempts: number; worker_id: string }[] };
  timings: { done: number; run_p50_ms: number | null; run_p95_ms: number | null; total_p50_ms: number | null; total_p95_ms: number | null };
  gpu: { today_s: number; d7_s: number; month_s: number; per_day: number[]; jobs_reported: number; jobs_not_reported: number; name: string | null;
    mem_used_mb: number | null; mem_total_mb: number | null; util_pct: number | null; mem_peak_today_mb: number | null; mem_peak_7d_mb: number | null };
  estimate: { month: string; uses_defaults: boolean; total_usd: number; gpu_usd_per_job: number | null;
    inputs: Record<string, { value: number; default: boolean }>;
    lines: { key: string; label: string; usd: number; formula: string; default?: boolean; items?: { name: string; usd: number }[] }[] };
  vpn: { registered: number; active: Windows<number>; connected_now: number; month: string; month_gb: number; allowance_gb: number; cap_set: boolean;
    accounts_with_traffic: number; median_gb: number | null; top_gb: number[]; over_80pct: number; at_allowance: number };
  worker: { ever: boolean; last_at: string | null; age_s: number | null; online: boolean; secure: boolean; kinds_online: string[] };
};
export type JobStats = { service: string; kind: string; name: string; today: number; d7: number; ok_7d: number; failed_7d: number; expired_7d: number;
  canceled_7d?: number; open: number; success_rate: number | null; p50_ms: number | null; p95_ms: number | null; queue_p50_ms: number | null; total_p50_ms: number | null;
  total_p95_ms?: number | null;
  gpu_seconds_7d: number; tokens_7d: number; cost_7d: number | null; unpriced_7d: number; price_set: boolean; limit_hits_7d: number;
  blocked_7d: number; model: string | null };
export type Check = "pass" | "warn" | "fail";
export type WorkerHeartbeat = { worker_id: string; version: string; at: string; age_s: number; online: boolean; secure: boolean; kinds: string[];
  models: Record<string, string>; gpu: Record<string, string | number | boolean | null>;
  resources?: Record<string, string | number | boolean | null>;
  security: { passed: boolean; checked_at: string; checks: Record<string, Check>; summary: string } };
export type WorkerView = { online: boolean; online_kinds: string[]; accept_kinds: string[]; workers: WorkerHeartbeat[];
  price_chat_checks: Record<string, Check> };

/** AI services (run on the customer worker): Preview first, then "Make public". The backend sends the list (registry.KINDS);
 * this is only the fallback for an older backend. Document Analysis was missing here, so it had no Preview button. */
const AI_FALLBACK = ["ai", "sec", "images", "audio", "docs"];
const STATUS_LABEL: Record<string, string> = { available: "Available", preview: "Preview", soon: "Upcoming" };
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
          <p className="small">Resources: {resourcesLine(x.resources)}</p>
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

/** "45 s", "3 min", "2 h 5 min", "3 d"; "—" when there is no value. */
export function ago(s: number | null | undefined): string {
  if (s == null) return "—";
  if (s < 90) return `${Math.round(s)} s`;
  if (s < 3600) return `${Math.round(s / 60)} min`;
  if (s < 86400) { const h = Math.floor(s / 3600); const m = Math.round((s % 3600) / 60); return m ? `${h} h ${m} min` : `${h} h`; }
  return `${Math.round(s / 86400)} d`;
}
const pct = (x: number | null | undefined) => (x == null ? "—" : `${(x * 100).toFixed(x < 0.1 ? 1 : 0)}%`);
const usd = (x: number, dp = 2) => `$${x.toFixed(dp)}`;
const mb = (x: number | null | undefined) => (x == null ? "not reported" : x >= 1024 ? `${(x / 1024).toFixed(1)} GB` : `${x} MB`);

/** One row of small day columns (oldest → today), scaled to `max`; each column's title says the day and the value. */
export function DayBars({ values, days, max, label, unit = "" }: { values: number[]; days: string[]; max: number; label: string; unit?: string }) {
  return (
    <div role="img" aria-label={label} style={{ display: "flex", alignItems: "flex-end", gap: 2, height: 28, minWidth: 14 * 8 }}>
      {values.map((v, i) => (
        <div key={days[i] ?? i} title={`${days[i] ?? ""}: ${v}${unit}`}
          style={{ width: 6, height: v > 0 && max > 0 ? Math.max(3, Math.round((v / max) * 28)) : 1, borderRadius: 2,
            background: v > 0 ? (i === values.length - 1 ? "var(--accent)" : "var(--info)") : "var(--border)" }} />
      ))}
    </div>
  );
}

/** The numbers the owner checks first, all from stored rows. */
export function AtAGlance({ d, o }: { d: KiwiReport; o: Ops }) {
  const today = o.requests.reduce((a, r) => a + r.today, 0);
  const failTone = o.failures.rate == null ? "neutral" : o.failures.rate > 0.2 ? "bad" : o.failures.rate > 0.05 ? "warn" : "good";
  const w = o.worker;
  return (
    <div className="stats" aria-label="At a glance">
      <Stat label="Registered" value={d.registered.total} hint={`${d.registered.in_group} in the group`} />
      <Stat label="Active today" value={o.active.d1.any} tone={o.active.d1.any > 0 ? "good" : "neutral"} hint={`AI ${o.active.d1.ai} · VPN ${o.active.d1.vpn}`} />
      <Stat label="Active 7 days" value={o.active.d7.any} hint={`AI ${o.active.d7.ai} · VPN ${o.active.d7.vpn}`} />
      <Stat label="Active 30 days" value={o.active.d30.any} hint={`AI ${o.active.d30.ai} · VPN ${o.active.d30.vpn}`} />
      <Stat label="Requests today" value={today} hint={`${o.requests.reduce((a, r) => a + r.total, 0)} in 14 days`} />
      <Stat label="Queue" value={`${o.queue.queued} · ${o.queue.running}`} tone={o.queue.queued > 0 && !w.online ? "bad" : "neutral"}
        hint={`queued · running${o.queue.oldest_queued_s != null ? ` · oldest waits ${ago(o.queue.oldest_queued_s)}` : ""}`} />
      <Stat label={`Failure rate (${o.failures.days} d)`} value={pct(o.failures.rate)} tone={failTone}
        hint={o.failures.rate == null ? "no finished jobs yet" : `${o.failures.failed + o.failures.expired} of ${o.failures.done + o.failures.failed + o.failures.expired}`} />
      <Stat label="GPU seconds (7 d)" value={o.gpu.d7_s} hint={`${o.gpu.month_s} this month`} />
      <Stat label="Est. cost this month" value={usd(o.estimate.total_usd)} hint={o.estimate.uses_defaults ? "estimate, uses defaults" : "estimate"} />
      <Stat label="Spark worker" value={!w.ever ? "Never connected" : w.online ? (w.secure ? "Online" : "Insecure") : "Offline"}
        tone={!w.ever ? "neutral" : w.online && w.secure ? "good" : "bad"}
        hint={w.ever ? `last heartbeat ${ago(w.age_s)} ago · ${w.kinds_online.length ? w.kinds_online.join(", ") : "no kinds online"}` : "no heartbeat stored"} />
    </div>
  );
}

export function PopularityPanel({ o }: { o: Ops }) {
  const max = Math.max(0, ...o.requests.flatMap((r) => r.per_day));
  const any = o.requests.some((r) => r.total > 0);
  return (
    <Card title="Service popularity (requests per day, 14 days)">
      <p className="muted small">A request = a job sent to the Spark (any outcome) or a request refused at the door (allowance or input filter). Opening a menu never counts.</p>
      {!any ? <Empty>No requests yet.</Empty> : (
        <table className="table" aria-label="Requests per service">
          <thead><tr><th>Service</th><th>{o.days[0]} → today</th><th>Today</th><th>14 days</th><th>Refused</th></tr></thead>
          <tbody>{o.requests.map((r) => (
            <tr key={r.service}><td>{r.name}</td><td><DayBars values={r.per_day} days={o.days} max={max} label={`${r.name} requests per day`} /></td>
              <td>{r.today}</td><td>{r.total}</td><td>{r.refused}</td></tr>
          ))}</tbody>
        </table>
      )}
    </Card>
  );
}

export function QueuePanel({ o, workerOnline }: { o: Ops; workerOnline: boolean }) {
  const q = o.queue;
  return (
    <Card title="Queued and running" actions={<Badge tone={q.queued + q.running === 0 ? "neutral" : workerOnline ? "info" : "bad"}>{q.queued} queued · {q.running} running</Badge>}>
      {q.jobs.length === 0 ? <Empty>Nothing waiting: the queue is empty.</Empty> : <>
        {!workerOnline && q.queued > 0 && <p className="tone-bad small">The worker is offline: queued jobs expire after 5 minutes and the person is told.</p>}
        <table className="table" aria-label="Open jobs">
          <thead><tr><th>Job</th><th>Service</th><th>Status</th><th>Age</th><th>Running for</th><th>Attempt</th><th>Worker</th></tr></thead>
          <tbody>{q.jobs.map((j) => (
            <tr key={j.id}><td><code>{j.id}</code></td><td>{j.service}</td><td>{j.status === "leased" ? "running" : j.status}</td><td>{ago(j.age_s)}</td>
              <td>{j.running_s == null ? "—" : ago(j.running_s)}</td><td>{j.attempts}</td><td>{j.worker_id || "—"}</td></tr>
          ))}</tbody>
        </table>
      </>}
    </Card>
  );
}

const ERROR_WORDS: Record<string, string> = { no_worker: "no worker claimed it in 5 min", timeout: "lease lost twice / timed out", unsafe: "refused by the worker's safety check",
  model_error: "model error", not_found: "not found (e.g. unknown ticker)", unavailable: "handed back 3 times (owner priority on the Spark)",
  gpu_busy: "GPU busy", too_long: "document too long", unsupported_format: "file format not readable", empty_doc: "no text in the document",
  bad_file: "the worker's file was not a valid picture / audio" };

export function FailuresPanel({ o }: { o: Ops }) {
  const f = o.failures;
  const ended = f.done + f.failed + f.expired;
  const canceled = f.canceled ?? 0;
  return (
    <Card title={`Failures (${f.days} days)`} actions={<Badge tone={f.rate == null ? "neutral" : f.rate > 0.2 ? "bad" : f.rate > 0.05 ? "warn" : "good"}>{pct(f.rate)} failure rate</Badge>}>
      {ended === 0 ? <Empty>No finished jobs yet, so no failure rate.</Empty> : <>
        <p className="small">{f.done} done · {f.failed} failed · {f.expired} expired{Object.entries(f.other).map(([k, v]) => ` · ${v} ${k}`).join("")}.
          Rate = (failed + expired) ÷ (done + failed + expired).</p>
        <p className="small">{canceled} cancelled by the customer while queued (not failures, not in the rate).</p>
        {f.reasons.length === 0 ? <Empty>No failures in {f.days} days.</Empty> : (
          <table className="table" aria-label="Failure reasons">
            <thead><tr><th>Service</th><th>Reason</th><th>Count</th></tr></thead>
            <tbody>{f.reasons.map((r) => <tr key={`${r.service}-${r.status}-${r.error}`}><td>{r.service}</td><td><code>{r.error}</code> {ERROR_WORDS[r.error] ?? r.status}</td><td>{r.count}</td></tr>)}</tbody>
          </table>
        )}
      </>}
      {f.recent.length > 0 && <>
        <h4>Latest failures</h4>
        <ul className="small" aria-label="Latest failures">{f.recent.map((r, i) => <li key={i}>{formatTime(r.at)} · {r.service} · <code>{r.error}</code> · attempt {r.attempts}{r.worker_id ? ` · ${r.worker_id}` : ""}</li>)}</ul>
      </>}
    </Card>
  );
}

export function GpuPanel({ o }: { o: Ops }) {
  const g = o.gpu;
  const t = o.timings;
  return (
    <Card title="Processing time and GPU">
      <p className="muted small">Times from finished jobs in the last 7 days. GPU seconds and memory are only what the worker reported.</p>
      <div className="stats">
        <Stat label="Run time p50 · p95" value={t.run_p50_ms == null ? "—" : `${secs(t.run_p50_ms)} · ${secs(t.run_p95_ms)}`} hint="on the Spark" />
        <Stat label="End to end p50 · p95" value={t.total_p50_ms == null ? "—" : `${secs(t.total_p50_ms)} · ${secs(t.total_p95_ms)}`} hint="request → result" />
        <Stat label="GPU seconds" value={g.today_s} hint={`today · ${g.d7_s} in 7 d · ${g.month_s} this month`} />
        <Stat label="GPU memory now" value={g.mem_used_mb == null ? "not reported" : `${mb(g.mem_used_mb)}${g.mem_total_mb ? ` of ${mb(g.mem_total_mb)}` : ""}`}
          hint={g.name ? `${g.name}${g.util_pct != null ? ` · ${g.util_pct}% busy` : ""} · whole GPU (your private Vortex work too)` : "from the last heartbeat"} />
        <Stat label="Peak GPU memory" value={g.mem_peak_today_mb == null ? "not reported" : mb(g.mem_peak_today_mb)} hint={`today · 7 days: ${mb(g.mem_peak_7d_mb)}`} />
      </div>
      {g.per_day.some((v) => v > 0) && <div style={{ marginTop: 12 }}><span className="muted small">GPU seconds per day</span>
        <DayBars values={g.per_day} days={o.days} max={Math.max(...g.per_day)} label="GPU seconds per day" unit=" s" /></div>}
      {g.jobs_not_reported > 0 && <p className="small tone-warn">{g.jobs_not_reported} finished job(s) this month came back without GPU seconds (not reported).</p>}
    </Card>
  );
}

export function CostPanel({ o }: { o: Ops }) {
  const e = o.estimate;
  const inp = (k: string, unit: string) => { const x = e.inputs[k]; return x ? `${x.value}${unit}${x.default ? " (default)" : ""}` : "—"; };
  return (
    <Card title={`Estimated operating cost (${e.month})`} actions={<Badge tone={e.uses_defaults ? "warn" : "info"}>{e.uses_defaults ? "estimate · uses defaults" : "estimate"}</Badge>}>
      <p className="muted small">An estimate, not a bill: electricity from the worker's GPU-seconds plus fixed monthly costs. Inputs: load {inp("spark_load_watts", " W")},
        idle {inp("spark_idle_watts", " W")}, {inp("usd_per_kwh", " $/kWh")}. Change them in Settings below.</p>
      <table className="table" aria-label="Cost estimate">
        <thead><tr><th>Line</th><th>How</th><th>$</th></tr></thead>
        <tbody>
          {e.lines.map((l) => (
            <tr key={l.key}><td>{l.label}{l.default ? <> <Badge tone="warn">default</Badge></> : null}</td>
              <td className="small">{l.formula}{l.items && l.items.length > 0 ? ` (${l.items.map((i) => `${i.name} $${i.usd}`).join(", ")})` : ""}</td>
              <td>{usd(l.usd, l.key === "gpu" ? 4 : 2)}</td></tr>
          ))}
          <tr><td><b>Total this month</b></td><td className="small">GPU work so far + full-month fixed costs</td><td><b>{usd(e.total_usd)}</b></td></tr>
        </tbody>
      </table>
      <p className="small">Electricity per finished job this month: {e.gpu_usd_per_job == null ? "— (no finished jobs yet)" : usd(e.gpu_usd_per_job, 5)}</p>
    </Card>
  );
}

export function VpnUsagePanel({ o }: { o: Ops }) {
  const v = o.vpn;
  const share = v.allowance_gb > 0 && v.accounts_with_traffic > 0 ? v.month_gb / (v.allowance_gb * v.accounts_with_traffic) : null;
  return (
    <Card title="Vortex VPN usage">
      <div className="stats">
        <Stat label="Registered" value={v.registered} hint="member VPN accounts" />
        <Stat label="Active (real traffic)" value={v.active.d1} hint={`today · ${v.active.d7} in 7 d · ${v.active.d30} in 30 d`} />
        <Stat label="Connected now" value={v.connected_now} />
        <Stat label={`Data ${v.month}`} value={`${v.month_gb} GB`} hint={`${v.accounts_with_traffic} account(s) used data`} />
        <Stat label="Allowance" value={`${v.allowance_gb} GB a month`} tone={v.cap_set ? "neutral" : "warn"} hint={v.cap_set ? "cap set in Admin › Vortex VPN" : "the bot's 50 GB; no cap set in Admin › Vortex VPN"} />
      </div>
      {v.accounts_with_traffic === 0 ? <Empty>No VPN data used this month yet.</Empty> : (
        <p className="small">Median {v.median_gb} GB per account · top {v.top_gb.map((g) => `${g} GB`).join(", ")} · {v.over_80pct} at 80%+ of the allowance · {v.at_allowance} at the allowance
          {share != null ? ` · ${(share * 100).toFixed(1)}% of the active accounts' allowance used` : ""}</p>
      )}
    </Card>
  );
}

const MODE: Record<KiwiSettings["mode"], string> = { off: "Off", preview: "Preview: you and VPN testers", live: "Live" };
const COSTS: [string, string][] = [["gpu_usd_per_hour", "$ per GPU-hour"], ["usd_per_mtok_in", "$ per million tokens in"],
  ["usd_per_mtok_out", "$ per million tokens out"], ["vpn_server_usd_month", "VPN servers $ a month"], ["vpn_included_tb", "VPN TB included"],
  ["spark_load_watts", "Spark watts under load"], ["spark_idle_watts", "Spark idle watts"], ["usd_per_kwh", "$ per kWh"]];
/** What the estimate uses while a field is empty (backend admin.ESTIMATE_DEFAULTS); shown as the field's placeholder. */
const COST_DEFAULTS: Record<string, string> = { spark_load_watts: "default 200", spark_idle_watts: "default 40", usd_per_kwh: "default 0.15",
  vpn_server_usd_month: "default: Finance / Hetzner prices" };
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

/** "posts → clicks → sign-ups → first use" for one promo slot. */
export function funnelText(f: KiwiReport["promo"]["funnel"][number]): string {
  return `${f.posts} posts → ${f.clicks} clicks → ${f.registered} sign-ups → ${f.first_use} first use`;
}

export const slotName = (slot: string): string => (slot === "vpn" ? BRAND.vpn : slot === "ai" ? BRAND.ai : "Explore Vortex AI Services");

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
      <p className="muted small">Vortex VPN's is its monthly cap in Admin › Vortex VPN. Plus and Pro are defined but not active; nothing is sold.</p>
      <table className="table">
        <thead><tr><th>Service</th><th>Limit</th><th>Per</th><th /></tr></thead>
        <tbody>
          {Object.entries(member).map(([svc, a]) => (
            <AllowanceRow key={svc} svc={svc} a={a} onSave={(v) => save({ allowances: { member: { [svc]: v } } }, `${svc}: ${v.limit} a ${v.period}`)} />
          ))}
        </tbody>
      </table>
      <h4>Costs</h4>
      <p className="muted small">$ per GPU-hour and token prices price each job (empty = not priced, nothing is guessed). Watts and $ per kWh feed the
        operating-cost estimate; while empty it uses the defaults shown and says so.</p>
      <CostForm costs={s.costs} onSave={(c) => save({ costs: c }, "Costs saved")} />
      {Object.keys(s.launch ?? {}).length > 0 && <>
        <h4>Opening by themselves</h4>
        <p className="muted small">Each service you approved (KIWI_LAUNCH) opens once a real request to your own Telegram was answered.</p>
        <ul aria-label="Launch progress">{Object.entries(s.launch ?? {}).map(([k, v]) => <li key={k}>{k}: <b>{v.stage}</b>{v.detail ? ` · ${v.detail}` : ""}</li>)}</ul>
      </>}
      {s.prices && <PriceForm prices={s.prices} names={Object.fromEntries(Object.entries(s.tiers).map(([k, t]) => [k, t.name]))}
        onSave={(p) => save({ prices: p }, "Prices saved")} />}
      {s.promo_every_days != null && <label className="field"><span>Promotion in the group</span>
        <select aria-label="Promotion frequency" value={s.promo_every_days} onChange={(e) => save({ promo_every_days: Number(e.target.value) }, "Promotion saved")}>
          {[...new Set([1, 2, 3, 7, 0, s.promo_every_days])].map((n) => <option key={n} value={n}>{n === 0 ? "Paused" : n === 1 ? "Every 24 hours" : `Every ${n} days`}</option>)}
        </select></label>}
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

function PriceForm({ prices, names, onSave }: { prices: Record<string, number | null>; names: Record<string, string>; onSave: (p: Record<string, number | null>) => void }) {
  const keys = Object.keys(prices);
  const [v, setV] = useState<Record<string, string>>(Object.fromEntries(keys.map((k) => [k, prices[k] == null ? "" : String(prices[k])])));
  return (
    <form onSubmit={(e) => { e.preventDefault(); onSave(Object.fromEntries(keys.map((k) => [k, v[k].trim() === "" ? null : Number(v[k])]))); }}>
      <h4>Planned prices</h4>
      <p className="muted small">For planning only: nobody is charged and members don't see these.</p>
      {keys.map((k) => (
        <label key={k} className="field"><span>{names[k] ?? k} $ a month</span>
          <input aria-label={`${k} price`} inputMode="decimal" value={v[k]} placeholder="not set" onChange={(e) => setV({ ...v, [k]: e.target.value })} />
        </label>
      ))}
      <button type="submit">Save prices</button>
    </form>
  );
}

function CostForm({ costs, onSave }: { costs: Record<string, number | null>; onSave: (c: Record<string, number | null>) => void }) {
  const [v, setV] = useState<Record<string, string>>(Object.fromEntries(COSTS.map(([k]) => [k, costs[k] == null ? "" : String(costs[k])])));
  return (
    <form onSubmit={(e) => { e.preventDefault(); onSave(Object.fromEntries(COSTS.map(([k]) => [k, v[k].trim() === "" ? null : Number(v[k])]))); }}>
      {COSTS.map(([k, label]) => (
        <label key={k} className="field"><span>{label}</span>
          <input aria-label={label} inputMode="decimal" value={v[k]} placeholder={COST_DEFAULTS[k] ?? "not set"} onChange={(e) => setV({ ...v, [k]: e.target.value })} />
        </label>
      ))}
      <button type="submit">Save costs</button>
    </form>
  );
}

/** Send a test request (owner 2026-12-18): a real request as you, through the queue and the Spark worker, answered in your own
 * Telegram chat and counted below like any member's (backend flows.owner_test). */
const TEST_SAMPLE: Record<string, string> = {
  ai: "Explain what a bond yield curve inversion is, in a few short paragraphs.",
  sec: "NVDA",
  docs: "Meeting notes, 12 March. Attendees: Ana, Ben. Decision: launch the newsletter in April. Action: Ben drafts the first issue by 1 April. Risk: the designer is away until 25 March.",
  stocks: "AAPL",
  audio: "Good morning! Here's a quick reminder: the team call starts at ten.",
  images: "A lighthouse at dawn, watercolour",
  transcribe: "(a short clip is sent)",
  research: "What does research say about coffee and sleep?",
  video: "A red fox walking through fresh snow in a pine forest",
};
const TEST_NAME: Record<string, string> = { ai: "AI Assistant", sec: "Company Research", docs: "Documents", stocks: "Stock Analysis", audio: "Audio", images: "Images", transcribe: "Transcribe", research: "Deep Research", video: "Video" };

export function TestRequestCard({ statuses, onSent }: { statuses: Record<string, string>; onSent: () => void }) {
  const [svc, setSvc] = useState("ai");
  const [text, setText] = useState(TEST_SAMPLE.ai);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const open = statuses[svc] === "preview" || statuses[svc] === "available";
  const send = async () => {
    setBusy(true); setErr(null); setMsg(null);
    try {
      const r = await request<{ queued: boolean; detail: string }>("/kiwi/admin/test", { method: "POST", body: JSON.stringify({ service: svc, text }) });
      setMsg(r.detail);
      onSent();
    } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  return (
    <Card title="Send a test request">
      <p className="muted small">A real request as you: it goes through the queue and the Spark worker, the answer arrives in your Telegram chat with the bot, and it is counted here like any member's.</p>
      <ApiErrorBanner error={err} />
      <div className="stack">
        <label>Service{" "}
          <select value={svc} onChange={(e) => { setSvc(e.target.value); setText(TEST_SAMPLE[e.target.value]); setMsg(null); }}>
            {Object.keys(TEST_NAME).map((k) => <option key={k} value={k}>{TEST_NAME[k]}{statuses[k] === "preview" || statuses[k] === "available" ? "" : " (closed)"}</option>)}
          </select>
        </label>
        <label>{svc === "sec" || svc === "stocks" ? "Ticker or company" : svc === "docs" ? "Document text (sent as a .txt file)" : svc === "audio" ? "Text to read aloud" : svc === "images" || svc === "video" ? "Description" : svc === "transcribe" ? "A short recorded clip is sent; nothing to write" : "Question"}
          <textarea rows={svc === "sec" || svc === "stocks" ? 1 : 4} value={text} onChange={(e) => setText(e.target.value)} maxLength={20000} />
        </label>
        <div>
          <button type="button" disabled={busy || !open || !text.trim()} onClick={send} title={open ? undefined : "Set it to Preview first"}>
            {busy ? "Sending…" : "Send to my Telegram"}
          </button>
          {msg && <span className="small" style={{ marginLeft: 12 }}>{msg}</span>}
        </div>
      </div>
    </Card>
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
      <PageHeader title={BRAND.services} subtitle="One Telegram account for every Vortex AI service: real sign-ups, genuine use, costs and the daily promo." />
      {r.failure ? <ApiErrorBanner error={r.failure} /> : null}
      {!d && !r.failure ? <Loading /> : null}
      {d && <>
        <Card title="Overview" actions={<Badge tone={d.settings.mode === "live" ? "good" : d.settings.mode === "preview" ? "warn" : "neutral"}>{MODE[d.settings.mode]}</Badge>}>
          <p className="muted small">Active = people who got a finished result from a service or really used Vortex VPN (traffic) that day. Opening a menu never counts.</p>
          {d.ops ? <AtAGlance d={d} o={d.ops} /> : (
            <div className="stats">
              <Stat label="Registered" value={d.registered.total} hint={`${d.registered.in_group} in the group`} />
              <Stat label="Active today" value={d.active.dau} tone={d.active.dau > 0 ? "good" : "neutral"} />
              <Stat label="Active 7 days" value={d.active.wau} />
              <Stat label="Active 30 days" value={d.active.mau} />
            </div>
          )}
          <p className="small" style={{ marginTop: 12 }}>Sign-ups and active people per day (14 days) · Vortex AI Plus interest: {d.promo.plus_interest}</p>
          {d.registered.per_day.some((x) => x.new > 0 || x.active > 0) ? (
            <table className="table" aria-label="New per day">
              <tbody>
                <tr><td>New</td><td><DayBars values={d.registered.per_day.map((x) => x.new)} days={d.registered.per_day.map((x) => x.day)}
                  max={Math.max(...d.registered.per_day.map((x) => Math.max(x.new, x.active)))} label="New registrations per day" /></td>
                  <td>{d.registered.per_day.reduce((a, x) => a + x.new, 0)}</td></tr>
                <tr><td>Active</td><td><DayBars values={d.registered.per_day.map((x) => x.active)} days={d.registered.per_day.map((x) => x.day)}
                  max={Math.max(...d.registered.per_day.map((x) => Math.max(x.new, x.active)))} label="Active people per day" /></td>
                  <td>{d.registered.per_day[d.registered.per_day.length - 1]?.active ?? 0} today</td></tr>
              </tbody>
            </table>
          ) : <Empty>No sign-ups or use in the last 14 days.</Empty>}
        </Card>
        {d.ops && <>
          <PopularityPanel o={d.ops} />
          <div className="grid-2">
            <QueuePanel o={d.ops} workerOnline={d.worker.online} />
            <FailuresPanel o={d.ops} />
          </div>
          <GpuPanel o={d.ops} />
        </>}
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
                      {st === "soon" && (d.settings.ai_services ?? AI_FALLBACK).includes(s.service) && d.settings.handlers.includes(s.service) &&
                        <button type="button" onClick={() => setStatus(s.service, "preview")}>Preview</button>}
                      {st === "preview" && <button type="button" onClick={() => makePublic(s.service, s.name)}>Make public</button>}
                      {st === "soon" && !((d.settings.ai_services ?? AI_FALLBACK).includes(s.service) && d.settings.handlers.includes(s.service)) &&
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
        <TestRequestCard statuses={d.settings.statuses} onSent={r.reload} />
        <JobsPanel jobs={d.jobs} />
        {d.ops && <div className="grid-2">
          <CostPanel o={d.ops} />
          <VpnUsagePanel o={d.ops} />
        </div>}
        <Card title="Priced job cost (your $ per GPU-hour)">
          {d.cost.has_data
            ? <>
                <p>GPU seconds (14 days): {d.cost.gpu_seconds_14d}</p>
                <table className="table"><tbody>{d.cost.days.map((x) => <tr key={String(x.day)}><td>{String(x.day)}</td><td>{Object.entries(x).filter(([k]) => k !== "day").map(([k, v]) => `${k} $${v}`).join(" · ")}</td></tr>)}</tbody></table>
              </>
            : <Empty>No data yet: no AI job has run.</Empty>}
        </Card>
        <Card title="Daily promo">
          <ul>{d.promo.funnel.map((f) => <li key={f.slot}><b>{slotName(f.slot)}</b>: {funnelText(f)}</li>)}</ul>
          <h4>Posts that went out</h4>
          {d.promo.posts?.length
            ? <table className="table"><thead><tr><th>Posted (UTC)</th><th>About</th><th>Opened within 24 h</th><th>New accounts within 24 h</th></tr></thead>
                <tbody>{d.promo.posts.map((p) => <tr key={p.at}><td>{p.at.slice(0, 16).replace("T", " ")}</td><td>{slotName(p.slot)}</td><td>{p.opened}</td><td>{p.activated}</td></tr>)}</tbody></table>
            : <Empty>No promotion has gone out yet.</Empty>}
          <p className="muted small">People, not taps. You, testers and review accounts are left out.</p>
        </Card>
        <Card title="Vortex AI customer channel">
          <p>Customer token: {d.vortex.customer_token_set ? "set" : "not set"} · worker {d.vortex.customer_online ? "online" : "not seen"} ·
            your private Vortex {d.vortex.public_on_owner_token ? "also takes public jobs (transition)" : "takes only your own jobs"}</p>
        </Card>
        <Settings s={d.settings} onSaved={r.reload} />
      </>}
    </div>
  );
}

/** The worker's measured resources (contract v1.1). Unmeasured readings stay "not reported"; an old worker sends none. */
export function resourcesLine(r?: Record<string, string | number | boolean | null>): string {
  if (!r || Object.keys(r).length === 0) return "not reported";
  const state = r.state === "paused" ? `paused (${r.paused_reason ?? "owner priority"})` : r.state === "heavy_held" ? "heavy jobs held" : String(r.state ?? "ok");
  const mem = typeof r.mem_available_mb === "number" ? `${(r.mem_available_mb / 1024).toFixed(1)} GB free` : "free memory not reported";
  return `${state} · ${mem}`;
}
