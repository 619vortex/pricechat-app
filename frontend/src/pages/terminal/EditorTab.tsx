import { useState } from "react";
import { request } from "../../api/client";
import { useApi } from "../../api/useApi";
import { shows, type SettingsPart } from "./parts";
import { ReadersSection } from "./ReadersSection";

/** Terminal › Settings › AI Editor (owner, 2026-11-29: "Make AI the editorial decision-maker, with deterministic verification and safety
 *  rules ... Start in shadow mode"). The editor's record: coverage of Watcher.Guru's stories against the rules, accuracy from what
 *  happened (benchmark desks, market reaction, your verdicts), confirmation→release speed, its lessons, the criteria for publishing
 *  authority, and recent decisions you can mark right or wrong. Shadow: nothing here posts. */

type Decision = { id: number; title: string; lane: string; first_seen: string; decision: string | null; urgency: string | null; priority: number | null;
  beat: string | null; why: string | null; angle: string | null; confidence: number | null; confirmed_at: string | null; confirmed_by?: string | null;
  floor: string | null; floor_reason: string | null; would_publish_at: string | null; status: string; model: string | null; label: boolean | null;
  correct: boolean | null; outcome: string | null; owner?: string | null; sources: number; original?: string | null; accuracy?: string | null;
  draft?: string | null; draft_status?: string | null; draft_holds?: string[] };
type Lesson2 = { id: number; kind: string; scope: Record<string, string>; text: string; status: string; confidence: number; evidence: number; errors: number; shown: number;
  before?: { n: number; k: number; rate: number | null } | null; after?: { n: number; k: number; rate: number | null } | null; effect?: number | null;
  verdict?: string | null; retire_reason?: string | null };
type Report = { day: string; final: boolean; stories: number; judged: number; released: number;
  quality: { agreement_pct: number | null; precision_pct: number | null; recall_pct: number | null; f1: number | null };
  coverage: { reference?: string; wg_in_scope: number; editor: number; editor_pct: number | null; rules_pct: number | null };
  missed: { held_back: number; never_seen: number; examples: string[] }; false_positives: { n: number; of: number; examples: string[] };
  originals: { first: number; exclusive: number; examples: string[]; median_lead_min: number | null };
  competitors: { shared: number; we_first: number; they_first: number; median_min: number | null };
  lessons: { activated: string[]; retired: string[]; helping: string[] }; breaking_refused?: number; stale_blocked?: number };
type Trend = { verdict: string; why: string; slope_per_day?: number; days: { day: string; f1: number | null; agreement_pct: number | null; judged: number }[] };
type Extra = {
  reports?: { latest: Report | null; trend: Trend; days: Report[] };
  false_positives?: { n: number; of: number; pct: number | null };
  missed?: { held_back: number; seen_before_desks: number; never_seen: number; never_seen_examples: { headline: string; at: string }[] };
  factual?: { released: number; judged: number; contradicted: number; claim_held: number; accuracy_pct: number | null; cases: Decision[] };
  originals?: { first: number; exclusive: number; of_relevant_publishes: number; share_pct: number | null; median_lead_min: number | null; examples: Decision[] };
  speed_more?: { seen_to_release_median_min: number | null; vs_first_desk_median_min: number | null };
  lanes?: Record<string, { decided?: number; publish?: number; judged?: number; right?: number; right_pct?: number | null }>;
  availability?: { decided_pct: number | null; no_model_pct: number | null; now: { pc: boolean; cloud: boolean } | null; waiting: number; cloud_key: boolean | null };
  lessons_v2?: Lesson2[];
  pipeline?: { switch: string; armed: boolean; why_not: string; shadow_days: number; shadow_needed: number; x: string; counts: Record<string, number>;
    drafts: { id: number; title: string; at: string | null; status: string; text: string | null; source: string | null; link: string | null; holds: string[] | null }[] } | null;
  signals?: { health: { source: string; ok: boolean; error: string | null; last_ok: string | null; found: number }[]; counts: Record<string, number>;
    signals: { id: number; kind: string; source: string; title: string; url: string | null; at: string }[] };
};
type Day = { day: string; n?: number; correct?: number; pub?: number; pub_ok?: number; rel?: number; rel_hit?: number };
export type EditorRecord = { mode: string; days: number; prompt_version: string; last_pass?: { at: string } | null;
  counts: Record<string, number>; coverage: { reference?: string; wg_in_scope: number; ai: number; rules: number; ai_pct: number | null; rules_pct: number | null };
  accuracy: { precision_pct: number | null; recall_pct: number | null; agreement_pct: number | null; owner_overrides: number; floor_held: Record<string, number> };
  speed: { ai_median_min: number | null; ai_p90_min: number | null; actual_median_min: number | null; target_min: number };
  daily: Day[]; lessons: { kind: string; beat: string; n: number; text: string }[]; lesson_history: { day: string; n: number }[];
  authority: { days_in_shadow: number; coverage_ok: boolean; precision_ok: boolean; speed_ok: boolean; labelled_ok: boolean; ready: boolean; criteria: string };
  recent: Decision[]; misses: Decision[]; noise: Decision[] } & Extra;

