import { useState } from "react";
import { request } from "../../api/client";
import { useApi } from "../../api/useApi";

/** Terminal › Settings › AI Editor (owner, 2026-11-29: "Make AI the editorial decision-maker, with deterministic verification and safety
 *  rules ... Start in shadow mode"). The editor's record: coverage of Watcher.Guru's stories against the rules, accuracy from what
 *  happened (benchmark desks, market reaction, your verdicts), confirmation→release speed, its lessons, the criteria for publishing
 *  authority, and recent decisions you can mark right or wrong. Shadow: nothing here posts. */

type Decision = { id: number; title: string; lane: string; first_seen: string; decision: string | null; urgency: string | null; priority: number | null;
  beat: string | null; why: string | null; angle: string | null; confidence: number | null; confirmed_at: string | null; confirmed_by?: string | null;
  floor: string | null; floor_reason: string | null; would_publish_at: string | null; status: string; model: string | null; label: boolean | null;
  correct: boolean | null; outcome: string | null; owner?: string | null; sources: number };
type Day = { day: string; n?: number; correct?: number; pub?: number; pub_ok?: number; rel?: number; rel_hit?: number };
export type EditorRecord = { mode: string; days: number; prompt_version: string; last_pass?: { at: string } | null;
  counts: Record<string, number>; coverage: { wg_in_scope: number; ai: number; rules: number; ai_pct: number | null; rules_pct: number | null };
  accuracy: { precision_pct: number | null; recall_pct: number | null; agreement_pct: number | null; owner_overrides: number; floor_held: Record<string, number> };
  speed: { ai_median_min: number | null; ai_p90_min: number | null; actual_median_min: number | null; target_min: number };
  daily: Day[]; lessons: { kind: string; beat: string; n: number; text: string }[]; lesson_history: { day: string; n: number }[];
  authority: { days_in_shadow: number; coverage_ok: boolean; precision_ok: boolean; speed_ok: boolean; labelled_ok: boolean; ready: boolean; criteria: string };
  recent: Decision[]; misses: Decision[]; noise: Decision[] };

const t = (iso: string | null | undefined) => (iso ? iso.slice(5, 16).replace("T", " ") : "—");
const pct = (v: number | null | undefined) => (v == null ? "—" : `${v}%`);
const mins = (v: number | null | undefined) => (v == null ? "—" : v >= 120 ? `${(v / 60).toFixed(1)} h` : `${v} min`);
const DEC: Record<string, string> = { publish: "Publish", watch: "Watch", skip: "Skip" };

function Check({ ok, label }: { ok: boolean; label: string }) {
  return <li><span className={`t2-chip ${ok ? "on" : ""}`}>{ok ? "Met" : "Not yet"}</span> {label}</li>;
}

