import { useState } from "react";
import { request } from "../../api/client";
import { useApi } from "../../api/useApi";
import { span, when } from "./RadarPanels";

/** R5, Early Signals (owner, 2026-12-01): emerging themes, unusual clusters of announcements, accelerating community discussions and changes
 *  in narrative momentum, found before widespread media coverage. Every signal is followed for seven days and judged useful (major outlets,
 *  a benchmark desk, a narrative or an unusual move followed, with the lead) or noise, and each detector gets a precision score. Internal. */

type EvidenceRow = { item?: number; key: string; title: string; source: string; tier: number; kind?: string; at: string };
export type EarlySignal = { id: number; kind: string; label: string; subject: { key: string; name: string }[]; title: string; why: string; detected_at: string;
  first_at: string | null; strength: number; metrics: Record<string, unknown>; coverage: { majors_24h?: number; outlets?: string[] }; evidence: EvidenceRow[];
  status: string; settled_at: string | null; narrative_id: number | null;
  outcome: { lead_min?: number | null; reasons?: string[]; outlets_after?: string[]; majors_after?: number; developments?: EvidenceRow[];
    competitor?: { source: string; at: string } | null; move?: { instrument: string; pct: number; typical_pct: number; unusual: boolean } | null; by?: string } };
type Score = { label: string; signals: number; useful: number; noise: number; watching: number; precision_pct: number | null; median_lead_min: number | null };
type EarlyView = { watching: EarlySignal[]; settled: EarlySignal[]; scoreboard: { days: number; kinds: Record<string, Score> }; kinds: Record<string, string> };

const STATUS: Record<string, string> = { watching: "Watching", useful: "Useful", noise: "Noise", dismissed: "Dismissed" };

function SignalCard({ w, onOpen, onDecided }: { w: EarlySignal; onOpen: (key: string) => void; onDecided: () => void }) {
  const [note, setNote] = useState<string | null>(null);
  async function decide(status: string) {
    try {
      await request(`/terminal/radar/early/${w.id}`, { method: "POST", body: JSON.stringify({ status, note: "" }) });
      setNote("Saved. Your call always wins.");
      onDecided();
    } catch (e) { setNote(String((e as Error)?.message ?? e)); }
  }
  const o = w.outcome ?? {};
  const devs = o.developments ?? [];
  return (
    <div className={`rd-claim rd-early st-${w.status}`}>
      <div className="rd-cx-top">
        <span className={`rd-early-status s-${w.status}`}>{STATUS[w.status] ?? w.status}</span>
        <span className="rd-kind">{w.label}</span>
        <strong>{w.title}</strong>
        <span className="t2-grow" />
        <span className="t2-meta">Spotted {when(w.detected_at)} · major outlets then: {w.coverage?.majors_24h ?? 0}</span>
      </div>
      <p className="t2-fine">{w.why}</p>
      {w.status === "useful" && o.reasons && <p className="rd-early-verdict">{o.reasons.join(" · ")}{o.lead_min != null ? ` · ${o.lead_min >= 0 ? `${span(o.lead_min)} ahead` : `${span(o.lead_min)} late`}` : ""}</p>}
      {w.status === "noise" && <p className="t2-fine">{(o.reasons ?? []).join(" · ")}</p>}
      {w.status === "watching" && <p className="t2-fine">Since then: {o.majors_after ?? 0} major-outlet report{(o.majors_after ?? 0) === 1 ? "" : "s"}{o.competitor ? ` · ${o.competitor.source} covered it` : ""}{o.move ? ` · ${o.move.instrument} ${o.move.pct >= 0 ? "+" : ""}${o.move.pct}%` : ""}</p>}
      <details className="rd-evidence">
        <summary>Evidence ({w.evidence.length}){devs.length ? ` and what came next (${devs.length})` : ""}</summary>
        <ul>{w.evidence.map((e) => (
          <li key={`e-${e.key}`}><span className="rd-role">signal</span> <button className="t2-link" onClick={() => onOpen(e.key)}>{e.title}</button><span className="t2-meta"> · {e.source} · {when(e.at)}</span></li>))}
          {devs.map((e) => (
            <li key={`d-${e.key}`}><span className="rd-role r-supports">next</span> <button className="t2-link" onClick={() => onOpen(e.key)}>{e.title}</button><span className="t2-meta"> · {e.source} · {when(e.at)}</span></li>))}</ul>
      </details>
      <div className="t2-actions">
        {(["useful", "noise", "dismissed"] as const).filter((s) => s !== w.status).map((s) => (
          <button key={s} className="t2-btn sm ghost" onClick={() => void decide(s)}>{{ useful: "Useful", noise: "Noise", dismissed: "Dismiss" }[s]}</button>))}
      </div>
      {note && <p className="t2-okline">{note}</p>}
    </div>
  );
}

export function EarlyTab({ onOpen }: { onOpen: (key: string) => void }) {
  const { data, error, reload } = useApi(() => request<EarlyView>("/terminal/radar/early"), 120_000);
  if (!data) return <p className="t2-meta">{error ? `Can't load early signals: ${error}` : "Loading early signals…"}</p>;
  const k = data.scoreboard.kinds;
  const order = ["theme", "cluster", "community", "momentum"];
  return (
    <div className="rd-claims">
      <div className="rd-board rd-board-5" aria-label="Early signal precision">
        {[...order, "all"].map((key) => {
          const s = k[key];
          if (!s) return null;
          return (
            <div key={key}><span className="ed-k">{s.label}</span>
              <strong>{s.precision_pct != null ? `${s.precision_pct}%` : "—"}</strong>
              <span className="t2-meta">{s.useful} useful · {s.noise} noise · {s.watching} watching{s.median_lead_min != null ? ` · lead ${span(s.median_lead_min)}` : ""}</span></div>
          );
        })}
      </div>
      <p className="t2-fine">Precision: of the signals settled in the last {data.scoreboard.days} days, how many proved useful. Useful = three or more major outlets, a benchmark desk, a narrative or an unusual move within seven days.</p>
      {data.watching.length === 0 && data.settled.length === 0 && <p className="t2-meta">No early signals yet. A theme, cluster or discussion has to rise well above its usual level while the major outlets are still quiet.</p>}
      {data.watching.length > 0 && <section><h3 className="rd-h">Watching <span className="t2-meta">{data.watching.length}</span></h3>
        {data.watching.map((w) => <SignalCard key={w.id} w={w} onOpen={onOpen} onDecided={() => void reload()} />)}</section>}
      {data.settled.length > 0 && <section><h3 className="rd-h">Settled <span className="t2-meta">{data.settled.length}</span></h3>
        {data.settled.map((w) => <SignalCard key={w.id} w={w} onOpen={onOpen} onDecided={() => void reload()} />)}</section>}
      <p className="t2-fine">Internal: early signals are never published.</p>
    </div>
  );
}
