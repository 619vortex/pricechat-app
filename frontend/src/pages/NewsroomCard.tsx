import { useState } from "react";
import { request } from "../api/client";
import { useApi } from "../api/useApi";
import { ApiErrorBanner, Badge, Card, Empty, relativeTime, type Tone } from "../components/ui";

/** The shadow newsroom inside Admin › Intelligence › Investigations: what was discovered, what the desk decided and why, which sources are
 *  cleared, and what it learned from the owner's verdicts. One read of GET /api/intel/investigations/newsroom every 30 s. A verdict is feedback
 *  only: nothing here publishes. */

type Decision = "lead" | "run" | "hold" | "reject";
type Post = { id: number; text: string; picture: boolean; url: string; publishable: boolean; blocked_by: string[]; review: string; reason: string; event_at: string | null;
  desk: { decision?: Decision; score?: number; why?: string[] } };
type Lesson = { about: string; type: string; good: number; bad: number; weight: number };
export type Newsroom = { posts: Post[]; left: { title: string; url: string; why: string[] | string }[]; waiting: { title: string; found: string }[]; lanes: { lane: string; ok_at: string | null; fails: number; error: string | null }[];
  sources: { key: string; name: string; stories: number; cleared: boolean }[]; drafts_today: number;
  memory: { verdicts: { good: number; rejected: number }; agreement: number | null; lessons: Lesson[]; week: Record<Decision, number>; readers: boolean } };

const BASE = "/intel/investigations";
const NAME: Record<Decision, string> = { lead: "Lead", run: "Run", hold: "Held", reject: "Rejected" };
const TONE: Record<Decision, Tone> = { lead: "good", run: "info", hold: "warn", reject: "neutral" };
const VIEWS = ["Stories", "Held and rejected", "Live discovery", "Sources", "Learning"] as const;

function Story({ p, onDone }: { p: Post; onDone: () => void }) {
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<unknown>(null);
  const [first, ...rest] = p.text.split("\n");
  async function send(verdict: "good" | "rejected") {
    setErr(null);
    try {
      await request(`${BASE}/drafts/${p.id}/review`, { method: "POST", body: JSON.stringify({ verdict, reason }) });
      onDone();
    } catch (e) { setErr(e); }
  }
  return (
    <div className="row">
      {p.picture && <img src={`/api${BASE}/drafts/${p.id}/chart.png`} alt={first} loading="lazy" style={{ width: 240 }} />}
      <div className="stack small">
        <b>{first}</b>
        <span style={{ whiteSpace: "pre-line" }}>{rest.join("\n").trim()}</span>
        <div>
          {p.desk.decision && <Badge tone={TONE[p.desk.decision]}>{NAME[p.desk.decision]}, {p.desk.score} of 100</Badge>}{" "}
          {p.publishable ? <Badge tone="good">sources cleared</Badge> : <Badge tone="bad">not cleared: {p.blocked_by.join(", ")}</Badge>}{" "}
          {p.url && <a href={p.url} target="_blank" rel="noreferrer">source</a>}
        </div>
        {p.desk.why && <span className="muted">{p.desk.why.join("; ")}</span>}
        <ApiErrorBanner error={err} />
        {p.review !== "pending" && <span>Your verdict: <b>{p.review === "good" ? "worth telling" : "not wanted"}</b>{p.reason ? `, ${p.reason}` : ""}</span>}
        <div className="row">
          <button className="btn sm" onClick={() => void send("good")}>Worth telling</button>
          <input aria-label={`Why story ${p.id} is not wanted`} placeholder="Why not?" value={reason} onChange={(e) => setReason(e.target.value)} />
          <button className="btn sm" disabled={!reason.trim()} onClick={() => void send("rejected")}>Not wanted</button>
        </div>
      </div>
    </div>
  );
}

export function NewsroomCard() {
  const { data, failure, reload } = useApi<Newsroom>(() => request<Newsroom>(`${BASE}/newsroom`), 30_000);
  const [view, setView] = useState<(typeof VIEWS)[number]>("Stories");
  if (!data) return <Card title="Newsroom"><ApiErrorBanner error={failure} /></Card>;
  const good = (p: Post) => !p.desk.decision || p.desk.decision === "lead" || p.desk.decision === "run";
  const list = data.posts.filter((p) => good(p) === (view === "Stories"));
  const m = data.memory;
  return (
    <Card title={`Newsroom: ${data.drafts_today} stories in 24 hours, none published`}>
      <div className="stack">
        <ApiErrorBanner error={failure} />
        <div className="row" role="tablist" aria-label="Newsroom">
          {VIEWS.map((v) => <button key={v} role="tab" aria-selected={v === view} className={`btn sm${v === view ? " primary" : ""}`} onClick={() => setView(v)}>{v}</button>)}
        </div>
        {(view === "Stories" || view === "Held and rejected") && (list.length ? list.slice(0, 40).map((p) => <Story key={p.id} p={p} onDone={() => void reload()} />) : <Empty>Nothing here yet.</Empty>)}
        {view === "Live discovery" && <>
          <ul className="small">{data.lanes.map((l) => <li key={l.lane}>{l.lane.replaceAll("_", " ")}: {l.ok_at ? `last good pass ${relativeTime(l.ok_at)}` : "not run yet"} {l.fails > 0 && <Badge tone="bad">{l.fails} failed: {l.error}</Badge>}</li>)}</ul>
          <h3>Waiting to be read</h3>
          {data.waiting.length ? <ul className="small">{data.waiting.map((w) => <li key={w.title + w.found}>{w.title}</li>)}</ul> : <Empty>Nothing is waiting.</Empty>}
          <h3>Read and not used</h3>
          <ul className="small">{data.left.slice(0, 40).map((x, i) => <li key={i}>{x.url ? <a href={x.url} target="_blank" rel="noreferrer">{x.title}</a> : x.title} <span className="muted">{[x.why].flat().join("; ")}</span></li>)}</ul>
        </>}
        {view === "Sources" && <div className="table-wrap"><table className="table"><thead><tr><th>Source</th><th>Stories in seven days</th><th>Publishing</th></tr></thead>
          <tbody>{data.sources.map((s) => <tr key={s.key}><td>{s.name}</td><td>{s.stories}</td><td><Badge tone={s.cleared ? "good" : "bad"}>{s.cleared ? "cleared" : "not cleared"}</Badge></td></tr>)}</tbody></table></div>}
        {view === "Learning" && <>
          <p className="small">{m.verdicts.good + m.verdicts.rejected ? `${m.verdicts.good} judged worth telling, ${m.verdicts.rejected} not wanted.` : "No verdicts yet. Each one changes what is led with, held and rejected."}
            {m.agreement != null && ` The desk's own decision agreed ${m.agreement}% of the time.`} {m.readers ? "Readers' views are counted." : "No readers' numbers are counted yet."}</p>
          {m.lessons.length > 0 && <div className="table-wrap"><table className="table"><thead><tr><th>Stories with</th><th>Wanted</th><th>Not wanted</th><th>Effect</th></tr></thead>
            <tbody>{m.lessons.map((l) => <tr key={l.type + l.about}><td>{l.type}: {l.about}</td><td>{l.good}</td><td>{l.bad}</td><td>{l.weight > 0 ? "+" : ""}{Math.round(l.weight * 20)} points</td></tr>)}</tbody></table></div>}
        </>}
      </div>
    </Card>
  );
}
