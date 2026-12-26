import { useEffect, useState } from "react";
import { request } from "../../api/client";
import { useApi } from "../../api/useApi";

/** Terminal › Settings › Benchmark (owner, 2026-11-29: "an independent intelligence source"). Other desks' public Telegram posts compared
 *  with ours: competitor performance, missed opportunities, publishing speed, stories we broke first or had alone, leads to verify (never a
 *  source), how their style differs, and the learning loop's proposals for the owner to accept or reject. Reads only; never posts. */

type Score = { posts: number; settled: number; in_scope: number; out_of_scope: number; pending: number; outcomes: Record<string, number>;
  coverage_pct: number | null; first_pct: number | null; missed: number; delay_median_min: number | null; delay_p75_min: number | null;
  lead_median_min: number | null; removed: number; edited: number };
type Style = { per_day?: number; median_chars?: number | null; median_words?: number | null; prefix_pct?: number | null; cashtag_pct?: number | null;
  emoji_pct?: number | null; media_pct?: number | null; link_pct?: number | null; subjects?: Record<string, number | null>; busiest_hours?: number[] };
type Desk = { channel: string; name: string; primary: boolean; x?: string; health: { read_at?: string; problem?: string | null; failures?: number };
  score: Score; style: Style };
type Story = { desk: string; at: string; headline: string; url: string; outcome: string; subject?: string; delay_min?: number | null;
  lead_min?: number | null; seen_min?: number | null; why?: string | null; ours?: { at: string; where: string; url?: string | null; title: string } | null };
type Lead = { desk: string; at: string; age_min: number; headline: string; url: string; state: string; note: string; why_not_ours?: string | null };
type Proposal = { id: string; kind: string; key: string; title: string; finding: string; action: string; metric: string; unit: string;
  baseline: number | null; now: number | null; target: number | null; cases: number; status: string; examples: { desk: string; at: string; headline: string; url: string; why?: string | null }[] };
export type Benchmark = { mode: string; days: number; rule: string; primary: string; desks: Desk[];
  ours: { published: number; stories: number; telegram: number; x: number; style: Style };
  missed: Story[]; first: Story[]; later: Story[]; only_us: { at: string; where: string; title: string; url?: string | null }[];
  daily: ({ day: string } & Record<string, number | string>)[]; leads: Lead[]; proposals: Proposal[]; last_pass?: { at: string } | null;
  /** set while Telegram reads are paused (2026-12-03): the reference is independent outlets from our own feeds */
  paused?: string; paused_desks?: string[];
  reference?: { name: string; rule: string; computed_at?: string | null; stories: number; source_gap: string };
  accuracy?: { outlet_corrections: number; ours: Record<string, number>; ours_total: number } };

const t = (iso: string | null | undefined) => (iso ? iso.slice(5, 16).replace("T", " ") : "—");
const pct = (v: number | null | undefined) => (v == null ? "—" : `${v}%`);
const mins = (v: number | null | undefined) => (v == null ? "—" : v >= 120 ? `${(v / 60).toFixed(1)} h` : `${Math.round(v)} min`);
const STATE: Record<string, string> = { confirmed: "Our sources confirm", one_source: "One source of ours", unverified: "Only them so far" };
const KIND: Record<string, string> = { source_gap: "Source gap", held: "Gate", judge: "Editorial judge", slow_detect: "Detection speed", slow_decide: "Release speed" };
const SEGMENTS: [string, string, string][] = [["covered", "We covered", "var(--t2-green)"], ["seen_not_posted", "Seen, held", "var(--t2-amber)"],
  ["not_seen", "Never seen", "var(--t2-red)"]];

type H2HDesk = { channel: string; name: string; posts: number; relevant_pct: number | null; value_median: number | null; radar_had_it_pct: number | null;
  radar_lead_median_min: number | null; radar_ahead_pct: number | null; deleted: number; edited: number; corrections_pct: number | null };
