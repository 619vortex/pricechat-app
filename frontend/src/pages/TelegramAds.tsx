import { useState } from "react";
import { request } from "../api/client";
import { useApi } from "../api/useApi";
import { ApiErrorBanner, Badge, Card, Empty, Loading, PageHeader, Stat } from "../components/ui";

/** Admin › Telegram Ads (owner, 2026-12-02): campaign links into the bot's GUMMY and BAKED welcome, and what those people did next.
 *  Every number is counted by the game, the Passport or the reward ledger; the spend is typed in. Nothing here buys an ad. */

interface Kept { of: number; back: number; pct: number | null }
interface Numbers {
  starts: number; new_starts: number; existing: number; picked: { gummy: number; baked: number }; first_action: number; first_care_seconds: number | null; under_30s: number; joined: number; in_group_before?: number; group_action: number;
  goal_completions: number; goal_players: number; passports: number; claims: number; claimers: number; d1: Kept; d7: Kept; d30: Kept;
  spend_usd: number; active_today: number; active_7d: number; cost_per_active: number | null; cost_per_join: number | null; cost_per_player: number | null; cost_per_passport: number | null;
}
export interface Day { date: string; new: number; cared: number; gummy: number; baked: number; joined: number; active: number; active_gummy: number; active_baked: number }
export interface TestRun { fresh: boolean; in_group_before: boolean; started: string | null; team: string | null; cared: string | null; joined: string | null; played_in_group: string | null; passed: boolean }
export interface Checklist { ready: boolean; ask: string; items: { key: string; label: string; state: "ok" | "fix" | "risk" | "unknown"; note: string; tick: boolean }[] }
export interface AdsReport {
  days: Day[];
  test: { link: string | null; max: number; runs: TestRun[] };
  mode: "off" | "preview" | "live";
  campaigns: ({ code: string; who: "gummy" | "baked" | "both"; name: string; link: string | null } & Numbers)[];
  total: Numbers;
  teams: { gummy: Numbers; baked: Numbers };
  eligibility: { rule: string; state: "ok" | "fix" | "risk"; note: string }[];
}

const usd = (v: number | null) => (v == null ? "–" : `$${v.toFixed(2)}`);
const kept = (k: Kept) => (k.pct == null ? "–" : `${k.pct}% (${k.back}/${k.of})`);
const share = (n: number, of: number) => (of ? `${Math.round((100 * n) / of)}% of new players` : undefined);
const clock = (t: string | null) => (t ? new Date(t).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "not yet");
const TONE = { ok: "good", fix: "warn", risk: "bad", unknown: "neutral" } as const;
const WORD = { ok: "fine", fix: "to do", risk: "risk", unknown: "unknown" } as const;

/** Every point before money is spent (backend ads.checklist): read from Telegram and the settings; two are the owner's own ticks. */
function Launch() {
  const r = useApi(() => request<Checklist>("/tg-ads/checklist"));
  const [err, setErr] = useState<unknown>(null);
  const d = r.data;
  async function tick(key: string, on: boolean) {
    setErr(null);
    try { r.setData(await request<Checklist>("/tg-ads/tick", { method: "POST", body: JSON.stringify({ key, on }) })); } catch (e) { setErr(e); }
  }
  return (
    <Card title={<>Launch checklist {d && <Badge tone={d.ready ? "good" : "warn"}>{d.ready ? "ready" : `${d.items.filter((x) => x.state !== "ok").length} left`}</Badge>}</>}>
      {Boolean(err || r.error) && <ApiErrorBanner error={err || r.error} />}
      {!d ? (r.error ? null : <Loading />) : (
        <>
          <ul className="list small">{d.items.map((x) => <li key={x.key}><Badge tone={TONE[x.state]}>{WORD[x.state]}</Badge> {x.tick
            ? <label><input type="checkbox" checked={x.state === "ok"} onChange={(e) => void tick(x.key, e.target.checked)} /> <b>{x.label}</b></label> : <b>{x.label}</b>} <span style={{ overflowWrap: "anywhere" }}>{x.note}</span></li>)}</ul>
          <details><summary>What to ask Telegram Ads</summary><p className="small">{d.ask}</p></details>
        </>)}
    </Card>
  );
}

