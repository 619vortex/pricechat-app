import { useEffect, useMemo, useRef, useState } from "react";
import { request } from "../../api/client";
import { useApi } from "../../api/useApi";
import { ClaimsTab } from "./RadarClaims";
import { EarlyTab } from "./RadarEarly";
import { ViralTab } from "./RadarViral";
import { EntitiesTab, EntityPanel } from "./RadarGraph";
import { CatalystsTab } from "./RadarCatalysts";
import { BriefingView } from "./RadarBriefing";
import { ResearchTab } from "./RadarResearch";
import { LearningTab } from "./RadarLearning";
import { ContactPanel, ContradictionsTab, NarrativesTab } from "./RadarPanels";

/** TERMINAL INTELLIGENCE RADAR (owner, 2026-12-01): the scanning radar at the bottom of the Terminal. Every contact is something Terminal
 *  already knows from the last week (a story, a follow-up, a primary signal, a finding, a community topic), placed by sector (the angle)
 *  and age (the distance from the centre: the last hour in the middle, a week at the rim). A blip lights up as the sweep passes it. The
 *  list beside it shows threads: subjects that keep coming back across hours and days. Every contact opens (the original story, its
 *  sources, the timeline, related developments); the Narratives and Contradictions tabs show the radar's memory (app/radar). Read only:
 *  nothing here publishes. */

export type RadarBlip = { id: string; kind: string; title: string; at: string; age_h: number; sector: string; subjects: string[]; weight: number; r: number;
  angle: number; lane?: string; status?: string; thread?: boolean; url?: string | null };
export type RadarThread = { subject: string; count: number; kinds: string[]; first_h: number; last_h: number; span_h: number; pace: string; state: string;
  score: number; sector: string; latest: string; ids: string[]; id?: number };
export type RadarData = { now: string; window_h: number; rings_h: number[]; sectors: { key: string; label: string }[]; kinds: Record<string, string>;
  blips: RadarBlip[]; total: number; counts: Record<string, number>; threads: RadarThread[]; last_hour: number; mode: string;
  narratives?: { id: number; title: string; level: string; confidence: number; state: string; competitor: string }[];
  contradictions?: { confirmed: number; speculative: number; pending: number } };

const PERIOD = 6; // seconds for one full sweep
const SIZE = 320;
const C = SIZE / 2;
const R = C - 26; // room for the sector labels
const KIND_COLOR: Record<string, string> = { story: "var(--t2-blue)", update: "#9fd0ff", signal: "var(--t2-amber)", finding: "var(--t2-green)", community: "#b48cff" };
const KIND_ORDER = ["story", "update", "signal", "finding", "community"];
const STATE_TEXT: Record<string, string> = { developing: "Developing", emerging: "Emerging", ongoing: "Ongoing" };

const polar = (deg: number, rr: number) => {
  const a = ((deg - 90) * Math.PI) / 180;
  return { x: C + rr * Math.cos(a), y: C + rr * Math.sin(a) };
};
const hours = (h: number) => (h < 1 ? `${Math.max(1, Math.round(h * 60))}m` : h < 48 ? `${Math.round(h)}h` : `${Math.round(h / 24)}d`);
const ringLabel = (h: number) => (h < 24 ? `${h}h` : `${h / 24}d`);

