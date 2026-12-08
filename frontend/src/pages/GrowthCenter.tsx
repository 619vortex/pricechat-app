import { useState } from "react";
import { request } from "../api/client";
import { useApi } from "../api/useApi";
import { ApiErrorBanner, Badge, Card, Empty, Loading, PageHeader, Stat, type Tone } from "../components/ui";
import "./growthCenter.css";

/** Admin › Community › Growth Center, MEASUREMENT ONLY. Where members come from (one named Telegram invite link per source), whether
 *  they stay, and lessons drawn from our own numbers with a before/after verdict. Nothing on this page, or behind it, posts, replies or
 *  sends anything; the only Telegram action is creating or revoking a named invite link with the buttons below. */

export type SourceRow = {
  source: string; label: string; where: string; placed: string; link: { id: number; name: string; url: string } | null;
  joins: number; still_members: number; posted: number; passport: number; active3: number; active3_n: number; day30: number; day30_n: number;
};
type Group = { segment: string; label: string; yes: number; n: number; rate: number | null };
export type Lesson = {
  id: number; created_at: string; updated_at: string; statement: string; action: string; metric: string; metric_label: string; segment: string;
  segment_label: string; evidence: { period?: { from: string; to: string }; periods?: { from: string; to: string }[]; groups?: Group[]; min_sample?: number; note?: string };
  status: string; applied_at: string | null; baseline: { value: number | null; n: number | null }; after: { value: number | null; n: number | null };
  verdict_due: string | null; verdict_at: string | null;
};
export type Overview = {
  mode: string; measurement_only: boolean; period: number; definitions: Record<string, string>; measured_from: string | null;
  headline: {
    acquired: number; acquired_named: number; acquired_unattributed: number; active7: number;
    tg_to_passport: { days: number; posters: number; linked: number; rate: number | null };
    return7: { rate: number | null; returned: number; people: number; from: string; to: string };
  };
  sources: SourceRow[];
  website: { days: number; visitors: number; passports: number; rate: number | null; measured_from: string | null };
  lessons: Lesson[];
  lesson_rules: { min_sample: number; window_days: number; z: number; metrics: Record<string, string> };
  referrals?: { link_opens: { website: number; telegram: number; total: number }; signups: number; signups_refused: number;
    qualified: { passport: number; telegram: number; credited: number } } | null;
};
type Perm = { key: string; name: string; why: string; required: boolean; granted: boolean | null; error: string };

const pct = (v: number | null | undefined) => (v == null ? "—" : `${v.toLocaleString("en-GB", { maximumFractionDigits: 1 })}%`);
const n = (v: number | null | undefined) => (v == null ? "—" : Math.round(v).toLocaleString("en-GB"));
const day = (iso: string | null) => (iso ? iso.slice(0, 10) : "—");
const STATUS: Record<string, { label: string; tone: Tone }> = {
  proposed: { label: "proposed", tone: "info" }, applied: { label: "applied, measuring", tone: "warn" }, improved: { label: "improved", tone: "good" },
  no_change: { label: "no change", tone: "neutral" }, worse: { label: "worse", tone: "bad" }, insufficient_data: { label: "not enough data", tone: "neutral" },
};
const PLACED: Record<string, string> = { owner: "you paste it", automatic: "used automatically", hook: "ready, not wired in" };

/** "x of n" with its share; "not yet" when nobody from this source is old enough. */
function Of({ yes, of, ready = true }: { yes: number; of: number; ready?: boolean }) {
  if (!ready || of === 0) return <span className="muted small">not yet</span>;
  return <>{n(yes)} <span className="muted small">{pct((100 * yes) / of)}</span></>;
}

