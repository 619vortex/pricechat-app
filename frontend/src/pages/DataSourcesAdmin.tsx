import { useMemo, useState } from "react";
import { request } from "../api/client";
import { useApi } from "../api/useApi";
import { Advanced, ApiErrorBanner, Badge, Card, Empty, Field, Loading, PageHeader, Stat, Tabs, formatTime, ms, relativeTime, type Tone } from "../components/ui";

/* Admin › Data Sources (2026-12-17): the unified data-source and licensing layer (backend app/datasources, routes /api/admin/datasources).
   One registry for every source: the code registries (Growth sources, News Desk feeds, primary collectors) plus APIs added here.
   Real data only: health is what the layer measured, series are what Market Memory holds; nothing here publishes. */

export type LicenceClass = "cleared" | "commercial_ok_unconfirmed" | "non_commercial" | "licence_needed" | "unknown";
export type HealthState = "ok" | "warn" | "error" | "unknown";
export type SourceSummary = {
  key: string; name: string; kind: string; builtin: boolean; enabled: boolean; terms: string; licence_class: LicenceClass; owner_confirmed: boolean;
  health: { state: HealthState; last_success_at: string | null; last_error: string | null; error_streak: number; p50_ms: number | null; rate_limited: boolean };
  series_count: number; used_by: string[]; auth_type: string; endpoints: number; collectors: string[];
};
export type ListResponse = { sources: SourceSummary[]; kinds: string[]; licence_classes: LicenceClass[]; env_confirmed: string[]; tools: number };
type Decision = { ok: boolean; reason: string; licence_class: string };
export type ToolRow = { name: string; description: string; source_key: string; licence_class: string; available: boolean; why_not: string | null;
  parameters: { properties: Record<string, { type?: string; description?: string; enum?: unknown[] }>; required: string[] } };
export type Endpoint = { name: string; path: string; format: string; rows: string; fields: Record<string, string>; series: string; tool: boolean;
  description: string; params: { name: string; type: string; required: boolean; in: string }[]; collect?: Record<string, unknown>[] };
export type Detail = SourceSummary & {
  base_url: string; terms_url: string; attribution: string; schedule_seconds: number; rate_limit_per_min: number; internal_use: boolean;
  endpoints_detail: Endpoint[];
  auth: { type: string; param: string; secret_name: string; field?: string; configured: boolean | null; source: string | null; saved_at: string | null; env_name?: string | null };
  health_detail: { state: HealthState; last_success_at?: string | null; last_error?: string | null; last_error_at?: string | null; error_streak?: number;
    calls?: number; errors?: number; p50_ms?: number | null; rate_limited: boolean; rate_limit?: { last_429_at?: string; retry_after_s?: number | null; until?: string };
    recent?: { at: string; ok: boolean; status: number | null; ms: number | null }[];
    feeds?: { url: string; items?: number; newest?: string | null; problem?: string | null; fails?: number; last_ok?: string | null }[]; measured_by?: string };
  licence: { terms: string; licence_class: LicenceClass; note: string; terms_url: string; attribution: string; publish_rule: string; owner_confirmed: boolean;
    confirmed_by: string | null; confirmed_at: string | null; env_confirmed: boolean; uses: Record<string, Decision> };
  series: { key: string; points: number; first_day: string | null; last_day: string | null }[];
  tools: ToolRow[]; meta: Record<string, unknown>; last_test: { at: string; ok: boolean; rows: number; error: string | null } | null; test_available: boolean;
};
export type Probe = { ok: boolean; status: number | null; ms: number | null; url: string; rows_count: number; sample: Record<string, unknown>[]; error: string | null;
  tool?: string; endpoint?: string };
export type Inspect = Probe & { detected: { fields: string[]; date_fields: string[]; numeric_fields: string[]; suggested: { date: string; value: string } | null };
  series_preview: { key: string; points: number; first_day: string | null; last_day: string | null; last_value: number | null }[];
  stored_series: { key: string; points: number; first_day: string | null; last_day: string | null }[] };

