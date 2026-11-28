import { useState } from "react";
import { request } from "../api/client";
import { useApi } from "../api/useApi";
import { ApiErrorBanner, Badge, Card, Empty, Loading, PageHeader, Stat, type Tone } from "../components/ui";
import "./growthCenter.css";

/** Admin › Community › Growth Center. One page for "are we growing": who is active, where they come from, whether they stay and how
 *  many Telegram regulars become Passport members. Lifetime activity is shown apart from 7-day retention, and every channel's
 *  conversion is computed inside that channel. The switches are Railway variables (GROWTH_CENTER_MODE, GROWTH_NUDGE_MODE,
 *  GROWTH_WELCOME_MODE, GROWTH_DIGEST_MODE): this page shows them and never changes them. */

type Link = { id: number; source: string; label: string; name: string; url: string; where: string; revoked: boolean; joins: number; posted: number; passport: number };
type Cohort = { week: string; people: number; d1: number | null; d7: number | null; d30: number | null };
type Nudge = { kind: string; name: string; status: string; sent_at: string; deleted: boolean; clicked: boolean; converted: boolean; details: Record<string, number>; error: string };
export type Overview = {
  mode: string; nudge_mode: string; welcome_mode: string; digest_mode: string; period: number; days: string[]; definitions: Record<string, string>;
  tiles: { active_avg: number; active_prev_avg: number | null; passports_new: number; passports_new_prev: number | null; tg_linked: number; joins: number; joins_prev: number | null; leaves: number;
    tg_new_posters: number; referrals_joined: number; referrals_qualified: number; pred_voters_avg: number; pred_votes: number; site_visitors: number };
  series: Record<string, number[]>;
  tg_to_passport: { active: number; linked: number; rate: number | null; eligible: number; eligible_sample: { name: string; active_days: number; pending_predictor_xp: number }[];
    nudged: number; dry: number; clicked: number; converted: number; click_rate: number | null; convert_rate: number | null; linked_new: number };
  retention: { cohorts: Cohort[]; d7: number | null; d7_people: number; d7_from: string; d7_to: string };
  lifetime: { posters: number; one_day: number; one_day_share: number | null };
  community_funnel: { measured_from: string | null; joined: number; first_post: number; linked: number };
  channels: {
    x: { impressions: number; profile_visits: number; link_clicks: number; posts: number; visit_rate: number | null; click_rate: number | null; followers: number | null; followers_start: number | null; joins: number };
    youtube: { views: number; subscribers: number | null; subscribers_start: number | null; joins: number };
    website: { visitors: number; views: number; signups: number; signup_rate: number | null; measured_from: string | null; joins: number };
    telegram: { members: number | null; members_start: number | null };
  };
  acquisition: { joins_by_source: Record<string, number>; visitors_by_source: Record<string, number>; signups_by_source: Record<string, number>; links: Link[];
    sources: Record<string, { label: string; where: string }> };
  nudges: Nudge[];
  updated_at: string | null;
};
type Perm = { key: string; name: string; why: string; required: boolean; granted: boolean | null; error: string };

const pct = (v: number | null | undefined) => (v == null ? "—" : `${v.toLocaleString("en-GB", { maximumFractionDigits: 1 })}%`);
const n = (v: number | null | undefined) => (v == null ? "—" : Math.round(v).toLocaleString("en-GB"));
const delta = (now: number, before: number | null) => (before == null ? "no earlier period to compare" : before === 0 ? "none in the previous period" : `${now >= before ? "+" : ""}${Math.round(((now - before) / before) * 100)}% vs previous period`);
const MODE_TONE: Record<string, Tone> = { on: "good", live: "good", dry: "warn", draft: "info", off: "neutral" };

