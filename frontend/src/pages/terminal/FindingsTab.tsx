import { useState } from "react";
import { request } from "../../api/client";
import { useApi } from "../../api/useApi";

/** Terminal › Findings (owner, 2026-11-30: "an original financial intelligence source, not another news aggregator"). One approval queue for
 *  what Price Chat measured itself: unexplained moves ("no confirmed catalyst identified"), records, anomalies, divergences, flow, narratives
 *  from clusters of primary announcements and the Growth Engine's originals; the internal Community Radar; the originality score. Approving
 *  re-checks the finding and posts it on the Telegram channel only (never X). Nothing posts without a click here. */

export type Finding = { id: number; kind: string; subject: string; headline: string; body: string; facts: Record<string, unknown>; sources: string[];
  origin: string; cleared: boolean; score: number; status: string; found_at: string; decided_at: string | null; decided_by: string; note: string;
  message_id: number | null; exclusive: boolean | null; preview: string; series?: string | null; x_text?: string; rights_missing?: string[];
  publishable?: boolean; x_variants?: { variant: string; angle: string; text: string }[] };
type Originality = { days: number; published: number; settled: number; exclusive: number; score: number | null; note: string;
  by_kind: Record<string, Record<string, number>>; daily: { day: string; found: number; published: number; exclusive: number; unexplained: number }[] };
export type FindingsView = { mode: { collect: string; publish: string; uncleared_market_data: string }; items: Finding[]; radar: Finding[];
  counts: Record<string, number>; originality: Originality; licence: string };

const KIND: Record<string, string> = { weekly: "Week in Numbers", unexplained: "Unexplained move", anomaly: "Anomaly", record: "Record", divergence: "Divergence", cross: "Cross-asset",
  flow: "Flow", narrative: "Narrative", original: "Growth original", radar: "Community Radar" };
const STATUS = [["pending", "Waiting"], ["published", "Published"], ["rejected", "Rejected"], ["expired", "Expired"]] as const;
const t = (iso: string | null | undefined) => (iso ? iso.slice(5, 16).replace("T", " ") : "—");
const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

