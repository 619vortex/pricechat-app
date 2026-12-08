import { useState } from "react";
import { request } from "../../api/client";
import { useApi } from "../../api/useApi";
import { ApiErrorBanner, Badge, Loading, type Tone } from "../../components/ui";
import "./terminal.css";

/** One Terminal story as an expandable row (owner, 2026-11-18), used by X Intelligence: viral potential and evidence kept apart, why it
 *  was detected, the timeline, gated hooks and edit / publish / reject. The server decides what is allowed: publishing goes through
 *  Trending's gates, stops and the one-story rule. (The legacy Diagnostics page that also used it was removed 2026-12-08.) */

type Ev = { score: number; level: string; rumor: boolean; reasons: string[]; outlets: number; official: boolean; mainstream: boolean };
type Vi = { score: number; parts: Record<string, number>; drivers: string[]; measured: string[]; words?: string[] };
type Link = { outlet: string; title: string; url: string; source: string; reliable: boolean; official: boolean; at: string | null };
type Post = { id: number; status: string; text: string; hold_reason: string | null; note: string | null; x_id: string | null; url: string | null; published_at: string | null };
export type Story = { id: number; title: string; category: string; topic_status: string; lane: string; trend_score: number; peak_score: number; viral: Vi | null;
  evidence: Ev | null; rumor: boolean; ahead_of_mainstream: boolean; fast: boolean; fast_why: string | null; breaking_ok: boolean; first_report: string | null;
  detected: string | null; last_update: string | null; age_hours: number | null; stale: string | null; why: string | null;
  incident: { label?: string; major?: boolean; verified?: boolean; evidence?: string } | null; sources: Link[]; decision: { status: string; reason: string }; post: Post | null;
  claim?: { status: string; kinds: string[]; disputes: { outlet: string; title: string; url: string }[]; original: { outlet: string; title: string; url: string; at: string | null } } | null };
type Hook = { kind: string; text: string; writer: string; ok: boolean; reason: string };
type Detail = Story & { timeline: { at: string | null; seen: string | null; source: string; outlet: string; title: string; url: string; reliable: boolean; official: boolean }[];
  posts: Post[]; hooks: Hook[]; ledger: Record<string, unknown> | null };

const LANES: { key: string; label: string; tone: Tone; about: string }[] = [
  { key: "breaking", label: "Breaking", tone: "bad", about: "Verified, fresh, high-impact: the fast lane" },
  { key: "disruption", label: "Disruptions", tone: "warn", about: "Outages, groundings, disasters, official alerts" },
  { key: "emerging", label: "Emerging", tone: "info", about: "Growing interest or spreading before the big outlets" },
  { key: "rumor", label: "Rumor watch", tone: "warn", about: "Unverified or hedged: human review only, never automatic" },
  { key: "watch", label: "Watch", tone: "neutral", about: "Everything else on the radar" },
  { key: "published", label: "Published", tone: "good", about: "Sent (or recorded in dry run)" },
  { key: "rejected", label: "Rejected", tone: "neutral", about: "Dismissed by you or refused" },
];
const LANE = Object.fromEntries(LANES.map((l) => [l.key, l]));
const CLAIM_TONE: Record<string, Tone> = { confirmed: "good", disputed: "bad", unsupported: "warn" };
const HOOK_LABEL: Record<string, string> = { breaking: "BREAKING", viral: "VIRAL", curiosity: "CURIOSITY", bold: "VIRAL" };
const utc = (iso: string | null | undefined) => (iso ? `${iso.slice(5, 10)} ${iso.slice(11, 16)}Z` : "-");

function Meter({ label, value, kind }: { label: string; value: number; kind: "viral" | "evidence" }) {
  return (
    <div className={`pt-meter pt-${kind}`} title={`${label} ${value.toFixed(0)}/100`}>
      <span className="pt-meter-label">{label}</span>
      <span className="pt-meter-bar"><span style={{ width: `${Math.max(2, Math.min(100, value))}%` }} /></span>
      <span className="pt-meter-num">{value.toFixed(0)}</span>
    </div>
  );
}