type H2HItem = { title: string; at: string; url?: string | null; value: number; why: string[] };
type H2H = { days: number; paused?: string; desks: H2HDesk[]; ours: { posts: number; relevant_pct: number | null; value_median: number | null };
  originality: { exclusives: H2HItem[]; ignored_by_desks: H2HItem[]; exclusive_n: number; ignored_n: number }; notes: string[] };

/** Head to head (2026-12-01): relevance to traders, radar speed, genuine exclusives, corrections; one value score for every desk and for us. */
export function HeadToHead({ days }: { days: number }) {
  const { data, failure, reload } = useApi(() => request<H2H>(`/terminal/benchmark/head-to-head?days=${days}`), 120_000);
  useEffect(() => { void reload(); }, [days, reload]);
  if (!data || !Array.isArray(data.desks)) return <p className="t2-meta">{failure ? "Couldn't load the head-to-head." : "Loading…"}</p>;
  if (data.paused) return (
    <section className="t2-section" aria-label="Head to head">
      <h4>Head to head</h4>
      <p className="t2-meta">Paused: {data.notes.join(" ")}</p>
    </section>);
  return (
    <section className="t2-section" aria-label="Head to head">
      <h4>Head to head</h4>
      <div className="t2-scroll"><table className="t2-table">
        <thead><tr><th>Desk</th><th>Relevant to traders</th><th>Median value</th><th>Radar had it</th><th>Radar ahead</th><th>Radar lead</th><th>Corrections</th></tr></thead>
        <tbody>
          <tr><td><strong>Price Chat</strong></td><td>{pct(data.ours.relevant_pct)}</td><td>{data.ours.value_median ?? "—"}</td><td colSpan={3} className="t2-meta">our own posts</td><td>—</td></tr>
          {data.desks.map((d) => (
            <tr key={d.channel}>
              <td><strong>{d.name}</strong><div className="t2-meta">{d.posts} posts</div></td>
              <td>{pct(d.relevant_pct)}</td><td>{d.value_median ?? "—"}</td><td>{pct(d.radar_had_it_pct)}</td><td>{pct(d.radar_ahead_pct)}</td>
              <td>{mins(d.radar_lead_median_min)}</td><td>{pct(d.corrections_pct)} <span className="t2-meta">({d.deleted} deleted, {d.edited} edited)</span></td>
            </tr>))}
        </tbody>
      </table></div>
      <h4>Only us: {data.originality.exclusive_n} genuine exclusive{data.originality.exclusive_n === 1 ? "" : "s"}, {data.originality.ignored_n} the desks ignored</h4>
      {data.originality.exclusives.length === 0 ? <p className="t2-meta">No exclusive with value to traders in this period.</p> : (
        <ul className="t2-plain">{data.originality.exclusives.map((x) => (
          <li key={x.at + x.title}>{x.url ? <a href={x.url} target="_blank" rel="noreferrer">{x.title}</a> : x.title} <span className="t2-meta">· value {x.value} · {x.why.join("; ")}</span></li>))}
        </ul>)}
      <p className="t2-fine">{data.notes.join(" ")}</p>
    </section>);
}