function SourceTable({ data, reload }: { data: Overview; reload: () => void }) {
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [copied, setCopied] = useState<string | null>(null);
  const missing = data.sources.filter((s) => s.placed && !s.link).length;
  async function createAll() {
    setBusy("create"); setErr(null);
    try { await request("/growth-center/links", { method: "POST", body: JSON.stringify({}) }); reload(); } catch (e) { setErr(e); } finally { setBusy(null); }
  }
  async function revoke(id: number) {
    setBusy(`r${id}`); setErr(null);
    try { await request(`/growth-center/links/${id}`, { method: "DELETE" }); reload(); } catch (e) { setErr(e); } finally { setBusy(null); }
  }
  async function copy(url: string) {
    try { await navigator.clipboard.writeText(url); setCopied(url); setTimeout(() => setCopied(null), 1500); } catch { /* the link is shown as text */ }
  }
  const d = data.definitions;
  return (
    <Card title="Where members come from" actions={missing > 0
      ? <button className="btn btn-sm btn-primary" disabled={busy === "create"} onClick={() => void createAll()}>{busy === "create" ? "Creating…" : `Create links (${missing})`}</button>
      : <span className="muted small">one named invite link per source</span>}>
      <ApiErrorBanner error={err} />
      <div className="gc-scroll"><table className="table gc-sources">
        <thead><tr>
          <th>Source and link</th>
          <th className="num" title={d.joins}>Joined</th><th className="num" title={d.still_members}>Still members</th>
          <th className="num" title={d.posted}>Posted</th><th className="num" title={d.active3}>Active 3+ of 14 days</th>
          <th className="num" title={d.passport}>Linked a Passport</th><th className="num" title={d.day30}>Active day 30</th>
        </tr></thead>
        <tbody>{data.sources.map((s) => (
          <tr key={s.source}>
            <td>
              <b>{s.label}</b>{s.placed && <span className="muted small"> · {PLACED[s.placed] ?? s.placed}</span>}
              {s.where && <div className="muted small">{s.where}</div>}
              {s.link ? (
                <div className="gc-link"><code className="gc-code">{s.link.url}</code>
                  <button className="btn btn-sm" onClick={() => void copy(s.link!.url)}>{copied === s.link.url ? "Copied" : "Copy"}</button>
                  <button className="btn btn-sm btn-ghost" disabled={busy === `r${s.link.id}`} onClick={() => void revoke(s.link!.id)}>Revoke</button>
                </div>
              ) : s.placed ? <div className="muted small">no link yet</div> : <div className="muted small">joins without one of our links</div>}
            </td>
            <td className="num">{n(s.joins)}</td>
            <td className="num"><Of yes={s.still_members} of={s.joins} /></td>
            <td className="num"><Of yes={s.posted} of={s.joins} /></td>
            <td className="num"><Of yes={s.active3} of={s.active3_n} />{s.active3_n > 0 && s.active3_n < s.joins && <div className="muted small">of {s.active3_n} old enough</div>}</td>
            <td className="num"><Of yes={s.passport} of={s.joins} /></td>
            <td className="num"><Of yes={s.day30} of={s.day30_n} />{s.day30_n > 0 && s.day30_n < s.joins && <div className="muted small">of {s.day30_n} old enough</div>}</td>
          </tr>))}
        </tbody>
      </table></div>
      <details className="gc-defs"><summary className="muted small">What each column means</summary>
        <dl>{(["joins", "still_members", "posted", "active3", "passport", "day30"] as const).map((k) => <div key={k}><dt>{k.replace("_", " ")}</dt><dd>{d[k]}</dd></div>)}</dl>
      </details>
    </Card>
  );
}

function Evidence({ e }: { e: Lesson["evidence"] }) {
  const periods = e.periods ?? (e.period ? [e.period] : []);
  return (
    <div className="gc-evidence">
      {(e.groups ?? []).map((g, i) => <span key={i} className="chip">{g.label}: {g.yes} of {g.n} ({pct(g.rate)})</span>)}
      <span className="muted small">{periods.map((p) => `${p.from} to ${p.to}`).join(" vs ")}{e.note ? ` · ${e.note}` : ""}{e.min_sample ? ` · at least ${e.min_sample} people per group` : ""}</span>
    </div>
  );
}

function Lessons({ data, reload }: { data: Overview; reload: () => void }) {
  const [busy, setBusy] = useState<number | null>(null);
  const [err, setErr] = useState<unknown>(null);
  async function act(id: number, what: "applied" | "dismiss") {
    setBusy(id); setErr(null);
    try { await request(`/growth-center/lessons/${id}/${what}`, { method: "POST" }); reload(); } catch (e) { setErr(e); } finally { setBusy(null); }
  }
  const r = data.lesson_rules;
  return (
    <Card title="Lessons" actions={<span className="muted small">from our own numbers, by fixed rules (no AI)</span>}>
      <ApiErrorBanner error={err} />
      {data.lessons.length === 0 ? <Empty>No lessons yet. A lesson appears only when every group it compares has at least {r.min_sample} people.</Empty> : (
        <ul className="gc-lessons">{data.lessons.map((l) => {
          const st = STATUS[l.status] ?? { label: l.status, tone: "neutral" as Tone };
          return (
            <li key={l.id}>
              <div className="gc-lesson-head"><Badge tone={st.tone}>{st.label}</Badge><span className="muted small">since {day(l.created_at)} · measured by {l.metric_label} ({l.segment_label})</span></div>
              <p className="gc-statement">{l.statement}</p>
              {l.action && <p className="muted small">Try: {l.action}</p>}
              <Evidence e={l.evidence} />
              {l.applied_at && (
                <p className="small gc-beforeafter">
                  Applied {day(l.applied_at)}. Before: {pct(l.baseline.value)} of {n(l.baseline.n)} people · after: {pct(l.after.value)} of {n(l.after.n)} people
                  {l.status === "applied" ? ` · verdict on ${day(l.verdict_due)}` : ` · verdict ${day(l.verdict_at)}`}
                </p>
              )}
              <div className="row">
                {l.status === "proposed" && <button className="btn btn-sm" disabled={busy === l.id} onClick={() => void act(l.id, "applied")}>I applied this</button>}
                <button className="btn btn-sm btn-ghost" disabled={busy === l.id} onClick={() => void act(l.id, "dismiss")}>Dismiss</button>
              </div>
            </li>
          );
        })}</ul>
      )}
      <p className="muted small gc-note">Verdict: the measure over the {r.window_days} days before you clicked "I applied this" against the {r.window_days} days after, once
        those people had the time the measure needs. Fewer than {r.min_sample} people on either side: not enough data. Otherwise "improved" or "worse" only when
        the difference is clear at 95% confidence; anything smaller is "no change".</p>
    </Card>
  );
}