function Chart({ days, lines }: { days: string[]; lines: { label: string; values: number[]; cls: string }[] }) {
  const W = 640, H = 170, L = 34, R = 8, T = 10, B = 22;
  const top = Math.max(5, ...lines.flatMap((l) => l.values));
  const nice = top <= 10 ? 10 : Math.ceil(top / 10) * 10;
  const x = (i: number) => L + (days.length < 2 ? 0 : (i * (W - L - R)) / (days.length - 1));
  const y = (v: number) => T + (H - T - B) * (1 - v / nice);
  const label = (d: string) => new Date(d + "T00:00:00Z").toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
  return (
    <svg className="gc-chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={lines.map((l) => l.label).join(" and ") + " per day"}>
      {[0, nice / 2, nice].map((t) => (
        <g key={t}><line x1={L} x2={W - R} y1={y(t)} y2={y(t)} className="gc-grid" /><text x={L - 6} y={y(t) + 4} textAnchor="end">{t}</text></g>
      ))}
      {lines.map((l, k) => {
        const pts = l.values.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
        return (
          <g key={l.label} className={l.cls}>
            {k === 0 && <path d={`M${x(0)},${y(0)} L${pts.replaceAll(" ", " L")} L${x(days.length - 1)},${y(0)} Z`} className="gc-area" />}
            <polyline points={pts} className="gc-line" />
          </g>
        );
      })}
      {[0, Math.floor((days.length - 1) / 2), days.length - 1].map((i) => (
        <text key={i} x={x(i)} y={H - 6} textAnchor={i === 0 ? "start" : i === days.length - 1 ? "end" : "middle"}>{label(days[i])}</text>
      ))}
    </svg>
  );
}

function Bar({ label, value, max, hint, tone = "good" }: { label: string; value: number; max: number; hint?: string; tone?: Tone }) {
  const w = max ? Math.max(1.5, (value / max) * 100) : 0;
  return (
    <div className="gc-bar">
      <div className="gc-bar-l"><b>{label}</b>{hint && <span className="muted small">{hint}</span>}</div>
      <div className="gc-track"><div className={`gc-fill tone-bg-${tone}`} style={{ width: `${w}%` }} /></div>
      <div className="gc-bar-n">{n(value)}</div>
    </div>
  );
}

