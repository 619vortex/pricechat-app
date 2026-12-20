import { useState } from "react";
import { request } from "../api/client";
import { useApi } from "../api/useApi";
import { ApiErrorBanner, Badge, Card, Empty, Loading, PageHeader, type Tone } from "../components/ui";

/** Admin › Community › Kiwi Reconnect: twice a day Kiwi tags one quiet member of @thepricechat (took part before, nothing for 14+ days)
 *  with a friendly question. Settings, today's slots, reactivation statistics (live against the shadow baseline), history and opt-outs.
 *  KIWI_RECONNECT_MODE (off | shadow | live) is a Railway variable: this page shows it but never changes it. Nothing here posts. */

export type Settings = { paused: boolean; timezone: string; windows: string; min_messages: number; inactive_days: number; max_inactive_days: number;
  cooldown_days: number; return_messages: number };
type Block = { tags: number; settled: number; replied: number; replied_to_tag: number; returned: number; opted_out: number; reply_rate: number | null;
  return_rate: number | null; messages_7d: number; last_30d: number };
export type Tag = { id: number; user_id: number; user_name: string; slot: string; mode: string; status: string; picked_at: string; message_id: number | null;
  text: string; topic: string; template: string; last_message_at: string | null; replied_at: string | null; replied_to_tag: boolean; messages_7d: number;
  returned: boolean; opted_out: boolean; settled: boolean; detail: Record<string, unknown> };
export type Overview = { mode: string; settings: Settings; today: { day: string | null; slots: string[]; done: Record<string, string> };
  stats: { live: Block; shadow: Block; optouts: number }; history: Tag[]; optouts: { user_id: number; user_name: string | null; via: string; at: string }[] };
type Preview = { eligible: number; sample: { user_id: number; user_name: string; messages: number; last_at: string; text: string; topic: string }[] };

const MODE_TONE: Record<string, Tone> = { live: "good", shadow: "warn", off: "neutral" };
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "—");
const pct = (v: number | null) => (v == null ? "—" : `${v}%`);
/** The tag as members see it: the HTML mention becomes the name, the italics plain. */
const plain = (html: string) => html.replace(/<a [^>]*>([^<]*)<\/a>/g, "@$1").replace(/<\/?i>/g, "").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&");

function Stats({ o }: { o: Overview }) {
  const row = (label: string, b: Block) => (
    <tr><td><b>{label}</b></td><td>{b.tags}</td><td>{b.settled}</td><td>{pct(b.reply_rate)}</td><td>{b.replied_to_tag}</td><td>{pct(b.return_rate)}</td>
      <td>{b.messages_7d}</td><td>{b.opted_out}</td></tr>
  );
  return (
    <Card title="Reactivation">
      <table className="small"><thead><tr><th /><th>Tags</th><th>7 days done</th><th>Wrote again</th><th>Replied to the tag</th><th>Returned</th>
        <th>Messages in 7 days</th><th>Opted out</th></tr></thead>
        <tbody>{row("Tagged (live)", o.stats.live)}{row("Not tagged (shadow baseline)", o.stats.shadow)}</tbody></table>
      <p className="muted small">Shadow picks are never posted: they show how many quiet members come back on their own, so the live numbers can be
        compared with doing nothing. "Returned" = {o.settings.return_messages} or more messages within 7 days. {o.stats.optouts} members have opted out.</p>
    </Card>
  );
}