const t = (iso: string | null | undefined) => (iso ? iso.slice(5, 16).replace("T", " ") : "—");
/** Whose stories coverage is measured on: Watcher.Guru, or independent outlets while Telegram reads are paused (2026-12-03). */
const refLabel = (r?: string) => (!r || r === "Watcher.Guru" ? "Watcher.Guru" : "independent-outlet");
const pct = (v: number | null | undefined) => (v == null ? "—" : `${v}%`);
const mins = (v: number | null | undefined) => (v == null ? "—" : v >= 120 ? `${(v / 60).toFixed(1)} h` : `${v} min`);
const DEC: Record<string, string> = { publish: "Publish", watch: "Watch", skip: "Skip" };
const LANES: Record<string, string> = { news: "News", lead: "Watcher.Guru leads", filing: "SEC filings", exchange: "Exchange notices", market: "Market moves",
  anomaly: "Anomalies", record: "Records", cross: "Cross-asset" };
const signed = (v: number | null | undefined) => (v == null ? "—" : `${v > 0 ? "+" : ""}${Math.round(v * 100)} pts`);

function Check({ ok, label }: { ok: boolean; label: string }) {
  return <li><span className={`t2-chip ${ok ? "on" : ""}`}>{ok ? "Met" : "Not yet"}</span> {label}</li>;
}