export function StoryRow({ s, open, onToggle, onChanged }: { s: Story; open: boolean; onToggle: () => void; onChanged: () => void }) {
  const l = LANE[s.lane] ?? LANE.watch;
  const ev = s.evidence?.score ?? 0;
  const vi = s.viral?.score ?? 0;
  return (
    <div className={`pt-story ${open ? "open" : ""}`}>
      <button className="pt-story-head" onClick={onToggle} aria-expanded={open}>
        <span className="pt-story-top">
          <Badge tone={l.tone}>{l.label}</Badge>
          {s.fast && <Badge tone="bad">FAST LANE</Badge>}
          {s.rumor && <Badge tone="warn">unverified</Badge>}
          {s.ahead_of_mainstream && <Badge tone="info">ahead of mainstream</Badge>}
          {s.claim && s.claim.status !== "reported" && <Badge tone={CLAIM_TONE[s.claim.status] ?? "neutral"} title={s.claim.kinds.join(", ")}>{s.claim.status}</Badge>}
          <span className="small muted">{s.category} · first report {utc(s.first_report)} · {s.sources.length} source{s.sources.length === 1 ? "" : "s"}</span>
        </span>
        <span className="pt-story-title">{s.title}</span>
        <span className="pt-meters"><Meter label="Viral" value={vi} kind="viral" /><Meter label="Evidence" value={ev} kind="evidence" /></span>
        <span className="small muted pt-decision">{s.decision.status}{s.decision.reason ? `: ${s.decision.reason}` : ""}</span>
      </button>
      {open && <StoryDetail id={s.id} onChanged={onChanged} />}
    </div>
  );
}