function SettingsCard({ s, onSaved }: { s: Settings; onSaved: () => void }) {
  const [f, setF] = useState<Settings>(s);
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const num = (k: keyof Settings, label: string, min: number) => (
    <label className="small">{label}<input type="number" min={min} value={f[k] as number} aria-label={label}
      onChange={(e) => setF({ ...f, [k]: Number(e.target.value) })} /></label>
  );
  async function save(body: Partial<Settings>) {
    setBusy(true); setErr(null);
    try { await request("/reconnect/settings", { method: "PUT", body: JSON.stringify(body) }); onSaved(); } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  return (
    <Card title="Settings" actions={<button className="btn sm" disabled={busy} onClick={() => save({ paused: !s.paused })}>{s.paused ? "Resume" : "Pause"}</button>}>
      <ApiErrorBanner error={err} />
      <div className="stack">
        <label className="small">Windows ({f.timezone})<input value={f.windows} aria-label="Windows" onChange={(e) => setF({ ...f, windows: e.target.value })} /></label>
        {num("min_messages", "Earlier messages needed", 1)}
        {num("inactive_days", "Quiet for at least (days)", 7)}
        {num("max_inactive_days", "Quiet for at most (days)", 14)}
        {num("cooldown_days", "Never the same person within (days)", 60)}
        {num("return_messages", "Messages in 7 days that count as returned", 1)}
        <div><button className="btn" disabled={busy} onClick={() => { const { paused: _p, ...rest } = f; void _p; void save(rest); }}>Save</button></div>
      </div>
    </Card>
  );
}

function PreviewCard() {
  const [p, setP] = useState<Preview | null>(null);
  const [err, setErr] = useState<unknown>(null);
  async function load() { setErr(null); try { setP(await request<Preview>("/reconnect/preview?n=3")); } catch (e) { setErr(e); } }
  return (
    <Card title="Who could be tagged now" actions={<button className="btn sm" onClick={() => void load()}>Show 3 examples</button>}>
      <ApiErrorBanner error={err} />
      {!p ? <p className="muted small">Draws a few eligible members and the question each would get. Nothing is posted.</p> : (
        <div className="stack small">
          <div><b>{p.eligible}</b> eligible right now.</div>
          {p.sample.map((x) => <div key={x.user_id}><div className="muted">{x.user_name || x.user_id} · {x.messages} earlier messages · last {when(x.last_at)}</div>
            <div>{plain(x.text)}</div></div>)}
        </div>)}
    </Card>
  );
}

function OptOut({ onDone }: { onDone: () => void }) {
  const [uid, setUid] = useState("");
  const [err, setErr] = useState<unknown>(null);
  async function go(opted_out: boolean) {
    setErr(null);
    try { await request("/reconnect/optout", { method: "POST", body: JSON.stringify({ user_id: Number(uid), opted_out }) }); setUid(""); onDone(); } catch (e) { setErr(e); }
  }
  return (
    <div className="row small">
      <ApiErrorBanner error={err} />
      <input placeholder="Telegram user id" aria-label="Telegram user id" value={uid} onChange={(e) => setUid(e.target.value.replace(/\D/g, ""))} />
      <button className="btn sm" disabled={!uid} onClick={() => void go(true)}>Opt out</button>
      <button className="btn sm ghost" disabled={!uid} onClick={() => void go(false)}>Allow again</button>
    </div>
  );
}

export function ReconnectAdminPage() {
  const { data, failure, loading, reload } = useApi(() => request<Overview>("/reconnect"), 60_000);
  if (loading && !data) return <Loading />;
  if (!data) return <ApiErrorBanner error={failure} />;
  const o = data;
  return (
    <div className="stack">
      <PageHeader title="Member Reconnect" subtitle="Twice a day, one quiet member is tagged once in @thepricechat with a friendly question." />
      <Card title="Status" actions={<Badge tone={MODE_TONE[o.mode] ?? "neutral"}>{`KIWI_RECONNECT_MODE ${o.mode}`}</Badge>}>
        <div className="small stack">
          <div>{o.mode === "off" ? "Off: nothing runs. The owner switches it on in Railway (shadow first)." : o.mode === "shadow"
            ? "Shadow: picks and drafts the tags below, posts nothing." : "Live: tags are posted in the community group."}
            {o.settings.paused && <> <Badge tone="warn">paused</Badge></>}</div>
          <div>Today ({o.today.day ?? "not planned yet"}): {o.today.slots.length ? o.today.slots.map((t, i) => {
            const key = `${o.today.day}#${i + 1}`;
            return <span key={t} className="muted"> slot {i + 1} at {when(t)}{o.today.done[key] ? ` (${o.today.done[key]})` : ""}</span>;
          }) : "—"}</div>
          <div className="muted">Never a private message, never a follow-up. Members opt out with the button under the tag or /reconnect_off.</div>
        </div>
      </Card>
      <Stats o={o} />
      <div className="grid-2">
        <SettingsCard key={JSON.stringify(o.settings)} s={o.settings} onSaved={() => void reload()} />
        <PreviewCard />
      </div>
      <Card title={`History (${o.history.length})`}>
        {!o.history.length ? <Empty>No tags yet.</Empty> : (
          <table className="small"><thead><tr><th>When</th><th>Member</th><th>Question</th><th>Status</th><th>After 7 days</th></tr></thead><tbody>
            {o.history.map((t) => (
              <tr key={t.id}>
                <td>{when(t.picked_at)}<div className="muted">{t.slot}</div></td>
                <td>{t.user_name || t.user_id}<div className="muted">quiet since {when(t.last_message_at)}</div></td>
                <td>{plain(t.text).split("\n")[0]}<div className="muted">{t.topic}</div></td>
                <td><Badge tone={t.status === "posted" ? "good" : t.status === "failed" ? "bad" : "neutral"}>{t.mode === "shadow" ? "shadow draft" : t.status}</Badge></td>
                <td>{t.replied_at ? <>wrote {t.messages_7d}×{t.replied_to_tag ? ", replied to the tag" : ""}</> : <span className="muted">no reply{t.settled ? "" : " yet"}</span>}
                  {t.returned && <> <Badge tone="good">returned</Badge></>}{t.opted_out && <> <Badge tone="warn">opted out</Badge></>}</td>
              </tr>
            ))}
          </tbody></table>)}
      </Card>
      <Card title={`Opted out (${o.optouts.length})`}>
        <OptOut onDone={() => void reload()} />
        {!o.optouts.length ? <Empty>Nobody has opted out.</Empty> : (
          <ul className="small">{o.optouts.map((x) => <li key={x.user_id}>{x.user_name || x.user_id} <span className="muted">· {x.via} · {when(x.at)}</span></li>)}</ul>)}
      </Card>
    </div>
  );
}
