import { useState } from "react";
import { request } from "../api/client";
import { useApi } from "../api/useApi";
import { ApiErrorBanner, Badge, Card, Empty, Loading, PageHeader, type Tone } from "../components/ui";

/** Admin › Publishing › Telegram Pulse (owner, 2026-12-03): one ranking of what is trending across Trending Topics, Radar early themes,
 *  News Desk events the Terminal skipped and the owner's /pulse submissions, with scope, verification, stage and our own draft.
 *  PULSE_MODE (off | shadow | approval), PULSE_OWN_METRICS and PULSE_OWN_VIEWS are Railway variables: shown here, never changed here.
 *  Nothing publishes on its own: Approve sends only in approval mode. Separate from the Terminal tabs. */

type Source = { name: string | null; url: string | null; kind: string };
type Story = { id: number; title: string; origin: string; origins: string[]; category: string | null; score: number | null; stage: string | null;
  why: string | null; scope_ok: boolean | null; scope_reason: string | null; verified: boolean | null; verified_by: string[] | null;
  verify_reason: string | null; sources: Source[]; status: string; ready: string; can_approve: boolean; proposed: string; draft_ok: boolean;
  draft_reason: string; photo: Record<string, unknown> | null; has_photo: boolean; would_publish_at: string | null; first_seen: string | null;
  coverage: string | null; coverage_reason: string | null; lead_minutes: number | null; link: string | null;
  signals: { independent: number; inputs: string[]; signals: string[]; growth_per_hour?: number | null } };
type Measurement = { name: string; state: string; how: string };
type OwnLane = { posts: number; median_detection_to_post_min: number | null };
type Overview = { modes: Record<string, string>; measurements: Measurement[]; approve_enabled: boolean; automatic: string;
  recommended: Story[]; emerging: Story[]; missed: Story[]; opportunities: Story[]; excluded: { id: number; title: string; reason: string }[];
  decisions: { at: string; candidate: number; kind: string; ok: boolean; reason: string }[]; counts: Record<string, number>;
  own: { days: number; posts: number; per_day: number; lanes: Record<string, OwnLane>; source: string };
  subscribers?: unknown; lanes?: { lanes: Record<string, { posts: number; median_reactions: number | null }> } };
type Report = { ok: boolean; message: string; candidate?: number; verified?: boolean; by?: string[]; stage?: string; proposed?: string };

const STAGE_TONE: Record<string, Tone> = { emerging: "good", accelerating: "warn", mainstream: "neutral", steady: "neutral" };
const MODE_TONE: Record<string, Tone> = { approval: "good", shadow: "warn", off: "neutral" };
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "—");