export function BenchmarkTab() {
  const [days, setDays] = useState(7);
  const { data, failure, reload } = useApi(() => request<Benchmark>(`/terminal/benchmark?days=${days}`), 60_000);
  useEffect(() => { void reload(); }, [days, reload]);
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  async function act(key: string, path: string, body: unknown = {}) {
    setBusy(key); setErr("");
    try { await request(path, { method: "POST", body: JSON.stringify(body) }); await reload(); }
    catch (e) { setErr(e instanceof Error ? e.message : "That didn't work."); } finally { setBusy(""); }
  }
  if (!data) return <p className="t2-meta">{failure ? "Couldn't load the benchmark." : "Loading…"}</p>;
  const primary = data.desks.find((d) => d.primary) ?? data.desks[0];
  const s = primary?.score;
  const max = Math.max(1, ...data.daily.map((d) => Number(d.we_first ?? 0) + Number(d.we_later ?? 0) + Number(d.seen_not_posted ?? 0) + Number(d.not_seen ?? 0)));
  const open = data.proposals.filter((p) => p.status === "open");
  const decided = data.proposals.filter((p) => p.status !== "open");
  return (
    <div className="t2-body" data-testid="benchmark-tab">
      <section className="t2-section">
        <h4>Benchmark</h4>
        <div className="t2-row"><span>Switch (TERMINAL_BENCHMARK)</span><strong>{data.mode === "on" ? "On: reading every 5 min" : "Off: nothing is read"}</strong></div>
        <div className="t2-row"><span>Last pass</span><strong>{t(data.last_pass?.at)}</strong></div>
        <div className="t2-actions" role="group" aria-label="Period">
          {[1, 7, 30].map((n) => <button key={n} className={`t2-chip ${days === n ? "on" : ""}`} aria-pressed={days === n} onClick={() => setDays(n)}>{n === 1 ? "24 h" : `${n} days`}</button>)}
          <button className="t2-btn" disabled={data.mode !== "on" || !!busy} onClick={() => void act("read", "/terminal/benchmark/read")}>Read now</button>
        </div>
        {data.paused && data.reference ? (
          <p className="t2-fine" data-testid="benchmark-paused">Telegram desks ({(data.paused_desks ?? []).join(", ")}) are {data.paused}: nothing is read from them.
            Measured against {data.reference.name} instead ({data.reference.stories} stories): {data.reference.rule} Source gaps: {data.reference.source_gap}.</p>
        ) : (
          <p className="t2-fine">Reads the public Telegram pages of {data.desks.map((d) => d.name).join(", ")} (no login, about one request a minute). Delays use
            each post's own Telegram time. No X reads: the X pilot is untouched. {data.rule}</p>)}
        {err && <p className="t2-error" role="alert">{err}</p>}
      </section>

      {s && (
        <section className="t2-section" aria-label={`Against ${primary.name}`}>
          <h4>Against {primary.name}</h4>
          <div className="t2-counters bm-counters">
            <div className="t2-counter"><span className="t2-counter-n">{pct(s.coverage_pct)}</span><span className="t2-counter-l">of their {s.in_scope} in-scope stories we published</span></div>
            <div className="t2-counter"><span className="t2-counter-n">{pct(s.first_pct)}</span><span className="t2-counter-l">of shared stories we had first</span></div>
            <div className="t2-counter"><span className="t2-counter-n">{s.missed}</span><span className="t2-counter-l">missed ({s.outcomes.seen_not_posted ?? 0} seen and held, {s.outcomes.not_seen ?? 0} never seen)</span></div>
            <div className="t2-counter"><span className="t2-counter-n">{mins(s.delay_median_min)}</span><span className="t2-counter-l">median delay when they were first</span></div>
          </div>
          {data.accuracy && <div className="t2-row"><span>Corrections</span><strong>outlets {data.accuracy.outlet_corrections} · ours {data.accuracy.ours_total}</strong></div>}
          {data.daily.length > 0 && (
            <figure className="bm-daily" aria-label="In-scope stories per day">
              <div className="bm-legend">{SEGMENTS.map(([k, label, c]) => <span key={k}><i style={{ background: c }} />{label}</span>)}</div>
              {data.daily.map((d) => {
                const v: Record<string, number> = { covered: Number(d.we_first ?? 0) + Number(d.we_later ?? 0), seen_not_posted: Number(d.seen_not_posted ?? 0), not_seen: Number(d.not_seen ?? 0) };
                return (
                  <div key={d.day} className="bm-bar-row">
                    <span className="t2-meta">{d.day.slice(5)}</span>
                    <div className="bm-bar" title={`${d.day}: ${v.covered} covered, ${v.seen_not_posted} seen and held, ${v.not_seen} never seen`}>
                      {SEGMENTS.map(([k, , c]) => v[k] > 0 && <span key={k} style={{ width: `${(100 * v[k]) / max}%`, background: c }} />)}
                    </div>
                    <span className="t2-meta">{v.covered}/{v.covered + v.seen_not_posted + v.not_seen}</span>
                  </div>);
              })}
            </figure>)}
        </section>)}

      <HeadToHead days={days} />

      <section className="t2-section">
        <h4>Competitors</h4>
        <div className="t2-scroll"><table className="t2-table">
          <thead><tr><th>Desk</th><th>Posts/day</th><th>In scope</th><th>We covered</th><th>We first</th><th>Missed</th><th>Median delay</th><th>Deleted / edited</th><th>Reading</th></tr></thead>
          <tbody>{data.desks.map((d) => (
            <tr key={d.channel}>
              <td><strong>{d.name}</strong>{d.primary ? <div className="t2-meta">primary</div> : null}</td>
              <td>{d.style.per_day ?? "—"}</td><td>{d.score.in_scope}</td><td>{pct(d.score.coverage_pct)}</td><td>{pct(d.score.first_pct)}</td>
              <td>{d.score.missed}</td><td>{mins(d.score.delay_median_min)}</td><td>{d.score.removed} / {d.score.edited}</td>
              <td>{d.health.problem ? <span className="t2-problem" title={d.health.problem}>Failing</span> : d.health.read_at ? t(d.health.read_at) : "—"}</td>
            </tr>))}</tbody>
        </table></div>
        <p className="t2-fine">In scope: crypto, markets, macro, commodities, regulation, geopolitics; one story (not a round-up, explainer or wallet-transfer alert). Deleted posts are a correction signal.</p>
      </section>

      <section className="t2-section">
        <h4>Leads to verify ({data.leads.length})</h4>
        {data.leads.length === 0 ? <p className="t2-meta">Nothing open from the last 6 hours.</p> : (
          <ul className="t2-plain">{data.leads.map((l) => (
            <li key={l.url}><span className={`t2-chip ${l.state === "confirmed" ? "on" : ""}`}>{STATE[l.state] ?? l.state}</span> <a href={l.url} target="_blank" rel="noreferrer">{l.headline}</a>
              <div className="t2-meta">{l.desk} · {l.age_min} min ago · {l.note}{l.why_not_ours ? ` · ours: ${l.why_not_ours}` : ""}</div></li>))}</ul>)}
      </section>

      <section className="t2-section">
        <h4>Learning loop: proposals ({open.length} open)</h4>
        {open.length === 0 ? <p className="t2-meta">No open proposals.</p> : (
          <ul className="t2-plain">{open.slice(0, 10).map((p) => (
            <li key={p.id} data-testid={`proposal-${p.id}`}>
              <span className="t2-meta">{KIND[p.kind] ?? p.kind} · {p.cases} cases</span> <strong>{p.title}</strong>
              <div>{p.finding}</div><div className="t2-meta">Proposed: {p.action}</div>
              <div className="t2-meta">Metric: {p.metric}: now {p.now ?? "—"} {p.unit}, target {p.target ?? "—"} {p.unit}</div>
              <details><summary className="t2-meta">Examples</summary><ul className="t2-plain">{p.examples.map((e) => (
                <li key={e.url}><span className="t2-meta">{t(e.at)} · {e.desk}</span> <a href={e.url} target="_blank" rel="noreferrer">{e.headline}</a>{e.why ? <span className="t2-meta"> · {e.why}</span> : null}</li>))}</ul></details>
              <div className="t2-actions">
                <button className="t2-btn" disabled={!!busy} onClick={() => void act(`a${p.id}`, `/terminal/benchmark/proposals/${p.id}`, { decision: "accepted" })}>Accept</button>
                <button className="t2-btn" disabled={!!busy} onClick={() => void act(`r${p.id}`, `/terminal/benchmark/proposals/${p.id}`, { decision: "rejected" })}>Reject</button>
              </div>
            </li>))}</ul>)}
        {decided.length > 0 && (
          <ul className="t2-plain">{decided.map((p) => (
            <li key={p.id}><span className="t2-meta">{p.status}</span> {p.title} · {p.metric}: baseline {p.baseline ?? "—"} → now {p.now ?? "—"} {p.unit} (target {p.target ?? "—"})</li>))}</ul>)}
        <p className="t2-fine">Accepting records the baseline so the metric can be followed; it changes no rule. Rule changes ship as reviewed code with a replay.</p>
      </section>

      <section className="t2-section">
        <h4>Missed opportunities ({data.missed.length})</h4>
        {data.missed.length === 0 ? <p className="t2-meta">None in this period.</p> : (
          <ul className="t2-plain">{data.missed.slice(0, 20).map((m) => (
            <li key={m.url}><span className="t2-meta">{t(m.at)} · {m.desk} · {m.outcome === "not_seen" ? "never seen" : "seen, held"}</span> <a href={m.url} target="_blank" rel="noreferrer">{m.headline}</a>
              {m.why ? <div className="t2-meta">Why not ours: {m.why}{m.seen_min != null && m.seen_min < 0 ? ` (we had it ${mins(-m.seen_min)} before them)` : ""}</div> : null}</li>))}</ul>)}
      </section>

      <section className="t2-section">
        <h4>Publishing speed: they were first ({data.later.length})</h4>
        {data.later.length === 0 ? <p className="t2-meta">None.</p> : (
          <ul className="t2-plain">{data.later.slice(0, 12).map((m) => (
            <li key={m.url}><span className="t2-meta">{mins(m.delay_min)} behind {m.desk}</span> {m.headline}
              {m.seen_min != null && <div className="t2-meta">Our first feed item: {m.seen_min < 0 ? `${mins(-m.seen_min)} before their post` : `${mins(m.seen_min)} after`}</div>}</li>))}</ul>)}
      </section>

      <section className="t2-section">
        <h4>Stories we broke first ({data.first.length}) and had alone ({data.only_us.length})</h4>
        <ul className="t2-plain">
          {data.first.map((m) => <li key={m.url}><span className="t2-meta">{mins(m.lead_min)} ahead of {m.desk}</span> {m.ours?.title ?? m.headline}</li>)}
          {data.only_us.slice(0, 15).map((o) => <li key={o.at + o.title}><span className="t2-meta">{t(o.at)} · {o.where} · {data.paused ? "not carried by two independent outlets" : "no benchmark desk carried it"}</span> {o.url ? <a href={o.url} target="_blank" rel="noreferrer">{o.title}</a> : o.title}</li>)}
        </ul>
      </section>

      {primary && !data.paused && (
        <section className="t2-section">
          <h4>Style: ours vs {primary.name}</h4>
          <div className="t2-scroll"><table className="t2-table">
            <thead><tr><th></th><th>Price Chat (Telegram)</th><th>{primary.name}</th></tr></thead>
            <tbody>
              <tr><td>Posts a day</td><td>{data.ours.style.per_day ?? "—"}</td><td>{primary.style.per_day ?? "—"}</td></tr>
              <tr><td>Median headline</td><td>{data.ours.style.median_words ?? "—"} words</td><td>{primary.style.median_words ?? "—"} words</td></tr>
              <tr><td>Label ("JUST IN:")</td><td>{pct(data.ours.style.prefix_pct)}</td><td>{pct(primary.style.prefix_pct)}</td></tr>
              <tr><td>Cashtags</td><td>{pct(data.ours.style.cashtag_pct)}</td><td>{pct(primary.style.cashtag_pct)}</td></tr>
              <tr><td>Subjects</td><td>{Object.entries(data.ours.style.subjects ?? {}).slice(0, 4).map(([k, v]) => `${k} ${v}%`).join(" · ") || "—"}</td>
                <td>{Object.entries(primary.style.subjects ?? {}).slice(0, 4).map(([k, v]) => `${k} ${v}%`).join(" · ") || "—"}</td></tr>
            </tbody>
          </table></div>
          <p className="t2-fine">What to learn is selection and speed, not wording: our posts are written from our own sources.</p>
        </section>)}
    </div>
  );
}