export const LICENCE_LABEL: Record<LicenceClass, string> = {
  cleared: "cleared", commercial_ok_unconfirmed: "commercial OK · unconfirmed", non_commercial: "non-commercial", licence_needed: "licence needed", unknown: "unknown",
};
const LICENCE_TONE: Record<LicenceClass, Tone> = { cleared: "good", commercial_ok_unconfirmed: "warn", non_commercial: "bad", licence_needed: "bad", unknown: "neutral" };
const HEALTH_TONE: Record<HealthState, Tone> = { ok: "good", warn: "warn", error: "bad", unknown: "neutral" };
const HEALTH_LABEL: Record<HealthState, string> = { ok: "healthy", warn: "errors or rate-limited", error: "failing", unknown: "no requests yet" };

export function LicenceBadge({ c }: { c: LicenceClass }) {
  return <Badge tone={LICENCE_TONE[c]}>{LICENCE_LABEL[c]}</Badge>;
}

export function HealthDot({ h }: { h: { state: HealthState; rate_limited?: boolean } }) {
  const label = h.rate_limited ? "rate-limited" : HEALTH_LABEL[h.state];
  return <span className={`tone-${HEALTH_TONE[h.state]}`} role="img" aria-label={`health: ${label}`} title={label}>●</span>;
}

export type Filters = { kind: string; licence: string; enabled: string; health: string; q: string };

/** The rows that pass the list's filters (pure, so it is tested on its own). */
export function filterSources(rows: SourceSummary[], f: Filters): SourceSummary[] {
  const q = f.q.trim().toLowerCase();
  return rows.filter((s) => (f.kind === "all" || s.kind === f.kind) && (f.licence === "all" || s.licence_class === f.licence)
    && (f.enabled === "all" || (f.enabled === "on") === s.enabled) && (f.health === "all" || s.health.state === f.health)
    && (!q || s.name.toLowerCase().includes(q) || s.key.includes(q) || s.used_by.some((u) => u.toLowerCase().includes(q))));
}

function Sample({ rows }: { rows: Record<string, unknown>[] }) {
  if (!rows.length) return <Empty>No rows in the sample.</Empty>;
  const cols = Array.from(new Set(rows.flatMap((r) => Object.keys(r)))).slice(0, 12);
  return (
    <table className="table" aria-label="Sample rows">
      <thead><tr>{cols.map((c) => <th key={c}>{c}</th>)}</tr></thead>
      <tbody>{rows.slice(0, 20).map((r, i) => <tr key={i}>{cols.map((c) => <td key={c}>{cell(r[c])}</td>)}</tr>)}</tbody>
    </table>
  );
}

function cell(v: unknown): string {
  if (v == null) return "—";
  if (typeof v === "object") return JSON.stringify(v).slice(0, 120);
  return String(v).slice(0, 160);
}

function ProbeView({ p }: { p: Probe }) {
  return (
    <div className="stack">
      <p>
        <Badge tone={p.ok ? "good" : "bad"}>{p.ok ? "pass" : "fail"}</Badge>{" "}
        {p.status != null ? `HTTP ${p.status}` : "no answer"} · {ms(p.ms)} · {p.rows_count} rows{p.tool ? ` · via ${p.tool}` : ""}{p.endpoint ? ` · ${p.endpoint}` : ""}
      </p>
      {p.url && <p className="muted small">Request: <code>{p.url}</code></p>}
      {p.error && <p className="tone-bad">{p.error}</p>}
      <Sample rows={p.sample} />
    </div>
  );
}

type TabKey = "auth" | "endpoints" | "inspect" | "test" | "health" | "series" | "licence";
const TABS: { key: TabKey; label: string }[] = [
  { key: "auth", label: "Auth" }, { key: "endpoints", label: "Endpoints" }, { key: "inspect", label: "Inspect" }, { key: "test", label: "Test" },
  { key: "health", label: "Health" }, { key: "series", label: "Series" }, { key: "licence", label: "Licence" },
];

