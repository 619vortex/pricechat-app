import { request } from "../../api/client";
import { useApi } from "../../api/useApi";
import { when } from "./RadarPanels";

/** R9, the Daily Intelligence Briefing (owner, 2026-12-01 overnight): six questions answered from the radar's memory, each line linking to
 *  its evidence. Publishing anything still needs the owner; this view only reads. */

type Line = { kind: string; at?: string | null; text: string; thread?: number; narrative?: number; claim?: number; signal?: number; url?: string | null; official?: boolean;
  source?: string };
export type TopItem = { kind: string; label: string; title: string; value: number; level: string; why: string[]; at?: string | null;
  open?: { thread?: number | null; key?: string | null; narrative?: number; signal?: number; claim?: number; post?: number; finding?: number }; sources?: string[] };
type Gap = { thread: number; title: string; sources: string[]; first_at: string | null; key: string; url: string | null; state: string; value?: number;
  value_level?: string; why_it_matters?: string[] };
export type Briefing = { at: string; summary: string[]; changed: Line[]; top?: TopItem[]; ignored?: Gap[];
  accelerating: { narrative: number; title: string; level: string; confidence: number; momentum: string | null; state: string; latest: string | null; latest_key: string | null; first_at: string | null }[];
  missing: Gap[]; desks_paused?: string | null;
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

/** Top intelligence (2026-12-01): every kind of finding in one list, ranked by value to traders; the first thing to read. */
export function TopList({ items, onOpen, onNarrative, max = 10 }: { items: TopItem[]; onOpen?: (key: string) => void; onNarrative?: (id: number) => void; max?: number }) {
  return (
    <ol className="rd-top">{items.slice(0, max).map((r, i) => {
      const key = r.open?.key;
      const title = key && onOpen ? <button className="t2-link" onClick={() => onOpen(key)}>{r.title}</button>
        : r.open?.narrative && onNarrative ? <button className="t2-link" onClick={() => onNarrative(r.open!.narrative!)}>{r.title}</button> : <span>{r.title}</span>;
      return (
        <li key={`${r.kind}-${i}`} className={`rd-top-item lv-${r.level}`}>
          <span className={`rd-top-v lv-${r.level}`} title="value to traders and investors, 0-100">{Math.round(r.value)}</span>
          <div className="rd-top-body">
            <div><span className="rd-kind">{r.label}</span> {title}</div>
            <div className="t2-fine">{r.why.filter(Boolean).slice(0, 2).join(" · ")}{r.at ? ` · ${when(r.at)}` : ""}</div>
          </div>
        </li>);
    })}</ol>);
}

/** The Terminal's main page: the top five, right under the featured story (the radar's full views stay at the bottom). */
export function TopStrip() {
  const { data } = useApi(() => request<Briefing>("/terminal/radar/briefing"), 300_000);
  const top = data && Array.isArray(data.top) ? data.top : [];
  if (top.length === 0) return null;
  return (
    <section className="t2-section rd-top-strip" aria-label="Top intelligence">
      <div className="rd-top-head"><h2>Top intelligence</h2><span className="t2-meta">ranked by value to traders · shadow, read only</span>
        <a className="t2-link" href="#intel">Full briefing ›</a></div>
      <TopList items={top} max={5} />
    </section>);
}

export function BriefingView({ onOpen, onNarrative }: { onOpen: (key: string) => void; onNarrative?: (id: number) => void }) {
  const { data, error } = useApi(() => request<Briefing>("/terminal/radar/briefing"), 300_000);
  if (!data) return <p className="t2-meta">{error ? `Can't load the briefing: ${error}` : "Preparing the briefing…"}</p>;
  if (!Array.isArray(data.summary)) return <p className="t2-meta">The briefing isn't available on this server yet.</p>;
  return (
    <div className="rd-briefing">
      {Array.isArray(data.top) && data.top.length > 0 && (
        <section className="rd-q rd-top-q" aria-label="Top intelligence">
          <h3 className="rd-q-h">Top intelligence <span className="t2-meta">ranked by value to traders and investors</span></h3>
          <TopList items={data.top} onOpen={onOpen} onNarrative={onNarrative} />
        </section>)}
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
        <Q n={3} title="Exclusives competitors are missing" empty={data.missing.length === 0 && !data.desks_paused}>
          {data.desks_paused && <p className="t2-meta">{data.desks_paused}</p>}
          <ul className="rd-plain-list">{data.missing.map((m) => (
            <li key={m.thread}><button className="t2-link" onClick={() => onOpen(m.key)}>{m.title}</button><span className="t2-meta"> · {m.sources.join(", ")} · since {when(m.first_at)}</span>
              {m.why_it_matters && m.why_it_matters.length > 0 && <div className="t2-fine">Why it matters: {m.why_it_matters.slice(0, 2).join("; ")}</div>}</li>))}</ul>
          {!data.desks_paused && <p className="t2-fine">On the record, valuable to traders, and not carried by any benchmark desk.</p>}
          {data.ignored && data.ignored.length > 0 && (
            <details className="rd-ignored"><summary className="t2-meta">{data.ignored.length} more the desks ignored (little market value)</summary>
              <ul className="rd-plain-list">{data.ignored.map((m) => <li key={m.thread}><button className="t2-link" onClick={() => onOpen(m.key)}>{m.title}</button></li>)}</ul>
            </details>)}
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
