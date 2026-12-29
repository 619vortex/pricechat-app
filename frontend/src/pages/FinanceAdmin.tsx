import { useState, type FormEvent } from "react";
import { ApiError, request } from "../api/client";
import { useApi } from "../api/useApi";
import { ApiErrorBanner, Badge, Card, Empty, Loading, PageHeader, Stat, relativeTime, type Tone } from "../components/ui";
import "./FinanceAdmin.css";

/** Admin › System › Finance (owner, 2026-12-02): every running cost and the project's wallets in one place. The monthly run-rate
 *  first, then by project and category, the cost items (add / edit / cancel), wallets with balances, the automatic readings and the
 *  money coming in. Nothing on this page moves money or signs anything: wallets are public addresses, provider tokens stay on the
 *  server. An amount the repo doesn't know is shown as "set the amount", never guessed. */

export type Cadence = "monthly" | "yearly" | "one_off" | "usage";
export type Counted = "amount" | "live" | "unknown" | "no_price" | "one_off" | "cancelled" | "see_reading";
export interface CostItem {
  id: number; vendor: string; category: string; project: string; amount: number | null; currency: string; cadence: Cadence;
  next_renewal: string | null; status: "active" | "cancelled"; notes: string; billing_url: string; reading: string; seeded: boolean;
  monthly_usd: number | null; counted: Counted;
}
export interface Wallet {
  id: number | null; label: string; chain: string; address: string; source: "gummy_welcome" | "added"; purpose: string;
  sol: number | null; gummy: number | null; sol_usd: number | null; gummy_usd: number | null; total_usd: number | null;
  read_at: string | null; error: string | null; explorer: string;
}
export interface Reading {
  key: string; label: string; status: "ok" | "not_connected" | "error"; read_at: string | null; error: string | null; note: string | null;
  this_month_usd: number | null; last_month_usd: number | null; monthly_usd: number | null; basis: string | null;
  monthly?: number; currency?: string; details: Record<string, unknown>;
}
export interface Renewal { id: number; vendor: string; date: string; amount: number | null; currency: string; days: number; overdue: boolean }
export interface FinanceData {
  summary: {
    run_rate_usd: number; by_project: Record<string, number>; by_category: Record<string, number>; live_usd: Record<string, number>;
    missing_amount: string[]; not_counted_no_price: string[]; one_off: string[]; renewals: Renewal[];
    wallets_usd: number; wallets_partly_unpriced: boolean; months: { this_month_measured_usd: number; last_month_measured_usd: number };
  };
  costs: CostItem[];
  wallets: Wallet[];
  readings: Reading[];
  revenue: Reading[];
  prices: { SOL: number | null; GUMMY: number | null; EUR: number | null; errors: string[]; read_at?: string };
  options: { categories: Record<string, string>; projects: Record<string, string>; currencies: string[]; cadences: Record<string, string>;
    readings: Record<string, string>; statuses: string[] };
  generated_at: string;
}

const BASE = "/finance";
const send = <T,>(path: string, method: string, body?: unknown) =>
  request<T>(path, { method, ...(body === undefined ? {} : { body: JSON.stringify(body) }) });

