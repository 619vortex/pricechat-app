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
  spend_usd: number; cost_per_player: number | null; cost_per_passport: number | null;
}
export interface AdsReport {
  mode: "off" | "preview" | "live";
  campaigns: ({ code: string; who: "gummy" | "baked" | "both"; name: string; link: string | null } & Numbers)[];
  total: Numbers;
  teams: { gummy: Numbers; baked: Numbers };
  eligibility: { rule: string; state: "ok" | "fix" | "risk"; note: string }[];
}

const usd = (v: number | null) => (v == null ? "–" : `$${v.toFixed(2)}`);
const kept = (k: Kept) => (k.pct == null ? "–" : `${k.pct}% (${k.back}/${k.of})`);
const TONE = { ok: "good", fix: "warn", risk: "bad" } as const;
const WORD = { ok: "fine", fix: "to do", risk: "risk" } as const;

export function TelegramAdsPage() {
  const r = useApi(() => request<AdsReport>("/tg-ads"));
  const [err, setErr] = useState<unknown>(null);
  const [f, setF] = useState({ code: "", who: "both", name: "", spend_usd: "0" });
  const d = r.data;
  async function save(body: { code: string; who: string; name: string; spend_usd: number }) {
    setErr(null);
    try { r.setData(await request<AdsReport>("/tg-ads/campaign", { method: "POST", body: JSON.stringify(body) })); } catch (e) { setErr(e); }
  }
  return (
    <div className="page">
      <PageHeader title="Telegram Ads" subtitle="Links for your ads into the bot, and what those people did: first action, group, goals, Passport, coming back." />
      {Boolean(err || r.error) && <ApiErrorBanner error={err || r.error} />}
      {!d ? <Loading /> : (
        <>
          <Card title={<>Everyone from ads <Badge tone={d.mode === "live" ? "good" : d.mode === "preview" ? "warn" : "neutral"}>{d.mode}</Badge></>}>
            <div className="stats">
              <Stat label="Bot starts" value={d.total.starts} hint={`${d.total.existing} already played or had a Passport (not counted below)`} />
              <Stat label="Chose a bear" value={d.total.picked.gummy + d.total.picked.baked} hint={`GUMMY ${d.total.picked.gummy}, BAKED ${d.total.picked.baked}`} />
              <Stat label="First care action" value={d.total.first_action} hint={d.total.first_care_seconds == null ? undefined : `half within ${d.total.first_care_seconds}s; ${d.total.under_30s} within 30s`} />
              <Stat label="Joined a group" value={d.total.joined} hint={`${d.total.group_action} played there${d.total.in_group_before ? `; ${d.total.in_group_before} were in a group already (not counted as joined)` : ""}`} />
              <Stat label="Goal days finished" value={d.total.goal_completions} hint={`${d.total.goal_players} people`} />
              <Stat label="Passports" value={d.total.passports} />
              <Stat label="Reward claims" value={d.total.claims} hint={`${d.total.claimers} people`} />
              <Stat label="Came back day 1 / 7 / 30" value={`${kept(d.total.d1)} / ${kept(d.total.d7)} / ${kept(d.total.d30)}`} />
              <Stat label="Spend" value={usd(d.total.spend_usd)} hint={`per active player ${usd(d.total.cost_per_player)}, per Passport ${usd(d.total.cost_per_passport)}`} />
            </div>
          </Card>
          <Card title="Team GUMMY and Team BAKED">
            <div style={{ overflowX: "auto" }}><table className="table"><thead><tr><th>Team</th><th>Chose it</th><th>First action</th><th>Joined</th><th>Played in group</th><th>Goal days</th>
              <th>Passports</th><th>Claims</th><th>Day 1</th><th>Day 7</th><th>Day 30</th><th>Spend</th><th>Per player</th><th>Per Passport</th></tr></thead>
              <tbody>{(["gummy", "baked"] as const).map((w) => { const t = d.teams[w]; return (
                <tr key={w}><td><b>{w.toUpperCase()}</b></td><td>{t.new_starts}</td><td>{t.first_action}</td><td>{t.joined}</td><td>{t.group_action}</td><td>{t.goal_completions}</td>
                  <td>{t.passports}</td><td>{t.claims}</td><td>{kept(t.d1)}</td><td>{kept(t.d7)}</td><td>{kept(t.d30)}</td><td>{usd(t.spend_usd)}</td><td>{usd(t.cost_per_player)}</td><td>{usd(t.cost_per_passport)}</td></tr>); })}</tbody></table></div>
            <p className="muted small">Team spend counts that bear's own campaigns; combined campaigns are only in the totals.</p>
          </Card>
          <Card title="Campaigns">
            {d.campaigns.length === 0 ? <Empty>No campaigns yet. Make one below: each ad gets its own link.</Empty> : (
              <div style={{ overflowX: "auto" }}><table className="table"><thead><tr><th>Campaign</th><th>Starts</th><th>Chose</th><th>First action</th><th>Joined</th><th>Played in group</th><th>Goal days</th>
                <th>Passports</th><th>Claims</th><th>Day 1</th><th>Day 7</th><th>Day 30</th><th>Spend</th><th>Per player</th><th>Per Passport</th></tr></thead>
                <tbody>{d.campaigns.map((c) => (
                  <tr key={c.code}><td><b>{c.name}</b> <Badge tone="neutral">{c.who}</Badge>{c.link && <><br /><code className="small">{c.link}</code></>}</td>
                    <td>{c.starts}{c.existing > 0 && <span className="muted small"> ({c.existing} existing)</span>}</td><td>{c.picked.gummy} / {c.picked.baked}</td><td>{c.first_action}</td><td>{c.joined}</td><td>{c.group_action}</td>
                    <td>{c.goal_completions}</td><td>{c.passports}</td><td>{c.claims}</td><td>{kept(c.d1)}</td><td>{kept(c.d7)}</td><td>{kept(c.d30)}</td>
                    <td>{c.link ? <input aria-label={`Spend for ${c.name}`} type="number" min={0} step="0.01" defaultValue={c.spend_usd} style={{ width: 90 }}
                      onBlur={(e) => { const v = Number(e.target.value); if (v !== c.spend_usd) void save({ code: c.code, who: c.who, name: c.name, spend_usd: v }); }} /> : "–"}</td>
                    <td>{usd(c.cost_per_player)}</td><td>{usd(c.cost_per_passport)}</td></tr>))}</tbody></table></div>)}
            <form className="rwa-actions" onSubmit={(e) => { e.preventDefault(); void save({ ...f, spend_usd: Number(f.spend_usd) || 0 }); }}>
              <input aria-label="Campaign code" placeholder="code, e.g. tg1" value={f.code} onChange={(e) => setF({ ...f, code: e.target.value.toLowerCase().replace(/[^a-z0-9]/g, "") })} required />
              <input aria-label="Campaign name" placeholder="name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
              <select aria-label="Which bear" value={f.who} onChange={(e) => setF({ ...f, who: e.target.value })}><option value="both">Both</option><option value="gummy">GUMMY</option><option value="baked">BAKED</option></select>
              <button className="btn btn-sm" type="submit">Make the link</button>
            </form>
            <p className="muted small">Active player = somebody new who did at least one care action. Spend is what you type in from ads.telegram.org, in dollars.</p>
          </Card>
          <Card title="Telegram's ad rules (read 2 Dec 2026)">
            <ul className="list small">{d.eligibility.map((x) => <li key={x.rule}><Badge tone={TONE[x.state]}>{WORD[x.state]}</Badge> <b>{x.rule}</b> {x.note}</li>)}</ul>
          </Card>
        </>
      )}
    </div>
  );
}