function Permissions() {
  const { data, failure, loading } = useApi(() => request<{ chat: string; permissions: Perm[] }>("/growth-center/permissions"));
  return (
    <Card title="Bot permissions in @thepricechat" actions={<span className="muted small">checked live with Telegram</span>}>
      {!data ? (loading ? <Loading /> : <ApiErrorBanner error={failure} />) : (
        <ul className="gc-perms">
          {data.permissions.map((p) => (
            <li key={p.key}>
              <Badge tone={p.granted == null ? "neutral" : p.granted ? "good" : p.required ? "bad" : "neutral"}>
                {p.granted == null ? "unknown" : p.granted ? "granted" : p.required ? "missing" : "not granted"}
              </Badge>
              <div><b>{p.name}</b><div className="muted small">{p.why}</div></div>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

const PERIODS = [[30, "30 days"], [90, "90 days"], [0, "Since measuring began"]] as const;

export function GrowthCenterView({ data, reload, period, setPeriod }: { data: Overview; reload: () => void; period: number; setPeriod: (p: number) => void }) {
  const h = data.headline, t = h.tg_to_passport, r = h.return7, d = data.definitions;
  return (
    <div className="stack gc">
      <div className="gc-top">
        <span className="gc-switch"><Badge tone="info">measurement only</Badge><span className="muted small">never posts, replies or messages anyone</span></span>
        <div className="btn-group" role="group" aria-label="Period">
          {PERIODS.map(([p, label]) => <button key={p} className={`btn btn-sm ${period === p ? "btn-primary" : ""}`} aria-pressed={period === p} onClick={() => setPeriod(p)}>{label}</button>)}
        </div>
      </div>

      <div className="stats">
        <Stat label="Acquired members" value={n(h.acquired)} hint={<span title={d.acquired}>{n(h.acquired_named)} via named links · {n(h.acquired_unattributed)} without one · joins recorded since {day(data.measured_from)}</span>} />
        <Stat label="Active members (7 days)" value={n(h.active7)} hint={<span title={d.active7}>posted, voted in Predictions or used their Passport</span>} />
        <Stat label="Telegram → Passport" value={pct(t.rate)} hint={<span title={d.tg_to_passport}>{n(t.linked)} of {n(t.posters)} people who posted in the last {t.days} days</span>} />
        <Stat label="7-day return" value={pct(r.rate)} hint={<span title={d.return7}>{n(r.returned)} of {n(r.people)} first-time posters, {r.from} to {r.to}</span>} />
      </div>

      <SourceTable data={data} reload={reload} />
      <p className="muted small">Website, last {data.website.days} days (our own counter, no cookie, no IP stored): {n(data.website.visitors)} visitors, {n(data.website.passports)} new Passports from those visits{data.website.measured_from ? ` · counted since ${data.website.measured_from}` : " · not counted yet"}.</p>

      {data.referrals && <p className="muted small">Referrals, same period: {n(data.referrals.link_opens.total)} invite links opened ({n(data.referrals.link_opens.website)} website · {n(data.referrals.link_opens.telegram)} Telegram) → {n(data.referrals.signups)} Passports through an invite{data.referrals.signups_refused ? ` (${n(data.referrals.signups_refused)} refused: own invite or unknown code)` : ""} → {n(data.referrals.qualified.credited)} friends who took part and were credited.</p>}
      <Lessons data={data} reload={reload} />
      <Permissions />
    </div>
  );
}

export function GrowthCenterPage() {
  const [period, setPeriod] = useState<number>(30);
  const { data, failure, loading, reload } = useApi(() => request<Overview>(`/growth-center/overview?period=${period}`), 300_000);
  return (
    <div className="stack">
      <PageHeader title="Growth Center" subtitle="Measurement only: where members come from, whether they stay, and what our own numbers teach us." />
      {!data ? (loading ? <Loading /> : (failure as { status?: number })?.status === 404
        ? <Empty>The Growth Center is off. It turns on with GROWTH_CENTER_MODE=on on Railway.</Empty> : <ApiErrorBanner error={failure} />)
        : <GrowthCenterView data={data} reload={reload} period={period} setPeriod={(p) => { setPeriod(p); setTimeout(reload, 0); }} />}
    </div>
  );
}