export function IntelRadar() {
  const { data, failure } = useApi(() => request<RadarData>("/terminal/radar"), 60_000);
  const t0 = useRef(Date.now());
  // Each blip's animation delay is fixed the first time it is drawn, so it flashes exactly when the sweep (started at t0) reaches it.
  // Recomputing it on a later render would shift a running animation.
  const delays = useRef(new Map<string, number>());
  const delayOf = (id: string, angle: number) => {
    let d = delays.current.get(id);
    if (d === undefined) {
      d = (angle / 360) * PERIOD - (((Date.now() - t0.current) / 1000) % PERIOD);
      delays.current.set(id, d);
    }
    return d;
  };
  const [focus, setFocus] = useState<string | null>(null); // a thread (its id in memory mode, else its subject)
  const tkey = (t: RadarThread) => String(t.id ?? t.subject);
  const [hover, setHover] = useState<RadarBlip | null>(null);
  const [open, setOpen] = useState<string | null>(null); // a contact's key
  const [entity, setEntity] = useState<string | null>(null); // an entity's key (R7)
  // owner, 2026-12-01 overnight: one product, few views; the briefing (what to act on) first; entities open from anywhere
  const [tab, setTab] = useState<"briefing" | "research" | "radar" | "stories" | "signals" | "viral" | "calendar" | "learning">("briefing");
  const [entities, setEntities] = useState(false);

  const sectors = data?.sectors ?? [];
  const width = sectors.length ? 360 / sectors.length : 60;
  const inSector = useMemo(() => {
    const n: Record<string, number> = {};
    for (const b of Array.isArray(data?.blips) ? data.blips : []) n[b.sector] = (n[b.sector] ?? 0) + 1;
    return n;
  }, [data]);
  const focused = useMemo(() => new Set(data?.threads?.find((t) => tkey(t) === focus)?.ids ?? []), [data, focus]);

  if (!data) return failure ? null : <section className="rd" aria-label="Intelligence radar"><div className="rd-boot"><span className="t2-dot" /> Radar warming up…</div></section>;
  if (!Array.isArray(data.blips) || !Array.isArray(data.threads)) return null; // an older backend without the radar
  const kinds = KIND_ORDER.filter((k) => data.counts[k]);

  return (
    <section className="rd" id="intel" aria-label="Intelligence radar" data-testid="intel-radar">
      <header className="rd-head">
        <span className="rd-title"><span className="rd-pip" />Intelligence</span>
        <span className="rd-badge">{data.mode === "memory" ? "SHADOW · read only" : "PREVIEW · read only"}</span>
        <div className="t2-chips rd-tabs" role="tablist">
          {([["briefing", "Briefing"], ["research", "Research"], ["radar", "Radar"], ["stories", `Stories${data.narratives?.length ? ` ${data.narratives.length}` : ""}`],
            ["signals", "Signals"], ["viral", "Viral Radar"], ["calendar", "Calendar & claims"], ["learning", "Learning"]] as const).map(([k, label]) => (
            <button key={k} role="tab" aria-selected={tab === k} className={`t2-chip ${tab === k ? "on" : ""}`} onClick={() => setTab(k)}>{label}</button>))}
        </div>
        <span className="t2-grow" />
        <button className="t2-btn sm ghost rd-ent-search" onClick={() => setEntities(true)} aria-label="Explore entities">Entities ⌕</button>
        {tab === "radar" && <Readout t0={t0.current} sectors={sectors} inSector={inSector} />}
      </header>
      {open && <ContactPanel key={open} contactKey={open} onClose={() => setOpen(null)} onOpen={setOpen} onEntity={(k) => { setOpen(null); setEntity(k); }} />}
      {entity && <EntityPanel key={entity} entityKey={entity} onClose={() => setEntity(null)} onOpen={(k) => { setEntity(null); setOpen(k); }} onEntity={setEntity} />}
      {entities && (
        <div className="t2-scrim" onClick={() => setEntities(false)}>
          <aside className="t2-panel wide" role="dialog" aria-modal="true" aria-label="Entities" onClick={(e) => e.stopPropagation()}>
            <div className="t2-sheet-head"><h3>Entities</h3><button className="t2-icon" aria-label="Close" onClick={() => setEntities(false)}>✕</button></div>
            <div className="t2-body"><EntitiesTab onEntity={(k) => { setEntities(false); setEntity(k); }} onOpen={setOpen} /></div>
          </aside>
        </div>
      )}
      {tab === "briefing" && <BriefingView onOpen={setOpen} onNarrative={() => setTab("stories")} />}
      {tab === "research" && <ResearchTab onOpen={setOpen} />}
      {tab === "stories" && (
        <div className="rd-claims">
          <h3 className="rd-h">Narratives <span className="t2-meta">themes across stories and days</span></h3>
          <NarrativesTab onOpen={setOpen} />
          <h3 className="rd-h">Contradictions <span className="t2-meta">inside developing stories</span></h3>
          <ContradictionsTab />
        </div>
      )}
      {tab === "signals" && <EarlyTab onOpen={setOpen} />}
      {tab === "viral" && <ViralTab />}
      {tab === "calendar" && (
        <div className="rd-claims">
          <h3 className="rd-h">Calendar <span className="t2-meta">official events, deadlines, earnings</span></h3>
          <CatalystsTab onEntity={setEntity} onOpen={setOpen} />
          <h3 className="rd-h">Claims and track records</h3>
          <ClaimsTab onOpen={setOpen} />
        </div>
      )}
      {tab === "learning" && <LearningTab onOpen={setOpen} />}
      <div className="rd-grid" hidden={tab !== "radar"}>
        <div className="rd-scope-wrap">
          <div className="rd-scope" style={{ width: SIZE, height: SIZE }}>
            <svg viewBox={`0 0 ${SIZE} ${SIZE}`} width={SIZE} height={SIZE} role="img" aria-label={`${data.total} contacts in the last ${data.window_h / 24} days, ${data.last_hour} in the last hour`}>
              <defs>
                <radialGradient id="rd-bg" cx="50%" cy="50%" r="50%">
                  <stop offset="0%" stopColor="rgba(46,224,122,0.10)" />
                  <stop offset="100%" stopColor="rgba(46,224,122,0.01)" />
                </radialGradient>
              </defs>
              <circle cx={C} cy={C} r={R} fill="url(#rd-bg)" className="rd-rim" />
              {data.rings_h.map((h, i) => {
                const rr = R * (0.06 + (0.94 * (i + 1)) / data.rings_h.length);
                return (
                  <g key={h}>
                    <circle cx={C} cy={C} r={rr} className="rd-ring" />
                    <text x={C + 4} y={C - rr + 11} className="rd-ring-l">{ringLabel(h)}</text>
                  </g>
                );
              })}
              {sectors.map((s, i) => {
                const edge = polar(i * width, R);
                const mid = polar(i * width + width / 2, R + 14);
                return (
                  <g key={s.key}>
                    <line x1={C} y1={C} x2={edge.x} y2={edge.y} className="rd-spoke" />
                    <text x={mid.x} y={mid.y} className="rd-sector" textAnchor="middle" dominantBaseline="middle">{s.label}</text>
                  </g>
                );
              })}
              {data.blips.map((b) => {
                const p = polar(b.angle, R * b.r);
                const dim = focus ? !focused.has(b.id) : false;
                const delay = delayOf(b.id, b.angle);
                return (
                  <g key={b.id} className={`rd-blip k-${b.kind} ${b.thread ? "thread" : ""} ${dim ? "dim" : ""} ${hover?.id === b.id ? "hot" : ""}`}
                    transform={`translate(${p.x.toFixed(1)} ${p.y.toFixed(1)})`} tabIndex={0} role="button"
                    aria-label={`${data.kinds[b.kind] ?? b.kind}: ${b.title}, ${hours(b.age_h)} ago`}
                    onMouseEnter={() => setHover(b)} onMouseLeave={() => setHover(null)} onFocus={() => setHover(b)} onBlur={() => setHover(null)}
                    onClick={() => setOpen(b.id)} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setOpen(b.id); } }}>
                    <circle r={2.2 + 3.2 * b.weight} fill={KIND_COLOR[b.kind] ?? "var(--t2-muted)"} className="rd-dot" style={{ animationDelay: `${delay.toFixed(2)}s` }} />
                    <circle r={2.2 + 3.2 * b.weight} className="rd-ping" stroke={KIND_COLOR[b.kind] ?? "var(--t2-muted)"} style={{ animationDelay: `${delay.toFixed(2)}s` }} />
                  </g>
                );
              })}
              <circle cx={C} cy={C} r={3} className="rd-core" />
            </svg>
            <div className="rd-sweep" style={{ width: R * 2, height: R * 2, left: C - R, top: C - R, animationDelay: `${delayOf("~sweep", 0).toFixed(2)}s` }} aria-hidden="true" />
          </div>
          <p className="rd-caption" aria-live="polite">
            {hover ? <><span className="rd-key" style={{ background: KIND_COLOR[hover.kind] }} /><strong>{data.kinds[hover.kind] ?? hover.kind}</strong> · {hours(hover.age_h)} ago · {hover.title}</>
              : data.total ? `${data.total} contacts this week · ${data.last_hour} in the last hour` : "No contacts in the last week. The radar keeps scanning."}
          </p>
          <ul className="rd-legend">{kinds.map((k) => (
            <li key={k}><span className="rd-key" style={{ background: KIND_COLOR[k] }} />{data.kinds[k] ?? k} <span className="t2-meta">{data.counts[k]}</span></li>))}</ul>
        </div>
        <div className="rd-threads">
          <h3>Threads <span className="t2-meta">subjects that keep coming back</span></h3>
          {data.threads.length === 0 ? <p className="t2-meta">No subject has come back across hours yet.</p> : (
            <ol>{data.threads.map((t) => (
              <li key={tkey(t)}>
                <button className={`rd-thread ${focus === tkey(t) ? "on" : ""}`} aria-pressed={focus === tkey(t)} onClick={() => setFocus(focus === tkey(t) ? null : tkey(t))}>
                  <span className="rd-thread-top">
                    <strong>{t.subject}</strong>
                    <span className={`rd-state s-${t.state}`}>{STATE_TEXT[t.state] ?? t.state}</span>
                    {t.pace !== "steady" && <span className={`rd-pace p-${t.pace}`}>{t.pace === "accelerating" ? "▲ accelerating" : "▼ fading"}</span>}
                    <span className="t2-grow" />
                    <span className="rd-kinds">{t.kinds.map((k) => <span key={k} className="rd-key" style={{ background: KIND_COLOR[k] }} title={data.kinds[k] ?? k} />)}</span>
                  </span>
                  <span className="rd-thread-line">{t.latest}</span>
                  {t.ids[0] && <span className="rd-thread-open" role="link" tabIndex={0} onClick={(e) => { e.stopPropagation(); setOpen(t.ids[0]); }}
                    onKeyDown={(e) => { if (e.key === "Enter") { e.stopPropagation(); setOpen(t.ids[0]); } }}>Open latest ›</span>}
                  <span className="t2-meta">{t.count} items over {hours(t.span_h)} · latest {hours(t.last_h)} ago</span>
                </button>
              </li>))}</ol>
          )}
          <p className="t2-fine">{data.mode === "memory" ? "From the radar's memory: developing stories threaded across hours and days. Click any contact to open it." : "Preview: threads are worked out on the fly from stories, signals, findings and community topics. Click any contact to open it."} Nothing here publishes.</p>
        </div>
      </div>
    </section>
  );
}

/** The read-out in the corner: which sector the sweep is crossing, and how many contacts it holds. Its own clock, so the radar itself
 *  doesn't redraw four times a second. */
function Readout({ t0, sectors, inSector }: { t0: number; sectors: { key: string; label: string }[]; inSector: Record<string, number> }) {
  const [phase, setPhase] = useState(0);
  useEffect(() => {
    const id = window.setInterval(() => setPhase((((Date.now() - t0) / 1000) % PERIOD) / PERIOD), 250);
    return () => window.clearInterval(id);
  }, [t0]);
  const s = sectors.length ? sectors[Math.min(sectors.length - 1, Math.floor(phase * sectors.length))] : null;
  return <span className="rd-readout">SCANNING{s ? ` · ${s.label.toUpperCase()} · ${inSector[s.key] ?? 0}` : ""}</span>;
}
