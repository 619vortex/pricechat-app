import { useState, type ReactNode } from "react";
import { request } from "../api/client";
import { useApi } from "../api/useApi";
import { NewsroomCard } from "./NewsroomCard";
import { ApiErrorBanner, Badge, Card, Empty, Loading, PageHeader, Stat, relativeTime, type Tone } from "../components/ui";

/** Admin › Intelligence › Investigations: the live intelligence dashboard (Milestone 1, shadow). One read of
 *  GET /api/intel/investigations/dashboard every 30 s: connected sources and their health, detected events, active investigations, the AI's
 *  tool calls, evidence, verified conclusions and finished drafts with charts; a case opens its full timeline. The review buttons only
 *  record the owner's feedback (LEARN). Nothing on this page publishes, changes a switch or queues a job. */

export type DraftRow = { id: number; headline: string; verified: boolean; licence: string; blocked_by: string[]; review: string; has_chart: boolean };
export type Catalyst = { status?: string; url?: string; title?: string; at?: string; source?: string; searched?: string[]; leads?: { title: string; url: string }[] };
export type CaseRow = { id: number; key: string; origin: string; question: string; subject: string; asset_class: string; status: string; stage: string;
  planner: string; sources_queried: string[]; tool_calls: number; evidence_count: number; verified_pct: number | null; catalyst: Catalyst; verdict: string;
  confidence: string; score: number; opened_at: string; concluded_at: string | null; draft: DraftRow | null; error: string | null;
  trigger: Record<string, unknown> };
type Source = { tool: string; source_key: string | null; licence_class: string | null; calls: number; ok: number; last_at: string | null;
  last_error: string | null; median_ms: number | null; health: string };
type Call = { case_id: number; case: string; n: number; at: string; kind: string; actor: string; tool: string; ok: boolean; summary: string; ms: number };
export type Dashboard = { now: string; mode: string; counts: Record<string, number>; sources: Source[]; events: CaseRow[]; active: CaseRow[];
  tool_calls: Call[]; evidence: { total: number; verified: number }; conclusions: CaseRow[]; posts: CaseRow[]; stages: string[]; publishing: string };
type Step = { n: number; at: string; kind: string; actor: string; tool: string; args: Record<string, unknown>; ok: boolean; summary: string; ms: number;
  tokens: number; error: string | null };
type Evidence = { id: number; kind: string; role: string; claim: string; source_key: string; url: string; at: string | null; value: number | null;
  verified: boolean | null; recomputed: number | null; why: string; licence_class: string };
type Draft = { id: number; headline: string; body: string; x_text: string; writer: string; verified: boolean; problems: string[]; originality: number;
  band: string; licence: string; blocked_by: string[]; has_chart: boolean; review: string; review_reason: string;
  numbers: { key: string; text: string; ok: boolean; method?: string; recomputed?: number; why?: string }[] };
export type CaseDetail = CaseRow & { stages: Record<string, { at: string; note: string }>; hypotheses: { n: number; text: string; status: string }[];
  budget: Record<string, number>; steps: Step[]; evidence: Evidence[]; drafts: Draft[] };

const BASE = "/intel/investigations";
const STATUS_TONE: Record<string, Tone> = { verified: "good", rejected: "bad", concluded: "info", investigating: "warn", open: "warn", stale: "neutral" };
const HEALTH_TONE: Record<string, Tone> = { ok: "good", degraded: "warn", down: "bad", unused: "neutral" };
export const chartUrl = (draftId: number) => `/api${BASE}/drafts/${draftId}/chart.png`;

function Table({ head, children }: { head: string[]; children: ReactNode }) {
  return <div className="table-wrap"><table className="table"><thead><tr>{head.map((h) => <th key={h}>{h}</th>)}</tr></thead><tbody>{children}</tbody></table></div>;
}

export function catalystText(c: Catalyst): string {
  if (c.status === "verified") return `verified: ${c.title ?? c.source ?? ""}`;
  if (c.status === "none confirmed") return "no confirmed catalyst";
  return c.status ?? "—";
}

function Licence({ d }: { d: { licence: string; blocked_by: string[] } | null }) {
  if (!d) return <span className="muted">—</span>;
  return d.licence === "publishable" ? <Badge tone="good">would be publishable</Badge> : <Badge tone="bad">blocked: {d.blocked_by.join(", ") || "not verified"}</Badge>;
}

function Stages({ all, reached }: { all: string[]; reached: Record<string, { at: string; note: string }> }) {
  return (
    <div className="stack small" aria-label="Loop stages">
      {all.map((s) => <div key={s}><Badge tone={reached[s] ? "good" : "neutral"}>{s.toUpperCase()}</Badge> <span className="muted">{reached[s]?.note ?? "—"}</span></div>)}
    </div>
  );
}