/** `part`: "general" only the AI editor's mode, "diagnostics" its record, reports, lessons and decisions. Without `part`, all. */
export function EditorTab({ part }: { part?: SettingsPart } = {}) {
  const { data, failure, reload } = useApi(() => request<EditorRecord>("/terminal/editor?days=7"), 60_000);
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  async function mark(id: number, verdict: "right" | "wrong" | "inaccurate") {
    setBusy(`${id}`); setErr("");
    try { await request(`/terminal/editor/decisions/${id}/label`, { method: "POST", body: JSON.stringify({ verdict }) }); await reload(); }
    catch (e) { setErr(e instanceof Error ? e.message : "That didn't work."); } finally { setBusy(""); }
  }
  if (!data) return <p className="t2-meta">{failure ? "Couldn't load the AI editor." : "Loading…"}</p>;
  const a = data.authority;
  const row = (d: Decision) => (
    <li key={d.id} data-testid={`decision-${d.id}`}>
      <span className="t2-meta">{t(d.first_seen)} · {d.lane !== "news" ? (LANES[d.lane] ?? d.lane) : `${d.sources} source${d.sources === 1 ? "" : "s"}`} · {d.beat ?? "—"} · priority {d.priority ?? "—"}{d.urgency === "breaking" ? " · breaking" : ""}</span>
      <span><span className={`t2-chip ${d.decision === "publish" ? "on" : ""}`}>{DEC[d.decision ?? ""] ?? d.status}</span> {d.title}</span>
      {d.why && <span className="t2-meta">Why: {d.why}</span>}
      <span className="t2-meta">
        {d.decision === "publish" ? (d.would_publish_at ? `Would have gone out ${t(d.would_publish_at)}${d.confirmed_at ? ` (confirmed ${t(d.confirmed_at)})` : ""}` : `Held: ${d.floor_reason ?? "—"}`) : ""}
        {d.outcome ? ` · Outcome: ${d.outcome}` : ""}{d.correct != null ? (d.correct ? " · right" : " · mistake") : ""}{d.owner ? ` · you said ${d.owner}` : ""}
        {d.original ? ` · ${d.original === "first" ? "we had it first" : "no other desk had it"}` : ""}{d.accuracy && d.accuracy !== "ok" ? ` · ${d.accuracy}` : ""}
      </span>
      {d.draft && <span className="t2-meta">Draft ({d.draft_status}): {d.draft.split("\n")[0]}{d.draft_holds && d.draft_holds.length ? ` · held: ${d.draft_holds.join("; ")}` : ""}</span>}
      <span className="t2-actions">
        <button className="t2-btn" disabled={!!busy} onClick={() => void mark(d.id, "right")}>Right call</button>
        <button className="t2-btn" disabled={!!busy} onClick={() => void mark(d.id, "wrong")}>Wrong call</button>
        <button className="t2-btn" disabled={!!busy} onClick={() => void mark(d.id, "inaccurate")} title="The story itself was factually wrong">Inaccurate</button>
      </span>
    </li>);
  return (
    <div className="t2-body" data-testid="editor-tab">
      {shows(part, "general") && <section className="t2-section">
        <h4>AI editor</h4>
        <div className="t2-row"><span>Switch (TERMINAL_EDITOR)</span><strong>{data.mode === "shadow" ? "Shadow: decides and records, never posts" : "Off"}</strong></div>
        <div className="t2-row"><span>Last pass</span><strong>{t(data.last_pass?.at)}</strong></div>
        <p className="t2-fine">The model decides what is worth publishing (your PC's model, Claude when the PC can't answer). Fixed checks only verify: an official source or two
          independent organisations, no rumour wording, no approval-only subject, never the same event twice, the emergency stop. News Desk and Trending still publish as before.</p>
      </section>}
      {err && <p className="t2-error" role="alert">{err}</p>}

      {shows(part, "diagnostics") && <>
      <section className="t2-section" aria-label="Record">
        <div className="t2-counters bm-counters">
          <div className="t2-counter"><span className="t2-counter-n">{pct(data.coverage.ai_pct)}</span><span className="t2-counter-l">of {data.coverage.wg_in_scope} {refLabel(data.coverage.reference)} stories the editor would publish (rules: {pct(data.coverage.rules_pct)}; target 70%)</span></div>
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

      {data.reports && (
        <section className="t2-section" aria-label="Daily intelligence report">
          <h4>Daily intelligence report{data.reports.latest ? ` · ${data.reports.latest.day}${data.reports.latest.final ? "" : " (settling)"}` : ""}</h4>
          <div className="t2-row"><span>Are decisions improving?</span><strong>{data.reports.trend.verdict}</strong></div>
          <p className="t2-fine">{data.reports.trend.why}</p>
          {data.reports.latest ? (() => { const r = data.reports.latest; return (
            <ul className="t2-plain">
              <li><span className="t2-meta">Decision quality</span> {pct(r.quality.agreement_pct)} right of {r.judged} judged · precision {pct(r.quality.precision_pct)} · recall {pct(r.quality.recall_pct)} · F1 {r.quality.f1 ?? "—"}</li>
              <li><span className="t2-meta">Coverage</span> {r.coverage.editor}/{r.coverage.wg_in_scope} {refLabel(r.coverage.reference)} stories ({pct(r.coverage.editor_pct)}; rules {pct(r.coverage.rules_pct)})</li>
              <li><span className="t2-meta">Missed</span> {r.missed.held_back} held back, {r.missed.never_seen} never seen{r.missed.examples.length ? ` · ${r.missed.examples.slice(0, 2).join(" · ")}` : ""}</li>
              <li><span className="t2-meta">False positives</span> {r.false_positives.n} of {r.false_positives.of}{r.false_positives.examples.length ? ` · ${r.false_positives.examples.slice(0, 2).join(" · ")}` : ""}</li>
              <li><span className="t2-meta">Original discoveries</span> {r.originals.first} first{r.originals.median_lead_min != null ? ` (median ${r.originals.median_lead_min} min ahead)` : ""}, {r.originals.exclusive} no desk had{r.originals.examples.length ? ` · ${r.originals.examples.slice(0, 2).join(" · ")}` : ""}</li>
              <li><span className="t2-meta">Competitor delays</span> {r.competitors.shared} shared · we first {r.competitors.we_first}× · they first {r.competitors.they_first}×{r.competitors.median_min != null ? ` · median ${r.competitors.median_min > 0 ? "+" : ""}${r.competitors.median_min} min` : ""}</li>
              <li><span className="t2-meta">Lessons learned</span> {r.lessons.activated.length} new · {r.lessons.retired.length} retired · {r.lessons.helping.length} proven{r.lessons.activated.length ? ` · ${r.lessons.activated[0]}` : ""}</li>
              {(r.breaking_refused || r.stale_blocked) ? <li><span className="t2-meta">Late stories</span> {r.breaking_refused ?? 0} kept from being breaking · {r.stale_blocked ?? 0} stale ones held</li> : null}
            </ul>); })() : <p className="t2-meta">The first report is built at 08:00 UTC for the previous day.</p>}
          {data.reports.days.length > 1 && (
            <div className="t2-scroll"><table className="t2-table" aria-label="Day by day">
              <thead><tr><th>Day</th><th>Judged</th><th>Right</th><th>Precision</th><th>Recall</th><th>F1</th><th>Coverage</th></tr></thead>
              <tbody>{data.reports.days.map((r) => (<tr key={r.day}><td>{r.day.slice(5)}</td><td>{r.judged}</td><td>{pct(r.quality.agreement_pct)}</td><td>{pct(r.quality.precision_pct)}</td>
                <td>{pct(r.quality.recall_pct)}</td><td>{r.quality.f1 ?? "—"}</td><td>{pct(r.coverage.editor_pct)}</td></tr>))}</tbody>
            </table></div>)}
        </section>)}

      {data.availability && (
        <section className="t2-section" aria-label="Model availability">
          <h4>Model availability</h4>
          <div className="t2-row"><span>Right now</span><strong>{data.availability.now?.pc ? "Your PC is answering" : data.availability.now?.cloud ? "Cloud fallback answering" : "No model: stories wait for your PC"}</strong></div>
          <div className="t2-row"><span>Stories decided (7 days)</span><strong>{pct(data.availability.decided_pct)} · {data.availability.waiting} waiting</strong></div>
          <div className="t2-row"><span>Passes with no model</span><strong>{pct(data.availability.no_model_pct)}</strong></div>
          {data.availability.cloud_key === false && <p className="t2-fine">No cloud fallback key: while your PC sleeps nothing is decided (stories wait and are asked again when it is back).
            Add a "Terminal AI editor" key in Admin › Settings › API keys (capped at $1/day) or keep the PC awake.</p>}
        </section>)}

      {data.false_positives && data.missed && data.factual && data.originals && (
        <section className="t2-section" aria-label="Scorecard">
          <h4>Scorecard</h4>
          <div className="t2-counters bm-counters">
            <div className="t2-counter"><span className="t2-counter-n">{pct(data.false_positives.pct)}</span><span className="t2-counter-l">false positives ({data.false_positives.n} of {data.false_positives.of} publish calls)</span></div>
            <div className="t2-counter"><span className="t2-counter-n">{data.missed.held_back + data.missed.never_seen}</span><span className="t2-counter-l">missed stories: {data.missed.held_back} held back ({data.missed.seen_before_desks} seen before the desks), {data.missed.never_seen} never seen</span></div>
            <div className="t2-counter"><span className="t2-counter-n">{pct(data.factual.accuracy_pct)}</span><span className="t2-counter-l">factual accuracy ({data.factual.contradicted} contradicted of {data.factual.judged}; {data.factual.claim_held} drafts held by the claim check)</span></div>
            <div className="t2-counter"><span className="t2-counter-n">{data.originals.first + data.originals.exclusive}</span><span className="t2-counter-l">original stories: {data.originals.first} before any desk{data.originals.median_lead_min != null ? ` (median ${mins(data.originals.median_lead_min)} ahead)` : ""}, {data.originals.exclusive} no desk had</span></div>
          </div>
          {data.speed_more && <div className="t2-row"><span>First seen → release · against the first desk</span><strong>{mins(data.speed_more.seen_to_release_median_min)} · {data.speed_more.vs_first_desk_median_min == null ? "—" : `${data.speed_more.vs_first_desk_median_min > 0 ? "+" : ""}${data.speed_more.vs_first_desk_median_min} min`}</strong></div>}
          {data.missed.never_seen_examples.length > 0 && (<><p className="t2-fine">{refLabel(data.coverage.reference)} stories no story of ours matched (coverage gaps):</p>
            <ul className="t2-plain">{data.missed.never_seen_examples.map((x, i) => <li key={i}><span className="t2-meta">{t(x.at)}</span> {x.headline}</li>)}</ul></>)}
          {data.lanes && Object.keys(data.lanes).length > 0 && (
            <div className="t2-scroll"><table className="t2-table">
              <thead><tr><th>Lane</th><th>Decided</th><th>Publish</th><th>Judged</th><th>Right</th></tr></thead>
              <tbody>{Object.entries(data.lanes).map(([k, v]) => (<tr key={k}><td>{LANES[k] ?? k}</td><td>{v.decided ?? 0}</td><td>{v.publish ?? 0}</td><td>{v.judged ?? 0}</td><td>{pct(v.right_pct)}</td></tr>))}</tbody>
            </table></div>)}
        </section>)}

      <section className="t2-section">
        <h4>Learning progress</h4>
        {data.daily.length === 0 ? <p className="t2-meta">Decisions are judged 6 hours after the story (final at 24 hours). The first results appear then.</p> : (
          <div className="t2-scroll"><table className="t2-table">
            <thead><tr><th>Day</th><th>Judged</th><th>Right</th><th>Publish calls that mattered</th><th>Stories that mattered it chose</th></tr></thead>
            <tbody>{data.daily.map((d) => (
              <tr key={d.day}><td>{d.day.slice(5)}</td><td>{d.n ?? 0}</td><td>{pct(d.n ? Math.round((1000 * (d.correct ?? 0)) / d.n) / 10 : null)}</td>
                <td>{d.pub ? `${d.pub_ok ?? 0}/${d.pub}` : "—"}</td><td>{d.rel ? `${d.rel_hit ?? 0}/${d.rel}` : "—"}</td></tr>))}</tbody>
          </table></div>)}
        {data.lessons_v2 && data.lessons_v2.length > 0 ? (<>
          <h4>Lessons ({data.lessons_v2.filter((l) => l.status === "active").length} in use)</h4>
          <div className="t2-scroll"><table className="t2-table" aria-label="Lessons">
            <thead><tr><th>Lesson</th><th>Confidence</th><th>Status</th><th>Error rate before → after</th><th>Effect</th></tr></thead>
            <tbody>{data.lessons_v2.map((l) => (
              <tr key={l.id}><td>{l.text}{l.retire_reason ? <span className="t2-meta"> · retired: {l.retire_reason}</span> : null}</td>
                <td>{Math.round(l.confidence * 100)}% <span className="t2-meta">({l.errors}/{l.evidence})</span></td>
                <td>{l.status}{l.verdict ? ` · ${l.verdict}` : ""}</td>
                <td>{l.before?.rate != null ? `${Math.round(l.before.rate * 100)}% (${l.before.n})` : "—"} → {l.after?.rate != null ? `${Math.round(l.after.rate * 100)}% (${l.after.n})` : "—"}</td>
                <td>{signed(l.effect)}</td></tr>))}</tbody>
          </table></div>
          <p className="t2-fine">Confidence is the lower bound of the evidence (90%). Each lesson is measured on the decisions that saw it, against the 14 days before it; one that hasn't helped after 12 decisions is retired.</p>
        </>) : (<>
          <h4>Lessons it is using ({data.lessons.length})</h4>
          {data.lessons.length === 0 ? <p className="t2-meta">None yet: lessons are drawn from its judged mistakes and original finds.</p> : (
            <ul className="t2-plain">{data.lessons.map((l, i) => <li key={i}><span className="t2-meta">{l.kind === "missed" ? "Held back" : "Too loose"} · {l.beat} · {l.n} cases</span> {l.text}</li>)}</ul>)}
        </>)}
      </section>

      <ReadersSection />

      <section className="t2-section">
        <h4>Publishing authority</h4>
        <ul className="t2-plain">
          <Check ok={a.days_in_shadow >= 7} label={`7 days in shadow (${a.days_in_shadow} so far)`} />
          <Check ok={a.labelled_ok} label="200 decisions judged" />
          <Check ok={a.coverage_ok} label={`70% of ${refLabel(data.coverage.reference)} in-scope stories`} />
          <Check ok={a.precision_ok} label="60% of publish calls matter" />
          <Check ok={a.speed_ok} label="median confirmation → release within 5 min" />
        </ul>
        <p className="t2-fine">{a.ready ? "Every criterion is met: you can grant publishing authority." : "Shadow until every criterion is met; then you decide."} {a.criteria}.</p>
      </section>

      {data.signals && (
        <section className="t2-section" aria-label="Primary signals">
          <h4>Primary signals</h4>
          <div className="t2-chips">{data.signals.health.map((h) => (
            <span key={h.source} className={`t2-chip ${h.ok ? "on" : ""}`} title={h.error ?? (h.last_ok ? `OK ${t(h.last_ok)}` : "not read yet")}>{h.source}{h.found ? ` · ${h.found}` : ""}{h.error ? " · down" : ""}</span>))}</div>
          {data.signals.signals.length === 0 ? <p className="t2-meta">No signals in the last 24 hours.</p> : (
            <ul className="t2-plain">{data.signals.signals.slice(0, 12).map((x) => (
              <li key={x.id}><span className="t2-meta">{t(x.at)} · {LANES[x.kind] ?? x.kind} · {x.source}</span> {x.url ? <a href={x.url} target="_blank" rel="noreferrer">{x.title}</a> : x.title}</li>))}</ul>)}
        </section>)}

      {data.pipeline && (
        <section className="t2-section" aria-label="Publishing pipeline">
          <h4>Publishing pipeline</h4>
          <div className="t2-row"><span>Switch (TERMINAL_EDITOR_PUBLISH)</span><strong>{data.pipeline.switch === "off" ? "Off" : `${data.pipeline.switch} (${data.pipeline.armed ? "armed" : "locked"})`}</strong></div>
          <div className="t2-row"><span>Shadow week</span><strong>{data.pipeline.shadow_days} of {data.pipeline.shadow_needed} days</strong></div>
          <div className="t2-row"><span>X</span><strong>Never: the AI editor has no X path</strong></div>
          <p className="t2-fine">Every story it would publish is drafted and checked here (claims against the sources, source licence, Telegram duplicates). Nothing is sent: {data.pipeline.why_not || "armed"}.</p>
          {data.pipeline.drafts.length > 0 && (
            <ul className="t2-plain">{data.pipeline.drafts.slice(0, 10).map((x) => (
              <li key={x.id}><span className="t2-meta">{t(x.at)} · {x.status === "dry_run" ? "would send" : x.status}{x.holds && x.holds.length ? ` · ${x.holds.join("; ")}` : ""}</span>
                <span className="ed-draft">{x.text}</span></li>))}</ul>)}
        </section>)}

      {data.misses.length > 0 && (<section className="t2-section"><h4>It held back, and it mattered ({data.misses.length})</h4><ul className="t2-plain">{data.misses.map(row)}</ul></section>)}
      {data.noise.length > 0 && (<section className="t2-section"><h4>It chose, and nobody cared ({data.noise.length})</h4><ul className="t2-plain">{data.noise.map(row)}</ul></section>)}
      <section className="t2-section"><h4>Recent decisions</h4>
        {data.recent.length === 0 ? <p className="t2-meta">No decisions yet.</p> : <ul className="t2-plain">{data.recent.slice(0, 25).map(row)}</ul>}</section>
      </>}
    </div>
  );
}
