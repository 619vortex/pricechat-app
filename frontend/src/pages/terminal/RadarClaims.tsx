import { useState } from "react";
import { request } from "../../api/client";
import { useApi } from "../../api/useApi";
import { useEscape, when } from "./RadarPanels";

/** R4, the Claim & Outcome Tracker (owner, 2026-12-01): measurable claims, predictions and promises with their original source and date,
 *  deadline, later developments and outcome, and each speaker's track record. Outcomes say what happened, never why: an incorrect
 *  prediction is not dishonesty. Read only, apart from the owner's own call on an outcome. */

export type ClaimEvidence = { item: number; key: string; title: string; source: string; url: string | null; tier: number; at: string; role: string };
export type Claim = { id: number; kind: string; speaker: string; speaker_key: string; claim: string; status: string; label: string; asset: string | null;
  comparator: string; value: number | null; unit: string; deadline: string | null; deadline_text: string; made_at: string | null;
  source: { key?: string; title?: string; name?: string; url?: string | null; tier?: number; at?: string }; hedged: boolean; extracted_by: string;
  resolved_at: string | null; baseline: number | null; resolution: { why?: string; by?: string; how?: string; original_deadline?: string | null; after_delay?: boolean;
    delays?: { at: string; source: string; title: string; new_deadline: string | null }[]; progress?: { share_of_move: number; best: number };
    measured?: { best: number; best_on: string } }; evidence: ClaimEvidence[]; significant: boolean; finding_id: number | null; subject: string[] };
export type TrackRecord = { speaker_key: string; speaker: string; claims: number; counts: Record<string, number>; settled: number; came_true_pct: number | null;
  enough: boolean; note: string | null; by_kind: Record<string, Record<string, number>>; first_at: string | null };
type ClaimsView = { open: Claim[]; delayed?: Claim[]; overdue: Claim[]; settled: Claim[]; counts: Record<string, number>; records: TrackRecord[]; labels: Record<string, string>;
  min_record: number };

const KIND: Record<string, string> = { prediction: "Prediction", promise: "Promise", target: "Target", guidance: "Guidance" };
const BY: Record<string, string> = { rules: "the rules", pc: "your PC's model", owner: "you" };
const ROLE: Record<string, string> = { supports: "supports", contradicts: "contradicts", delays: "delay", development: "later development" };
const CALL: Record<string, string> = { fulfilled: "Came true", partially_fulfilled: "Partly", delayed: "Delayed", cancelled: "Cancelled", contradicted: "Incorrect",
  dismissed: "Not a claim" };

function daysTo(iso: string | null): string {
  if (!iso) return "no deadline";
  const d = Math.round((Date.parse(iso) - Date.now()) / 86_400_000);
  return d > 1 ? `${d} days left` : d >= 0 ? "due now" : `${-d} days past`;
}
const fmt = (v: number | null) => (v == null ? "" : v >= 1000 ? `$${v.toLocaleString("en-US", { maximumFractionDigits: 0 })}` : `$${v}`);