function Links({ data, reload }: { data: Overview; reload: () => void }) {
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [copied, setCopied] = useState<number | null>(null);
  const live = new Set(data.acquisition.links.filter((l) => !l.revoked).map((l) => l.source));
  async function create(source: string) {
    setBusy(source); setErr(null);
    try { await request("/growth-center/links", { method: "POST", body: JSON.stringify({ source }) }); reload(); } catch (e) { setErr(e); } finally { setBusy(null); }
  }
  async function revoke(id: number) {
    setBusy(`r${id}`); setErr(null);
    try { await request(`/growth-center/links/${id}`, { method: "DELETE" }); reload(); } catch (e) { setErr(e); } finally { setBusy(null); }
  }
  async function copy(l: Link) {
    try { await navigator.clipboard.writeText(l.url); setCopied(l.id); setTimeout(() => setCopied(null), 1500); } catch { /* the link is shown as text */ }
  }
  const missing = Object.entries(data.acquisition.sources).filter(([k]) => !live.has(k) && k !== "other");
  return (
    <Card title="Named invite links" actions={<span className="muted small">Telegram names the link on every join, so each source is counted</span>}>
      <ApiErrorBanner error={err} />
      {data.acquisition.links.length === 0 ? <Empty>No named links yet. Create one per place you share the group.</Empty> : (
        <div className="gc-scroll"><table className="table">
          <thead><tr><th>Source</th><th>Link</th><th className="num">Joined</th><th className="num">Posted</th><th className="num">Passport</th><th /></tr></thead>
          <tbody>{data.acquisition.links.map((l) => (
            <tr key={l.id} className={l.revoked ? "gc-revoked" : ""}>
              <td><b>{l.label}</b><div className="muted small">{l.where}</div></td>
              <td><code className="gc-code">{l.url}</code></td>
              <td className="num">{l.joins}</td><td className="num">{l.posted}</td><td className="num">{l.passport}</td>
              <td className="gc-actions">{l.revoked ? <Badge>revoked</Badge> : <>
                <button className="btn btn-sm" onClick={() => void copy(l)}>{copied === l.id ? "Copied" : "Copy"}</button>
                <button className="btn btn-sm btn-ghost" disabled={busy === `r${l.id}`} onClick={() => void revoke(l.id)}>Revoke</button></>}</td>
            </tr>))}
          </tbody>
        </table></div>
      )}
      {missing.length > 0 && (
        <div className="gc-create">
          <span className="muted small">Create a link for</span>
          {missing.map(([k, v]) => (
            <button key={k} className="btn btn-sm" disabled={busy === k} title={v.where} onClick={() => void create(k)}>{busy === k ? "Creating…" : v.label}</button>
          ))}
        </div>
      )}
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
              <div><b>{p.name}</b>{!p.required && <span className="muted small"> · optional</span>}<div className="muted small">{p.why}</div></div>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

/** The digest is Telegram HTML with only <b> and escaped text: shown as React text, never as raw HTML. */
function digestNodes(text: string) {
  const unescape = (t: string) => t.replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#x27;/g, "'").replace(/&amp;/g, "&");
  return text.split(/(<b>[\s\S]*?<\/b>)/).map((part, i) => part.startsWith("<b>") ? <b key={i}>{unescape(part.slice(3, -4))}</b> : unescape(part));
}

function Digest({ mode }: { mode: string }) {
  const { data, failure, loading, reload } = useApi(() => request<{ digest: { week: string; status: string; text: string; sent_at: string | null; error: string } }>("/growth-center/digest"));
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [sure, setSure] = useState(false);
  async function send() {
    setBusy(true); setErr(null);
    try { await request("/growth-center/digest/send", { method: "POST" }); setSure(false); reload(); } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  return (
    <Card title="Weekly community digest" actions={<Badge tone={MODE_TONE[mode] ?? "neutral"}>{mode}</Badge>}>
      {!data ? (loading ? <Loading /> : <ApiErrorBanner error={failure} />) : (
        <>
          <p className="muted small">Week of {data.digest.week}. {mode === "live" ? "Posts by itself on Mondays at 14:00 UTC." : mode === "draft" ? "You post it with the button." : "Off: this is only a preview."}</p>
          <pre className="gc-digest">{digestNodes(data.digest.text)}</pre>
          <ApiErrorBanner error={err} />
          {data.digest.status === "sent" ? <Badge tone="good">Posted {data.digest.sent_at?.slice(0, 16).replace("T", " ")} UTC</Badge>
            : mode !== "off" && (sure
              ? <div className="row"><button className="btn btn-primary btn-sm" disabled={busy} onClick={() => void send()}>{busy ? "Posting…" : "Yes, post to @thepricechat"}</button>
                  <button className="btn btn-sm btn-ghost" onClick={() => setSure(false)}>Cancel</button></div>
              : <button className="btn btn-sm" onClick={() => setSure(true)}>Post this week's digest…</button>)}
        </>
      )}
    </Card>
  );
}

function sourceRows(a: Overview["acquisition"]): { key: string; label: string; joins: number; visitors: number; signups: number }[] {
  const keys = new Set([...Object.keys(a.joins_by_source), ...Object.keys(a.visitors_by_source), ...Object.keys(a.signups_by_source)]);
  const label = (k: string) => a.sources[k]?.label ?? ({ unattributed: "No named link", direct: "Direct / typed", search: "Search", telegram: "Telegram (link in chat)",
    other_site: "Other websites", worker: "Worker invites", other_link: "Other invite links", "tg-nudge": "Bot nudge", "tg-welcome": "Bot welcome" } as Record<string, string>)[k] ?? k;
  return [...keys].map((k) => ({ key: k, label: label(k), joins: a.joins_by_source[k] ?? 0, visitors: a.visitors_by_source[k] ?? 0, signups: a.signups_by_source[k] ?? 0 }))
    .sort((p, q) => q.joins + q.visitors - (p.joins + p.visitors));
}

export function GrowthCenterView({ data, reload, period, setPeriod }: { data: Overview; reload: () => void; period: 7 | 30; setPeriod: (p: 7 | 30) => void }) {
  const t = data.tiles, tp = data.tg_to_passport, ch = data.channels, ret = data.retention;
  const rows = sourceRows(data.acquisition);
  const funnelMax = Math.max(data.community_funnel.joined, data.community_funnel.first_post, 1);
  return (
    <div className="stack gc">
      <div className="gc-top">
        <div className="chips">
          {([["Growth Center", data.mode], ["Passport nudge", data.nudge_mode], ["Welcome", data.welcome_mode], ["Digest", data.digest_mode]] as const).map(([k, v]) => (
            <span key={k} className="gc-switch"><span className="muted small">{k}</span> <Badge tone={MODE_TONE[v] ?? "neutral"}>{v}</Badge></span>
          ))}
        </div>
        <div className="btn-group" role="group" aria-label="Period">
          {([7, 30] as const).map((p) => <button key={p} className={`btn btn-sm ${period === p ? "btn-primary" : ""}`} aria-pressed={period === p} onClick={() => setPeriod(p)}>{p} days</button>)}
        </div>
      </div>

      <Card className="gc-hero" title="Telegram members → active Passport users" actions={<span className="muted small">the priority</span>}>
        <div className="gc-hero-grid">
          <div className="gc-big">
            <span className="gc-big-n">{pct(tp.rate)}</span>
            <span className="muted">of the {n(tp.active)} people who posted in the group in the last {period} days have a Passport ({n(tp.linked)}).</span>
            <span className="muted small">{n(tp.linked_new)} Telegram accounts were linked in this period.</span>
          </div>
          <div className="gc-steps">
            <Bar label="Eligible for the one-time nudge" value={tp.eligible} max={Math.max(tp.eligible, tp.nudged, 1)} hint="unlinked, active on 3+ days in 14, never nudged" tone="info" />
            <Bar label="Nudged" value={tp.nudged} max={Math.max(tp.eligible, tp.nudged, 1)} hint={tp.dry ? `${tp.dry} more decided in dry mode, not sent` : "a quiet reply in the group that deletes itself"} />
            <Bar label="Opened the Passport" value={tp.clicked} max={Math.max(tp.eligible, tp.nudged, 1)} hint={`${pct(tp.click_rate)} of nudged`} />
            <Bar label="Linked a Passport" value={tp.converted} max={Math.max(tp.eligible, tp.nudged, 1)} hint={`${pct(tp.convert_rate)} of nudged`} />
          </div>
        </div>
        {tp.eligible_sample.length > 0 && (
          <div className="gc-sample">
            <span className="muted small">Eligible now:</span>
            {tp.eligible_sample.map((c, i) => <span key={i} className="chip">{c.name || "someone"} · {c.active_days} days{c.pending_predictor_xp ? ` · ${c.pending_predictor_xp} Predictor XP waiting` : ""}</span>)}
          </div>
        )}
        <p className="muted small gc-note">The nudge names real pending XP only: Predictor XP from Predictions calls. Telegram messages start earning XP when the account is linked, so no Telegram XP is promised for the past.</p>
      </Card>

      <div className="stats">
        <Stat label="Daily active people" value={n(t.active_avg)} hint={`avg a day · ${delta(t.active_avg, t.active_prev_avg)}`} />
        <Stat label="New Passports" value={n(t.passports_new)} hint={delta(t.passports_new, t.passports_new_prev)} />
        <Stat label="Joined the group" value={n(t.joins)} hint={`${n(t.leaves)} left · recorded since ${data.community_funnel.measured_from?.slice(0, 10) ?? "not yet"}`} />
        <Stat label="First messages" value={n(t.tg_new_posters)} hint="people who posted for the first time" />
        <Stat label="Prediction voters" value={n(t.pred_voters_avg)} hint={`avg a day · ${n(t.pred_votes)} votes`} />
        <Stat label="Referrals" value={n(t.referrals_qualified)} hint={`qualified · ${n(t.referrals_joined)} joined`} tone={t.referrals_qualified ? "good" : "warn"} />
        <Stat label="Telegram accounts linked" value={n(t.tg_linked)} hint="Telegram members who got a Passport" tone={t.tg_linked ? "good" : "neutral"} />
        <Stat label="Website visitors" value={n(t.site_visitors)} hint={ch.website.measured_from ? `counted since ${ch.website.measured_from}` : "not counted yet"} />
      </div>

      <div className="grid-2 gc-two">
        <Card title="Active people per day" actions={<span className="gc-legend"><i className="gc-k1" /> active <i className="gc-k2" /> first message</span>}>
          <Chart days={data.days} lines={[{ label: "Active people", values: data.series.active, cls: "gc-s1" }, { label: "First messages", values: data.series.tg_new_posters, cls: "gc-s2" }]} />
          <p className="muted small">{data.definitions.active}</p>
        </Card>
        <Card title="Do they come back?">
          <div className="gc-ret">
            <div><span className="gc-big-n">{pct(ret.d7)}</span><span className="muted small">7-day return · {n(ret.d7_people)} people whose first message was {ret.d7_from} to {ret.d7_to}</span></div>
            <div className="gc-life"><span className="gc-mid-n">{pct(data.lifetime.one_day_share)}</span><span className="muted small">lifetime: of all {n(data.lifetime.posters)} people who ever posted, posted on one day only. Not retention.</span></div>
          </div>
          <div className="gc-scroll"><table className="table gc-coh">
            <thead><tr><th>First week</th><th className="num">People</th><th className="num">Next day</th><th className="num">7 days</th><th className="num">30 days</th></tr></thead>
            <tbody>{ret.cohorts.map((c) => (
              <tr key={c.week}><td>{c.week}</td><td className="num">{c.people}</td>
                {[c.d1, c.d7, c.d30].map((v, i) => <td key={i} className="num gc-cell" style={v == null ? undefined : { ["--p" as string]: v / 100 }}>{v == null ? <span className="muted small">not yet</span> : pct(v)}</td>)}</tr>
            ))}</tbody>
          </table></div>
        </Card>
      </div>

      <Card title="Community funnel" actions={<span className="muted small">{data.community_funnel.measured_from ? `joins recorded since ${data.community_funnel.measured_from.slice(0, 10)}` : "joins are recorded once the Growth Center is on"}</span>}>
        <Bar label="Joined @thepricechat" value={data.community_funnel.joined} max={funnelMax} hint="every join the bot saw" tone="info" />
        <Bar label="Posted a first message" value={data.community_funnel.first_post} max={funnelMax} hint="anyone, including people who joined earlier" />
        <Bar label="Linked a Telegram account to a Passport" value={data.community_funnel.linked} max={funnelMax} />
      </Card>

      <div className="gc-channels">
        <Card title="X @pricechat">
          <dl className="gc-dl">
            <dt>Impressions</dt><dd>{n(ch.x.impressions)}</dd>
            <dt>Profile visits</dt><dd>{n(ch.x.profile_visits)} <span className="muted small">{pct(ch.x.visit_rate)} of impressions</span></dd>
            <dt>Link clicks</dt><dd>{n(ch.x.link_clicks)} <span className="muted small">{pct(ch.x.click_rate)} of impressions</span></dd>
            <dt>Followers</dt><dd>{n(ch.x.followers)} <span className="muted small">from {n(ch.x.followers_start)}</span></dd>
            <dt>Joins via X link</dt><dd>{n(ch.x.joins)}</dd>
          </dl>
          <p className="muted small">{data.definitions.x_funnel}</p>
        </Card>
        <Card title="YouTube">
          <dl className="gc-dl">
            <dt>Views</dt><dd>{n(ch.youtube.views)}</dd>
            <dt>Subscribers</dt><dd>{n(ch.youtube.subscribers)} <span className="muted small">from {n(ch.youtube.subscribers_start)}</span></dd>
            <dt>Joins via YouTube link</dt><dd>{n(ch.youtube.joins)}</dd>
          </dl>
          <p className="muted small">{data.definitions.youtube}</p>
        </Card>
        <Card title="Website">
          <dl className="gc-dl">
            <dt>Visitors</dt><dd>{n(ch.website.visitors)}</dd>
            <dt>Page views</dt><dd>{n(ch.website.views)}</dd>
            <dt>New Passports</dt><dd>{n(ch.website.signups)} <span className="muted small">{pct(ch.website.signup_rate)} of visitors</span></dd>
            <dt>Joins via site link</dt><dd>{n(ch.website.joins)}</dd>
          </dl>
          <p className="muted small">{data.definitions.website}</p>
        </Card>
        <Card title="Telegram group">
          <dl className="gc-dl">
            <dt>Members</dt><dd>{n(ch.telegram.members)} <span className="muted small">from {n(ch.telegram.members_start)}</span></dd>
            <dt>Joined</dt><dd>{n(t.joins)}</dd>
            <dt>Left</dt><dd>{n(t.leaves)}</dd>
          </dl>
        </Card>
      </div>

      <Card title="Where people come from">
        {rows.length === 0 ? <Empty>Nothing attributed yet: create the named links below and share them.</Empty> : (
          <div className="gc-scroll"><table className="table">
            <thead><tr><th>Source</th><th className="num">Joined the group</th><th className="num">Website visitors</th><th className="num">New Passports</th></tr></thead>
            <tbody>{rows.map((r) => <tr key={r.key}><td>{r.label}</td><td className="num">{n(r.joins)}</td><td className="num">{n(r.visitors)}</td><td className="num">{n(r.signups)}</td></tr>)}</tbody>
          </table></div>
        )}
      </Card>

      <Links data={data} reload={reload} />

      <div className="grid-2 gc-two">
        <Permissions />
        <Card title="The bot's replies" actions={<span className="muted small">at most 4 an hour for the whole group</span>}>
          {data.nudges.length === 0 ? <Empty>No nudges or welcomes yet.</Empty> : (
            <ul className="gc-log">{data.nudges.map((x, i) => (
              <li key={i}><Badge tone={x.status === "sent" ? "good" : x.status === "dry" ? "warn" : "bad"}>{x.status}</Badge>
                <span>{x.kind === "passport" ? "Passport nudge" : "Welcome"} → {x.name || "someone"}</span>
                <span className="muted small">{x.sent_at.slice(5, 16).replace("T", " ")}{x.deleted ? " · deleted" : ""}{x.clicked ? " · opened" : ""}{x.converted ? " · linked ✓" : ""}</span></li>
            ))}</ul>
          )}
        </Card>
      </div>

      <Digest mode={data.digest_mode} />
    </div>
  );
}

export function GrowthCenterPage() {
  const [period, setPeriod] = useState<7 | 30>(30);
  const { data, failure, loading, reload } = useApi(() => request<Overview>(`/growth-center/overview?period=${period}`), 300_000);
  return (
    <div className="stack">
      <PageHeader title="Growth Center" subtitle="Who is active, where they come from, whether they stay, and how many Telegram regulars become Passport members." />
      {!data ? (loading ? <Loading /> : (failure as { status?: number })?.status === 404
        ? <Empty>The Growth Center is off. It turns on with GROWTH_CENTER_MODE=on on Railway.</Empty> : <ApiErrorBanner error={failure} />)
        : <GrowthCenterView data={data} reload={reload} period={period} setPeriod={(p) => { setPeriod(p); setTimeout(reload, 0); }} />}
    </div>
  );
}
