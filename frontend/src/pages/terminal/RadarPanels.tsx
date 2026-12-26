import { useEffect, useState, type ReactNode } from "react";
import { request } from "../../api/client";
import { useApi } from "../../api/useApi";
import { ClaimCard, type Claim } from "./RadarClaims";

/** The Intelligence Radar's panels (owner, 2026-12-01): one contact opened (the original story, its sources, the timeline of its developing
 *  story, related developments, contradictions, its narrative), the narratives (confidence, first discovery, latest development, evidence,
 *  ahead of the benchmark desks or not) and the contradictions (confirmed apart from speculation). Read only, apart from the owner's own
 *  verdict on a contradiction. */

export type RItem = { key: string; kind: string; lane: string; title: string; source: string; tier: number | null; url: string | null; at: string | null;
  sector: string; entities: { key: string; name: string; type: string }[]; on_record: boolean | null; hedged: boolean; denial: boolean; thread_id: number | null;
  this?: boolean };
export type Change = { at: string; item: number; what: string };
export type Competitor = { outcome: string; source?: string; headline?: string; at?: string; discovery_lead_min?: number; first_seen_lead_min?: number };
export type Narrative = { id: number; title: string; thesis: string; named_by: string; state: string; confidence: number; level: string;
  entities: { key: string; name: string }[]; first_at: string | null; discovered_at: string | null; latest_at: string | null;
  latest: { title?: string; source?: string; at?: string; url?: string | null; what?: string; key?: string }; competitor: Competitor; thread_ids: number[];
  evidence?: { item: number; key: string; title: string; source: string; tier: number; kind: string; at: string; url: string | null }[];
  stats?: { items: number; threads: number; sources: number; days: number; momentum: string; contradictions?: { confirmed: number; speculative: number } } };
export type Contradiction = { id: number; kind: string; status: string; decided_by: string; why: string; owner_note: string; at: string | null;
  a: Partial<RItem> | null; b: Partial<RItem> | null; thread_id: number | null };
export type Contact = { mode: string; item: RItem; sources: { name: string; url: string | null; at: string | null; tier: number | null; original: boolean }[];
  thread: { id: number; title: string; state: string; first_at: string | null; last_at: string | null; items: number; sources: number;
    lead: Record<string, string>; changes: Change[]; entities: string[] } | null;
  timeline: RItem[]; developments: Change[]; related: { id: number; title: string; state: string; last_at: string | null; items: number; shared: string[];
    same_narrative: boolean }[]; contradictions: Contradiction[]; narrative: Narrative | null; claims?: Claim[] };
export type Scoreboard = { days: number; narratives: number; ahead: number; saw_first: number; behind: number; not_covered: number; pending: number;
  ahead_pct: number | null; median_lead_min: number | null };

const KIND_TEXT: Record<string, string> = { news: "News", story: "News", update: "Follow-up", market: "Market move", signal: "Primary signal", finding: "Finding",
  community: "Community", event: "News Desk" };
const LEAD_TEXT: Record<string, string> = { news: "news", update: "a follow-up", market: "the market", signal: "a primary signal", finding: "a finding",
  community: "the community" };
const CX_KIND: Record<string, string> = { price: "Headline vs measured price", denial: "Assertion vs denial", direction: "Opposite headlines",
  figure: "Figures disagree" };
const STATUS_TEXT: Record<string, string> = { confirmed: "Confirmed contradiction", speculative: "Speculation", pending: "Awaiting the PC's check",
  dismissed: "Dismissed: compatible" };
const BY_TEXT: Record<string, string> = { rules: "the rules", pc: "your PC's model", owner: "you", "": "" };

