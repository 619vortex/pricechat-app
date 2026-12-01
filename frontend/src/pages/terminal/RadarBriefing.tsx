import { request } from "../../api/client";
import { useApi } from "../../api/useApi";
import { when } from "./RadarPanels";

/** R9, the Daily Intelligence Briefing (owner, 2026-12-01 overnight): six questions answered from the radar's memory, each line linking to
 *  its evidence. Publishing anything still needs the owner; this view only reads. */

type Line = { kind: string; at?: string | null; text: string; thread?: number; narrative?: number; claim?: number; signal?: number; url?: string | null; official?: boolean;
  source?: string };
export type Briefing = { at: string; summary: string[]; changed: Line[];
  accelerating: { narrative: number; title: string; level: string; confidence: number; momentum: string | null; state: string; latest: string | null; latest_key: string | null; first_at: string | null }[];
  missing: { thread: number; title: string; sources: string[]; first_at: string | null; key: string; url: string | null; state: string }[];
  viral: { post: number; handle: string; url: string; text: string; kind: string; score: number; verification: string; small_account: boolean }[];
  watch: Line[]; ready: { kind: string; id: number; text: string; finding_kind?: string; publishable: boolean; waiting_for: string[] }[] };

const VER: Record<string, string> = { verified: "verified", unverified: "unverified", disputed: "disputed", pending: "not checked" };
const WATCH: Record<string, string> = { catalyst: "Event", deadline: "Deadline", early_signal: "Early signal" };

function Q({ n, title, empty, children }: { n: number; title: string; empty: boolean; children: React.ReactNode }) {
  return (
    <section className="rd-q">
      <h3 className="rd-q-h"><span className="rd-q-n">{n}</span>{title}</h3>
      {empty ? <p className="t2-meta">Nothing yet.</p> : children}
    </section>
  );
}

export function BriefingView({ onOpen, onNarrative }: { onOpen: (key: string) => void; onNarrative?: (id: number) => void }) {
  const { data, error } = useApi(() => request<Briefing>("/terminal/radar/briefing"), 300_000);
  if (!data) return <p className="t2-meta">{error ? `Can't load the briefing: ${error}` : "Preparing the briefing…"}</p>;
  if (!Array.isArray(data.summary)) return <p className="t2-meta">The briefing isn't available on this server yet.</p>;
  return (
    <div className="rd-briefing">
      <ul className="rd-summary">{data.summary.map((s, i) => <li key={i}>{s}</li>)}</ul>
      <div className="rd-q-grid">
        <Q n={1} title="What changed in the last 24 hours" empty={data.changed.length === 0}>
          <ol className="rd-changes">{data.changed.slice(0, 8).map((c, i) => <li key={i}><span className="t2-tl-time">{when(c.at)}</span>{c.text}</li>)}</ol>
        </Q>
        <Q n={2} title="Narratives accelerating" empty={data.accelerating.length === 0}>
          <ul className="rd-plain-list">{data.accelerating.map((n) => (
            <li key={n.narrative}><button className="t2-link" onClick={() => onNarrative?.(n.narrative)}>{n.title}</button>
              <span className="t2-meta"> · {n.level} confidence{n.momentum === "rising" ? " · rising" : ""} · since {when(n.first_at)}</span>
              {n.latest && <div className="t2-fine">Latest: {n.latest_key ? <button className="t2-link" onClick={() => onOpen(n.latest_key!)}>{n.latest}</button> : n.latest}</div>}</li>))}</ul>
        </Q>
        <Q n={3} title="Stories competitors are missing" empty={data.missing.length === 0}>
          <ul className="rd-plain-list">{data.missing.map((m) => (
            <li key={m.thread}><button className="t2-link" onClick={() => onOpen(m.key)}>{m.title}</button><span className="t2-meta"> · {m.sources.join(", ")} · since {when(m.first_at)}</span></li>))}</ul>
          <p className="t2-fine">On the record (two sources, or a primary source) and not carried by any benchmark desk.</p>
        </Q>
        <Q n={4} title="Going viral" empty={data.viral.length === 0}>
          <ul className="rd-plain-list">{data.viral.map((v) => (
            <li key={v.post}><a href={v.url} target="_blank" rel="noreferrer">@{v.handle}</a> <span className={`rd-vver v-${v.verification}`}>{VER[v.verification] ?? v.verification}</span>
              <span className="t2-meta"> · {v.kind}{v.small_account ? " · small account" : ""}</span><div className="t2-fine">{v.text}</div></li>))}</ul>
        </Q>
        <Q n={5} title="Watch tomorrow" empty={data.watch.length === 0}>
          <ul className="rd-plain-list">{data.watch.map((w, i) => (
            <li key={i}><span className="rd-kind">{WATCH[w.kind] ?? w.kind}</span> <span className="t2-meta">{when(w.at)}</span> {w.url ? <a href={w.url} target="_blank" rel="noreferrer">{w.text}</a> : w.text}{w.official ? <span className="t2-meta"> · official</span> : null}</li>))}</ul>
        </Q>
        <Q n={6} title="Ready to publish (on your approval)" empty={data.ready.length === 0}>
          <ul className="rd-plain-list">{data.ready.map((r) => (
            <li key={`${r.kind}-${r.id}`}>{r.text}<div className="t2-fine">{r.publishable ? "Sources cleared: approve it in Findings" : `Waiting for: ${r.waiting_for.join(", ")}`}</div></li>))}</ul>
        </Q>
      </div>
    </div>
  );
}
