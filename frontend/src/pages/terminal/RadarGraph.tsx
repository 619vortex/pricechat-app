import { useState, type ReactNode } from "react";
import { request } from "../../api/client";
import { useApi } from "../../api/useApi";
import { ClaimCard, type Claim, type TrackRecord } from "./RadarClaims";
import { type Contradiction, type Narrative, type RItem, useEscape, when } from "./RadarPanels";

/** R7, the Financial Knowledge Graph (owner, 2026-12-01 overnight): click any entity (a company, person, asset, country or institution) and
 *  see everything Terminal knows about it: its history and developments, narratives, claims and track record, early signals, viral posts,
 *  contradictions and the entities around it, each with its evidence. The Entities view searches them and shows hidden connections:
 *  active stories that share no name but are linked through the graph. */

type Related = { key: string; name: string; type: string; weight: number; count: number; kinds: Record<string, number>; first_at: string; last_at: string;
  examples: { key: string; title: string; source: string; at: string; url: string | null }[] };
export type EntityProfile = { key: string; name: string; type: string; first_at: string | null; last_at: string | null; mentions: number; mentions_30d: number;
  activity: { day: string; items: number }[]; sectors: Record<string, number>; latest: RItem[]; developments: { at: string; what: string; thread: number; thread_title: string }[];
  threads: { id: number; title: string; state: string; items: number; last_at: string }[]; narratives: Narrative[]; claims_by: Claim[]; track_record: TrackRecord | null;
  claims_about: Claim[]; early_signals: { id: number; label: string; title: string; why: string; status: string; detected_at: string }[];
  contradictions: Contradiction[]; viral: { id: number; handle: string; url: string; text: string; score: number; kind: string }[]; related: Related[] };
type Connection = { a: { id: number; title: string; state: string }; b: { id: number; title: string; state: string };
  via: { from: string; to: string; from_key: string; to_key: string; weight: number; count: number; examples: { title: string; source: string }[] }; why: string };
type Directory = { entities: { key: string; name: string; type: string; mentions: number; mentions_7d: number }[]; connections: Connection[] };

const TYPE: Record<string, string> = { asset: "Asset", company: "Company", inst: "Institution", country: "Country", theme: "Theme", person: "Person" };
const KIND: Record<string, string> = { comention: "named together", thread: "same story", narrative: "same narrative", claim: "claim about" };

export function EntityChip({ k, name, onEntity }: { k: string; name: string; onEntity?: (key: string) => void }) {
  return onEntity ? <button className="rd-ent rd-ent-btn" onClick={() => onEntity(k)}>{name}</button> : <span className="rd-ent">{name}</span>;
}

function Block({ title, children, hide }: { title: string; children: ReactNode; hide?: boolean }) {
  if (hide) return null;
  return <section className="t2-section"><h4>{title}</h4>{children}</section>;
}

function Activity({ days }: { days: { day: string; items: number }[] }) {
  if (days.length === 0) return null;
  const max = Math.max(...days.map((d) => d.items));
  return (
    <div className="rd-activity" aria-label="Reports a day, last 30 days">{days.map((d) => (
      <span key={d.day} title={`${d.day}: ${d.items}`} style={{ height: `${Math.max(8, (d.items / max) * 100)}%` }} />))}</div>
  );
}