export function EditorTab() {
  const { data, failure, reload } = useApi(() => request<EditorRecord>("/terminal/editor?days=7"), 60_000);
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  async function mark(id: number, verdict: "right" | "wrong") {
    setBusy(`${id}`); setErr("");
    try { await request(`/terminal/editor/decisions/${id}/label`, { method: "POST", body: JSON.stringify({ verdict }) }); await reload(); }
    catch (e) { setErr(e instanceof Error ? e.message : "That didn't work."); } finally { setBusy(""); }
  }
  if (!data) return <p className="t2-meta">{failure ? "Couldn't load the AI editor." : "Loading…"}</p>;
  const a = data.authority;
  const row = (d: Decision) => (
    <li key={d.id} data-testid={`decision-${d.id}`}>
      <span className="t2-meta">{t(d.first_seen)} · {d.lane === "lead" ? "lead" : `${d.sources} source${d.sources === 1 ? "" : "s"}`} · {d.beat ?? "—"} · priority {d.priority ?? "—"}{d.urgency === "breaking" ? " · breaking" : ""}</span>
      <span><span className={`t2-chip ${d.decision === "publish" ? "on" : ""}`}>{DEC[d.decision ?? ""] ?? d.status}</span> {d.title}</span>
      {d.why && <span className="t2-meta">Why: {d.why}</span>}
      <span className="t2-meta">
        {d.decision === "publish" ? (d.would_publish_at ? `Would have gone out ${t(d.would_publish_at)}${d.confirmed_at ? ` (confirmed ${t(d.confirmed_at)})` : ""}` : `Held: ${d.floor_reason ?? "—"}`) : ""}
        {d.outcome ? ` · Outcome: ${d.outcome}` : ""}{d.correct != null ? (d.correct ? " · right" : " · mistake") : ""}{d.owner ? ` · you said ${d.owner}` : ""}
      </span>
      <span className="t2-actions">
        <button className="t2-btn" disabled={!!busy} onClick={() => void mark(d.id, "right")}>Right call</button>
        <button className="t2-btn" disabled={!!busy} onClick={() => void mark(d.id, "wrong")}>Wrong call</button>
      </span>
    </li>);
  return (
    <div className="t2-body" data-testid="editor-tab">
      <section className="t2-section">
        <h4>AI editor</h4>
        <div className="t2-row"><span>Switch (TERMINAL_EDITOR)</span><strong>{data.mode === "shadow" ? "Shadow: decides and records, never posts" : "Off"}</strong></div>
        <div className="t2-row"><span>Last pass</span><strong>{t(data.last_pass?.at)}</strong></div>
        <p className="t2-fine">The model decides what is worth publishing (your PC's model, Claude when the PC can't answer). Fixed checks only verify: an official source or two
          independent organisations, no rumour wording, no approval-only subject, never the same event twice, the emergency stop. News Desk and Trending still publish as before.</p>
        {err && <p className="t2-error" role="alert">{err}</p>}
      </section>

      <section className="t2-section" aria-label="Record">
        <div className="t2-counters bm-counters">
          <div className="t2-counter"><span className="t2-counter-n">{pct(data.coverage.ai_pct)}</span><span className="t2-counter-l">of Watcher.Guru's {data.coverage.wg_in_scope} stories the editor would publish (rules: {pct(data.coverage.rules_pct)}; target 70%)</span></div>
          <div className="t2-counter"><span className="t2-counter-n">{pct(data.accuracy.precision_pct)}</span><span className="t2-counter-l">of its publish calls that mattered</span></div>
          <div className="t2-counter"><span className="t2-counter-n">{mins(data.speed.ai_median_min)}</span><span className="t2-counter-l">median confirmation → release (target {data.speed.target_min} min; actual desk {mins(data.speed.actual_median_min)})</span></div>
          <div className="t2-counter"><span className="t2-counter-n">{data.counts.labelled ?? 0}</span><span className="t2-counter-l">decisions judged by what happened ({data.accuracy.owner_overrides} by you)</span></div>
        </div>
        <div className="t2-row"><span>Stories / decided / would publish</span><strong>{data.counts.stories} / {data.counts.decided} / {data.counts.would_publish}</strong></div>
        <div className="t2-row"><span>Publish · watch · skip</span><strong>{data.counts.publish} · {data.counts.watch} · {data.counts.skip}</strong></div>
        <div className="t2-row"><span>Recall (stories that mattered it chose)</span><strong>{pct(data.accuracy.recall_pct)}</strong></div>
        {Object.keys(data.accuracy.floor_held).length > 0 && (
          <div className="t2-row"><span>Held by the checks</span><strong>{Object.entries(data.accuracy.floor_held).map(([k, v]) => `${k} ${v}`).join(" · ")}</strong></div>)}
      </section>

      <section className="t2-section">
        <h4>Learning progress</h4>
        {data.daily.length === 0 ? <p className="t2-meta">Decisions are judged 6 hours after the story (final at 24 hours). The first results appear then.</p> : (
          <div className="t2-scroll"><table className="t2-table">
            <thead><tr><th>Day</th><th>Judged</th><th>Right</th><th>Publish calls that mattered</th><th>Stories that mattered it chose</th></tr></thead>
            <tbody>{data.daily.map((d) => (
              <tr key={d.day}><td>{d.day.slice(5)}</td><td>{d.n ?? 0}</td><td>{pct(d.n ? Math.round((1000 * (d.correct ?? 0)) / d.n) / 10 : null)}</td>
                <td>{d.pub ? `${d.pub_ok ?? 0}/${d.pub}` : "—"}</td><td>{d.rel ? `${d.rel_hit ?? 0}/${d.rel}` : "—"}</td></tr>))}</tbody>
          </table></div>)}
        <h4>Lessons it is using ({data.lessons.length})</h4>
        {data.lessons.length === 0 ? <p className="t2-meta">None yet: lessons are drawn daily from its judged mistakes.</p> : (
          <ul className="t2-plain">{data.lessons.map((l, i) => <li key={i}><span className="t2-meta">{l.kind === "missed" ? "Held back" : "Too loose"} · {l.beat} · {l.n} cases</span> {l.text}</li>)}</ul>)}
      </section>

      <section className="t2-section">
        <h4>Publishing authority</h4>
        <ul className="t2-plain">
          <Check ok={a.days_in_shadow >= 7} label={`7 days in shadow (${a.days_in_shadow} so far)`} />
          <Check ok={a.labelled_ok} label="200 decisions judged" />
          <Check ok={a.coverage_ok} label="70% of Watcher.Guru's in-scope stories" />
          <Check ok={a.precision_ok} label="60% of publish calls matter" />
          <Check ok={a.speed_ok} label="median confirmation → release within 5 min" />
        </ul>
        <p className="t2-fine">{a.ready ? "Every criterion is met: you can grant publishing authority." : "Shadow until every criterion is met; then you decide."} {a.criteria}.</p>
      </section>

      {data.misses.length > 0 && (<section className="t2-section"><h4>It held back, and it mattered ({data.misses.length})</h4><ul className="t2-plain">{data.misses.map(row)}</ul></section>)}
      {data.noise.length > 0 && (<section className="t2-section"><h4>It chose, and nobody cared ({data.noise.length})</h4><ul className="t2-plain">{data.noise.map(row)}</ul></section>)}
      <section className="t2-section"><h4>Recent decisions</h4>
        {data.recent.length === 0 ? <p className="t2-meta">No decisions yet.</p> : <ul className="t2-plain">{data.recent.slice(0, 25).map(row)}</ul>}</section>
    </div>
  );
}