function Review({ draft, onDone }: { draft: Draft; onDone: () => void }) {
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<unknown>(null);
  async function send(verdict: "good" | "rejected") {
    setErr(null);
    try {
      await request(`${BASE}/drafts/${draft.id}/review`, { method: "POST", body: JSON.stringify({ verdict, reason }) });
      onDone();
    } catch (e) { setErr(e); }
  }
  return (
    <div className="stack small">
      <ApiErrorBanner error={err} />
      <div className="muted">Feedback only: nothing is published. Current review: <b>{draft.review}</b>{draft.review_reason ? ` (${draft.review_reason})` : ""}</div>
      <div className="row">
        <button className="btn" onClick={() => void send("good")}>Approve as good</button>
        <input aria-label="Reject reason" placeholder="Why is it wrong or weak?" value={reason} onChange={(e) => setReason(e.target.value)} />
        <button className="btn" disabled={!reason.trim()} onClick={() => void send("rejected")}>Reject</button>
      </div>
    </div>
  );
}

function CaseView({ id, stages, onClose }: { id: number; stages: string[]; onClose: () => void }) {
  const { data, failure, loading, reload } = useApi<CaseDetail>(() => request<CaseDetail>(`${BASE}/cases/${id}`));
  if (loading && !data) return <Loading />;
  if (!data) return <ApiErrorBanner error={failure} />;
  const d = data.drafts[data.drafts.length - 1];
  return (
    <Card title={`Case ${data.id}: ${data.question}`} actions={<button className="btn sm" onClick={onClose}>Close</button>}>
      <div className="stack">
        <div className="row small">
          <Badge tone={STATUS_TONE[data.status] ?? "neutral"}>{data.status}</Badge> <span>planner: <b>{data.planner || "—"}</b></span>
          <span>catalyst: <b>{catalystText(data.catalyst)}</b></span>
          {data.catalyst.url && <a href={data.catalyst.url} target="_blank" rel="noreferrer">primary source</a>}
          {data.catalyst.searched && data.catalyst.searched.length > 0 && <span className="muted">checked: {data.catalyst.searched.join(", ")}</span>}
        </div>
        <Stages all={stages} reached={data.stages} />
        <h3>Hypotheses</h3>
        <ul className="small">{data.hypotheses.map((h) => <li key={h.n}>{h.text} <Badge tone={h.status === "supported" ? "good" : h.status === "refuted" ? "bad" : "neutral"}>{h.status}</Badge></li>)}</ul>
        <h3>Timeline</h3>
        <Table head={["#", "Kind", "Who", "Tool", "Arguments", "Result", "ms"]}>
          {data.steps.map((s) => (
            <tr key={s.n}><td>{s.n}</td><td>{s.kind}</td><td>{s.actor}</td><td>{s.tool || "—"}</td><td className="small mono">{JSON.stringify(s.args)}</td>
              <td className="small">{s.ok ? "" : <Badge tone="bad">failed</Badge>} {s.summary}</td><td>{s.ms}</td></tr>
          ))}
        </Table>
        <h3>Evidence</h3>
        <Table head={["Id", "Role", "Claim", "Source", "Recompute", "Licence"]}>
          {data.evidence.map((e) => (
            <tr key={e.id}><td>{e.id}</td><td><Badge tone={e.role === "catalyst" ? "good" : e.role === "lead" ? "warn" : "neutral"}>{e.role}</Badge></td>
              <td className="small">{e.claim}{e.why && e.kind !== "number" ? <span className="muted"> ({e.why})</span> : null}</td>
              <td className="small">{e.url ? <a href={e.url} target="_blank" rel="noreferrer">{e.source_key || "link"}</a> : e.source_key}{e.at ? ` · ${e.at.slice(0, 16)}` : ""}</td>
              <td>{e.kind !== "number" ? "—" : e.verified == null ? <span className="muted">not in the draft</span> : e.verified ? <Badge tone="good">recomputed {String(e.recomputed)}</Badge> : <Badge tone="bad">failed</Badge>}</td>
              <td className="small">{e.licence_class}</td></tr>
          ))}
        </Table>
        {d ? (
          <>
            <h3>Draft (private preview)</h3>
            <div className="row small"><Badge tone={d.verified ? "good" : "bad"}>{d.verified ? "verified" : "not verified"}</Badge> <Licence d={d} />
              <span>writer {d.writer} · originality {d.originality} ({d.band})</span></div>
            <p><b>{d.headline}</b></p>
            <pre className="small" style={{ whiteSpace: "pre-wrap" }}>{d.x_text || d.body}</pre>
            {d.problems.length > 0 && <ul className="small">{d.problems.map((p) => <li key={p}>{p}</li>)}</ul>}
            {d.has_chart && <img src={chartUrl(d.id)} alt={`Chart for case ${data.id}`} style={{ maxWidth: "100%" }} />}
            <Review draft={d} onDone={() => void reload()} />
          </>
        ) : <Empty>No draft: {data.error ?? "the case has not concluded"}</Empty>}
      </div>
    </Card>
  );
}

