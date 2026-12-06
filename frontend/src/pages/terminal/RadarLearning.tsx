import { useState } from "react";
import { request } from "../../api/client";
import { useApi } from "../../api/useApi";
import { span, when } from "./RadarPanels";

/** R10, Intelligence Learning (owner, 2026-12-01 overnight): how well the radar does, measured; recurring mistakes and missed
 *  opportunities; proposed rule changes with their evidence. A proposal changes nothing until the owner accepts it, and an accepted change
 *  is listed here, dated, and can be reverted. */

type KindScore = { signals: number; useful: number; noise: number; watching: number; precision_pct: number | null; median_lead_min: number | null };
type Proposal = { id: string; rule: string; label: string; from: number; to: number; why: string; status: string; decided_at: string | null };
type Override = { value: number; was: number; since: string; by: string; proposal?: string; why?: string; active: boolean; reverted_at?: string };
export type LearningView = {
  measures: { days: number; early_signals: Record<string, KindScore>;
    narratives: { identified: number; judged: number; held_up: number; accuracy_pct: number | null; ahead_of_desks: number; only_terminal: number; behind: number;
      ahead_pct: number | null; median_lead_min: number | null; originality_pct: number | null };
    claims: { extracted: number; by_pc: number; owner_dismissed: number; dismissed_pct: number | null };
    contradictions: { found: number; confirmed: number; owner_overturned: number; precision_pct: number | null };
    briefings: { flagged: number; desks_followed: number };
    missed: { desk: string; headline: string; desk_at: string; ours_first: string; ours: string; source: string; lead_min: number; key: string }[] };
  mistakes: { pattern: string; count: number; of?: number; kind: string }[]; proposals: Proposal[]; overrides: Record<string, Override>;
  rules: Record<string, { value: number; default: number; label: string }> };

const KIND: Record<string, string> = { theme: "Emerging themes", cluster: "Announcement clusters", community: "Community discussions", momentum: "Momentum changes",
  viral: "Discussions on X" };
const pct = (v: number | null | undefined) => (v == null ? "—" : `${v}%`);