function AuthTab({ d, onSaved }: { d: Detail; onSaved: () => void }) {
  const [value, setValue] = useState("");
  const [err, setErr] = useState<unknown>(null);
  const a = d.auth;
  if (a.type === "none") return <Empty>This source needs no key.</Empty>;
  const save = async () => {
    setErr(null);
    try {
      await request(`/admin/datasources/${encodeURIComponent(d.key)}/credential`, { method: "PUT", body: JSON.stringify({ field: a.field ?? "api_key", value }) });
      setValue("");
      onSaved();
    } catch (e) { setErr(e); }
  };
  const remove = async () => {
    setErr(null);
    try { await request(`/admin/datasources/${encodeURIComponent(d.key)}/credential`, { method: "DELETE" }); onSaved(); } catch (e) { setErr(e); }
  };
  return (
    <div className="stack">
      <ApiErrorBanner error={err} />
      <p>Sent as {a.type === "header" ? <>header <code>{a.param}</code></> : a.type === "query" ? <>query parameter <code>{a.param}</code></> : <>request body field <code>{a.param}</code></>}.
        Stored encrypted as <code>{a.secret_name}</code>; the value is never shown again.</p>
      <p>Key: {a.configured ? <Badge tone="good">{a.source === "dashboard" ? `saved here ${formatTime(a.saved_at)}` : `from ${a.env_name ?? "the server environment"}`}</Badge>
        : <Badge tone="warn">missing</Badge>}{a.env_name ? <span className="muted small"> · server variable {a.env_name} is the fallback</span> : null}</p>
      <Field label="New key">
        <input className="input" type="password" autoComplete="off" aria-label="API key" value={value} onChange={(e) => setValue(e.target.value)} />
      </Field>
      <div className="row">
        <button type="button" disabled={!value.trim()} onClick={save}>Save key</button>{" "}
        {a.source === "dashboard" && <button type="button" onClick={remove}>Remove saved key</button>}
      </div>
    </div>
  );
}

function EndpointsTab({ d, onSaved }: { d: Detail; onSaved: () => void }) {
  const [text, setText] = useState(JSON.stringify(d.endpoints_detail, null, 2));
  const [err, setErr] = useState<unknown>(null);
  const save = async () => {
    setErr(null);
    try {
      await request(`/admin/datasources/${encodeURIComponent(d.key)}`, { method: "PUT", body: JSON.stringify({ endpoints: JSON.parse(text) }) });
      onSaved();
    } catch (e) { setErr(e instanceof SyntaxError ? new Error("The endpoints are not valid JSON") : e); }
  };
  return (
    <div className="stack">
      <p className="muted small">Base URL: <code>{d.base_url || "—"}</code>{d.collectors.length ? ` · code collectors: ${d.collectors.join(", ")}` : ""}</p>
      <h3>Investigator tools</h3>
      {d.tools.length ? (
        <table className="table" aria-label="Tools">
          <thead><tr><th>Tool</th><th>Parameters</th><th>Licence</th><th>Available</th></tr></thead>
          <tbody>{d.tools.map((t) => (
            <tr key={t.name}>
              <td><code>{t.name}</code><div className="muted small">{t.description}</div></td>
              <td className="small">{Object.keys(t.parameters.properties).map((p) => t.parameters.required.includes(p) ? `${p}*` : p).join(", ") || "—"}</td>
              <td><LicenceBadge c={t.licence_class as LicenceClass} /></td>
              <td>{t.available ? <Badge tone="good">yes</Badge> : <span className="tone-warn small">{t.why_not}</span>}</td>
            </tr>))}
          </tbody>
        </table>
      ) : <Empty>No investigator tool reads this source.</Empty>}
      {!d.builtin && <>
        <h3>Endpoints (declarative)</h3>
        <ApiErrorBanner error={err} />
        <textarea className="input textarea" rows={12} aria-label="Endpoints JSON" value={text} onChange={(e) => setText(e.target.value)} />
        <p className="muted small">Saving a changed request disables the source until its test passes again.</p>
        <div><button type="button" onClick={save}>Save endpoints</button></div>
      </>}
    </div>
  );
}