export function ClaimCard({ c, onSpeaker, onOpen, onDecided }: { c: Claim; onSpeaker?: (key: string) => void; onOpen?: (key: string) => void;
  onDecided?: () => void }) {
  const [note, setNote] = useState<string | null>(null);
  async function decide(status: string) {
    try {
      await request(`/terminal/radar/claims/${c.id}`, { method: "POST", body: JSON.stringify({ status, note: "" }) });
      setNote("Saved. Your call always wins.");
      onDecided?.();
    } catch (e) { setNote(String((e as Error)?.message ?? e)); }
  }
  const prog = c.resolution?.progress;
  return (
    <div className={`rd-claim st-${c.status}`}>
      <div className="rd-cx-top">
        <span className={`rd-outcome o-${c.status}`}>{c.label}</span>
        <span className="rd-kind">{KIND[c.kind] ?? c.kind}</span>
        {onSpeaker ? <button className="t2-link rd-speaker" onClick={() => onSpeaker(c.speaker_key)}>{c.speaker}</button> : <strong>{c.speaker}</strong>}
        {c.hedged && <span className="rd-flag">hedged</span>}
        <span className="t2-grow" />
        <span className="t2-meta">{c.deadline ? `Deadline ${when(c.deadline)}${c.status === "open" ? ` · ${daysTo(c.deadline)}` : ""}` : "No deadline"}</span>
      </div>
      <p className="rd-claim-text">“{c.claim}”{c.asset && c.value != null ? <span className="t2-meta"> · {c.asset} {c.comparator === "at_most" ? "≤" : "≥"} {fmt(c.value)}</span> : null}</p>
      <p className="t2-meta">Made {when(c.made_at)} · {c.source.key && onOpen ? <button className="t2-link" onClick={() => onOpen(c.source.key!)}>{c.source.name}</button> : c.source.name}
        {c.source.url && <> · <a href={c.source.url} target="_blank" rel="noreferrer">original</a></>}{c.extracted_by === "pc" ? " · read by your PC" : ""}</p>
      {(c.resolution?.delays?.length ?? 0) > 0 && <p className="t2-fine">Originally due {when(c.resolution.original_deadline ?? null) || "with no date"} · delayed {c.resolution.delays!.length}× ({c.resolution.delays!.map((d) => d.source).join(", ")}){c.resolution.after_delay ? " · delivered after the delay" : ""}.</p>}
      {prog && c.status === "open" && <p className="t2-fine">So far: {Math.round(prog.share_of_move * 100)}% of the way (best close {fmt(prog.best)}).</p>}
      {c.resolution?.why && c.status !== "open" && <p className="t2-fine">{c.resolution.why}{c.resolution.by ? ` · by ${BY[c.resolution.by] ?? c.resolution.by}` : ""}</p>}
      {c.evidence.length > 0 && (
        <details className="rd-evidence">
          <summary>Evidence and developments ({c.evidence.length})</summary>
          <ul>{c.evidence.map((e) => (
            <li key={e.item}><span className={`rd-role r-${e.role}`}>{ROLE[e.role] ?? e.role}</span>{" "}
              {onOpen ? <button className="t2-link" onClick={() => onOpen(e.key)}>{e.title}</button> : e.title}
              <span className="t2-meta"> · {e.source} · {when(e.at)}</span>{e.url && <> · <a href={e.url} target="_blank" rel="noreferrer">source</a></>}</li>))}</ul>
        </details>
      )}
      {onDecided && (
        <div className="t2-actions">
          {Object.keys(CALL).filter((s) => s !== c.status).map((s) => (
            <button key={s} className="t2-btn sm ghost" onClick={() => void decide(s)}>{CALL[s]}</button>))}
        </div>
      )}
      {note && <p className="t2-okline">{note}</p>}
    </div>
  );
}

function Record({ r, onOpen }: { r: TrackRecord; onOpen: () => void }) {
  const c = r.counts;
  return (
    <button className="rd-record" onClick={onOpen}>
      <strong>{r.speaker}</strong>
      <span className="rd-record-n">{r.came_true_pct != null ? `${r.came_true_pct}% came true` : "too few to judge"}</span>
      <span className="t2-meta">{r.claims} {r.claims === 1 ? "claim" : "claims"} · {c.fulfilled ?? 0} true · {c.partially_fulfilled ?? 0} partly · {c.delayed ?? 0} delayed · {c.cancelled ?? 0} cancelled · {c.contradicted ?? 0} incorrect · {(c.overdue ?? 0) + (c.unresolved ?? 0)} unresolved</span>
    </button>
  );
}