export function LearningTab({ onOpen }: { onOpen?: (key: string) => void }) {
  const { data, error, reload } = useApi(() => request<LearningView>("/terminal/radar/learning"), 300_000);
  const [note, setNote] = useState<string | null>(null);
  if (!data) return <p className="t2-meta">{error ? `Can't load the scorecard: ${error}` : "Measuring…"}</p>;
  const m = data.measures;
  async function act(path: string, body?: unknown, ok = "Saved.") {
    try {
      await request(path, { method: "POST", body: body ? JSON.stringify(body) : undefined });
      setNote(ok);
      await reload();
    } catch (e) { setNote(String((e as Error)?.message ?? e)); }
  }
  const active = Object.entries(data.overrides).filter(([, o]) => o.active);
  return (
    <div className="rd-claims">
      <div className="rd-board rd-board-5" aria-label="Scorecard">
        <div><span className="ed-k">Narratives that held up</span><strong>{pct(m.narratives.accuracy_pct)}</strong><span className="t2-meta">{m.narratives.held_up} of {m.narratives.judged} judged</span></div>
        <div><span className="ed-k">Before the desks</span><strong>{pct(m.narratives.ahead_pct)}</strong><span className="t2-meta">median lead {m.narratives.median_lead_min != null ? span(m.narratives.median_lead_min) : "—"}</span></div>
        <div><span className="ed-k">Original</span><strong>{pct(m.narratives.originality_pct)}</strong><span className="t2-meta">{m.narratives.only_terminal} only on Terminal</span></div>
        <div><span className="ed-k">Contradictions right</span><strong>{pct(m.contradictions.precision_pct)}</strong><span className="t2-meta">{m.contradictions.owner_overturned} you overturned</span></div>
        <div><span className="ed-k">Claims kept</span><strong>{m.claims.dismissed_pct != null ? `${Math.round(100 - m.claims.dismissed_pct)}%` : "—"}</strong><span className="t2-meta">{m.claims.owner_dismissed} of {m.claims.extracted} not claims</span></div>
      </div>
      <section>
        <h3 className="rd-h">Early signals: did they become significant? <span className="t2-meta">last {m.days} days</span></h3>
        <div className="rd-table-wrap"><table className="rd-table">
          <thead><tr><th>Detector</th><th>Useful</th><th>Noise</th><th>Watching</th><th>Precision</th><th>Median lead</th></tr></thead>
          <tbody>{Object.entries(m.early_signals).map(([k, v]) => (
            <tr key={k}><td>{KIND[k] ?? k}</td><td>{v.useful}</td><td>{v.noise}</td><td>{v.watching}</td><td>{pct(v.precision_pct)}</td><td>{v.median_lead_min != null ? span(v.median_lead_min) : "—"}</td></tr>))}</tbody>
        </table></div>
        <p className="t2-fine">Briefings flagged {m.briefings.flagged} stories the desks lacked; {m.briefings.desks_followed} were carried by a desk later.</p>
      </section>
      {m.missed.length > 0 && (
        <section>
          <h3 className="rd-h">Missed opportunities <span className="t2-meta">desk stories Terminal had first but never flagged</span></h3>
          <ul className="rd-plain-list">{m.missed.map((x, i) => (
            <li key={i}><strong>{x.desk}</strong>: {x.headline}<div className="t2-fine">Terminal had it {span(x.lead_min)} earlier from {x.source}: {onOpen ? <button className="t2-link" onClick={() => onOpen(x.key)}>{x.ours}</button> : x.ours}</div></li>))}</ul>
        </section>
      )}
      {data.mistakes.length > 0 && (
        <section>
          <h3 className="rd-h">Recurring mistakes</h3>
          <ul className="rd-plain-list">{data.mistakes.map((x, i) => <li key={i}>{x.pattern}{x.of ? <span className="t2-meta"> · {x.count} of {x.of}</span> : null}</li>)}</ul>
        </section>
      )}
      <section>
        <h3 className="rd-h">Proposed improvements <span className="t2-meta">nothing changes until you accept</span></h3>
        {note && <p className="t2-okline">{note}</p>}
        {data.proposals.length === 0 ? <p className="t2-meta">No proposals: not enough settled results yet, or the rules are doing well.</p> : (
          <ul className="rd-vlist">{data.proposals.map((p) => (
            <li key={p.id} className="rd-claim">
              <div className="rd-cx-top"><strong>{p.label}</strong><span className="t2-grow" /><span className="t2-meta">{p.from} → {p.to}</span></div>
              <p className="t2-fine">{p.why}</p>
              {p.status === "proposed" ? (
                <div className="t2-actions">
                  <button className="t2-btn sm" onClick={() => void act(`/terminal/radar/learning/proposals/${p.id}`, { accept: true }, "Accepted: the change is listed below and can be reverted.")}>Accept</button>
                  <button className="t2-btn sm ghost" onClick={() => void act(`/terminal/radar/learning/proposals/${p.id}`, { accept: false }, "Rejected.")}>Reject</button>
                </div>
              ) : <p className="t2-meta">{p.status} {when(p.decided_at)}</p>}
            </li>))}</ul>
        )}
      </section>
      <section>
        <h3 className="rd-h">Rule changes in force <span className="t2-meta">{active.length}</span></h3>
        {active.length === 0 ? <p className="t2-meta">None: every rule is at its default.</p> : (
          <ul className="rd-plain-list">{active.map(([rule, o]) => (
            <li key={rule}>{data.rules[rule]?.label ?? rule}: <strong>{o.was} → {o.value}</strong> <span className="t2-meta">since {when(o.since)} by {o.by}</span>
              <button className="t2-link" onClick={() => void act(`/terminal/radar/learning/overrides/${rule}/revert`, undefined, "Reverted to the default.")}> Revert</button></li>))}</ul>
        )}
      </section>
    </div>
  );
}