function ProbeTab({ d, kind, onDone }: { d: Detail; kind: "test" | "inspect"; onDone: () => void }) {
  const [res, setRes] = useState<Inspect | Probe | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const run = async () => {
    setBusy(true); setErr(null);
    try {
      setRes(await request<Inspect | Probe>(`/admin/datasources/${encodeURIComponent(d.key)}/${kind}`, { method: "POST", body: JSON.stringify({}) }, 60_000));
      onDone();
    } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const ins = res && "detected" in res ? (res as Inspect) : null;
  return (
    <div className="stack">
      <p className="muted small">{kind === "test" ? "Calls one endpoint and parses it. Nothing is stored." : "Fetches one sample, detects its fields and series, and lists what Market Memory already holds."}
        {" "}Sources whose terms forbid any use are never called.</p>
      {d.last_test && kind === "test" && <p className="small">Last test {relativeTime(d.last_test.at)}: <Badge tone={d.last_test.ok ? "good" : "bad"}>{d.last_test.ok ? "pass" : "fail"}</Badge> {d.last_test.rows} rows{d.last_test.error ? ` · ${d.last_test.error}` : ""}</p>}
      <div><button type="button" disabled={busy || !d.test_available} onClick={run}>{busy ? "Working…" : kind === "test" ? "Run test" : "Fetch a sample"}</button>
        {!d.test_available && <span className="muted small"> No test request is defined for this source.</span>}</div>
      <ApiErrorBanner error={err} />
      {res && <ProbeView p={res} />}
      {ins && <>
        <h3>Detected</h3>
        <p className="small">Fields: {ins.detected.fields.join(", ") || "—"} · dates: {ins.detected.date_fields.join(", ") || "none"} · numbers: {ins.detected.numeric_fields.join(", ") || "none"}
          {ins.detected.suggested ? ` · suggested mapping: date = ${ins.detected.suggested.date}, value = ${ins.detected.suggested.value}` : ""}</p>
        {ins.series_preview.length > 0 && <table className="table" aria-label="Series preview"><thead><tr><th>Series</th><th>Points</th><th>From</th><th>To</th><th>Last</th></tr></thead>
          <tbody>{ins.series_preview.map((s) => <tr key={s.key}><td><code>{s.key}</code></td><td>{s.points}</td><td>{s.first_day ?? "—"}</td><td>{s.last_day ?? "—"}</td><td>{s.last_value ?? "—"}</td></tr>)}</tbody></table>}
      </>}
    </div>
  );
}

function HealthTab({ d }: { d: Detail }) {
  const h = d.health_detail;
  return (
    <div className="stack">
      <div className="stats">
        <Stat label="State" value={<><HealthDot h={h} /> {HEALTH_LABEL[h.state]}</>} />
        <Stat label="Last success" value={relativeTime(h.last_success_at)} />
        <Stat label="Error streak" value={h.error_streak ?? 0} tone={(h.error_streak ?? 0) > 0 ? "warn" : "neutral"} />
        <Stat label="Median latency" value={ms(h.p50_ms)} hint={h.calls != null ? `${h.calls} requests · ${h.errors ?? 0} errors` : undefined} />
      </div>
      {h.measured_by && <p className="muted small">Measured by the {h.measured_by}.</p>}
      {h.last_error && <p>Last error{h.last_error_at ? ` (${formatTime(h.last_error_at)})` : ""}: <span className="tone-bad">{h.last_error}</span></p>}
      {h.rate_limited ? <p className="tone-warn">Rate-limited until {formatTime(h.rate_limit?.until)}.</p>
        : h.rate_limit?.last_429_at ? <p className="muted small">Last HTTP 429 {relativeTime(h.rate_limit.last_429_at)}.</p> : null}
      {h.feeds?.length ? (
        <table className="table" aria-label="Feeds"><thead><tr><th>Feed</th><th>Items</th><th>Newest</th><th>Last OK</th><th>Problem</th></tr></thead>
          <tbody>{h.feeds.map((f) => <tr key={f.url}><td className="small">{f.url}</td><td>{f.items ?? "—"}</td><td>{formatTime(f.newest)}</td><td>{relativeTime(f.last_ok)}</td><td>{f.problem ?? "—"}</td></tr>)}</tbody></table>
      ) : null}
      {h.recent?.length ? (
        <table className="table" aria-label="Recent requests"><thead><tr><th>When</th><th>Result</th><th>Status</th><th>Latency</th></tr></thead>
          <tbody>{[...h.recent].reverse().map((r, i) => <tr key={i}><td>{formatTime(r.at)}</td><td><Badge tone={r.ok ? "good" : "bad"}>{r.ok ? "ok" : "error"}</Badge></td><td>{r.status ?? "—"}</td><td>{ms(r.ms)}</td></tr>)}</tbody></table>
      ) : !h.feeds?.length ? <Empty>No requests recorded yet. Health is measured on every request the data layer makes.</Empty> : null}
    </div>
  );
}

function SeriesTab({ d }: { d: Detail }) {
  if (!d.series.length) return <Empty>Market Memory holds no series from this source.</Empty>;
  return (
    <table className="table" aria-label="Series">
      <thead><tr><th>Series</th><th>Points</th><th>First day</th><th>Last day</th></tr></thead>
      <tbody>{d.series.map((s) => <tr key={s.key}><td><code>{s.key}</code></td><td>{s.points}</td><td>{s.first_day ?? "—"}</td><td>{s.last_day ?? "—"}</td></tr>)}</tbody>
    </table>
  );
}

function LicenceTab({ d, onSaved }: { d: Detail; onSaved: () => void }) {
  const l = d.licence;
  const [err, setErr] = useState<unknown>(null);
  const [effect, setEffect] = useState<string | null>(null);
  const set = async (confirmed: boolean) => {
    const msg = confirmed ? `Confirm that Price Chat may republish data from ${d.name}? This is recorded with your name and the time.` : `Withdraw your confirmation for ${d.name}?`;
    if (!window.confirm(msg)) return;
    setErr(null);
    try {
      const r = await request<Detail & { effect: string }>(`/admin/datasources/${encodeURIComponent(d.key)}/confirm`, { method: "POST", body: JSON.stringify({ confirmed }) });
      setEffect(r.effect);
      onSaved();
    } catch (e) { setErr(e); }
  };
  return (
    <div className="stack">
      <p><LicenceBadge c={l.licence_class} /> Terms research: <b>{l.terms.replace(/_/g, " ")}</b>{l.terms_url && <> · <a href={l.terms_url} target="_blank" rel="noreferrer">terms</a></>}</p>
      {l.note && <p className="small">{l.note}</p>}
      {l.attribution && <p className="small">Credit line: <i>{l.attribution}</i></p>}
      <table className="table" aria-label="Uses">
        <thead><tr><th>Use</th><th>Allowed</th><th>Why</th></tr></thead>
        <tbody>{Object.entries(l.uses).map(([u, x]) => <tr key={u}><td>{u}</td><td><Badge tone={x.ok ? "good" : "bad"}>{x.ok ? "yes" : "no"}</Badge></td><td className="small">{x.reason}</td></tr>)}</tbody>
      </table>
      {l.publish_rule === "terms" ? <p className="muted small">News feeds have no confirmation step: the outlet's terms decide.</p> : <>
        <p>Owner confirmation: {l.env_confirmed ? <Badge tone="good">confirmed in CONFIRMED_DATA_SOURCES</Badge> : null}{" "}
          {l.owner_confirmed ? <Badge tone="good">{`confirmed here by ${l.confirmed_by ?? "?"} ${formatTime(l.confirmed_at)}`}</Badge>
            : !l.env_confirmed ? <Badge tone="warn">awaiting your confirmation</Badge> : null}</p>
        <p className="muted small">Publishing needs cleared terms AND your confirmation (strictest wins). Confirming never clears terms the research didn't clear.
          A confirmation in CONFIRMED_DATA_SOURCES can only be removed on the server.</p>
        <ApiErrorBanner error={err} />
        <div>{l.owner_confirmed ? <button type="button" onClick={() => set(false)}>Withdraw confirmation</button>
          : <button type="button" onClick={() => set(true)}>Confirm for publication</button>} <span className="muted small">owner only</span></div>
        {effect && <p role="status">{effect}</p>}
      </>}
    </div>
  );
}

export function SourceDetail({ k, onChanged, initialTab = "auth" }: { k: string; onChanged: () => void; initialTab?: TabKey }) {
  const r = useApi(() => request<Detail>(`/admin/datasources/${encodeURIComponent(k)}`));
  const [tab, setTab] = useState<TabKey>(initialTab);
  const [err, setErr] = useState<unknown>(null);
  const d = r.data;
  const reload = () => { void r.reload(); onChanged(); };
  const toggle = async () => {
    if (!d) return;
    setErr(null);
    try { await request(`/admin/datasources/${encodeURIComponent(k)}/enabled`, { method: "POST", body: JSON.stringify({ enabled: !d.enabled }) }); reload(); } catch (e) { setErr(e); }
  };
  return (
    <Card title={d ? <>{d.name} <span className="muted small"><code>{d.key}</code> · {d.kind}{d.builtin ? " · built-in" : " · added in Admin"}</span></> : "Source"}
      actions={d ? <button type="button" onClick={toggle}>{d.enabled ? "Disable" : "Enable"}</button> : undefined}>
      {r.failure ? <ApiErrorBanner error={r.failure} /> : null}
      <ApiErrorBanner error={err} />
      {!d && !r.failure ? <Loading /> : null}
      {d && <>
        <p className="small">{d.enabled ? <Badge tone="good">enabled</Badge> : <Badge tone="neutral">disabled</Badge>} <LicenceBadge c={d.licence_class} /> <HealthDot h={d.health} />
          {d.used_by.length ? <span className="muted"> · used by {d.used_by.join(", ")}</span> : null}</p>
        <Tabs tabs={TABS} value={tab} onChange={setTab} />
        {tab === "auth" && <AuthTab d={d} onSaved={reload} />}
        {tab === "endpoints" && <EndpointsTab d={d} onSaved={reload} />}
        {tab === "inspect" && <ProbeTab key="inspect" d={d} kind="inspect" onDone={reload} />}
        {tab === "test" && <ProbeTab key="test" d={d} kind="test" onDone={reload} />}
        {tab === "health" && <HealthTab d={d} />}
        {tab === "series" && <SeriesTab d={d} />}
        {tab === "licence" && <LicenceTab d={d} onSaved={reload} />}
        <Advanced label="Rate limit and schedule"><p className="small">{d.rate_limit_per_min} requests a minute · {d.schedule_seconds ? `collected every ${Math.round(d.schedule_seconds / 60)} min` : "on demand only"}</p></Advanced>
      </>}
    </Card>
  );
}

/** "name:type*" lines -> endpoint params ("*" = required). */
export function parseParams(text: string): { name: string; type: string; required: boolean }[] {
  return text.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
    const required = l.endsWith("*");
    const [name, type] = l.replace(/\*$/, "").split(":").map((x) => x.trim());
    return { name, type: type || "string", required };
  });
}