function FreshTest({ d, set }: { d: AdsReport["test"]; set: (on: boolean) => void }) {
  return (
    <Card title="Fresh-user test" actions={<span className="rwa-actions"><button className="btn btn-sm" onClick={() => set(true)}>{d.link ? "New link" : "Make a test link"}</button> {d.link && <button className="btn btn-sm btn-ghost" onClick={() => set(false)}>Close it</button>}</span>}>
      <p className="small">Open the link in a Telegram account that never played, has no Passport and isn't in either group. It works while the ads are owner-only, for up to {d.max} accounts. Those accounts are left out of every number on this page, but what they do in the game is real.</p>
      {d.link && <p><code className="small" style={{ overflowWrap: "anywhere" }}>{d.link}</code></p>}
      {d.runs.length === 0 ? <Empty>No test yet.</Empty> : (
        <ol className="list small">{d.runs.map((x, i) => <li key={i}><Badge tone={x.passed ? "good" : "warn"}>{x.passed ? "passed" : !x.fresh ? "not a new player" : x.in_group_before ? "was in a group" : "in progress"}</Badge>{" "}
          Started {clock(x.started)} · first care {clock(x.cared)}{x.team ? ` (${x.team.toUpperCase()})` : ""} · joined {clock(x.joined)} · played in the group {clock(x.played_in_group)}</li>)}</ol>)}
    </Card>
  );
}

