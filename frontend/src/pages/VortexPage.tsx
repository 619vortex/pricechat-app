import { useState } from "react";
import { AI_TIMEOUT_MS, request } from "../api/client";
import { useApi } from "../api/useApi";
import { ApiErrorBanner, Badge, Card, Empty, Loading, PageHeader, Stat, relativeTime, type Tone } from "../components/ui";
import { VortexAssist, type VortexCfg } from "./TradingOS";
import { BRAND } from "../brand";

/** Admin › System › Vortex (owner, 2026-11-30). The owner's home AI on one page: whether it's connected, asking it something directly,
 *  the work it did (trade checks from /help in the bot, the AI Investment Committee's calls, the owner's own questions) and its
 *  settings and token (the same controls as Trading OS › Settings). A question goes to Vortex over the channel it already polls and
 *  the answer is shown here only; nothing is posted anywhere. */

type Check = { id: string; kind: string; status: string; question: string; answer: string; created_at: string; seconds: number | null };
type Call = { id: string; role: string; tier: string; status: string; model: string | null; tokens_in: number | null; tokens_out: number | null;
  created_at: string; seconds: number | null; question: string | null; answer: string | null };
export type VortexOverview = { assist: VortexCfg; llm_pending: number; last_24h: { checks: Record<string, number>; llm: Record<string, number> };
  checks: Check[]; calls: Call[] };
type Answer = { id: string; text: string; model: string; tokens_in: number; tokens_out: number; seconds: number };

const STATUS_TONE: Record<string, Tone> = { answered: "good", fallback: "warn", pending: "info", claimed: "info", failed: "bad", expired: "bad" };
const ROLE: Record<string, string> = { owner: "You asked" };
const sum = (m: Record<string, number>) => Object.values(m).reduce((a, b) => a + b, 0);
const secs = (n: number | null) => (n == null ? "—" : `${n} s`);

function Ask({ online, tokenSet, onAsked }: { online: boolean; tokenSet: boolean; onAsked: () => void }) {
  const [q, setQ] = useState("");
  const [tier, setTier] = useState<"fast" | "deep">("fast");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const [res, setRes] = useState<(Answer & { question: string }) | null>(null);
  async function ask() {
    setBusy(true); setErr(null);
    try {
      const a = await request<Answer>("/tradingos/admin/vortex/ask", { method: "POST", body: JSON.stringify({ question: q, tier }) }, AI_TIMEOUT_MS);
      setRes({ ...a, question: q });
      setQ("");
      onAsked();
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  return (
    <Card title="Ask your private Vortex">
      {!tokenSet ? <p className="muted">Vortex has no token yet: set one under Settings below, and the same value in Vortex's .env as VORTEX_ASSIST_TOKEN.</p>
        : !online ? <p className="muted">Vortex is away. Start it on the PC; questions open again as soon as it checks in.</p> : null}
      <div className="tba-settings">
        <label className="tba-field"><span>Your question</span>
          <textarea rows={4} value={q} maxLength={4000} placeholder="Ask Vortex anything…" onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && q.trim() && !busy) void ask(); }} /></label>
        <div className="btn-group">
          <label className="tba-check"><input type="radio" name="vx-tier" checked={tier === "fast"} onChange={() => setTier("fast")} /><span>Quick answer</span></label>
          <label className="tba-check"><input type="radio" name="vx-tier" checked={tier === "deep"} onChange={() => setTier("deep")} /><span>Think longer</span></label>
          <button className="btn btn-primary" disabled={busy || !q.trim() || !online || !tokenSet} onClick={() => void ask()}>
            {busy ? "Vortex is thinking…" : "Ask"}</button>
          <span className="muted small">Ctrl+Enter sends. Vortex has up to 85 seconds to answer.</span>
        </div>
        {err ? <ApiErrorBanner error={err} /> : null}
        {res && <div className="card" style={{ padding: 12, marginTop: 8 }}>
          <p className="muted small">You: {res.question}</p>
          <p style={{ whiteSpace: "pre-wrap" }}>{res.text}</p>
          <p className="muted small">{res.model} · {res.seconds} s · {res.tokens_in} in / {res.tokens_out} out</p>
        </div>}
      </div>
    </Card>
  );
}