function StoryDetail({ id, onChanged }: { id: number; onChanged: () => void }) {
  const { data, error, loading, reload } = useApi(() => request<Detail>(`/terminal/stories/${id}`));
  const [text, setText] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);

  async function act(path: string, body: unknown, done: string) {
    setBusy(true); setNote(null);
    try { await request(`/terminal/stories/${id}/${path}`, { method: "POST", body: JSON.stringify(body) }); setNote({ ok: true, text: done }); reload(); onChanged(); }
    catch (e) { setNote({ ok: false, text: String((e as Error).message) }); }
    finally { setBusy(false); }
  }

  if (loading && !data) return <Loading />;
  if (!data) return <ApiErrorBanner error={error} />;
  const draft = text ?? data.post?.text ?? "";
  const sent = data.post && ["published", "dry_run", "uncertain", "publishing"].includes(data.post.status);
  return (
    <div className="pt-detail">
      <div className="pt-cols">
        <div>
          <h4>Why it was detected</h4>
          <ul className="small pt-why">
            {data.fast_why && <li><strong>Fast lane:</strong> {data.fast_why}</li>}
            {data.why && <li><strong>Trend score {data.trend_score.toFixed(0)}:</strong> {data.why}</li>}
            {data.viral && <li><strong>Viral {data.viral.score.toFixed(0)}:</strong> {data.viral.drivers.join(", ") || "no strong driver"}{data.viral.measured.length ? ` · measured: ${data.viral.measured.join("; ")}` : " · no social measurement"}</li>}
            {data.evidence && <li><strong>Evidence {data.evidence.score.toFixed(0)} ({data.evidence.level}):</strong> {data.evidence.reasons.join("; ")}</li>}
            {data.claim && <li><strong>Claim:</strong> {data.claim.status}{data.claim.kinds.length ? ` (${data.claim.kinds.join(", ")})` : ""}; first: {data.claim.original?.url ? <a className="link" href={data.claim.original.url} target="_blank" rel="noreferrer">{data.claim.original.outlet}</a> : data.claim.original?.outlet}
              {data.claim.disputes.map((d, i) => <div key={i} className="small bad-text">Disputed by {d.outlet}: {d.title}</div>)}</li>}
            <li><strong>Decision:</strong> {data.decision.status}{data.decision.reason ? ` (${data.decision.reason})` : ""}</li>
          </ul>
          {data.viral && <div className="pt-parts">{Object.entries(data.viral.parts).map(([k, v]) => <span key={k} className="pt-chip">{k} {v}</span>)}</div>}
          <h4>Timeline</h4>
          <ol className="pt-timeline">{data.timeline.map((t, i) => (
            <li key={i}><span className="small muted">{utc(t.at)}</span> <Badge tone={t.official ? "good" : t.reliable ? "info" : "neutral"}>{t.official ? "official" : t.reliable ? t.outlet : t.source}</Badge>{" "}
              {t.url ? <a className="link" href={t.url} target="_blank" rel="noreferrer">{t.title}</a> : t.title}
              {t.seen && t.seen !== t.at && <span className="small muted"> · seen {utc(t.seen)}</span>}</li>))}</ol>
        </div>
        <div>
          <h4>Hooks</h4>
          {data.rumor && <p className="small warn-text">Unverified: these can't be published as fact. Wait for a reliable outlet or an official source.</p>}
          <ul className="pt-hooks">{data.hooks.map((h, i) => (
            <li key={i} className={h.ok ? "" : "bad"}>
              <span className="small muted">{HOOK_LABEL[h.kind] ?? h.kind} · {h.writer}</span>
              <div className="pt-hook-text">{h.text}</div>
              {h.ok ? <button className="btn btn-sm" onClick={() => setText(h.text)} disabled={!!sent}>Use</button> : <span className="small bad-text">Blocked: {h.reason}</span>}
            </li>))}</ul>
          <button className="btn btn-sm" disabled={busy} onClick={() => act("hooks", {}, "The model wrote three more hooks.")}>Write hooks with the model</button>
          <h4>Post</h4>
          {data.post?.hold_reason && <p className="small warn-text">Held: {data.post.hold_reason}</p>}
          {sent ? (
            <p className="small">Sent ({data.post?.status}) {utc(data.post?.published_at)} {data.post?.x_id && <a className="link" href={`https://x.com/i/web/status/${data.post.x_id}`} target="_blank" rel="noreferrer">on X</a>}<br />{data.post?.text}</p>
          ) : (
            <>
              <textarea className="input pt-text" rows={5} maxLength={280} value={draft} placeholder="Write or pick a hook" onChange={(e) => setText(e.target.value)} />
              <div className="small muted">{draft.length}/280</div>
              <div className="pt-actions">
                <button className="btn btn-sm" disabled={busy} onClick={() => act("draft", { text: draft || null }, "Saved and checked.")}>Save draft</button>
                <button className="btn btn-sm btn-primary" disabled={busy || data.rumor} onClick={() => window.confirm("Publish this to X now (dry run if X isn't live)?") && act("publish", { text: draft || null }, "Published.")}>Publish now</button>
                <button className="btn btn-sm btn-danger" disabled={busy} onClick={() => act("reject", { reason: "" }, "Rejected.")}>Reject</button>
              </div>
            </>
          )}
          {note && <p className={`small ${note.ok ? "good-text" : "bad-text"}`}>{note.text}</p>}
          <h4>Original sources</h4>
          <ul className="small pt-list">{data.sources.map((x, i) => (
            <li key={i}>{x.url ? <a className="link" href={x.url} target="_blank" rel="noreferrer">{x.outlet}</a> : x.outlet} {x.official ? <Badge tone="good">official</Badge> : x.reliable ? <Badge tone="info">reliable</Badge> : <Badge tone="neutral">signal</Badge>} {x.title}</li>))}</ul>
        </div>
      </div>
    </div>
  );
}
