import { useState } from "react";
import { request } from "../../api/client";
import { useApi } from "../../api/useApi";
import { when } from "./RadarPanels";

/** Research Desk (owner, 2026-12-01): what Terminal discovered today, questions under investigation, new discoveries, unanswered
 *  questions, completed research and findings ready for the owner's approval. Read only; publishing still needs the owner (Findings). */

type Ev = { item: number; key?: string; title: string; source: string; tier: number; at: string | null; url: string | null; role: string; why: string };
export type ResearchCard = { id: number; kind: string; question: string; claim: string; subject: string[]; value: number; status: string; verdict: string;
  confidence: string; opened_at: string | null; answered_at: string | null; evidence: Ev[]; history: { title: string; at: string | null; source: string; url: string | null; why: string }[];
  log: { at: string; what: string }[]; report: { headline?: string; answer?: string; unknowns?: string; written_by?: string }; gap: { covered?: boolean; by?: string | null };
  finding_id: number | null };
export type ResearchView = { discovered_today: { at: string; kind: string; text: string; research: number }[]; investigating: ResearchCard[];
  new_discoveries: ResearchCard[]; unanswered: ResearchCard[]; completed: ResearchCard[];
  ready: { finding: number; headline: string; body: string; cleared: boolean; score: number }[];
  rules: { min_value: number; new_per_day: number; open_max: number; answer_window_days: number; watch_days: number } };

const VERDICT: Record<string, string> = { supported: "Yes", contradicted: "No", mixed: "Disputed" };
const ROLE: Record<string, string> = { supports: "supports", contradicts: "contradicts", context: "context" };

function Card({ c, onOpen }: { c: ResearchCard; onOpen: (key: string) => void }) {
  const [open, setOpen] = useState(false);
  const ev = c.evidence.filter((e) => e.role !== "context");
  return (
    <li className={`rd-rc v-${c.verdict || c.status}`}>
      <div className="rd-rc-head">
        {c.verdict ? <span className={`rd-verdict v-${c.verdict}`}>{VERDICT[c.verdict] ?? c.verdict}{c.confidence ? ` · ${c.confidence}` : ""}</span>
          : <span className="rd-verdict v-open">{c.status === "unanswered" ? "Unanswered" : "Investigating"}</span>}
        <span className="t2-meta">value {Math.round(c.value)} · opened {when(c.opened_at)}</span>
      </div>
      <div className="rd-rc-q">{c.question}</div>
      {c.report.answer && <p className="rd-rc-a">{c.report.answer}{c.report.unknowns ? <span className="t2-meta"> Unknown: {c.report.unknowns}</span> : null}</p>}
      {c.gap?.covered === false && <div className="t2-fine">No benchmark desk has explored this.</div>}
      <button className="t2-link" onClick={() => setOpen(!open)} aria-expanded={open}>{open ? "Hide" : "Evidence"} ({ev.length}){c.history.length ? ` · history (${c.history.length})` : ""}</button>
      {open && (
        <div className="rd-rc-more">
          <ul className="rd-plain-list">{ev.map((e) => (
            <li key={e.item}><span className={`rd-role r-${e.role}`}>{ROLE[e.role] ?? e.role}</span>{" "}
              {e.key ? <button className="t2-link" onClick={() => onOpen(e.key!)}>{e.title}</button> : e.url ? <a href={e.url} target="_blank" rel="noreferrer">{e.title}</a> : e.title}
              <span className="t2-meta"> · {e.source} · {when(e.at)}</span></li>))}</ul>
          {c.history.length > 0 && (<><h5>History</h5><ul className="rd-plain-list">{c.history.map((h, i) => (
            <li key={i}>{h.url ? <a href={h.url} target="_blank" rel="noreferrer">{h.title}</a> : h.title}<span className="t2-meta"> · {h.source} · {when(h.at)} · {h.why}</span></li>))}</ul></>)}
          <h5>Log</h5><ol className="rd-changes">{c.log.map((l, i) => <li key={i}><span className="t2-tl-time">{when(l.at)}</span>{l.what}</li>)}</ol>
        </div>)}
    </li>);
}

function Section({ title, items, empty, onOpen }: { title: string; items: ResearchCard[]; empty: string; onOpen: (key: string) => void }) {
  return (
    <section className="rd-q">
      <h3 className="rd-q-h">{title} <span className="t2-meta">{items.length}</span></h3>
      {items.length === 0 ? <p className="t2-meta">{empty}</p> : <ul className="rd-rc-list">{items.map((c) => <Card key={c.id} c={c} onOpen={onOpen} />)}</ul>}
    </section>);
}

export function ResearchTab({ onOpen }: { onOpen: (key: string) => void }) {
  const { data, error } = useApi(() => request<ResearchView>("/terminal/radar/research"), 120_000);
  if (!data) return <p className="t2-meta">{error ? `Can't load the Research Desk: ${error}` : "Loading the Research Desk…"}</p>;
  if (!Array.isArray(data.investigating)) return <p className="t2-meta">The Research Desk isn't available on this server yet.</p>;
  return (
    <div className="rd-research">
      <section className="rd-q rd-top-q" aria-label="What Terminal discovered today">
        <h3 className="rd-q-h">What Terminal discovered today</h3>
        {data.discovered_today.length === 0 ? <p className="t2-meta">Nothing worth your time yet today.</p> : (
          <ul className="rd-plain-list">{data.discovered_today.map((d, i) => <li key={i}>{d.text} <span className="t2-meta">· {when(d.at)}</span></li>)}</ul>)}
      </section>
      <div className="rd-q-grid">
        <Section title="Currently investigating" items={data.investigating} empty="No open questions." onOpen={onOpen} />
        <Section title="New discoveries" items={data.new_discoveries} empty="No new evidence in the last 24 hours." onOpen={onOpen} />
        <Section title="Unanswered questions" items={data.unanswered} empty="None." onOpen={onOpen} />
        <Section title="Completed research" items={data.completed} empty="Nothing answered yet." onOpen={onOpen} />
      </div>
      <section className="rd-q">
        <h3 className="rd-q-h">Findings ready for publication <span className="t2-meta">on your approval, in Findings</span></h3>
        {data.ready.length === 0 ? <p className="t2-meta">None waiting.</p> : (
          <ul className="rd-plain-list">{data.ready.map((f) => (
            <li key={f.finding}>{f.headline}<div className="t2-fine">{f.cleared ? "Sources cleared: approve it in Findings." : "Internal: a source isn't cleared for publication."}</div></li>))}</ul>)}
      </section>
      <p className="t2-fine">Questions open only for what matters (value {data.rules.min_value}+, at most {data.rules.new_per_day} a day, {data.rules.open_max} at once).
        Evidence comes from Terminal's own sources; an answer needs independent on-record sources or a primary one. Unanswered after {data.rules.answer_window_days} days,
        watched for {data.rules.watch_days}. Nothing here publishes.</p>
    </div>);
}