export function EntityPanel({ entityKey, onClose, onOpen, onEntity }: { entityKey: string; onClose: () => void; onOpen: (key: string) => void;
  onEntity: (key: string) => void }) {
  const { data, error } = useApi(() => request<EntityProfile>(`/terminal/radar/entity?key=${encodeURIComponent(entityKey)}`));
  useEscape(onClose);
  return (
    <div className="t2-scrim" onClick={onClose}>
      <aside className="t2-panel wide" role="dialog" aria-modal="true" aria-label="Entity" onClick={(e) => e.stopPropagation()}>
        <div className="t2-sheet-head">
          <span className="t2-card-top"><span className="rd-kind">{data ? TYPE[data.type] ?? data.type : "Entity"}</span><strong className="rd-ent-name">{data?.name ?? ""}</strong></span>
          <button className="t2-icon" aria-label="Close" onClick={onClose}>✕</button>
        </div>
        {!data ? <div className="t2-body">{error ? <p className="t2-problem">{error}</p> : <p className="t2-meta">Loading…</p>}</div> : (
          <div className="t2-body">
            <p className="t2-meta">{data.mentions} reports since {when(data.first_at) || "the claims tracker"} · {data.mentions_30d} in the last 30 days · last {when(data.last_at)}</p>
            <Activity days={data.activity} />
            <Block title="Related entities" hide={data.related.length === 0}>
              <ul className="rd-related-ents">{data.related.map((r) => (
                <li key={r.key}>
                  <EntityChip k={r.key} name={r.name} onEntity={onEntity} />
                  <span className="t2-meta"> {Object.entries(r.kinds).map(([k, v]) => `${v}× ${KIND[k] ?? k}`).join(" · ")}</span>
                  {r.examples[0] && <div className="t2-fine">e.g. {r.examples[0].key && !r.examples[0].key.startsWith("narrative:") ? <button className="t2-link" onClick={() => onOpen(r.examples[0].key)}>{r.examples[0].title}</button> : r.examples[0].title} ({r.examples[0].source})</div>}
                </li>))}</ul>
            </Block>
            <Block title="What changed" hide={data.developments.length === 0}>
              <ol className="rd-changes">{data.developments.map((d, i) => <li key={i}><span className="t2-tl-time">{when(d.at)}</span>{d.what} <span className="t2-meta">· {d.thread_title}</span></li>)}</ol>
            </Block>
            <Block title="Narratives" hide={data.narratives.length === 0}>
              <ul className="rd-related">{data.narratives.map((n) => <li key={n.id}><strong>{n.title}</strong><span className="t2-meta"> · {n.level} confidence · {n.state} · since {when(n.first_at)}</span></li>)}</ul>
            </Block>
            <Block title={`Claims by ${data.name}`} hide={data.claims_by.length === 0}>
              {data.track_record && <p className="t2-meta">{data.track_record.came_true_pct != null ? `${data.track_record.came_true_pct}% came true of ${data.track_record.settled} settled` : data.track_record.note} · outcomes, not intent</p>}
              {data.claims_by.slice(0, 5).map((c) => <ClaimCard key={c.id} c={c} onOpen={onOpen} />)}
            </Block>
            <Block title={`Claims about ${data.name}`} hide={data.claims_about.length === 0}>
              {data.claims_about.slice(0, 5).map((c) => <ClaimCard key={c.id} c={c} onOpen={onOpen} />)}
            </Block>
            <Block title="Early signals" hide={data.early_signals.length === 0}>
              <ul className="rd-related">{data.early_signals.map((w) => <li key={w.id}><strong>{w.label}</strong> <span className="t2-meta">· {w.status} · {when(w.detected_at)}</span><div className="t2-fine">{w.why}</div></li>)}</ul>
            </Block>
            <Block title="On X" hide={data.viral.length === 0}>
              <ul className="rd-related">{data.viral.map((v) => <li key={v.id}><a href={v.url} target="_blank" rel="noreferrer">@{v.handle}</a> <span className="t2-meta">· {v.kind} · score {Math.round(v.score)}</span><div className="t2-fine">{v.text}</div></li>)}</ul>
            </Block>
            <Block title="Contradictions" hide={data.contradictions.length === 0}>
              <ul className="rd-related">{data.contradictions.map((c) => <li key={c.id}><strong>{c.status}</strong> <span className="t2-meta">· {c.a?.title} ↔ {c.b?.title}</span></li>)}</ul>
            </Block>
            <Block title="Latest reports" hide={data.latest.length === 0}>
              <ol className="t2-timeline">{data.latest.map((t) => (
                <li key={t.key}><span className="t2-tl-time">{when(t.at)}</span><button className="t2-link rd-tl-open" onClick={() => onOpen(t.key)}>{t.title}</button><span className="t2-meta"> · {t.source}</span></li>))}</ol>
            </Block>
            <p className="t2-fine">Everything here comes from Terminal's own memory. Read only.</p>
          </div>
        )}
      </aside>
    </div>
  );
}

export function EntitiesTab({ onEntity }: { onEntity: (key: string) => void; onOpen?: (key: string) => void }) {
  const [q, setQ] = useState("");
  const { data, error, reload } = useApi(() => request<Directory>(`/terminal/radar/entities?q=${encodeURIComponent(q)}`), 300_000);
  return (
    <div className="rd-claims">
      <form className="rd-search" onSubmit={(e) => { e.preventDefault(); void reload(); }}>
        <input className="t2-search" type="search" placeholder="Search a company, person, asset, country…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search entities" />
      </form>
      {!data ? <p className="t2-meta">{error ? `Can't load entities: ${error}` : "Loading…"}</p> : (
        <>
          {(data.connections ?? []).length > 0 && (
            <section>
              <h3 className="rd-h">Hidden connections <span className="t2-meta">stories that share no name, linked through the graph</span></h3>
              <ul className="rd-vlist">{(data.connections ?? []).map((c, i) => (
                <li key={i} className="rd-claim">
                  <p className="rd-claim-text">{c.a.title} <span className="t2-meta">↔</span> {c.b.title}</p>
                  <p className="t2-meta">via <EntityChip k={c.via.from_key} name={c.via.from} onEntity={onEntity} /> – <EntityChip k={c.via.to_key} name={c.via.to} onEntity={onEntity} /> · {c.why}</p>
                </li>))}</ul>
            </section>
          )}
          <section>
            <h3 className="rd-h">{q ? "Matches" : "Most discussed this week"}</h3>
            <div className="rd-records">{(data.entities ?? []).map((e) => (
              <button key={e.key} className="rd-record" onClick={() => onEntity(e.key)}>
                <strong>{e.name}</strong><span className="t2-meta">{TYPE[e.type] ?? e.type} · {e.mentions_7d} this week · {e.mentions} in all</span>
              </button>))}</div>
          </section>
        </>
      )}
      <p className="t2-fine">Click any entity, anywhere in the radar, to see its profile.</p>
    </div>
  );
}
