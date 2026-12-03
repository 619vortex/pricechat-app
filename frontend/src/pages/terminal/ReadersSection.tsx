import { useState } from "react";
import { request } from "../../api/client";
import { useApi } from "../../api/useApi";

/** Terminal › Settings › AI Editor › Readers (owner, 2026-12-03: "I will provide Telegram Statistics screenshots regularly. Build a simple
 *  manual import and use those results to improve future editorial decisions"). Paste the numbers from Telegram's Statistics; a screenshot
 *  can be attached and is only kept to be shown back for typing. Nothing here reads Telegram. */

type Entry = { message_id: number; headline: string; views: number; forwards: number | null; reactions: number | null; read_at: string };
type Problem = { line: string; why: string };
type ImportResult = { preview: boolean; stored?: number; entries: Entry[]; problems: Problem[]; learnt?: { kept: number; learnt: string[]; dropped: string[]; note: string } | null };
type Row = { message_id: number; headline: string; perf: number; views: number; age_h: number };
export type ReadersView = { mode: string; readings: number;
  last: { at?: string; posts?: number; kept?: number; k?: number; pairs?: number; note?: string; top?: Row[]; bottom?: Row[] };
  lessons: { id: number; text: string; status: string; applies: string | null; verdict: string | null; accuracy: number | null; retire_reason: string | null }[];
  imports: { id: number; at: string; stored: number; problems: number; shot: boolean }[] };

const MODE: Record<string, string> = { off: "Off", shadow: "Shadow: learns and reports, changes nothing", live: "Live: kept lessons gently rank stories" };
const EXAMPLE = "t.me/Pricechatupdates/268  3.4K views  12 shares  45 reactions\n270 2,104 8 30\nBITCOIN SLIPS BELOW $90K | 1.9K | 5 | 22";

function readFile(f: File): Promise<string> {
  return new Promise((ok, fail) => { const r = new FileReader(); r.onload = () => ok(String(r.result)); r.onerror = () => fail(r.error); r.readAsDataURL(f); });
}

export function ReadersSection() {
  const { data, reload } = useApi(() => request<ReadersView>("/terminal/readers"), 0);
  const [text, setText] = useState("");
  const [asOf, setAsOf] = useState("");
  const [shot, setShot] = useState<string | null>(null);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [shown, setShown] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  async function send(preview: boolean) {
    setBusy(true); setErr("");
    try {
      const body = { text, preview, read_at: asOf ? `${asOf}:00Z` : null, screenshot: preview ? null : shot };
      const r = await request<ImportResult>("/terminal/readers/import", { method: "POST", body: JSON.stringify(body) });
      setResult(r);
      if (!preview) { setText(""); setShot(null); await reload(); }
    } catch (e) { setErr(e instanceof Error ? e.message : "That didn't work."); } finally { setBusy(false); }
  }
  async function showShot(id: number) {
    try { setShown((await request<{ image: string }>(`/terminal/readers/imports/${id}/shot`)).image); } catch { setErr("Couldn't load that screenshot."); }
  }
  const lessons = Array.isArray(data?.lessons) ? data!.lessons : [];
  const last = data?.last ?? {};
  return (
    <section className="t2-section" aria-label="Readers" data-testid="readers-section">
      <h4>Readers: what they enjoy</h4>
      <div className="t2-row"><span>Switch (EDITOR_READER_LEARNING)</span><strong>{MODE[data?.mode ?? ""] ?? "—"}</strong></div>
      <div className="t2-row"><span>Readings / posts measured / lessons kept</span><strong>{data?.readings ?? 0} / {last.posts ?? 0} / {last.kept ?? 0}</strong></div>
      {last.note && <p className="t2-meta">{last.note}</p>}
      <p className="t2-fine">Paste each post's numbers from Telegram's Statistics: the post number or its t.me link (or part of its headline), then views, shares and
        reactions. 3.4K and 3,412 both work. Posts are compared at equal age and against their own week.</p>
      <textarea className="t2-text" rows={4} aria-label="Post numbers" placeholder={EXAMPLE} value={text} onChange={(e) => setText(e.target.value)} />
      <div className="t2-actions">
        <label className="t2-meta">Numbers as of (UTC, optional) <input type="datetime-local" aria-label="Numbers as of" value={asOf} onChange={(e) => setAsOf(e.target.value)} /></label>
        <label className="t2-meta">Screenshot (kept to type from) <input type="file" accept="image/png,image/jpeg,image/webp" aria-label="Screenshot"
          onChange={async (e) => { const f = e.target.files?.[0]; setShot(f ? await readFile(f) : null); }} /></label>
        <button className="t2-btn" disabled={busy || !text.trim()} onClick={() => void send(true)}>Check</button>
        <button className="t2-btn" disabled={busy || (!text.trim() && !shot)} onClick={() => void send(false)}>Save</button>
      </div>
      {err && <p className="t2-error" role="alert">{err}</p>}
      {result && (<div data-testid="readers-result">
        <p className="t2-meta">{result.preview ? `Matched ${result.entries.length} post${result.entries.length === 1 ? "" : "s"} (not saved yet)` : `Saved ${result.stored ?? 0}`}
          {result.problems.length ? ` · ${result.problems.length} line${result.problems.length === 1 ? "" : "s"} not used` : ""}</p>
        <ul className="t2-plain">
          {result.entries.map((e) => <li key={`${e.message_id}-${e.read_at}`}>#{e.message_id} {e.headline} · {e.views} views{e.forwards != null ? ` · ${e.forwards} shares` : ""}{e.reactions != null ? ` · ${e.reactions} reactions` : ""}</li>)}
          {result.problems.map((p, i) => <li key={`p${i}`} className="t2-meta">Not used: “{p.line}” · {p.why}</li>)}
        </ul>
      </div>)}
      {lessons.length > 0 && (<ul className="t2-plain" aria-label="Reader lessons">
        {lessons.map((l) => <li key={l.id}><span className={`t2-chip ${l.status === "active" || l.status === "shadow" ? "on" : ""}`}>{l.status === "shadow" ? "kept (shadow)" : l.status === "active" ? "in use" : l.status}</span> {l.text}
          {l.retire_reason ? <span className="t2-meta"> · {l.retire_reason}</span> : null}</li>)}
      </ul>)}
      {(last.top?.length ?? 0) > 0 && (<p className="t2-meta">Best lately: {last.top!.slice(0, 3).map((r) => `#${r.message_id} ${r.headline.slice(0, 60)} (${r.perf}x its week)`).join(" · ")}</p>)}
      {(data?.imports?.length ?? 0) > 0 && (<p className="t2-meta">Recent imports: {data!.imports.map((i) => (
        <span key={i.id}>{i.at.slice(5, 16).replace("T", " ")} · {i.stored} saved{i.shot ? <> · <button className="t2-btn" onClick={() => void showShot(i.id)}>screenshot</button></> : null}{" "}</span>))}</p>)}
      {shown && <img src={shown} alt="Imported Telegram Statistics screenshot" style={{ maxWidth: "100%" }} />}
    </section>
  );
}