export const usd = (n: number | null | undefined) =>
  n === null || n === undefined ? "–" : `$${n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const qty = (n: number | null | undefined, digits = 4) => (n === null || n === undefined ? "–" : n.toLocaleString("en-US", { maximumFractionDigits: digits }));
const short = (a: string) => (a.length > 12 ? `${a.slice(0, 4)}…${a.slice(-4)}` : a);
const money = (amount: number | null, currency: string) =>
  amount === null ? null : currency === "USD" ? usd(amount) : `${qty(amount, 2)} ${currency}`;

const COUNTED: Record<Counted, { text: string; tone: Tone }> = {
  amount: { text: "counted", tone: "good" }, live: { text: "live reading", tone: "info" }, unknown: { text: "set the amount", tone: "warn" },
  no_price: { text: "no rate: not counted", tone: "warn" }, one_off: { text: "one-off", tone: "neutral" },
  cancelled: { text: "cancelled", tone: "neutral" }, see_reading: { text: "see payouts", tone: "neutral" },
};
const STATUS: Record<Reading["status"], { text: string; tone: Tone }> = {
  ok: { text: "read", tone: "good" }, not_connected: { text: "not connected", tone: "neutral" }, error: { text: "couldn't read", tone: "bad" },
};

function errorText(e: unknown): string {
  return e instanceof ApiError || e instanceof Error ? e.message : String(e);
}

function Breakdown({ title, values, names, total }: { title: string; values: Record<string, number>; names: Record<string, string>; total: number }) {
  const rows = Object.entries(values);
  return (
    <Card title={title}>
      {rows.length === 0 ? <Empty>Nothing counted yet.</Empty> : (
        <ul className="fin-bars">
          {rows.map(([k, v]) => (
            <li key={k}>
              <span>{names[k] ?? k}</span>
              <span className="fin-bar" aria-hidden="true"><span style={{ width: `${total > 0 ? Math.max(2, (v / total) * 100) : 0}%` }} /></span>
              <b>{usd(v)}</b>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

type Draft = { vendor: string; category: string; project: string; amount: string; currency: string; cadence: string; next_renewal: string;
  notes: string; billing_url: string; reading: string };

const toDraft = (c?: CostItem): Draft => ({
  vendor: c?.vendor ?? "", category: c?.category ?? "subscriptions", project: c?.project ?? "price_chat", amount: c?.amount === null || c?.amount === undefined ? "" : String(c.amount),
  currency: c?.currency ?? "USD", cadence: c?.cadence ?? "monthly", next_renewal: c?.next_renewal ?? "", notes: c?.notes ?? "",
  billing_url: c?.billing_url ?? "", reading: c?.reading ?? "",
});

function CostForm({ initial, options, onSave, onCancel }: {
  initial?: CostItem; options: FinanceData["options"]; onSave: (body: Record<string, unknown>) => Promise<void>; onCancel: () => void;
}) {
  const [d, setD] = useState<Draft>(toDraft(initial));
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const set = (k: keyof Draft) => (e: { target: { value: string } }) => setD({ ...d, [k]: e.target.value });
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const amount = d.amount.trim() === "" ? null : Number(d.amount);
    if (amount !== null && (!Number.isFinite(amount) || amount < 0)) { setErr("The amount must be a number, 0 or more."); return; }
    setBusy(true);
    setErr(null);
    try {
      await onSave({ vendor: d.vendor.trim(), category: d.category, project: d.project, amount, currency: d.currency, cadence: d.cadence,
        next_renewal: d.next_renewal || null, notes: d.notes, billing_url: d.billing_url.trim(), reading: d.reading });
    } catch (e2) {
      setErr(errorText(e2));
    } finally {
      setBusy(false);
    }
  };
  const select = (k: keyof Draft, opts: Record<string, string> | string[]) => (
    <select className="input" value={d[k]} onChange={set(k)}>
      {(Array.isArray(opts) ? opts.map((o) => [o, o]) : Object.entries(opts)).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
    </select>
  );
  return (
    <form className="fin-form" onSubmit={submit} aria-label={initial ? `Edit ${initial.vendor}` : "New cost"}>
      <label>Vendor<input className="input" value={d.vendor} onChange={set("vendor")} required maxLength={80} /></label>
      <label>Amount<input className="input" inputMode="decimal" value={d.amount} onChange={set("amount")} placeholder="unknown" /></label>
      <label>Currency{select("currency", options.currencies)}</label>
      <label>Cadence{select("cadence", options.cadences)}</label>
      <label>Project{select("project", options.projects)}</label>
      <label>Category{select("category", options.categories)}</label>
      <label>Next renewal<input className="input" type="date" value={d.next_renewal} onChange={set("next_renewal")} /></label>
      <label>Automatic reading{select("reading", options.readings)}</label>
      <label className="fin-wide">Billing page<input className="input" value={d.billing_url} onChange={set("billing_url")} placeholder="https://…" maxLength={300} /></label>
      <label className="fin-wide">Notes<textarea className="input" rows={2} value={d.notes} onChange={set("notes")} maxLength={2000} /></label>
      {err && <p className="banner banner-error fin-wide" role="alert">{err}</p>}
      <div className="rwa-actions fin-wide">
        <button className="btn btn-primary" type="submit" disabled={busy}>{busy ? "Saving…" : "Save"}</button>
        <button className="btn btn-ghost" type="button" onClick={onCancel}>Close</button>
      </div>
    </form>
  );
}

function Costs({ data, reload }: { data: FinanceData; reload: () => Promise<void> }) {
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const [showCancelled, setShowCancelled] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const o = data.options;
  const rows = data.costs.filter((c) => showCancelled || c.status === "active");
  const hidden = data.costs.length - data.costs.filter((c) => c.status === "active").length;
  const act = async (fn: () => Promise<unknown>) => {
    setErr(null);
    try { await fn(); await reload(); } catch (e) { setErr(errorText(e)); }
  };
  const save = (id: number | "new") => async (body: Record<string, unknown>) => {
    await (id === "new" ? send(`${BASE}/costs`, "POST", body) : send(`${BASE}/costs/${id}`, "PATCH", body));
    setEditing(null);
    await reload();
  };
  return (
    <Card title="Costs" actions={<button className="btn btn-sm" type="button" onClick={() => setEditing("new")}>Add a cost</button>}>
      {err && <p className="banner banner-error" role="alert">{err}</p>}
      {editing === "new" && <CostForm options={o} onSave={save("new")} onCancel={() => setEditing(null)} />}
      <div className="table-wrap">
        <table className="table fin-costs">
          <thead><tr><th>Vendor</th><th>Project</th><th>Amount</th><th>Per month</th><th>Renews</th><th /></tr></thead>
          <tbody>
            {rows.map((c) => (
              <FragmentRow key={c.id} c={c} o={o} editing={editing === c.id} onEdit={() => setEditing(editing === c.id ? null : c.id)}
                onSave={save(c.id)} onClose={() => setEditing(null)}
                onStatus={() => act(() => send(`${BASE}/costs/${c.id}`, "PATCH", { status: c.status === "active" ? "cancelled" : "active" }))}
                onDelete={() => { if (window.confirm(`Delete ${c.vendor}? Cancel keeps it in the list instead.`)) void act(() => send(`${BASE}/costs/${c.id}`, "DELETE")); }} />
            ))}
          </tbody>
        </table>
      </div>
      {hidden > 0 && (
        <button className="btn btn-sm btn-ghost" type="button" onClick={() => setShowCancelled(!showCancelled)}>
          {showCancelled ? "Hide cancelled" : `Show cancelled (${hidden})`}
        </button>
      )}
    </Card>
  );
}

function FragmentRow({ c, o, editing, onEdit, onSave, onClose, onStatus, onDelete }: {
  c: CostItem; o: FinanceData["options"]; editing: boolean; onEdit: () => void; onSave: (b: Record<string, unknown>) => Promise<void>;
  onClose: () => void; onStatus: () => void; onDelete: () => void;
}) {
  const counted = COUNTED[c.counted];
  return (
    <>
      <tr className={c.status === "cancelled" ? "fin-cancelled" : undefined}>
        <td>
          <b>{c.vendor}</b>
          <div className="muted small">{o.categories[c.category] ?? c.category}{c.billing_url && <> · <a href={c.billing_url} target="_blank" rel="noreferrer">billing</a></>}</div>
          {c.notes && <div className="muted small fin-notes">{c.notes}</div>}
        </td>
        <td>{o.projects[c.project] ?? c.project}</td>
        <td>
          {c.amount === null ? <button className="btn btn-sm btn-ghost fin-set" type="button" onClick={onEdit}>set the amount</button> : money(c.amount, c.currency)}
          <div className="muted small">{o.cadences[c.cadence] ?? c.cadence}</div>
        </td>
        <td>{c.monthly_usd !== null ? usd(c.monthly_usd) : null} <Badge tone={counted.tone}>{counted.text}</Badge></td>
        <td>{c.next_renewal ?? <span className="muted">–</span>}</td>
        <td className="fin-row-actions">
          <button className="btn btn-sm" type="button" onClick={onEdit}>Edit</button>
          <button className="btn btn-sm btn-ghost" type="button" onClick={onStatus}>{c.status === "active" ? "Cancel" : "Reactivate"}</button>
          <button className="btn btn-sm btn-ghost" type="button" aria-label={`Delete ${c.vendor}`} onClick={onDelete}>Delete</button>
        </td>
      </tr>
      {editing && (
        <tr><td colSpan={6}><CostForm initial={c} options={o} onSave={onSave} onCancel={onClose} /></td></tr>
      )}
    </>
  );
}

function Wallets({ data, reload }: { data: FinanceData; reload: () => Promise<void> }) {
  const [label, setLabel] = useState("");
  const [address, setAddress] = useState("");
  const [purpose, setPurpose] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const add = async (e: FormEvent) => {
    e.preventDefault();
    setErr(null);
    try {
      await send(`${BASE}/wallets`, "POST", { label: label.trim(), address: address.trim(), purpose: purpose.trim() });
      setLabel(""); setAddress(""); setPurpose("");
      await reload();
    } catch (e2) { setErr(errorText(e2)); }
  };
  const remove = async (w: Wallet) => {
    if (!window.confirm(`Stop tracking ${w.label}? Nothing happens to the wallet itself.`)) return;
    try { await send(`${BASE}/wallets/${w.id}`, "DELETE"); await reload(); } catch (e) { setErr(errorText(e)); }
  };
  return (
    <Card title="Wallets">
      <p className="muted small">Public addresses only, read from Solana. Finance never holds a key or sends anything.</p>
      {data.wallets.length === 0 ? <Empty>No wallets tracked yet. Add one below, or set the GUMMY welcome treasury in Rank rewards.</Empty> : (
        <div className="table-wrap">
          <table className="table">
            <thead><tr><th>Wallet</th><th>SOL</th><th>GUMMY</th><th>Value</th><th /></tr></thead>
            <tbody>
              {data.wallets.map((w) => (
                <tr key={w.address}>
                  <td>
                    <b>{w.label}</b>
                    <div className="small"><a className="mono" href={w.explorer} target="_blank" rel="noreferrer" title={w.address}>{short(w.address)}</a> · Solscan</div>
                    {w.purpose && <div className="muted small">{w.purpose}</div>}
                    {w.error && <div className="small tone-bad">{w.error}</div>}
                  </td>
                  <td>{qty(w.sol)}<div className="muted small">{usd(w.sol_usd)}</div></td>
                  <td>{qty(w.gummy, 0)}<div className="muted small">{usd(w.gummy_usd)}</div></td>
                  <td><b>{usd(w.total_usd)}</b>{w.read_at && <div className="muted small">{relativeTime(w.read_at)}</div>}</td>
                  <td>{w.id !== null
                    ? <button className="btn btn-sm btn-ghost" type="button" onClick={() => void remove(w)}>Remove</button>
                    : <span className="muted small">from GUMMY welcome</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <form className="fin-form" onSubmit={add} aria-label="Track a wallet">
        <label>Name<input className="input" value={label} onChange={(e) => setLabel(e.target.value)} required maxLength={80} /></label>
        <label className="fin-wide">Solana address<input className="input mono" value={address} onChange={(e) => setAddress(e.target.value)} required minLength={32} maxLength={64} /></label>
        <label className="fin-wide">What it's for<input className="input" value={purpose} onChange={(e) => setPurpose(e.target.value)} maxLength={200} /></label>
        {err && <p className="banner banner-error fin-wide" role="alert">{err}</p>}
        <div className="rwa-actions fin-wide"><button className="btn btn-primary" type="submit">Track wallet</button></div>
      </form>
    </Card>
  );
}

function ReadingDetails({ r }: { r: Reading }) {
  const d = r.details;
  if (r.key === "hetzner" && Array.isArray(d.servers)) {
    const servers = d.servers as { name: string; type: string; location: string; monthly: number | null }[];
    return (
      <ul className="fin-detail">
        {servers.map((s) => <li key={s.name}><span>{s.name} · {s.type} · {s.location}</span><b>{s.monthly === null ? "no price" : `${qty(s.monthly, 2)} ${r.currency ?? ""}`}</b></li>)}
        {((d.floating_ips as { name: string; monthly: number | null }[]) ?? []).map((f) => <li key={f.name}><span>floating IP {f.name}</span><b>{f.monthly === null ? "no price" : `${qty(f.monthly, 2)} ${r.currency ?? ""}`}</b></li>)}
      </ul>
    );
  }
  const table = (d.by_purpose ?? d.this_month_by_service ?? d.estimated_usage) as Record<string, unknown> | undefined;
  if (table && typeof table === "object" && Object.keys(table).length) {
    return (
      <ul className="fin-detail">
        {Object.entries(table).map(([k, v]) => (
          <li key={k}><span>{k}</span><b>{typeof v === "number" ? (d.estimated_usage ? qty(v, 2) : usd(v)) : `${usd((v as { this_month: number }).this_month)} this month · ${usd((v as { last_month: number }).last_month)} last`}</b></li>
        ))}
      </ul>
    );
  }
  const facts = Object.entries(d).filter(([, v]) => typeof v === "number" || typeof v === "string");
  return facts.length ? <ul className="fin-detail">{facts.map(([k, v]) => <li key={k}><span>{k.replace(/_/g, " ")}</span><b>{typeof v === "number" ? qty(v, 2) : String(v)}</b></li>)}</ul> : null;
}

function ReadingCard({ r }: { r: Reading }) {
  const st = STATUS[r.status];
  return (
    <section className="fin-reading" aria-label={r.label}>
      <div className="row"><b>{r.label}</b><Badge tone={st.tone}>{st.text}</Badge></div>
      {r.status === "ok" && (r.this_month_usd !== null || r.monthly_usd !== null || r.monthly !== undefined) && (
        <p className="small">
          {r.this_month_usd !== null && <>This month <b>{usd(r.this_month_usd)}</b> · last month <b>{usd(r.last_month_usd)}</b></>}
          {r.monthly !== undefined && r.monthly_usd === null && <>Monthly <b>{qty(r.monthly, 2)} {r.currency}</b></>}
          {r.monthly_usd !== null && <> · counts <b>{usd(r.monthly_usd)}</b>/month</>}
        </p>
      )}
      {r.basis && <p className="muted small">{r.basis}</p>}
      {r.error && <p className="small tone-bad">{r.error}</p>}
      {r.note && <p className="muted small">{r.note}</p>}
      {r.status === "ok" && <ReadingDetails r={r} />}
      <p className="muted small">{r.read_at ? `Last read ${relativeTime(r.read_at)}` : "Not read"}</p>
    </section>
  );
}

export function FinanceAdminPage() {
  const [refreshing, setRefreshing] = useState(false);
  const f = useApi(() => request<FinanceData>(BASE));
  const d = f.data;
  const readAgain = async () => {
    setRefreshing(true);
    try { f.setData(await request<FinanceData>(`${BASE}?refresh=true`)); } catch { await f.reload(); } finally { setRefreshing(false); }
  };
  if (!d) return f.failure ? <ApiErrorBanner error={f.failure} /> : <Loading />;
  const s = d.summary;
  return (
    <div className="page fin-page">
      <PageHeader title="Finance" subtitle="Every running cost and the project's wallets. Nothing here moves money."
        actions={<button className="btn btn-sm" type="button" disabled={refreshing} onClick={() => void readAgain()}>{refreshing ? "Reading…" : "Read again"}</button>} />
      {f.failure ? <ApiErrorBanner error={f.failure} /> : null}
      <div className="stats">
        <Stat label="Monthly run-rate" value={usd(s.run_rate_usd)} tone="info"
          hint={s.missing_amount.length ? `${s.missing_amount.length} costs have no amount yet` : "every active cost counted"} />
        <Stat label="Measured this month" value={usd(s.months.this_month_measured_usd)} hint={`AI, X and Vercel so far · last month ${usd(s.months.last_month_measured_usd)}`} />
        <Stat label="Wallets" value={usd(s.wallets_usd)} hint={s.wallets_partly_unpriced ? "some balances have no price" : `${d.wallets.length} tracked`} />
        <Stat label="Renewals (30 days)" value={s.renewals.length} tone={s.renewals.some((r) => r.overdue) ? "warn" : "neutral"} />
      </div>
      {s.missing_amount.length > 0 && (
        <p className="banner banner-warn">Set the amount for: {s.missing_amount.join(", ")}. Until then they aren't in the run-rate.</p>
      )}
      {s.not_counted_no_price.length > 0 && <p className="banner banner-warn">No exchange rate right now, not counted: {s.not_counted_no_price.join(", ")}.</p>}
      <div className="grid-2">
        <Breakdown title="By project" values={s.by_project} names={d.options.projects} total={s.run_rate_usd} />
        <Breakdown title="By category" values={s.by_category} names={d.options.categories} total={s.run_rate_usd} />
      </div>
      {s.renewals.length > 0 && (
        <Card title="Upcoming renewals">
          <ul className="fin-detail">
            {s.renewals.map((r) => (
              <li key={r.id}><span>{r.vendor} · {r.date}</span>
                <b>{money(r.amount, r.currency) ?? "amount not set"} {r.overdue ? <Badge tone="warn">date passed: update it</Badge> : <Badge>{r.days === 0 ? "today" : `in ${r.days} d`}</Badge>}</b></li>
            ))}
          </ul>
        </Card>
      )}
      <Costs data={d} reload={f.reload} />
      <Wallets data={d} reload={f.reload} />
      <Card title="Automatic readings">
        <p className="muted small">Read-only. A reading that works counts instead of the cost items it covers, so nothing is counted twice.</p>
        <div className="fin-readings">{d.readings.map((r) => <ReadingCard key={r.key} r={r} />)}</div>
      </Card>
      <Card title="Money in and payouts">
        <div className="fin-readings">{d.revenue.map((r) => <ReadingCard key={r.key} r={r} />)}</div>
      </Card>
      <p className="muted small">
        Prices: SOL {usd(d.prices.SOL)} · GUMMY {d.prices.GUMMY === null ? "–" : `$${d.prices.GUMMY.toPrecision(3)}`} · €1 = {usd(d.prices.EUR)}
        {d.prices.errors.length > 0 && <> · {d.prices.errors.join("; ")}</>}
      </p>
    </div>
  );
}