export function FindingsTab() {
  const [status, setStatus] = useState<string>("pending");
  const [kind, setKind] = useState("");
  const { data, failure, reload } = useApi(() => request<FindingsView>(`/terminal/findings?status=${status}&kind=${kind}`), 30000);
  const [busy, setBusy] = useState<number | string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [edit, setEdit] = useState<Record<number, string>>({});
  async function act(key: number | string, path: string, body: unknown) {
    setBusy(key); setErr(null);
    try { await request(path, { method: "POST", body: JSON.stringify(body) }); await reload(); }
    catch (e) { setErr(errText(e)); }
    finally { setBusy(null); }
  }
  if (!data) return <p className="t2-meta">{failure ? "Couldn't load the findings." : "Loading…"}</p>;
  const o = data.originality;
  const publishOn = data.mode.publish === "telegram";
  return (
    <div className="t2-body" data-testid="findings-tab">
      <section className="t2-section">
        <h4>Original findings</h4>
        <div className="t2-row"><span>Collecting (TERMINAL_FINDINGS)</span><strong>{data.mode.collect === "on" ? "On: every 5 minutes" : "Off"}</strong></div>
        <div className="t2-row"><span>Publishing (TERMINAL_FINDINGS_PUBLISH)</span><strong>{publishOn ? "Telegram channel, after your approval; never X" : "Off: approval refused"}</strong></div>
        <div className="t2-row"><span>Market posts on uncleared data</span><strong>{data.mode.uncleared_market_data === "paused" ? "Paused (Yahoo prices, exchange liquidation feeds)" : "Live"}</strong></div>
        <div className="t2-actions" role="group" aria-label="Status">
          {STATUS.map(([k, l]) => <button key={k} className={`t2-chip ${status === k ? "on" : ""}`} aria-pressed={status === k} onClick={() => setStatus(k)}>
            {l} ({data.counts[k] ?? 0})</button>)}
          <select className="input" aria-label="Kind" value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">Every kind</option>
            {Object.entries(KIND).filter(([k]) => k !== "radar").map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </select>
          <button className="t2-btn" disabled={busy === "run"} onClick={() => void act("run", "/terminal/findings/run", {})}>Collect now</button>
        </div>
        {err && <p className="t2-error" role="alert">{err}</p>}
      </section>

      <section className="t2-section" aria-label="Queue">
        {data.items.length === 0 ? <p className="t2-meta">Nothing here.</p> : data.items.map((f) => (
          <article key={f.id} className="t2-section" data-testid={`finding-${f.id}`}>
            <div className="t2-row"><span>{f.series ? `${f.series} · ` : ""}{KIND[f.kind] ?? f.kind} · {f.subject || "—"} · score {f.score}</span><strong>{t(f.found_at)} UTC</strong></div>
            <p><b>{f.headline}</b></p>
            {f.status === "pending" ? (
              <textarea className="t2-text" rows={3} aria-label={`Text of finding ${f.id}`} value={edit[f.id] ?? f.body}
                onChange={(e) => setEdit({ ...edit, [f.id]: e.target.value })} />
            ) : <p>{f.body}</p>}
            <p className="t2-fine">Sources: {f.sources.join(", ") || "—"}{f.cleared ? "" : " · not cleared for publication"} · from {f.origin}
              {f.facts && (f.facts as { catalyst?: { title: string; source: string } }).catalyst ? ` · catalyst: ${(f.facts as { catalyst: { title: string; source: string } }).catalyst.title} (${(f.facts as { catalyst: { title: string; source: string } }).catalyst.source})` : ""}</p>
            {f.note && <p className="t2-fine">{f.note}</p>}
            {f.rights_missing && f.rights_missing.length > 0 && <p className="t2-fine">Waiting for confirmed redistribution rights: {f.rights_missing.join(", ")}. Not publishable yet.</p>}
            {f.status === "pending" && (f.x_variants ?? (f.x_text ? [{ variant: "A", angle: "finding", text: f.x_text }] : [])).map((v) => (
              <p key={v.variant} className="t2-fine">For X, version {v.variant}{v.variant === "B" ? ` (with a question: ${v.angle})` : ""}, post it yourself in a slot:{" "}
                <span>{v.text}</span>{" "}
                <button className="t2-btn" onClick={() => void navigator.clipboard?.writeText(v.text)}>Copy</button></p>))}
            {f.status === "published" && <p className="t2-fine">Posted as channel message {f.message_id}{f.exclusive == null ? "" : f.exclusive ? " · exclusive: no desk carried it" : " · a desk carried it too"}</p>}
            {f.status === "pending" && (
              <div className="t2-actions">
                <button className="t2-btn" disabled={!publishOn || !f.cleared || (f.rights_missing ?? []).length > 0 || busy === f.id}
                  title={!publishOn ? "Publishing is off" : !f.cleared ? "A data source isn't cleared" : (f.rights_missing ?? []).length ? "Redistribution rights not confirmed" : "Re-check, then post on the Telegram channel"}
                  onClick={() => void act(f.id, `/terminal/findings/${f.id}/approve`, { by: "owner", text: edit[f.id] ?? null })}>
                  {busy === f.id ? "Posting…" : "Approve and post"}</button>
                <button className="t2-btn" disabled={busy === f.id} onClick={() => void act(f.id, `/terminal/findings/${f.id}/reject`, { by: "owner", reason: "" })}>Reject</button>
              </div>
            )}
          </article>
        ))}
      </section>

      <section className="t2-section" aria-label="Originality score">
        <h4>Originality score (last {o.days} days)</h4>
        <div className="t2-row"><span>Published</span><strong>{o.published}</strong></div>
        <div className="t2-row"><span>Exclusive (no desk carried it within 24 h)</span><strong>{o.exclusive} of {o.settled} settled{o.score == null ? "" : ` · ${Math.round(o.score * 100)}%`}</strong></div>
        {o.daily.slice(0, 7).map((d) => <div key={d.day} className="t2-row"><span>{d.day}</span><strong>{d.found} found · {d.unexplained} unexplained · {d.published} published · {d.exclusive} exclusive</strong></div>)}
        <p className="t2-fine">{o.note}</p>
      </section>

      <section className="t2-section" aria-label="Community Radar">
        <h4>Community Radar (internal)</h4>
        {data.radar.length === 0 ? <p className="t2-meta">Nothing rising in the groups yet.</p> : data.radar.map((r) => (
          <div key={r.id} className="t2-row"><span>{r.headline}</span><strong>{t(r.found_at)}</strong></div>))}
        <p className="t2-fine">Rising topics and recurring questions in Price Chat's own groups. Shown here only; never published.</p>
      </section>

      <section className="t2-section" aria-label="Data licence">
        <p className="t2-fine">Hyperliquid: {data.licence}</p>
      </section>
    </div>
  );
}