export function VortexPage() {
  const ov = useApi(() => request<VortexOverview>("/tradingos/admin/vortex/overview"), 20000);
  if (ov.failure && !ov.data) return <><PageHeader title={BRAND.privateVortex} /><ApiErrorBanner error={ov.failure} /></>;
  if (!ov.data) return <><PageHeader title={BRAND.privateVortex} /><Loading /></>;
  const d = ov.data;
  const a = d.assist;
  return (
    <>
      <PageHeader title={BRAND.privateVortex} subtitle="Your home AI: whether it's connected, ask it something, what it did, and its settings." />
      <div className="stats">
        <Stat label="Status" value={a.online ? "Online" : "Away"} tone={a.online ? "good" : "neutral"} hint={`last seen ${relativeTime(a.last_seen)}`} />
        <Stat label="Waiting for your Vortex" value={a.pending + d.llm_pending} hint={`${a.pending} trade checks · ${d.llm_pending} AI calls`} />
        <Stat label="Trade checks, 24 h" value={sum(d.last_24h.checks)} hint={`${d.last_24h.checks.answered ?? 0} answered by your Vortex · ${d.last_24h.checks.fallback ?? 0} by the bot`} />
        <Stat label="AI calls, 24 h" value={sum(d.last_24h.llm)} hint={`${d.last_24h.llm.answered ?? 0} answered · ${(d.last_24h.llm.expired ?? 0) + (d.last_24h.llm.failed ?? 0)} missed`}
          tone={(d.last_24h.llm.expired ?? 0) + (d.last_24h.llm.failed ?? 0) ? "warn" : "neutral"} />
      </div>

      <Ask online={a.online} tokenSet={a.token_set} onAsked={() => void ov.reload()} />

      <Card title="AI calls (committee and your questions)">
        {!d.calls.length ? <Empty>None yet.</Empty> : (
          <div className="table-wrap"><table className="table">
            <thead><tr>{["When", "From", "Tier", "Status", "Model", "Tokens", "Took", "Question / answer"].map((h) => <th key={h}>{h}</th>)}</tr></thead>
            <tbody>{d.calls.map((c) => (
              <tr key={c.id}>
                <td>{relativeTime(c.created_at)}</td><td>{ROLE[c.role] ?? `Committee: ${c.role}`}</td><td>{c.tier}</td>
                <td><Badge tone={STATUS_TONE[c.status] ?? "neutral"}>{c.status}</Badge></td><td>{c.model ?? "—"}</td>
                <td>{c.tokens_out != null ? `${c.tokens_in ?? 0} / ${c.tokens_out}` : "—"}</td><td>{secs(c.seconds)}</td>
                <td className="small">{c.question ? <><b>{c.question}</b>{c.answer && <div className="muted">{c.answer}</div>}</> : <span className="muted">—</span>}</td>
              </tr>))}</tbody>
          </table></div>)}
      </Card>

      <Card title="Trade checks (/help in the bot)">
        {!d.checks.length ? <Empty>None yet.</Empty> : (
          <div className="table-wrap"><table className="table">
            <thead><tr>{["When", "Kind", "Status", "Took", "Question", "Answer"].map((h) => <th key={h}>{h}</th>)}</tr></thead>
            <tbody>{d.checks.map((c) => (
              <tr key={c.id}>
                <td>{relativeTime(c.created_at)}</td><td>{c.kind}</td>
                <td><Badge tone={STATUS_TONE[c.status] ?? "neutral"}>{c.status === "fallback" ? "bot answered" : c.status}</Badge></td>
                <td>{secs(c.seconds)}</td><td className="small">{c.question}</td><td className="small muted">{c.answer || "—"}</td>
              </tr>))}</tbody>
          </table></div>)}
      </Card>

      <VortexAssist v={{ ...a, online: a.online, pending: a.pending }} onSaved={() => void ov.reload()} />
    </>
  );
}