function StoryCard({ s, onDone }: { s: Story; onDone: () => void }) {
  const [text, setText] = useState(s.proposed);
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  async function act(kind: "approve" | "reject") {
    setBusy(true); setErr(null);
    try {
      await request(`/pulse/candidates/${s.id}/${kind}`, { method: "POST", body: JSON.stringify(kind === "approve" ? { text: text !== s.proposed ? text : null } : { note: "" }) });
      onDone();
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  return (
    <div className="stack" style={{ borderBottom: "1px solid var(--border, #333)", paddingBottom: 10, marginBottom: 10 }}>
      <ApiErrorBanner error={err} />
      <div><b>{s.title}</b>{" "}
        {s.stage && <Badge tone={STAGE_TONE[s.stage] ?? "neutral"}>{s.stage}</Badge>}{" "}
        <span className="muted small">score {s.score ?? "—"} · {s.category ?? "—"}</span></div>
      {s.why && <div className="small">Why it's trending: {s.why}</div>}
      <div className="small muted">Signals: {s.signals.independent} independent · inputs {s.signals.inputs.join(", ") || "—"}
        {s.signals.signals.length ? ` · signals only: ${s.signals.signals.join(", ")}` : ""}</div>
      <div className="small">{s.verified ? "Verified" : "Not verified"}: {s.verify_reason ?? "—"}</div>
      <div className="small muted">Scope: {s.scope_reason ?? "—"}</div>
      {s.proposed ? <textarea rows={4} value={text} aria-label="Proposed post" onChange={(e) => setText(e.target.value)} disabled={!s.can_approve} />
        : <div className="small muted">No draft yet{s.draft_reason ? `: ${s.draft_reason}` : ""}</div>}
      <div className="small muted">Picture: {s.has_photo ? "licensed photo" : "text only"} · first seen {when(s.first_seen)}</div>
      <div className="small"><b>{s.ready}</b></div>
      {s.can_approve && (
        <div className="row">
          <button className="btn sm" disabled={busy} onClick={() => act("approve")}>Approve and send</button>{" "}
          <button className="btn sm" disabled={busy} onClick={() => act("reject")}>Reject</button>
        </div>
      )}
    </div>
  );
}

function Submit({ onDone }: { onDone: () => void }) {
  const [text, setText] = useState("");
  const [rep, setRep] = useState<Report | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  async function go() {
    setBusy(true); setErr(null); setRep(null);
    try { setRep(await request<Report>("/pulse/submit", { method: "POST", body: JSON.stringify({ text }) })); onDone(); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  }
  return (
    <Card title="Submit a story">
      <ApiErrorBanner error={err} />
      <div className="row">
        <input style={{ flex: 1 }} value={text} placeholder="A headline or a link" aria-label="Headline or link" onChange={(e) => setText(e.target.value)} />
        <button className="btn sm" disabled={busy || text.trim().length < 3} onClick={go}>{busy ? "Looking into it…" : "Investigate"}</button>
      </div>
      <p className="muted small">Same as /pulse in your private chat with the bot. Telegram links are never opened: type the headline too.</p>
      {rep && <pre className="small" style={{ whiteSpace: "pre-wrap" }}>{rep.message}</pre>}
    </Card>
  );
}

function List({ title, items, onDone, empty }: { title: string; items: Story[]; onDone: () => void; empty: string }) {
  return (
    <Card title={`${title} (${items.length})`}>
      {items.length ? items.map((s) => <StoryCard key={s.id} s={s} onDone={onDone} />) : <Empty>{empty}</Empty>}
    </Card>
  );
}

export function TelegramPulsePage() {
  const { data, error, loading, reload } = useApi(() => request<Overview>("/pulse"), 60_000);
  if (loading && !data) return <Loading />;
  if (!data) return <ApiErrorBanner error={error} />;
  const m = data.modes;
  return (
    <div className="stack">
      <PageHeader title="Telegram Pulse" subtitle="What is trending, verified and in scope, with our own draft. Nothing publishes on its own." />
      <ApiErrorBanner error={error} />
      <Card title="Modes (Railway variables, read-only)">
        <div className="row small">
          <span>PULSE_MODE <Badge tone={MODE_TONE[m.mode] ?? "neutral"}>{m.mode}</Badge></span>{" "}
          <span>PULSE_OWN_METRICS <Badge tone="neutral">{m.own_metrics}</Badge></span>{" "}
          <span>PULSE_OWN_VIEWS <Badge tone="neutral">{m.own_views}</Badge></span>{" "}
          <span className="muted">Automatic publishing: {data.automatic}</span>
        </div>
        {m.mode === "off" && <p className="small muted">PULSE_MODE is off: no stories are collected. Set it to shadow to watch what Pulse would do.</p>}
      </Card>
      <List title="Recommended stories" items={data.recommended} onDone={reload} empty="Nothing ready yet." />
      <Submit onDone={reload} />
      <List title="Emerging" items={data.emerging} onDone={reload} empty="No emerging stories." />
      <List title="Missed (verified, in scope, not covered)" items={data.missed} onDone={reload} empty="Nothing missed." />
      <List title="Opportunities and decisions" items={data.opportunities} onDone={reload} empty="None." />
      <Card title="Our channel">
        <p className="small muted">{data.own.posts} posts in {data.own.days} days ({data.own.per_day}/day), from {data.own.source}.</p>
        <table className="small"><thead><tr><th>Lane</th><th>Posts</th><th>Median detection → post (min)</th>
          {data.lanes && <th>Median reactions</th>}</tr></thead>
          <tbody>{Object.entries(data.own.lanes).map(([k, v]) => (
            <tr key={k}><td>{k}</td><td>{v.posts}</td><td>{v.median_detection_to_post_min ?? "—"}</td>
              {data.lanes && <td>{data.lanes.lanes[k]?.median_reactions ?? "—"}</td>}</tr>))}</tbody></table>
      </Card>
      <Card title="Measurements">
        <table className="small"><tbody>{data.measurements.map((x) => (
          <tr key={x.name}><td>{x.name}</td><td><Badge tone={x.state === "on" ? "good" : "neutral"}>{x.state}</Badge></td><td className="muted">{x.how}</td></tr>))}
        </tbody></table>
      </Card>
      <Card title="Excluded (out of scope)">
        {data.excluded.length ? <ul className="small">{data.excluded.map((x) => <li key={x.id}>{x.title} — <span className="muted">{x.reason}</span></li>)}</ul>
          : <Empty>None.</Empty>}
      </Card>
      <Card title="Decision log">
        {data.decisions.length ? <ul className="small">{data.decisions.slice(0, 40).map((d, i) => (
          <li key={i}>{when(d.at)} · #{d.candidate} · {d.kind} · {d.ok ? "ok" : "no"} — <span className="muted">{d.reason}</span></li>))}</ul>
          : <Empty>No decisions yet.</Empty>}
      </Card>
    </div>
  );
}