export function InvestigationsAdminPage() {
  const { data, failure, loading } = useApi<Dashboard>(() => request<Dashboard>(`${BASE}/dashboard`), 30_000);
  const [open, setOpen] = useState<number | null>(null);
  if (loading && !data) return <Loading />;
  if (!data) return <ApiErrorBanner error={failure} />;
  const row = (c: CaseRow) => (
    <tr key={c.id}>
      <td><button className="btn sm" onClick={() => setOpen(c.id)}>Case {c.id}</button></td>
      <td className="small">{c.question}</td>
      <td><Badge tone={STATUS_TONE[c.status] ?? "neutral"}>{c.status}</Badge> <span className="muted small">{c.stage}</span></td>
      <td className="small">{c.planner || "—"}</td>
      <td className="small">{c.sources_queried.join(", ") || "—"}</td>
      <td>{c.evidence_count}</td>
      <td>{c.verified_pct == null ? "—" : `${c.verified_pct}%`}</td>
      <td className="small">{catalystText(c.catalyst)}</td>
      <td><Licence d={c.draft} /></td>
    </tr>
  );
  const head = ["", "Trigger", "Status", "Planner", "Sources queried", "Evidence", "Verified", "Catalyst", "Licence"];
  return (
    <div className="stack">
      <PageHeader title="Investigations" subtitle={`Live intelligence dashboard · mode ${data.mode} · ${data.publishing} · refreshed every 30 s`} />
      <ApiErrorBanner error={failure} />
      <div className="stats">
        {Object.entries(data.counts).map(([k, v]) => <Stat key={k} label={k} value={v} tone={STATUS_TONE[k] ?? "neutral"} />)}
        <Stat label="evidence" value={data.evidence.total} hint={`${data.evidence.verified} numbers recomputed`} />
      </div>
      <Card title="Loop">
        <div className="row small">{data.stages.map((s) => <Badge key={s} tone="info">{s.toUpperCase()}</Badge>)}</div>
        <p className="muted small">PUBLISH is private preview only; LEARN is your review below.</p>
      </Card>
      <NewsroomCard />
      {open != null && <CaseView id={open} stages={data.stages} onClose={() => setOpen(null)} />}
      <Card title="Connected sources">
        <Table head={["Tool", "Source", "Licence", "Calls", "Health", "Median", "Last error"]}>
          {data.sources.map((s) => (
            <tr key={s.tool}><td>{s.tool}</td><td className="small">{s.source_key || "computed"}</td><td className="small">{s.licence_class}</td>
              <td>{s.ok}/{s.calls}</td><td><Badge tone={HEALTH_TONE[s.health] ?? "neutral"}>{s.health}</Badge></td>
              <td>{s.median_ms == null ? "—" : `${s.median_ms} ms`}</td><td className="small">{s.last_error ?? ""}</td></tr>
          ))}
        </Table>
      </Card>
      <Card title={`Finished original posts (${data.posts.length})`}>
        {data.posts.length === 0 ? <Empty>No verified draft yet.</Empty> : (
          <div className="stack">
            {data.posts.map((c) => (
              <div key={c.id} className="row">
                {c.draft?.has_chart && <img src={chartUrl(c.draft.id)} alt={`Chart for case ${c.id}`} style={{ width: 240 }} />}
                <div className="stack small"><b>{c.draft?.headline}</b><span>{catalystText(c.catalyst)} · score {c.score}</span>
                  <Licence d={c.draft} /><button className="btn sm" onClick={() => setOpen(c.id)}>Open case {c.id}</button></div>
              </div>
            ))}
          </div>
        )}
      </Card>
      <Card title={`Active investigations (${data.active.length})`}>
        {data.active.length === 0 ? <Empty>None running right now.</Empty> : <Table head={head}>{data.active.map(row)}</Table>}
      </Card>
      <Card title="AI tool calls">
        {data.tool_calls.length === 0 ? <Empty>No tool calls yet.</Empty> : (
          <Table head={["When", "Case", "Who", "Tool", "Result", "ms"]}>
            {data.tool_calls.map((t) => (
              <tr key={`${t.case_id}-${t.n}`}><td className="small">{relativeTime(t.at)}</td><td>{t.case_id} {t.case}</td><td className="small">{t.actor}</td>
                <td>{t.tool || t.kind}</td><td className="small">{t.ok ? "" : <Badge tone="bad">failed</Badge>} {t.summary}</td><td>{t.ms}</td></tr>
            ))}
          </Table>
        )}
      </Card>
      <Card title={`Verified conclusions and rejects (${data.conclusions.length})`}>
        {data.conclusions.length === 0 ? <Empty>Nothing concluded yet.</Empty> : <Table head={head}>{data.conclusions.map(row)}</Table>}
      </Card>
      <Card title={`Detected events (${data.events.length})`}>
        {data.events.length === 0 ? <Empty>No detections yet.</Empty> : <Table head={head}>{data.events.map(row)}</Table>}
      </Card>
    </div>
  );
}