export function AddApiForm({ onCreated }: { onCreated: (key: string) => void }) {
  const [v, setV] = useState({ key: "", name: "", kind: "discovery", base_url: "https://", auth_type: "none", auth_param: "", terms: "unknown", licence_note: "",
    attribution: "", ep_name: "data", path: "", format: "json", rows: "$", date: "", value: "", series: "", params: "" });
  const [err, setErr] = useState<unknown>(null);
  const set = (k: keyof typeof v) => (e: { target: { value: string } }) => setV({ ...v, [k]: e.target.value });
  const submit = async () => {
    setErr(null);
    const fields: Record<string, string> = {};
    if (v.date) fields.date = v.date;
    if (v.value) fields.value = v.value;
    const body = { key: v.key, name: v.name, kind: v.kind, base_url: v.base_url, auth_type: v.auth_type, auth_param: v.auth_param, terms: v.terms,
      licence_note: v.licence_note, attribution: v.attribution,
      endpoints: [{ name: v.ep_name, path: v.path, format: v.format, rows: v.rows, fields, series: v.series, params: parseParams(v.params) }] };
    try {
      await request(`/admin/datasources`, { method: "POST", body: JSON.stringify(body) });
      onCreated(v.key);
    } catch (e) { setErr(e); }
  };
  return (
    <Card title="Add API">
      <p className="muted small">A simple REST/JSON or CSV API. It starts disabled with licence "unknown": internal evidence only until its terms are cleared and you confirm it. Enable it after a passing test.</p>
      <ApiErrorBanner error={err} />
      <div className="grid-2">
        <Field label="Key" hint="lower-case, becomes the tool and series prefix"><input className="input" aria-label="Key" value={v.key} onChange={set("key")} /></Field>
        <Field label="Name"><input className="input" aria-label="Name" value={v.name} onChange={set("name")} /></Field>
        <Field label="Kind"><select aria-label="Kind" value={v.kind} onChange={set("kind")}>{["official", "market", "news", "discovery"].map((k) => <option key={k}>{k}</option>)}</select></Field>
        <Field label="Base URL" hint="https only"><input className="input" aria-label="Base URL" value={v.base_url} onChange={set("base_url")} /></Field>
        <Field label="Auth"><select aria-label="Auth" value={v.auth_type} onChange={set("auth_type")}><option value="none">none</option><option value="header">API key header</option><option value="query">query parameter</option></select></Field>
        {v.auth_type !== "none" && <Field label={v.auth_type === "header" ? "Header name" : "Query parameter"}><input className="input" aria-label="Auth parameter" value={v.auth_param} onChange={set("auth_param")} placeholder={v.auth_type === "header" ? "X-API-Key" : "api_key"} /></Field>}
        <Field label="Endpoint name"><input className="input" aria-label="Endpoint name" value={v.ep_name} onChange={set("ep_name")} /></Field>
        <Field label="Path" hint="may use {param}"><input className="input" aria-label="Path" value={v.path} onChange={set("path")} placeholder="/v1/series/{id}" /></Field>
        <Field label="Format"><select aria-label="Format" value={v.format} onChange={set("format")}><option>json</option><option>csv</option></select></Field>
        <Field label="Rows path" hint="JSONPath: $.data[*]"><input className="input" aria-label="Rows path" value={v.rows} onChange={set("rows")} /></Field>
        <Field label="Date field"><input className="input" aria-label="Date field" value={v.date} onChange={set("date")} /></Field>
        <Field label="Value field"><input className="input" aria-label="Value field" value={v.value} onChange={set("value")} /></Field>
        <Field label="Series key" hint="optional: prefix:{param}"><input className="input" aria-label="Series key" value={v.series} onChange={set("series")} /></Field>
        <Field label="Terms research"><select aria-label="Terms" value={v.terms} onChange={set("terms")}>{["unknown", "commercial_ok", "non_commercial", "licence_needed"].map((t) => <option key={t}>{t}</option>)}</select></Field>
      </div>
      <Field label="Parameters" hint="one per line: name:type, * = required (types: string, integer, number, boolean, date)">
        <textarea className="input textarea" rows={3} aria-label="Parameters" value={v.params} onChange={set("params")} placeholder={"id:string*\nstart:date"} />
      </Field>
      <Field label="Licence note"><input className="input" aria-label="Licence note" value={v.licence_note} onChange={set("licence_note")} /></Field>
      <div><button type="button" disabled={!v.key || !v.name} onClick={submit}>Add source</button></div>
    </Card>
  );
}

