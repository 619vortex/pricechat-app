import { useState } from "react";
import { ApiError, request } from "../api/client";
import { useApi } from "../api/useApi";
import { ApiErrorBanner, Badge, Card, Empty, Loading, Stat, relativeTime, type Tone } from "../components/ui";

/** Admin → Rank rewards → GUMMY welcome: the one-time 100 GUMMY welcome reward. The mode comes from the server's
 *  GUMMY_WELCOME_MODE env var (read-only here). Nothing on this page sends tokens: each payout is sent by hand from the
 *  treasury wallet, then recorded with its Solana transaction signature (the existing reward-claims endpoint). */

export interface GummyConfig {
  amount: number; budget: number; treasury: string; min_messages: number; min_days: number; min_age_days: number;
  existing_min_rank: number; group_gap_hours: number; group_daily_cap: number; user_cooldown_days: number;
  user_lifetime_prompts: number; dm_cooldown_days: number; autodelete_minutes: number;
  auto_pay: number; auto_pay_daily_cap: number; hold_flags: string;
}
export interface GummyClaim {
  id: string; status: string; created_at: string; member: { id: string; username: string; rank_level: number };
  wallet: string; existing_member: boolean; flags: string[]; tx: string | null; explorer: string | null;
}
export interface GummyAdmin {
  mode: "off" | "preview" | "live";
  config: GummyConfig;
  activation: { activated: boolean; activated_at: string | null; activated_by: string | null; checks: { name: string; ok: boolean; detail: string }[] };
  treasury: { address: string; balance: number | null; needed: number; checked_at: string | null; error: string | null;
              sol?: number | null; sol_needed?: number; campaign_wallet?: string | null; payouts?: { sent_24h: number; failed: number; held: number } };
  funnel: {
    prompted_users: number; prompts_group: number; prompts_dm: number; prompts_shadow: number; cards: number; clicks: number;
    registered: number; conversion_pct: number | null; wallets: number; claims: number; approved: number; sent: number;
    rejected: number; reserved_tokens: number; retained_7d: number | null; retained_30d: number | null;
    existing_claims: number; new_claims: number; optouts: number;
  };
  claims: GummyClaim[];
}

const BASE = "/gummy-welcome-admin";
const post = <T,>(path: string, body: unknown = {}) => request<T>(path, { method: "POST", body: JSON.stringify(body) });
const MODE_TONE: Record<GummyAdmin["mode"], Tone> = { off: "neutral", preview: "warn", live: "good" };
const CLAIM_TONE: Record<string, Tone> = { PENDING: "warn", APPROVED: "info", FULFILLED: "good", REJECTED: "bad" };
const ACTIONS: Record<string, ("approve" | "fulfill" | "reject")[]> = { PENDING: ["approve", "reject"], APPROVED: ["fulfill", "reject"] };
const ACTION_LABEL = { approve: "Approve", fulfill: "Mark sent", reject: "Reject" };
const SOLANA_SIG = /^[1-9A-HJ-NP-Za-km-z]{64,90}$/;

const num = (n: number | null | undefined, suffix = "") => (n === null || n === undefined ? "–" : `${n.toLocaleString()}${suffix}`);
const short = (a: string, n = 4) => (a && a.length > n * 2 + 1 ? `${a.slice(0, n)}…${a.slice(-n)}` : a || "–");

