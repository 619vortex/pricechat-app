import { useState } from "react";
import { request } from "../api/client";
import { useApi } from "../api/useApi";
import { ApiErrorBanner, Badge, Card, Empty, Loading, PageHeader, type Tone } from "../components/ui";
import { PredictionsAnalytics } from "./PredictionsAnalytics";

/** Admin › Community › Predictions: every call with its votes (by source), settlement evidence and audit trail; create a call for a day,
 *  resolve a held call by hand (with a logged reason), cancel (void: no XP, XP already written is reversed). The feature flag
 *  (PREDICTIONS_MODE off | preview | live) is a Railway variable: this page shows it but never changes it. */

type Q = {
  id: number; kind: string; title: string; status: string; outcome: string | null; ref_price: number | null; settle_price: number | null;
  settle_day: string; opens_at: string; locks_at: string; settles_at: string; calls: number; split: Record<string, number>;
  options: { key: string; label: string }[]; evidence: Record<string, unknown>; audit: { at: string; who: string; what: string; reason?: string }[];
  tg_chat: string; tg_message_id: number | null; votes_by: Record<string, number>; void_reason: string; created_by: string;
};
type List = { questions: Q[]; mode: string; group: string; preview_chat: boolean; preview_members: string[]; rules: Record<string, string>; players_week: number };

type Cov = { mode: string; active: string[]; public: string[]; calendar_until: string; oracle_tolerance: number;
  instruments: { key: string; name: string; category_label: string; coin: string; source: string; underlying: string; status: string; note: string;
    rolls: boolean; active: boolean; upcoming: { day: string; call: boolean; why: string | null; locks_at?: string; settles_at?: string }[] }[] };

/** Beyond crypto: every instrument, its settlement rule, whether it is scheduled, and the next 14 days (call or the reason for none). */
function Coverage() {
  const { data } = useApi(() => request<Cov>("/predictions/coverage?days=14"), 300_000);
  if (!data) return null;
  return (
    <Card title="Markets and data coverage" actions={<Badge tone={data.mode === "live" ? "good" : data.mode === "preview" ? "warn" : "neutral"}>{`expansion ${data.mode}`}</Badge>}>
      <div className="small stack">
        <div>PREDICTIONS_MULTI_MODE is <b>{data.mode}</b>. Scheduled: {data.active.join(", ")}. Public: {data.public.join(", ")}.
          {" "}Market calendar loaded to {data.calendar_until}. A settlement more than {(data.oracle_tolerance * 100).toFixed(1)}% from the oracle is held.</div>
        <table className="small"><thead><tr><th>Market</th><th>Settles on</th><th>Status</th><th>Next 14 days</th></tr></thead><tbody>
          {data.instruments.map((i) => (
            <tr key={i.key}>
              <td><b>{i.name}</b><div className="muted">{i.category_label} · {i.coin}</div></td>
              <td>{i.source}<div className="muted">{i.underlying}{i.rolls ? " · rolls" : ""}</div></td>
              <td><Badge tone={i.status === "ready" ? (i.active ? "good" : "neutral") : "warn"}>{i.status === "ready" ? (i.active ? "scheduled" : "off") : "needs owner"}</Badge>
                {i.note && <div className="muted">{i.note}</div>}</td>
              <td title={i.upcoming.filter((u) => !u.call).map((u) => `${u.day}: ${u.why}`).join("\n")}>
                {i.upcoming.map((u) => <span key={u.day} aria-label={`${u.day}: ${u.call ? "call" : u.why}`}
                  style={{ display: "inline-block", width: 10, height: 10, marginRight: 2, borderRadius: 2, background: u.call ? "#00e58f" : "rgba(255,255,255,.15)" }} />)}
              </td>
            </tr>
          ))}
        </tbody></table>
        <a href="/api/predictions/preview/digest.png" target="_blank" rel="noreferrer">Today's consolidated Telegram post (image)</a>
      </div>
    </Card>
  );
}