export function DataSourcesAdminPage() {
  const r = useApi(() => request<ListResponse>("/admin/datasources"), 60_000);
  const [f, setF] = useState<Filters>({ kind: "all", licence: "all", enabled: "all", health: "all", q: "" });
  const [open, setOpen] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const d = r.data;
  const rows = useMemo(() => (d ? filterSources(d.sources, f) : []), [d, f]);
  const sel = (k: keyof Filters) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const counts = d ? {
    total: d.sources.length, enabled: d.sources.filter((s) => s.enabled).length, cleared: d.sources.filter((s) => s.licence_class === "cleared").length,
    failing: d.sources.filter((s) => s.health.state === "error").length,
  } : null;
  return (
    <div className="stack">
      <PageHeader title="Data Sources" subtitle="Every API and feed Price Chat reads: keys, tests, health, the data it holds and what its licence allows."
        actions={<button type="button" onClick={() => setAdding(!adding)}>{adding ? "Close" : "+ Add API"}</button>} />
      {r.failure ? <ApiErrorBanner error={r.failure} /> : null}
      {!d && !r.failure ? <Loading /> : null}
      {adding && <AddApiForm onCreated={(k) => { setAdding(false); setOpen(k); void r.reload(); }} />}
      {d && counts && <>
        <div className="stats">
          <Stat label="Sources" value={counts.total} hint={`${counts.enabled} enabled`} />
          <Stat label="Cleared for publishing" value={counts.cleared} hint={`confirmed on the server: ${d.env_confirmed.join(", ") || "none"}`} />
          <Stat label="Failing" value={counts.failing} tone={counts.failing ? "bad" : "neutral"} />
          <Stat label="Investigator tools" value={d.tools} />
        </div>
        {open && <SourceDetail key={open} k={open} onChanged={() => void r.reload()} />}
        <Card title="Sources">
          <div className="row" role="group" aria-label="Filters">
            <select aria-label="Kind filter" value={f.kind} onChange={sel("kind")}><option value="all">all kinds</option>{d.kinds.map((k) => <option key={k}>{k}</option>)}</select>{" "}
            <select aria-label="Licence filter" value={f.licence} onChange={sel("licence")}><option value="all">any licence</option>{d.licence_classes.map((c) => <option key={c} value={c}>{LICENCE_LABEL[c]}</option>)}</select>{" "}
            <select aria-label="Enabled filter" value={f.enabled} onChange={sel("enabled")}><option value="all">enabled or not</option><option value="on">enabled</option><option value="off">disabled</option></select>{" "}
            <select aria-label="Health filter" value={f.health} onChange={sel("health")}><option value="all">any health</option>{(["ok", "warn", "error", "unknown"] as HealthState[]).map((h) => <option key={h} value={h}>{HEALTH_LABEL[h]}</option>)}</select>{" "}
            <input className="input" aria-label="Search" placeholder="search" value={f.q} onChange={sel("q")} />
          </div>
          {rows.length ? (
            <table className="table" aria-label="Data sources">
              <thead><tr><th>Source</th><th>Kind</th><th>Licence</th><th>Enabled</th><th>Health</th><th>Last success</th><th>Series</th><th>Used by</th><th /></tr></thead>
              <tbody>{rows.map((s) => (
                <tr key={s.key}>
                  <td>{s.name}<div className="muted small"><code>{s.key}</code></div></td>
                  <td>{s.kind}</td>
                  <td><LicenceBadge c={s.licence_class} /></td>
                  <td>{s.enabled ? "on" : "off"}</td>
                  <td><HealthDot h={s.health} />{s.health.error_streak > 0 ? <span className="small tone-bad"> {s.health.error_streak}×</span> : null}</td>
                  <td>{s.health.last_success_at ? relativeTime(s.health.last_success_at) : "never"}</td>
                  <td>{s.series_count || "—"}</td>
                  <td className="small">{s.used_by.join(", ") || "—"}</td>
                  <td><button type="button" aria-label={`Open ${s.name}`} onClick={() => setOpen(s.key)}>Open</button></td>
                </tr>))}
              </tbody>
            </table>
          ) : <Empty>No source matches these filters.</Empty>}
        </Card>
      </>}
    </div>
  );
}