function Copy({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  return (
    <button type="button" className="btn btn-sm btn-ghost" aria-label="Copy" title={text}
            onClick={() => void navigator.clipboard?.writeText(text).then(() => { setDone(true); window.setTimeout(() => setDone(false), 1500); }).catch(() => undefined)}>
      {done ? "Copied" : "Copy"}
    </button>
  );
}

export function GummyWelcomeTab() {
  const g = useApi(() => request<GummyAdmin>(BASE));
  const d = g.data;
  const update = g.setData;
  const reload = g.reload;
  return (
    <>
      <div className="banner banner-warn">Automatic payouts: once distribution is active, clean claims are paid from the campaign wallet within the daily cap.
        Claims with a hold flag wait for you here. The wallet's key was made on the server and never leaves it; turn "Pay automatically" off to pay by hand instead.</div>
      <ApiErrorBanner error={g.failure} />
      {!d ? <Loading /> : (
        <>
          <ModeCard d={d} />
          <ActivationCard d={d} onChange={update} />
          <TreasuryCard d={d} onChange={update} />
          <FunnelCard f={d.funnel} />
          <ClaimsCard claims={d.claims} reload={reload} />
          <ConfigCard c={d.config} onChange={update} />
        </>
      )}
    </>
  );
}

function ModeCard({ d }: { d: GummyAdmin }) {
  return (
    <Card title={<>GUMMY welcome <Badge tone={MODE_TONE[d.mode]}>GUMMY_WELCOME_MODE {d.mode}</Badge></>}>
      <p className="muted small">The mode is set by the GUMMY_WELCOME_MODE environment variable on the server and can't be changed here.
        off: nobody sees the campaign. preview: only admins see it. live: everyone sees it.
        Members can only claim once distribution is activated below; until then eligible members see "reserved, claims open soon".</p>
    </Card>
  );
}

function ActivationCard({ d, onChange }: { d: GummyAdmin; onChange: (d: GummyAdmin) => void }) {
  const [typed, setTyped] = useState("");
  const [err, setErr] = useState<unknown>(null);
  const a = d.activation;
  async function activate() {
    setErr(null);
    try { onChange(await post<GummyAdmin>(`${BASE}/activate`, { confirm: "ACTIVATE" })); setTyped(""); } catch (e) { setErr(e); }
  }
  async function deactivate() {
    if (!window.confirm("Close claims? Members keep their reserved reward; new claims wait until you activate again.")) return;
    setErr(null);
    try { onChange(await post<GummyAdmin>(`${BASE}/deactivate`)); } catch (e) { setErr(e); }
  }
  return (
    <Card title={<>Distribution <Badge tone={a.activated ? "good" : "neutral"}>{a.activated ? "claims open" : "claims closed"}</Badge></>}>
      {a.activated && <p className="muted small">Activated {relativeTime(a.activated_at)}{a.activated_by ? ` by ${a.activated_by}` : ""}.</p>}
      <ul className="gwa-checks" style={{ listStyle: "none", padding: 0, display: "grid", gap: 6 }}>
        {a.checks.map((c) => (
          <li key={c.name}><Badge tone={c.ok ? "good" : "bad"}>{c.ok ? "ok" : "not ready"}</Badge> <b>{c.name}</b> <span className="muted small">{c.detail}</span></li>
        ))}
      </ul>
      {a.activated ? (
        <div className="rwa-actions"><button className="btn" onClick={() => void deactivate()}>Deactivate</button></div>
      ) : (
        <form className="rwa-actions" onSubmit={(e) => { e.preventDefault(); if (typed === "ACTIVATE") void activate(); }}>
          <input className="input" value={typed} onChange={(e) => setTyped(e.target.value)} placeholder="Type ACTIVATE" aria-label="Type ACTIVATE to confirm" autoComplete="off" />
          <button className="btn btn-primary" type="submit" disabled={typed !== "ACTIVATE"}>Activate</button>
          <span className="muted small">{d.config.auto_pay ? "Opens claims and starts automatic payouts from the campaign wallet." : "Opens claims for eligible members. You pay each claim by hand."}</span>
        </form>
      )}
      <ApiErrorBanner error={err} />
    </Card>
  );
}

function TreasuryCard({ d, onChange }: { d: GummyAdmin; onChange: (d: GummyAdmin) => void }) {
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<React.ReactNode>(null);
  const t = d.treasury;
  const auto = !!d.config.auto_pay;
  async function run(fn: () => Promise<void>) {
    setErr(null); setBusy(true);
    try { await fn(); } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  const check = () => run(async () => onChange(await post<GummyAdmin>(`${BASE}/treasury/check`)));
  const create = () => run(async () => {
    if (!window.confirm("Create the campaign wallet on the server? Its key is generated there and never shown. You'll deposit GUMMY and a little SOL to its address.")) return;
    onChange(await post<GummyAdmin>(`${BASE}/wallet`));
  });
  const test = () => run(async () => {
    const to = (window.prompt("Send a test payout to which Solana address (one of yours)?") ?? "").trim();
    if (!to) return;
    const amount = Number(window.prompt("How many GUMMY?", "1") ?? "0");
    if (!(amount > 0)) return;
    if (window.prompt(`Type SEND to send ${amount} GUMMY to ${to}`) !== "SEND") return;
    const r = await post<{ signature: string; explorer: string; status: string }>(`${BASE}/test-payout`, { to, amount, confirm: "SEND" });
    setNote(<>Test payout {r.status}: <a href={r.explorer} target="_blank" rel="noopener noreferrer">{short(r.signature, 6)} ↗</a></>);
    onChange(await post<GummyAdmin>(`${BASE}/treasury/check`));
  });
  const sweep = () => run(async () => {
    const to = (window.prompt("Send ALL remaining GUMMY from the campaign wallet to which Solana address?") ?? "").trim();
    if (!to || window.prompt(`Type SWEEP to send every GUMMY left to ${to}`) !== "SWEEP") return;
    const r = await post<{ signature: string; explorer: string; amount: number }>(`${BASE}/sweep`, { to, confirm: "SWEEP" });
    setNote(<>Swept {num(r.amount)} GUMMY: <a href={r.explorer} target="_blank" rel="noopener noreferrer">{short(r.signature, 6)} ↗</a></>);
  });
  const lowGummy = t.balance !== null && t.balance !== undefined && t.balance < t.needed;
  const lowSol = auto && t.sol !== null && t.sol !== undefined && t.sol < (t.sol_needed ?? 0);
  return (
    <Card title={auto ? "Campaign wallet (automatic payouts)" : "Treasury wallet"} actions={<>
      <button className="btn btn-sm" disabled={busy} onClick={() => void check()}>{busy ? "Working…" : "Check balance"}</button>
      {auto && t.campaign_wallet && <button className="btn btn-sm" disabled={busy} onClick={() => void test()}>Test payout</button>}
      {auto && t.campaign_wallet && !d.activation.activated && <button className="btn btn-sm" disabled={busy} onClick={() => void sweep()}>Sweep</button>}
    </>}>
      {auto && !t.campaign_wallet ? (
        <div className="rwa-actions">
          <button className="btn btn-primary" disabled={busy} onClick={() => void create()}>Create campaign wallet</button>
          <span className="muted small">A new Solana wallet made on the server for payouts. Deposit GUMMY and about {t.sol_needed ?? "0.01"} SOL to it.</span>
        </div>
      ) : (
        <p className="small">{auto ? "Deposit address: " : ""}{t.address ? <><span className="mono" title={t.address}>{auto ? t.address : short(t.address, 6)}</span> <Copy text={t.address} />{" "}
          <a href={`https://solscan.io/account/${t.address}`} target="_blank" rel="noopener noreferrer">Solscan ↗</a></> : <span className="muted">No treasury address set.</span>}</p>
      )}
      <div className="stats">
        <Stat label="GUMMY" value={num(t.balance)} tone={t.balance === null ? "neutral" : lowGummy ? "bad" : "good"} hint={t.checked_at ? `checked ${relativeTime(t.checked_at)}` : "not checked yet"} />
        <Stat label="Needed (GUMMY)" value={num(t.needed)} hint="budget × GUMMY per member" />
        {auto && <Stat label="SOL" value={t.sol === null || t.sol === undefined ? "–" : t.sol.toFixed(4)} tone={t.sol === null || t.sol === undefined ? "neutral" : lowSol ? "bad" : "good"}
                       hint={`about ${t.sol_needed ?? 0} needed (fees + new token accounts)`} />}
        {auto && t.payouts && <Stat label="Paid, last 24 h" value={num(t.payouts.sent_24h)} hint={`${num(t.payouts.held)} held for review · ${num(t.payouts.failed)} failed`} />}
      </div>
      {t.error && <div className="banner banner-error" role="alert">{t.error}</div>}
      {lowGummy && <div className="banner banner-warn">The wallet holds less GUMMY than the budget needs.</div>}
      {lowSol && <div className="banner banner-warn">Not enough SOL for fees: payouts would stop.</div>}
      {note && <div className="banner">{note}</div>}
      <ApiErrorBanner error={err} />
    </Card>
  );
}

function FunnelCard({ f }: { f: GummyAdmin["funnel"] }) {
  return (
    <Card title="Funnel">
      <div className="stats">
        <Stat label="People prompted" value={num(f.prompted_users)} hint={`${num(f.prompts_group)} in groups · ${num(f.prompts_dm)} by DM · ${num(f.prompts_shadow)} shadow`} />
        <Stat label="Cards shown" value={num(f.cards)} hint={`${num(f.clicks)} clicks`} />
        <Stat label="New Passports" value={num(f.registered)} hint={`conversion ${num(f.conversion_pct, "%")}`} />
        <Stat label="Wallets verified" value={num(f.wallets)} />
        <Stat label="Claims" value={num(f.claims)} hint={`${num(f.new_claims)} new · ${num(f.existing_claims)} existing members`} />
        <Stat label="Approved" value={num(f.approved)} />
        <Stat label="Sent" value={num(f.sent)} tone="good" />
        <Stat label="Rejected" value={num(f.rejected)} />
        <Stat label="Reserved GUMMY" value={num(f.reserved_tokens)} />
        <Stat label="Retained 7 days" value={num(f.retained_7d, "%")} hint={`30 days: ${num(f.retained_30d, "%")}`} />
        <Stat label="Opt-outs" value={num(f.optouts)} />
      </div>
    </Card>
  );
}

function ClaimsCard({ claims, reload }: { claims: GummyClaim[]; reload: () => Promise<void> }) {
  const [err, setErr] = useState<unknown>(null);
  async function act(c: GummyClaim, action: "approve" | "fulfill" | "reject") {
    setErr(null);
    let reference: string | null = null;
    let note = "";
    if (action === "fulfill") {
      reference = (window.prompt(`Solana transaction signature of the payout to ${c.wallet}:`) ?? "").trim();
      if (!reference) return;
      if (!SOLANA_SIG.test(reference)) { setErr(new ApiError("validation", "That doesn't look like a Solana transaction signature.")); return; }
    } else {
      const n = window.prompt(action === "reject" ? "Reason (internal note, not shown to the member):" : "Note (internal, optional):");
      if (n === null) return;
      note = n;
    }
    try { await post(`/rewards-admin/claims/${c.id}/${action}`, { note, reference }); await reload(); } catch (e) { setErr(e); }
  }
  return (
    <Card title={`Claims (${claims.length})`}>
      <ApiErrorBanner error={err} />
      {claims.length === 0 ? <Empty>No claims yet.</Empty> : (
        <table className="table">
          <thead><tr><th>Member</th><th>Status</th><th>Wallet</th><th>Flags</th><th>Requested</th><th /></tr></thead>
          <tbody>{claims.map((c) => (
            <tr key={c.id}>
              <td>@{c.member.username} <span className="muted small">rank {c.member.rank_level}{c.existing_member ? " · existing" : " · new"}</span></td>
              <td><Badge tone={CLAIM_TONE[c.status] ?? "neutral"}>{c.status}</Badge>
                {c.tx && <div className="small">{c.explorer ? <a href={c.explorer} target="_blank" rel="noopener noreferrer">{short(c.tx, 6)} ↗</a> : <span className="mono">{short(c.tx, 6)}</span>}</div>}</td>
              <td className="mono small"><span title={c.wallet}>{short(c.wallet)}</span> <Copy text={c.wallet} /></td>
              <td>{c.flags.length ? c.flags.map((f) => <Badge key={f} tone="warn">{f}</Badge>) : <span className="muted small">none</span>}</td>
              <td>{relativeTime(c.created_at)}</td>
              <td className="rwa-actions">{(ACTIONS[c.status] ?? []).map((a) => <button key={a} className="btn btn-sm" onClick={() => void act(c, a)}>{ACTION_LABEL[a]}</button>)}</td>
            </tr>
          ))}</tbody>
        </table>
      )}
    </Card>
  );
}

type FieldKey = keyof GummyConfig;
const FIELDS: { key: FieldKey; label: string; text?: boolean }[] = [
  { key: "amount", label: "GUMMY per member" },
  { key: "budget", label: "Budget (number of welcome rewards)" },
  { key: "treasury", label: "Treasury wallet address (Solana)", text: true },
  { key: "min_messages", label: "Messages needed in the Price Chat Telegram" },
  { key: "min_days", label: "Active days needed" },
  { key: "min_age_days", label: "First group message at least (days old)" },
  { key: "existing_min_rank", label: "Minimum rank for existing members" },
  { key: "group_gap_hours", label: "Hours between group prompts" },
  { key: "group_daily_cap", label: "Group prompts per day (max)" },
  { key: "user_cooldown_days", label: "Days before prompting the same person again" },
  { key: "user_lifetime_prompts", label: "Prompts per person, ever (max)" },
  { key: "dm_cooldown_days", label: "Days between DMs to the same person" },
  { key: "autodelete_minutes", label: "Delete group prompts after (minutes)" },
  { key: "auto_pay", label: "Pay automatically (1 = yes, 0 = by hand)" },
  { key: "auto_pay_daily_cap", label: "Automatic payouts per day (max)" },
  { key: "hold_flags", label: "Hold for review when flagged (comma list)", text: true },
];

function ConfigCard({ c, onChange }: { c: GummyConfig; onChange: (d: GummyAdmin) => void }) {
  const [v, setV] = useState<Record<string, string>>(() => Object.fromEntries(FIELDS.map((f) => [f.key, String(c[f.key] ?? "")])));
  const [err, setErr] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);
  async function save() {
    setErr(null); setSaved(false);
    const body: Record<string, unknown> = {};
    for (const f of FIELDS) {
      const val = f.text ? v[f.key].trim() : Number(v[f.key]);
      if (val !== c[f.key]) body[f.key] = val;
    }
    if (!Object.keys(body).length) { setSaved(true); return; }
    try { onChange(await request<GummyAdmin>(`${BASE}/config`, { method: "PUT", body: JSON.stringify(body) })); setSaved(true); } catch (e) { setErr(e); }
  }
  return (
    <Card title="Settings">
      <form className="rwa-form" onSubmit={(e) => { e.preventDefault(); void save(); }}>
        {FIELDS.map((f) => (
          <label key={f.key}>{f.label}
            <input className="input" type={f.text ? "text" : "number"} min={f.text ? undefined : 0} value={v[f.key]}
                   onChange={(e) => setV({ ...v, [f.key]: e.target.value })} autoComplete="off" />
          </label>
        ))}
        <div className="rwa-actions"><button className="btn btn-primary" type="submit">Save</button>{saved && <span className="muted small">Saved ✓</span>}</div>
        <ApiErrorBanner error={err} />
      </form>
    </Card>
  );
}