type AdminBattle = { id: number; kind: string; title: string; status: string; day: string; end_day: string; locks_at: string; end: string;
  players: number; split: Record<string, number>; options: { key: string; label: string; emoji: string }[]; void_reason: string; preset: string | null;
  result: { returns: Record<string, number>; void: Record<string, string>; winners: string[] } | null; roll: Record<string, number> | null;
  snaps: Record<string, { px?: Record<string, number>; missing?: Record<string, string>; done?: boolean }>; tg_message_id: number | null; tg_chat: string;
  audit: { at: string; who: string; what: string; reason?: string }[] };
type BattlesStatus = { mode: string; chat: string | null; battles: AdminBattle[]; presets: { key: string; title: string }[]; special_available: boolean;
  today: { start: string; locks_at: string; end: string; weekend: boolean; roll: boolean } | null;
  championship: { voter_key: string; right: number; played: number; crowd: number; position: number }[] };

/** Market Battles (PREDICTIONS_BATTLES off | preview | live, a Railway variable): status, today's window, recent battles with their
 *  snapshots, holds and roll adjustments, and the three preset special-battle buttons (one a day). */
function Battles() {
  const { data, reload } = useApi(() => request<BattlesStatus>("/predictions/battles"), 30_000);
  const [err, setErr] = useState<unknown>(null);
  const [reason, setReason] = useState("");
  async function post(path: string, body: unknown) {
    setErr(null);
    try { await request(path, { method: "POST", body: JSON.stringify(body) }); await reload(); } catch (e) { setErr(e); }
  }
  if (!data) return null;
  return (
    <Card title="Market Battles" actions={<Badge tone={data.mode === "live" ? "good" : data.mode === "preview" ? "warn" : "neutral"}>{`battles ${data.mode}`}</Badge>}>
      <div className="small stack">
        <div>PREDICTIONS_BATTLES is <b>{data.mode}</b>. Posts go to {data.chat ?? "nowhere (not set)"}. {data.mode === "live" ? "The old higher / lower calls are no longer posted to Telegram." : ""}</div>
        {data.today ? <div>Today: voting closes {t(data.today.locks_at)} UTC · window {t(data.today.start)} → {t(data.today.end)} UTC{data.today.weekend ? " (weekend battle)" : ""}{data.today.roll ? " · energy roll evening: break left out" : ""}</div>
          : <div className="muted">No battle today (NYSE closed).</div>}
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <span>Start today's special battle:</span>
          {data.presets.map((p) => <button key={p.key} className="btn" disabled={!data.special_available} onClick={() => post("/predictions/battles/special", { preset: p.key })}>{p.title}</button>)}
          {!data.special_available && <span className="muted">not available now (one a day, before voting closes, battles on)</span>}
        </div>
        <ApiErrorBanner error={err} />
        <table className="small"><thead><tr><th>Battle</th><th>Status</th><th>Picks</th><th>Result</th><th /></tr></thead><tbody>
          {data.battles.map((b) => (
            <tr key={b.id}>
              <td><b>#{b.id}</b> {b.kind === "special" ? b.title : "Main"}<div className="muted">{b.day} → {b.end_day} · {b.tg_message_id ? `posted ${b.tg_chat}` : "not posted"}</div></td>
              <td><Badge tone={TONE[b.status] ?? "neutral"}>{b.status}</Badge>{b.status === "held" && <div className="muted">{b.audit.filter((a) => a.what === "held").slice(-1)[0]?.reason}</div>}</td>
              <td>{b.players}: {b.options.map((o) => `${o.emoji} ${b.split[o.key] ?? 0}`).join(" ")}</td>
              <td>{b.result ? b.options.map((o) => `${o.emoji} ${o.key in b.result!.void ? "void" : `${b.result!.returns[o.key]?.toFixed(2)}%`}${b.result!.winners.includes(o.key) ? "🏆" : ""}`).join(" ")
                : b.status === "void" ? b.void_reason : Object.entries(b.snaps).map(([k, s]) => `${k} ${s.done ? "✓" : "…"}`).join(" ")}
                {b.roll && Object.keys(b.roll).length > 0 && <div className="muted">roll break left out: {Object.entries(b.roll).map(([c, v]) => `${c} ${v}%`).join(", ")}</div>}</td>
              <td>{b.status === "held" && <>
                <input aria-label="Reason" placeholder="Checked by hand because…" value={reason} onChange={(e) => setReason(e.target.value)} />
                <button className="btn" disabled={reason.trim().length < 5} onClick={() => post(`/predictions/battles/${b.id}/release`, { reason })}>Release</button></>}
                <a href={`/api/predictions/questions/${b.id}/card.png`} target="_blank" rel="noreferrer">card</a></td>
            </tr>
          ))}
        </tbody></table>
        {data.championship.length > 0 && <div>This week's championship: {data.championship.slice(0, 5).map((r) => `#${r.position} ${r.voter_key} ${r.right}/${r.played}`).join(" · ")}</div>}
      </div>
    </Card>
  );
}

const TONE: Record<string, Tone> = { open: "good", locked: "info", held: "warn", settled: "neutral", void: "bad", scheduled: "info" };
const usd = (v: number | null) => (v == null ? "—" : `$${v.toLocaleString("en-US", { maximumFractionDigits: v < 1000 ? 4 : 0 })}`);
const t = (iso: string) => iso.slice(5, 16).replace("T", " ");

function Row({ q, onChanged }: { q: Q; onChanged: () => void }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const [close, setClose] = useState("");
  const [reason, setReason] = useState("");
  async function post(path: string, body: unknown) {
    setBusy(true); setErr(null);
    try { await request(`/predictions/questions/${q.id}/${path}`, { method: "POST", body: JSON.stringify(body) }); onChanged(); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  }
  const label = (k: string | null) => q.options.find((o) => o.key === k)?.label ?? k ?? "—";
  return (
    <Card title={<span>#{q.id} {q.title} <span className="muted small">· {q.settle_day}</span></span>} actions={<Badge tone={TONE[q.status] ?? "neutral"}>{q.status}</Badge>}>
      <div className="stack small">
        <div>Opens {t(q.opens_at)} · locks {t(q.locks_at)} · settles {t(q.settles_at)} UTC · reference {usd(q.ref_price)}</div>
        <div><b>{q.calls}</b> calls: {q.options.map((o) => `${o.label} ${q.split[o.key] ?? 0}`).join(" · ")} · by source: {Object.entries(q.votes_by).map(([k, v]) => `${k} ${v}`).join(", ") || "none"}</div>
        {q.status === "settled" && <div>Result: <b>{label(q.outcome)}</b> at {usd(q.settle_price)} ({String(q.evidence.how ?? "")}{q.evidence.reason ? `: ${String(q.evidence.reason)}` : ""})</div>}
        {q.status === "void" && <div>Cancelled: {q.void_reason}</div>}
        <div className="muted">Group post: {q.tg_message_id ? `${q.tg_chat} #${q.tg_message_id}` : "not posted"}</div>
        <details><summary>Settlement evidence and audit</summary>
          <pre className="small" style={{ whiteSpace: "pre-wrap" }}>{JSON.stringify(q.evidence, null, 1)}</pre>
          <ul>{q.audit.map((a, i) => <li key={i}>{t(a.at)} · {a.who} · {a.what}{a.reason ? `: ${a.reason}` : ""}</li>)}</ul>
        </details>
        <a href={`/api/predictions/questions/${q.id}/card.png`} target="_blank" rel="noreferrer">The group post's image</a>
        <ApiErrorBanner error={err} />
        {q.status !== "void" && q.status !== "settled" && (
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
            {(q.status === "held" || q.status === "locked") && <>
              <input aria-label="Checked close" placeholder="Close you checked, e.g. 61234.5" value={close} onChange={(e) => setClose(e.target.value)} />
              <button className="btn" disabled={busy || !close || reason.trim().length < 5} onClick={() => post("resolve", { close: Number(close), reason })}>Resolve by hand</button>
            </>}
            <input aria-label="Reason" placeholder="Reason (logged and shown)" value={reason} onChange={(e) => setReason(e.target.value)} style={{ minWidth: 220 }} />
            <button className="btn" disabled={busy || reason.trim().length < 5} onClick={() => post("cancel", { reason })}>Cancel (void)</button>
          </div>
        )}
        {q.status === "settled" && (
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <input aria-label="Reason" placeholder="Reason to cancel a settled call" value={reason} onChange={(e) => setReason(e.target.value)} style={{ minWidth: 220 }} />
            <button className="btn" disabled={busy || reason.trim().length < 5} onClick={() => post("cancel", { reason })}>Cancel and reverse XP</button>
          </div>
        )}
      </div>
    </Card>
  );
}

export function PredictionsAdminPage() {
  const { data, failure, loading, reload } = useApi(() => request<List>("/predictions/questions?limit=60"), 30_000);
  const [kind, setKind] = useState<"daily" | "weekly">("daily");
  const [asset, setAsset] = useState("BTC");
  const [day, setDay] = useState(() => new Date().toISOString().slice(0, 10));
  const [err, setErr] = useState<unknown>(null);
  async function create() {
    setErr(null);
    try { await request("/predictions/questions", { method: "POST", body: JSON.stringify({ kind, day, asset }) }); await reload(); } catch (e) { setErr(e); }
  }
  return (
    <div className="stack">
      <PageHeader title="Predictions" subtitle="Free daily and weekly market calls for Predictor XP (never rank or money). Telegram and the Passport share one vote." />
      {!data ? (loading ? <Loading /> : <ApiErrorBanner error={failure} />) : (
        <>
          <Card title="Switch" actions={<Badge tone={data.mode === "live" ? "good" : data.mode === "preview" ? "warn" : "neutral"}>{data.mode}</Badge>}>
            <div className="small stack">
              <div>PREDICTIONS_MODE is <b>{data.mode}</b>. Group: {data.group}. {data.mode === "preview" ? `Preview posts go to the test chat${data.preview_chat ? "" : " (not set: nothing posts)"}; the Passport tab shows to ${data.preview_members.join(", ") || "nobody"}.` : ""}</div>
              <div className="muted">{data.players_week} players on this week's board. The switch is a Railway variable: changing it redeploys.</div>
            </div>
          </Card>
          <Battles />
          <Coverage />
          <PredictionsAnalytics />
          <Card title="Create a call for a day">
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }} className="small">
              <select aria-label="Kind" value={kind} onChange={(e) => setKind(e.target.value as "daily" | "weekly")}><option value="daily">Daily</option><option value="weekly">Weekly (a Monday)</option></select>
              <input aria-label="Market" value={asset} onChange={(e) => setAsset(e.target.value.toUpperCase())} style={{ width: 90 }} />
              <input aria-label="Day" type="date" value={day} onChange={(e) => setDay(e.target.value)} />
              <button className="btn primary" onClick={create}>Create</button>
              <span className="muted">The schedule creates them itself; use this for a missed day or a test. The reference close is read from Hyperliquid.</span>
            </div>
            <ApiErrorBanner error={err} />
          </Card>
          {data.questions.length === 0 ? <Empty>No calls yet.</Empty> : data.questions.map((q) => <Row key={`${q.id}-${q.status}`} q={q} onChanged={reload} />)}
          <details><summary className="small">Rules members see</summary><ul className="small">{Object.values(data.rules).map((r) => <li key={r}>{r}</li>)}</ul></details>
        </>
      )}
    </div>
  );
}