export function TelegramAdsPage() {
  const r = useApi(() => request<AdsReport>("/tg-ads"));
  const [err, setErr] = useState<unknown>(null);
  const [f, setF] = useState({ code: "", who: "both", name: "", spend_usd: "0" });
  const d = r.data;
  async function save(body: { code: string; who: string; name: string; spend_usd: number }) {
    setErr(null);
    try { r.setData(await request<AdsReport>("/tg-ads/campaign", { method: "POST", body: JSON.stringify(body) })); } catch (e) { setErr(e); }
  }
  async function setTest(on: boolean) {
    setErr(null);
    try { r.setData(await request<AdsReport>("/tg-ads/test-link", { method: "POST", body: JSON.stringify({ on }) })); } catch (e) { setErr(e); }
  }
  return (
    <div className="page">
      <PageHeader title="Telegram Ads" subtitle="Links for your ads into the bot, and what those people did: first action, group, goals, Passport, coming back." />
      {Boolean(err || r.error) && <ApiErrorBanner error={err || r.error} />}
      {!d ? <Loading /> : (
        <>
          <Card title={<>Everyone from ads <Badge tone={d.mode === "live" ? "good" : d.mode === "preview" ? "warn" : "neutral"}>{d.mode}</Badge></>}>
            <div className="stats">
              <Stat label="New players" value={d.total.new_starts} hint={`${d.total.starts} bot starts; ${d.total.existing} already played or had a Passport (not counted below)`} />
              <Stat label="Chose a team" value={d.total.picked.gummy + d.total.picked.baked} hint={`GUMMY ${d.total.picked.gummy}, BAKED ${d.total.picked.baked}`} />
              <Stat label="First care action" value={d.total.first_action} hint={d.total.first_care_seconds == null ? share(d.total.first_action, d.total.new_starts) : `${share(d.total.first_action, d.total.new_starts)}; half within ${d.total.first_care_seconds}s; ${d.total.under_30s} within 30s`} />
              <Stat label="Joined a group" value={d.total.joined} hint={`${d.total.group_action} played there${d.total.in_group_before ? `; ${d.total.in_group_before} were in a group already (not counted as joined)` : ""}`} />
              <Stat label="Active today" value={d.total.active_today} hint={`${d.total.active_7d} in the last 7 days`} />
              <Stat label="Cost per active player" value={usd(d.total.cost_per_active)} hint={`active in the last 7 days; per first care ${usd(d.total.cost_per_player)}, per join ${usd(d.total.cost_per_join)}`} />
              <Stat label="Goal days finished" value={d.total.goal_completions} hint={`${d.total.goal_players} people`} />
              <Stat label="Passports" value={d.total.passports} />
              <Stat label="Reward claims" value={d.total.claims} hint={`${d.total.claimers} people`} />
              <Stat label="Came back day 1 / 7 / 30" value={`${kept(d.total.d1)} / ${kept(d.total.d7)} / ${kept(d.total.d30)}`} />
              <Stat label="Spend" value={usd(d.total.spend_usd)} hint={`per Passport ${usd(d.total.cost_per_passport)}`} />
            </div>
          </Card>
          <Launch />
          <FreshTest d={d.test} set={(on) => void setTest(on)} />
          <Card title="Day by day">
            <div style={{ overflowX: "auto" }}><table className="table"><thead><tr><th>Dubai day</th><th>New players</th><th>First care</th><th>GUMMY / BAKED</th><th>Joined</th><th>Active that day</th><th>GUMMY / BAKED</th></tr></thead>
              <tbody>{d.days.map((x) => <tr key={x.date}><td style={{ whiteSpace: "nowrap" }}>{x.date}</td><td>{x.new}</td><td>{x.cared}</td><td>{x.gummy} / {x.baked}</td><td>{x.joined}</td><td><b>{x.active}</b></td><td>{x.active_gummy} / {x.active_baked}</td></tr>)}</tbody></table></div>
            <p className="muted small">Active: somebody the ads brought who looked after a bear that day, in the bot or the group.</p>
          </Card>
          <Card title="Team GUMMY and Team BAKED">
            <div style={{ overflowX: "auto" }}><table className="table"><thead><tr><th>Team</th><th>Chose it</th><th>First action</th><th>Joined</th><th>Played in group</th><th>Goal days</th>
              <th>Passports</th><th>Claims</th><th>Day 1</th><th>Day 7</th><th>Day 30</th><th>Spend</th><th>Active 7 days</th><th>Per active</th><th>Per player</th><th>Per Passport</th></tr></thead>
              <tbody>{(["gummy", "baked"] as const).map((w) => { const t = d.teams[w]; return (
                <tr key={w}><td><b>{w.toUpperCase()}</b></td><td>{t.new_starts}</td><td>{t.first_action}</td><td>{t.joined}</td><td>{t.group_action}</td><td>{t.goal_completions}</td>
                  <td>{t.passports}</td><td>{t.claims}</td><td>{kept(t.d1)}</td><td>{kept(t.d7)}</td><td>{kept(t.d30)}</td><td>{usd(t.spend_usd)}</td><td>{t.active_7d}</td><td>{usd(t.cost_per_active)}</td><td>{usd(t.cost_per_player)}</td><td>{usd(t.cost_per_passport)}</td></tr>); })}</tbody></table></div>
            <p className="muted small">Team spend counts that bear's own campaigns; combined campaigns are only in the totals.</p>
          </Card>
          <Card title="Campaigns">
            {d.campaigns.length === 0 ? <Empty>No campaigns yet. Make one below: each ad gets its own link.</Empty> : (
              <div style={{ overflowX: "auto" }}><table className="table"><thead><tr><th>Campaign</th><th>Starts</th><th>Chose</th><th>First action</th><th>Joined</th><th>Played in group</th><th>Goal days</th>
                <th>Passports</th><th>Claims</th><th>Day 1</th><th>Day 7</th><th>Day 30</th><th>Spend</th><th>Active 7 days</th><th>Per active</th><th>Per player</th><th>Per Passport</th></tr></thead>
                <tbody>{d.campaigns.map((c) => (
                  <tr key={c.code}><td><b>{c.name}</b> <Badge tone="neutral">{c.who}</Badge>{c.link && <><br /><code className="small">{c.link}</code></>}</td>
                    <td>{c.starts}{c.existing > 0 && <span className="muted small"> ({c.existing} existing)</span>}</td><td>{c.picked.gummy} / {c.picked.baked}</td><td>{c.first_action}</td><td>{c.joined}</td><td>{c.group_action}</td>
                    <td>{c.goal_completions}</td><td>{c.passports}</td><td>{c.claims}</td><td>{kept(c.d1)}</td><td>{kept(c.d7)}</td><td>{kept(c.d30)}</td>
                    <td>{c.link ? <input aria-label={`Spend for ${c.name}`} type="number" min={0} step="0.01" defaultValue={c.spend_usd} style={{ width: 90 }}
                      onBlur={(e) => { const v = Number(e.target.value); if (v !== c.spend_usd) void save({ code: c.code, who: c.who, name: c.name, spend_usd: v }); }} /> : "–"}</td>
                    <td>{c.active_7d}</td><td>{usd(c.cost_per_active)}</td><td>{usd(c.cost_per_player)}</td><td>{usd(c.cost_per_passport)}</td></tr>))}</tbody></table></div>)}
            <form className="rwa-actions" onSubmit={(e) => { e.preventDefault(); void save({ ...f, spend_usd: Number(f.spend_usd) || 0 }); }}>
              <input aria-label="Campaign code" placeholder="code, e.g. tg1" value={f.code} onChange={(e) => setF({ ...f, code: e.target.value.toLowerCase().replace(/[^a-z0-9]/g, "") })} required />
              <input aria-label="Campaign name" placeholder="name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
              <select aria-label="Which bear" value={f.who} onChange={(e) => setF({ ...f, who: e.target.value })}><option value="both">Both</option><option value="gummy">GUMMY</option><option value="baked">BAKED</option></select>
              <button className="btn btn-sm" type="submit">Make the link</button>
            </form>
            <p className="muted small">Per player = per somebody new who did at least one care action. Spend is what you type in from ads.telegram.org, in dollars.</p>
          </Card>
          <Card title="Telegram's ad rules (read 2 Dec 2026)">
            <ul className="list small">{d.eligibility.map((x) => <li key={x.rule}><Badge tone={TONE[x.state]}>{WORD[x.state]}</Badge> <b>{x.rule}</b> {x.note}</li>)}</ul>
          </Card>
        </>
      )}
    </div>
  );
}