const ms = (iso: string | null | undefined) => (iso ? Date.parse(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`) : NaN);
export function when(iso: string | null | undefined): string {
  const t = ms(iso);
  if (!Number.isFinite(t)) return "";
  return new Date(t).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}
export function span(min: number): string {
  const a = Math.abs(min);
  return a < 60 ? `${a} min` : a < 48 * 60 ? `${Math.round(a / 60)} h` : `${Math.round(a / 1440)} d`;
}
export function competitorText(c: Competitor): { text: string; tone: string } {
  if (c.outcome === "ahead") return { text: `Ahead of ${c.source} by ${span(c.discovery_lead_min ?? 0)}`, tone: "ok" };
  if (c.outcome === "saw_first") return { text: `Saw it ${span(c.first_seen_lead_min ?? 0)} before ${c.source}; they posted before we flagged the narrative`, tone: "amber" };
  if (c.outcome === "behind") return { text: `${c.source} had it ${span(c.first_seen_lead_min ?? 0)} before our first evidence`, tone: "bad" };
  if (c.outcome === "not_covered") return { text: "No benchmark desk covered it", tone: "cool" };
  return { text: "Watching the benchmark desks", tone: "mute" };
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return <section className="t2-section"><h4>{title}</h4>{children}</section>;
}
function Link({ url, children }: { url: string | null | undefined; children: ReactNode }) {
  return url ? <a href={url} target="_blank" rel="noreferrer">{children}</a> : <span>{children}</span>;
}
function Tier({ tier, onRecord }: { tier: number | null | undefined; onRecord?: boolean | null }) {
  const t = tier === 0 ? "Primary" : tier === 1 ? "Major outlet" : tier === 3 ? "Unverified" : tier === 2 ? "Outlet" : null;
  return <>{t && <span className={`t2-src ${tier === 0 ? "official" : tier === 1 ? "reliable" : tier === 3 ? "x" : ""}`}>{t}</span>}
    {onRecord === false && <span className="rd-flag">not on the record</span>}</>;
}

export function useEscape(fn: () => void) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") fn(); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [fn]);
}

export function ContactPanel({ contactKey, onClose, onOpen, onEntity }: { contactKey: string; onClose: () => void; onOpen: (key: string) => void;
  onEntity?: (key: string) => void }) {
  const { data, error } = useApi(() => request<Contact>(`/terminal/radar/contact?key=${encodeURIComponent(contactKey)}`));
  useEscape(onClose);
  const it = data?.item;
  return (
    <div className="t2-scrim" onClick={onClose}>
      <aside className="t2-panel" role="dialog" aria-modal="true" aria-label="Radar contact" onClick={(e) => e.stopPropagation()}>
        <span className="t2-grab" aria-hidden="true" />
        <div className="t2-sheet-head">
          <span className="t2-card-top">
            <span className={`rd-kind k-${it?.kind ?? ""}`}>{it ? KIND_TEXT[it.kind] ?? it.kind : "Contact"}</span>
            {it && <Tier tier={it.tier} onRecord={it.on_record} />}
            {it?.hedged && <span className="rd-flag">hedged</span>}
            {it && <span className="t2-meta">{it.source} · {when(it.at)}</span>}
          </span>
          <button className="t2-icon" aria-label="Close" onClick={onClose}>✕</button>
        </div>
        {!data ? <div className="t2-body">{error ? <p className="t2-problem">{error}</p> : <p className="t2-meta">Loading…</p>}</div> : (
          <div className="t2-body">
            <h2 className="t2-panel-title"><Link url={it!.url}>{it!.title}</Link></h2>
            {it!.url && <p className="t2-fine"><a href={it!.url} target="_blank" rel="noreferrer">Open the original story ›</a></p>}
            {it!.entities.length > 0 && <p className="rd-ents">{it!.entities.map((e) => onEntity && e.type
              ? <button key={e.key} className="rd-ent rd-ent-btn" onClick={() => onEntity(e.key)}>{e.name}</button>
              : <span key={e.key} className="rd-ent">{e.name}</span>)}</p>}
            {data.mode === "preview" && <p className="t2-fine">Preview: the radar's memory hasn't threaded this one yet, so related items are matched by subject.</p>}

            {data.narrative && (
              <Section title="Narrative">
                <div className="rd-mini-narr">
                  <strong>{data.narrative.title}</strong>
                  <span className={`rd-level l-${data.narrative.level}`}>{data.narrative.level} confidence</span>
                  <span className="t2-meta">since {when(data.narrative.first_at)} · {competitorText(data.narrative.competitor).text}</span>
                </div>
              </Section>
            )}

            {data.thread && (
              <Section title="Developing story">
                <p><strong>{data.thread.title}</strong></p>
                <p className="t2-meta">{data.thread.state} · {data.thread.items} items from {data.thread.sources} sources · {when(data.thread.first_at)} → {when(data.thread.last_at)}</p>
                {Object.keys(data.thread.lead).length > 1 && <p className="t2-fine">First seen through {LEAD_TEXT[Object.keys(data.thread.lead)[0]] ?? Object.keys(data.thread.lead)[0]}.</p>}
              </Section>
            )}

            {data.developments.length > 0 && (
              <Section title="What changed">
                <ol className="rd-changes">{[...data.developments].reverse().map((c, i) => <li key={i}><span className="t2-tl-time">{when(c.at)}</span>{c.what}</li>)}</ol>
              </Section>
            )}

            <Section title="Sources">
              <ul className="t2-sources">{data.sources.map((s, i) => (
                <li key={i}><Tier tier={s.tier} /> <Link url={s.url}>{s.name}</Link>{s.original && <span className="t2-meta"> · this report</span>}{s.at && <span className="t2-meta"> · {when(s.at)}</span>}</li>))}</ul>
            </Section>

            {(data.claims?.length ?? 0) > 0 && (
              <Section title="Claims in this report">
                {data.claims!.map((c) => <ClaimCard key={c.id} c={c} onOpen={onOpen} />)}
              </Section>
            )}

            {data.contradictions.length > 0 && (
              <Section title="Contradictions">
                {data.contradictions.map((c) => <CxCard key={c.id} c={c} compact />)}
              </Section>
            )}

            <Section title="Timeline">
              <ol className="t2-timeline">{data.timeline.map((t) => (
                <li key={t.key} className={t.this ? "rd-this" : ""}>
                  <span className="t2-tl-time">{when(t.at)}</span>
                  <span className={`rd-kind k-${t.kind}`}>{KIND_TEXT[t.kind] ?? t.kind}</span>
                  {t.this ? <strong>{t.title}</strong> : <button className="t2-link rd-tl-open" onClick={() => onOpen(t.key)}>{t.title}</button>}
                  {t.source && <span className="t2-meta"> · {t.source}</span>}
                </li>))}</ol>
            </Section>

            {data.related.length > 0 && (
              <Section title="Related developments">
                <ul className="rd-related">{data.related.map((r) => (
                  <li key={r.id}><strong>{r.title}</strong><span className="t2-meta"> · {r.state} · {r.items} items · shares {r.shared.join(", ")}{r.same_narrative ? " · same narrative" : ""} · {when(r.last_at)}</span></li>))}</ul>
              </Section>
            )}
            <p className="t2-fine">Read only. Nothing on the radar is published.</p>
          </div>
        )}
      </aside>
    </div>
  );
}

export function NarrativesTab({ onOpen }: { onOpen: (key: string) => void }) {
  const { data, error } = useApi(() => request<{ narratives: Narrative[]; scoreboard: Scoreboard }>("/terminal/radar/narratives"), 120_000);
  if (!data) return <p className="t2-meta">{error ? `Can't load narratives: ${error}` : "Loading narratives…"}</p>;
  const b = data.scoreboard;
  const settled = b.ahead + b.saw_first + b.behind;
  return (
    <div className="rd-narrs">
      <div className="rd-board" aria-label="Narratives identified before competitors">
        <div><span className="ed-k">Identified first</span><strong>{settled ? `${b.ahead} of ${settled}` : "—"}</strong><span className="t2-meta">{b.ahead_pct != null ? `${b.ahead_pct}% before the benchmark desks` : "none settled yet"}</span></div>
        <div><span className="ed-k">Median lead</span><strong>{b.median_lead_min != null ? span(b.median_lead_min) : "—"}</strong><span className="t2-meta">when we were first</span></div>
        <div><span className="ed-k">Only on Terminal</span><strong>{b.not_covered}</strong><span className="t2-meta">no desk covered it in 72 h</span></div>
        <div><span className="ed-k">Watching</span><strong>{b.pending}</strong><span className="t2-meta">last {b.days} days · {b.narratives} narratives</span></div>
      </div>
      {data.narratives.length === 0 ? <p className="t2-meta">No narrative yet: a theme needs at least two days and three independent sources.</p> : (
        <ol className="rd-narr-list">{data.narratives.map((n) => {
          const c = competitorText(n.competitor);
          return (
            <li key={n.id} className={`rd-narr s-${n.state}`}>
              <div className="rd-narr-top">
                <span className={`rd-level l-${n.level}`} title={`Confidence ${Math.round(n.confidence * 100)}/100`}>{n.level} · {Math.round(n.confidence * 100)}</span>
                <span className={`rd-state s-${n.state === "active" ? "developing" : n.state === "fading" ? "ongoing" : "emerging"}`}>{n.state}</span>
                {n.stats?.momentum === "rising" && <span className="rd-pace p-accelerating">▲ rising</span>}
                <span className="t2-grow" />
                <span className={`rd-comp t-${c.tone}`}>{c.text}</span>
              </div>
              <h3>{n.title}</h3>
              {n.thesis && <p className="rd-thesis">{n.thesis}{n.named_by === "pc" && <span className="t2-meta"> · written on your PC</span>}</p>}
              <dl className="rd-facts">
                <div><dt>First evidence</dt><dd>{when(n.first_at)}</dd></div>
                <div><dt>Identified</dt><dd>{when(n.discovered_at)}</dd></div>
                <div><dt>Latest</dt><dd>{n.latest?.what ? `${n.latest.what} · ` : ""}{n.latest?.key ? <button className="t2-link" onClick={() => onOpen(n.latest.key!)}>{n.latest.title}</button> : n.latest?.title} <span className="t2-meta">{n.latest?.source} · {when(n.latest?.at)}</span></dd></div>
                {n.stats && <div><dt>Breadth</dt><dd>{n.stats.items} items · {n.stats.sources} sources · {n.stats.threads} {n.stats.threads === 1 ? "story" : "stories"} · {n.stats.days} days
                  {n.stats.contradictions && (n.stats.contradictions.confirmed + n.stats.contradictions.speculative) > 0 ? ` · ${n.stats.contradictions.confirmed} confirmed / ${n.stats.contradictions.speculative} speculative contradictions` : ""}</dd></div>}
              </dl>
              {n.evidence && n.evidence.length > 0 && (
                <details className="rd-evidence">
                  <summary>Supporting evidence ({n.evidence.length})</summary>
                  <ul>{n.evidence.map((e) => (
                    <li key={e.item}><Tier tier={e.tier} /> <button className="t2-link" onClick={() => onOpen(e.key)}>{e.title}</button>
                      <span className="t2-meta"> · {e.source} · {when(e.at)}</span>{e.url && <> · <a href={e.url} target="_blank" rel="noreferrer">source</a></>}</li>))}</ul>
                </details>
              )}
            </li>
          );
        })}</ol>
      )}
    </div>
  );
}

function Side({ x, label }: { x: Partial<RItem> | null; label: string }) {
  if (!x) return null;
  return (
    <div className="rd-side">
      <span className="rd-side-l">{label}</span>
      <span><Tier tier={x.tier} onRecord={x.on_record} />{x.hedged && <span className="rd-flag">hedged</span>} <span className="t2-meta">{x.source}{x.at ? ` · ${when(x.at)}` : ""}</span></span>
      <Link url={x.url}>{x.title}</Link>
    </div>
  );
}

function CxCard({ c, compact, onDecide }: { c: Contradiction; compact?: boolean; onDecide?: (status: string) => void }) {
  return (
    <div className={`rd-cx st-${c.status}`}>
      <div className="rd-cx-top">
        <span className={`rd-cx-status st-${c.status}`}>{STATUS_TEXT[c.status] ?? c.status}</span>
        <span className="t2-meta">{CX_KIND[c.kind] ?? c.kind}{c.decided_by ? ` · by ${BY_TEXT[c.decided_by] ?? c.decided_by}` : ""}</span>
      </div>
      <div className="rd-cx-sides"><Side x={c.a} label="A" /><Side x={c.b} label="B" /></div>
      {c.why && <p className="t2-fine">{c.why}{c.owner_note ? ` · your note: ${c.owner_note}` : ""}</p>}
      {!compact && onDecide && (
        <div className="t2-actions">
          {c.status !== "confirmed" && <button className="t2-btn sm" onClick={() => onDecide("confirmed")}>Confirm</button>}
          {c.status !== "speculative" && <button className="t2-btn sm ghost" onClick={() => onDecide("speculative")}>Speculation</button>}
          {c.status !== "dismissed" && <button className="t2-btn sm ghost" onClick={() => onDecide("dismissed")}>Dismiss</button>}
        </div>
      )}
    </div>
  );
}

export function ContradictionsTab() {
  const { data, error, reload } = useApi(() => request<Record<string, Contradiction[]>>("/terminal/radar/contradictions"), 120_000);
  const [note, setNote] = useState<string | null>(null);
  if (!data) return <p className="t2-meta">{error ? `Can't load contradictions: ${error}` : "Loading contradictions…"}</p>;
  async function decide(id: number, status: string) {
    try {
      await request(`/terminal/radar/contradictions/${id}`, { method: "POST", body: JSON.stringify({ status, note: "" }) });
      setNote("Saved. Your call always wins.");
      await reload();
    } catch (e) { setNote(String((e as Error)?.message ?? e)); }
  }
  const groups: [string, string, string][] = [
    ["confirmed", "Confirmed contradictions", "Both sides on the record (a primary source or major outlet, not hedged) and checked by measured data, your PC's model or you."],
    ["speculative", "Speculation", "At least one side is hedged, anonymous, a rumour or from an unverified source: it can't be contradicted as fact."],
    ["pending", "Awaiting the PC's check", "Both on the record; your PC checks them after the AI editor's work."],
    ["dismissed", "Dismissed", "Compatible after all."],
  ];
  const total = groups.reduce((n, [k]) => n + (data[k]?.length ?? 0), 0);
  return (
    <div className="rd-cxs">
      {note && <p className="t2-okline">{note}</p>}
      {total === 0 && <p className="t2-meta">No contradictions in the last 30 days.</p>}
      {groups.map(([k, title, hint]) => (data[k]?.length ?? 0) > 0 && (
        <section key={k} className="rd-cx-group">
          <h3>{title} <span className="t2-meta">{data[k].length}</span></h3>
          <p className="t2-fine">{hint}</p>
          {data[k].map((c) => <CxCard key={c.id} c={c} onDecide={(s) => void decide(c.id, s)} />)}
        </section>
      ))}
    </div>
  );
}
