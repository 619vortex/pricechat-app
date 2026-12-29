import { useState } from "react";
import { request } from "../../api/client";
import { useApi } from "../../api/useApi";
import { shows, type SettingsPart } from "./parts";

/** Terminal › Settings › Markets (owner, 2026-11-29: market-first). The market lane's switch (TERMINAL_MARKET_FIRST, a Railway variable: shown,
 *  never changed here), every market with its lines and state, pauses per class (independent of the News Desk's pauses), the alerts it sent,
 *  and the statistics waiting for the owner's approval (each re-checked against Hyperliquid before it posts). Telegram only. */

type Inst = { key: string; name: string; class: string; class_label: string; coin: string; open: boolean; windows: string[]; lines: Record<string, number | null>;
  typical: number | null; history_days: number | null; paused: string; last: { at: number; pct: number; window: string } | null };
type Alert = { id: number; at: string | null; headline: string; major: boolean; status: string; note: string; message: number | null };
type Stat = { id: number; headline: string; body: string; status: string; note: string; asset: string; at: string | null };
export type MarketLane = { mode: string; class_pause: Record<string, string>; instruments: Inst[]; alerts: Alert[]; stats: Stat[];
  log: { at: string; what: string; asset?: string; pct?: number; why?: string }[];
  rules: { confirm_seconds: number; mark_tolerance: number; cooldown_hours: number; growth: number; major_multiple: number; daily_target: number; lane_gap_minutes: number; per_asset_day: number } };

const CLASSES: [string, string][] = [["crypto", "Crypto"], ["metals", "Metals"], ["stocks", "Stocks & indices"], ["energy", "Energy"], ["fx", "Currencies"]];
const W: Record<string, string> = { "1h": "1 hour", "4h": "4 hours", "24h": "24 hours", day: "day" };
const t = (iso: string | null) => (iso ? iso.slice(5, 16).replace("T", " ") : "—");

/** `part`: "general" the lane's switch and pauses, "limits" its pacing rules (the market lane budget), "diagnostics" the statistics waiting,
 *  the alerts, the markets and the decisions log. Without `part` everything shows. */