export function SpeakerPanel({ speakerKey, onClose, onOpen }: { speakerKey: string; onClose: () => void; onOpen: (key: string) => void }) {
  const { data, error } = useApi(() => request<TrackRecord & { history: Claim[] }>(`/terminal/radar/speakers?key=${encodeURIComponent(speakerKey)}`));
  useEscape(onClose);
  return (
    <div className="t2-scrim" onClick={onClose}>
      <aside className="t2-panel" role="dialog" aria-modal="true" aria-label="Track record" onClick={(e) => e.stopPropagation()}>
        <div className="t2-sheet-head"><h3>{data?.speaker ?? "Track record"}</h3><button className="t2-icon" aria-label="Close" onClick={onClose}>✕</button></div>
        {!data ? <div className="t2-body">{error ? <p className="t2-problem">{error}</p> : <p className="t2-meta">Loading…</p>}</div> : (
          <div className="t2-body">
            <div className="rd-board">
              <div><span className="ed-k">Came true</span><strong>{data.came_true_pct != null ? `${data.came_true_pct}%` : "—"}</strong><span className="t2-meta">{data.note ?? `of ${data.settled} settled (partly counts half)`}</span></div>
              <div><span className="ed-k">Claims followed</span><strong>{data.claims}</strong><span className="t2-meta">since {when(data.first_at)}</span></div>
            </div>
            <p className="t2-fine">A track record counts outcomes, not intent: a prediction that didn&apos;t come true is not dishonesty.</p>
            {data.history.map((c) => <ClaimCard key={c.id} c={c} onOpen={onOpen} />)}
          </div>
        )}
      </aside>
    </div>
  );
}

export function ClaimsTab({ onOpen }: { onOpen: (key: string) => void }) {
  const { data, error, reload } = useApi(() => request<ClaimsView>("/terminal/radar/claims"), 120_000);
  const [speaker, setSpeaker] = useState<string | null>(null);
  if (!data) return <p className="t2-meta">{error ? `Can't load claims: ${error}` : "Loading claims…"}</p>;
  const n = data.counts;
  const groups: [string, string, Claim[]][] = [["open", "Open: waiting for the deadline", data.open], ["delayed", "Delayed: followed against the new date", data.delayed ?? []],
    ["overdue", "Overdue: the deadline passed, no evidence yet", data.overdue], ["settled", "Settled", data.settled]];
  return (
    <div className="rd-claims">
      <div className="rd-board rd-board-6" aria-label="Claims">
        <div><span className="ed-k">Open</span><strong>{n.open ?? 0}</strong><span className="t2-meta">deadline ahead</span></div>
        <div><span className="ed-k">Came true</span><strong>{(n.fulfilled ?? 0) + (n.partially_fulfilled ?? 0)}</strong><span className="t2-meta">{n.partially_fulfilled ?? 0} of them partly</span></div>
        <div><span className="ed-k">Delayed</span><strong>{n.delayed ?? 0}</strong><span className="t2-meta">not a failure: still followed</span></div>
        <div><span className="ed-k">Cancelled</span><strong>{n.cancelled ?? 0}</strong><span className="t2-meta">called off</span></div>
        <div><span className="ed-k">Incorrect</span><strong>{n.contradicted ?? 0}</strong><span className="t2-meta">an outcome, not a judgement</span></div>
        <div><span className="ed-k">Unresolved</span><strong>{(n.overdue ?? 0) + (n.unresolved ?? 0)}</strong><span className="t2-meta">{n.overdue ?? 0} overdue · {n.unresolved ?? 0} no evidence</span></div>
      </div>
      {data.records.length > 0 && (
        <section>
          <h3 className="rd-h">Track records <span className="t2-meta">a rate after {data.min_record} settled claims</span></h3>
          <div className="rd-records">{data.records.map((r) => <Record key={r.speaker_key} r={r} onOpen={() => setSpeaker(r.speaker_key)} />)}</div>
        </section>
      )}
      {groups.every(([, , list]) => list.length === 0) && <p className="t2-meta">No measurable claims yet: a claim needs a named speaker and a deadline or a price level.</p>}
      {groups.map(([k, title, list]) => list.length > 0 && (
        <section key={k}>
          <h3 className="rd-h">{title} <span className="t2-meta">{list.length}</span></h3>
          {list.map((c) => <ClaimCard key={c.id} c={c} onSpeaker={setSpeaker} onOpen={onOpen} onDecided={() => void reload()} />)}
        </section>
      ))}
      <p className="t2-fine">Outcomes say what happened, never why. An incorrect prediction is not dishonesty. Nothing here is published: a significant settled claim becomes a finding in the Findings queue, and only you can approve publishing it.</p>
      {speaker && <SpeakerPanel speakerKey={speaker} onClose={() => setSpeaker(null)} onOpen={onOpen} />}
    </div>
  );
}