export function MarketsTab({ part }: { part?: SettingsPart } = {}) {
  const { data, failure, reload } = useApi(() => request<MarketLane>("/terminal/market"), 30_000);
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  async function act(key: string, path: string, body: unknown = {}) {
    setBusy(key); setErr("");
    try { await request(path, { method: "POST", body: JSON.stringify(body) }); await reload(); }
    catch (e) { setErr(e instanceof Error ? e.message : "That didn't work."); } finally { setBusy(""); }
  }
  if (!data) return <p className="t2-meta">{failure ? "Couldn't load the market lane." : "Loading…"}</p>;
  const waiting = data.stats.filter((s) => s.status === "approval");
  const on = (p: SettingsPart) => shows(part, p);
  return (
    <div className="t2-body" data-testid="markets-tab">
      {(on("general") || on("limits")) && <section className="t2-section">
        <h4>{part === "limits" ? "Market lane budget" : "Market lane"}</h4>
        {on("general") && <div className="t2-row"><span>Switch (TERMINAL_MARKET_FIRST)</span><strong>{data.mode === "live" ? "Live: posting to the channel" : data.mode === "preview" ? "Preview: alerts go to your chat only" : "Off"}</strong></div>}
        {on("limits") && <p className="t2-fine">Verified moves post at once (two readings {data.rules.confirm_seconds} s apart; traded price within {(data.rules.mark_tolerance * 100).toFixed(1)}% of the oracle).
          Major moves ({data.rules.major_multiple}× a market's line) skip every quota. Others: one per market per {data.rules.cooldown_hours} h unless {data.rules.growth}× bigger,
          {" "}{data.rules.lane_gap_minutes} min apart. Moves never wait for the daily target ({data.rules.daily_target} posts): news gives way.
          Prices: Hyperliquid perpetuals, named as such (not official exchange or spot prices). Telegram only.</p>}
        {on("general") && <div className="t2-actions" role="group" aria-label="Pause by class">
          {[["all", "Whole lane"] as [string, string], ...CLASSES].map(([k, label]) => {
            const on = !!data.class_pause[k];
            return <button key={k} className={`t2-btn ${on ? "danger" : ""}`} disabled={busy === k} aria-pressed={on}
              onClick={() => void act(k, "/terminal/market/pause", { which: k, on: !on, reason: on ? "" : "paused in the Terminal" })}>
              {on ? `Resume ${label.toLowerCase()}` : `Pause ${label.toLowerCase()}`}</button>;
          })}
        </div>}
      </section>}
      {err && <p className="t2-error" role="alert">{err}</p>}

      {on("diagnostics") && <>
      <section className="t2-section">
        <h4>Statistics waiting for you ({waiting.length})</h4>
        {waiting.length === 0 ? <p className="t2-meta">None waiting. New ones are drafted after each market's close.</p> : (
          <ul className="t2-plain">{waiting.map((s) => (
            <li key={s.id} data-testid={`stat-${s.id}`}>
              <strong>{s.headline}</strong><div className="t2-meta">{s.body}</div>
              <div className="t2-actions">
                <button className="t2-btn" disabled={!!busy} onClick={() => void act(`a${s.id}`, `/terminal/market/stats/${s.id}/approve`)}>Approve and post</button>
                <button className="t2-btn" disabled={!!busy} onClick={() => void act(`r${s.id}`, `/terminal/market/stats/${s.id}/reject`, { reason: "" })}>Reject</button>
              </div>
            </li>))}</ul>)}
        <p className="t2-fine">Approving re-reads the closes from Hyperliquid; it posts only if the figures still match.</p>
      </section>

      <section className="t2-section">
        <h4>Alerts sent</h4>
        {data.alerts.length === 0 ? <p className="t2-meta">No alerts yet.</p> : (
          <ul className="t2-plain">{data.alerts.slice(0, 12).map((a) => (
            <li key={a.id}><span className="t2-meta">{t(a.at)} · {a.status}{a.major ? " · major" : ""}</span> {a.headline}{a.note ? <span className="t2-meta"> · {a.note}</span> : null}</li>))}</ul>)}
      </section>

      <section className="t2-section">
        <h4>Markets ({data.instruments.length})</h4>
        <div className="t2-scroll"><table className="t2-table">
          <thead><tr><th>Market</th><th>Now</th><th>Lines (move needed)</th><th>Typical day</th><th>Last alert</th></tr></thead>
          <tbody>{data.instruments.map((i) => (
            <tr key={i.key}>
              <td><strong>{i.name}</strong><div className="t2-meta">{i.class_label}</div></td>
              <td>{i.paused ? <span title={i.paused}>Paused</span> : i.open ? "Open" : "Closed"}</td>
              <td>{i.windows.map((w) => `${W[w] ?? w} ${i.lines[w] != null ? `${Number(i.lines[w]).toFixed(2)}%` : "—"}`).join(" · ")}</td>
              <td>{i.typical != null ? `${i.typical.toFixed(2)}%` : "—"}</td>
              <td>{i.last ? `${i.last.pct > 0 ? "+" : ""}${i.last.pct.toFixed(1)}% (${W[i.last.window] ?? i.last.window})` : "—"}</td>
            </tr>))}</tbody>
        </table></div>
        <p className="t2-fine">Lines come from each market's own history while it was open (a move that size happens about one session in ten), never below the class minimum.</p>
      </section>

      <section className="t2-section">
        <h4>Decisions log</h4>
        <ul className="t2-plain">{data.log.slice(0, 15).map((l, i) => (
          <li key={i}><span className="t2-meta">{t(l.at)} · {l.what}</span> {l.asset ?? ""} {l.pct != null ? `${l.pct > 0 ? "+" : ""}${l.pct}%` : ""} {l.why ? `· ${l.why}` : ""}</li>))}</ul>
      </section>
      </>}
    </div>
  );
}
