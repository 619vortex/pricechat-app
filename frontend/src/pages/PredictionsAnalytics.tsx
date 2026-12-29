import { useEffect, useState } from "react";
import { request } from "../api/client";
import { useApi } from "../api/useApi";
import { ApiErrorBanner, Card, Loading } from "../components/ui";

/** Admin › Predictions › Analytics (2026-11-29): daily unique and returning players, participation by asset and platform,
 *  Telegram-to-Passport conversions, voting activity and retention. Read-only (GET /api/predictions/analytics). */

type Day = { day: string; players: number; new: number; returning: number; votes: number; changes: number; telegram: number; web: number };
type Analytics = {
  window: { start: string; end: string; days: number };
  totals: { players: number; votes: number; new: number; returning_players: number; today: Day | null };
  daily: Day[];
  by_asset: { asset: string; votes: number; players: number; telegram: number; web: number }[];
  by_platform: { platform: string; votes: number; players: number }[];
  conversions: { telegram_players: number; linked: number; rate: number | null; daily: { day: string; linked: number }[] };
  retention: { cohort: string; size: number; d1: number | null; week: number | null; week_partial: number | null; active_last_7: number | null;
    d30?: number | null; d30_partial?: number | null }[];
  retention_summary?: { d1: number | null; d7: number | null; d30: number | null };
  definitions: string;
};

const pct = (v: number | null) => (v == null ? "—" : `${Math.round(v * 100)}%`);
const short = (d: string) => d.slice(5);

/** Stacked daily bars: one bar per day, segments bottom-up in the order given. Native tooltips per segment; a table sits below. */
function DayBars({ rows, series, label }: { rows: Day[]; series: { key: keyof Day; name: string; color: string; opacity?: number }[]; label: string }) {
  const W = 640, H = 150, pad = { l: 28, r: 6, t: 8, b: 20 };
  const max = Math.max(1, ...rows.map((r) => series.reduce((s, x) => s + Number(r[x.key]), 0)));
  const bw = (W - pad.l - pad.r) / Math.max(1, rows.length);
  const y = (v: number) => (H - pad.b) - (v / max) * (H - pad.t - pad.b);
  const ticks = [0, Math.ceil(max / 2), max];
  return (
    <figure style={{ margin: 0 }}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label} style={{ width: "100%", height: "auto", display: "block" }}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={pad.l} x2={W - pad.r} y1={y(t)} y2={y(t)} stroke="var(--border)" strokeWidth={t === 0 ? 1 : 0.5} />
            <text x={pad.l - 4} y={y(t) + 3} textAnchor="end" fontSize="9" fill="var(--muted)">{t}</text>
          </g>
        ))}
        {rows.map((r, i) => {
          let acc = 0;
          const x = pad.l + i * bw + Math.min(2, bw * 0.15);
          const w = Math.max(1, bw - 2 * Math.min(2, bw * 0.15));
          return (
            <g key={r.day}>
              {series.map((s) => {
                const v = Number(r[s.key]);
                if (!v) return null;
                const top = y(acc + v), bottom = y(acc);
                acc += v;
                return (
                  <rect key={String(s.key)} x={x} y={top} width={w} height={Math.max(0, bottom - top - 1)} rx={2} fill={s.color} fillOpacity={s.opacity ?? 1}>
                    <title>{`${r.day} · ${s.name}: ${v}`}</title>
                  </rect>
                );
              })}
              {(i % Math.ceil(rows.length / 8) === 0 || i === rows.length - 1) && (
                <text x={x + w / 2} y={H - 6} textAnchor="middle" fontSize="9" fill="var(--muted)">{short(r.day)}</text>
              )}
            </g>
          );
        })}
      </svg>
      <figcaption className="small muted" style={{ display: "flex", gap: 14, flexWrap: "wrap" }}>
        {series.map((s) => (
          <span key={String(s.key)}><span style={{ display: "inline-block", width: 10, height: 10, borderRadius: 2, background: s.color, opacity: s.opacity ?? 1, marginRight: 4, verticalAlign: "middle" }} />{s.name}</span>
        ))}
      </figcaption>
    </figure>
  );
}

function Tile({ label, value, sub }: { label: string; value: string | number; sub?: string }) {
  return (
    <div style={{ border: "1px solid var(--border)", borderRadius: 8, padding: "10px 12px", minWidth: 150, flex: "1 1 150px" }}>
      <div className="small muted">{label}</div>
      <div style={{ fontSize: 24, fontWeight: 600, margin: "2px 0" }}>{value}</div>
      {sub && <div className="small muted">{sub}</div>}
    </div>
  );
}

export function PredictionsAnalytics() {
  const [days, setDays] = useState(30);
  const { data, failure, loading, reload } = useApi(() => request<Analytics>(`/predictions/analytics?days=${days}`), 60_000);
  useEffect(() => { void reload(); }, [days]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <Card title="Analytics" actions={
      <select aria-label="Window" value={days} onChange={(e) => setDays(Number(e.target.value))}>
        {[14, 30, 90].map((d) => <option key={d} value={d}>Last {d} days</option>)}
      </select>}>
      {!data ? (loading ? <Loading /> : <ApiErrorBanner error={failure} />) : (
        <div className="stack">
          <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
            <Tile label="Players" value={data.totals.players} sub={`${data.totals.returning_players} played on more than one day`} />
            <Tile label="Today" value={data.totals.today?.players ?? 0} sub={`${data.totals.today?.new ?? 0} new · ${data.totals.today?.returning ?? 0} returning`} />
            <Tile label="Votes" value={data.totals.votes} sub={data.by_platform.map((p) => `${p.platform} ${p.votes}`).join(" · ") || "none yet"} />
            <Tile label="Telegram → Passport" value={pct(data.conversions.rate)} sub={`${data.conversions.linked} of ${data.conversions.telegram_players} Telegram players linked`} />
          </div>

          <div>
            <div className="small" style={{ fontWeight: 600, marginBottom: 4 }}>Daily unique players</div>
            <DayBars rows={data.daily} label="Daily unique players, returning and new" series={[
              { key: "returning", name: "Returning", color: "var(--accent)" },
              { key: "new", name: "New", color: "var(--accent)", opacity: 0.45 },
            ]} />
          </div>

          <div>
            <div className="small" style={{ fontWeight: 600, marginBottom: 4 }}>Votes per day, by platform</div>
            <DayBars rows={data.daily} label="Votes per day by platform" series={[
              { key: "telegram", name: "Telegram", color: "var(--info)" },
              { key: "web", name: "Website", color: "var(--info)", opacity: 0.45 },
            ]} />
          </div>

          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))", gap: 16 }}>
            <div>
              <div className="small" style={{ fontWeight: 600, marginBottom: 4 }}>Participation by asset</div>
              <table className="small" style={{ width: "100%" }}>
                <thead><tr><th style={{ textAlign: "left" }}>Asset</th><th>Players</th><th>Votes</th><th>Telegram</th><th>Website</th></tr></thead>
                <tbody>{data.by_asset.length === 0 ? <tr><td colSpan={5} className="muted">No votes in this window.</td></tr> :
                  data.by_asset.map((a) => <tr key={a.asset}><td>{a.asset}</td><td align="right">{a.players}</td><td align="right">{a.votes}</td><td align="right">{a.telegram}</td><td align="right">{a.web}</td></tr>)}</tbody>
              </table>
            </div>
            <div>
              <div className="small" style={{ fontWeight: 600, marginBottom: 4 }}>Participation by platform</div>
              <table className="small" style={{ width: "100%" }}>
                <thead><tr><th style={{ textAlign: "left" }}>Platform</th><th>Players</th><th>Votes</th></tr></thead>
                <tbody>{data.by_platform.length === 0 ? <tr><td colSpan={3} className="muted">No votes in this window.</td></tr> :
                  data.by_platform.map((p) => <tr key={p.platform}><td>{p.platform === "web" ? "Website" : "Telegram"}</td><td align="right">{p.players}</td><td align="right">{p.votes}</td></tr>)}</tbody>
              </table>
              <div className="small muted" style={{ marginTop: 6 }}>Passports linked from Telegram in this window: {data.conversions.daily.reduce((s, d) => s + d.linked, 0)}</div>
            </div>
          </div>

          <div>
            <div className="small" style={{ fontWeight: 600, marginBottom: 4 }}>Retention by first day played</div>
            {data.retention_summary && (
              <div className="small" style={{ marginBottom: 6 }}>
                All new players: back next day {pct(data.retention_summary.d1)} · within 7 days {pct(data.retention_summary.d7)} · within 30 days {pct(data.retention_summary.d30)}
              </div>
            )}
            <table className="small" style={{ width: "100%" }}>
              <thead><tr><th style={{ textAlign: "left" }}>First day</th><th>Players</th><th>Back next day</th><th>Back within 7 days</th><th>Back within 30 days</th><th>Active in the last 7 days</th></tr></thead>
              <tbody>{data.retention.filter((r) => r.size > 0).length === 0 ? <tr><td colSpan={6} className="muted">No new players in this window.</td></tr> :
                data.retention.filter((r) => r.size > 0).reverse().map((r) => (
                  <tr key={r.cohort}><td>{r.cohort}</td><td align="right">{r.size}</td><td align="right">{pct(r.d1)}</td>
                    <td align="right">{r.week != null ? pct(r.week) : r.week_partial != null ? `${pct(r.week_partial)} so far` : "—"}</td>
                    <td align="right">{r.d30 != null ? pct(r.d30) : r.d30_partial != null ? `${pct(r.d30_partial)} so far` : "—"}</td>
                    <td align="right">{pct(r.active_last_7)}</td></tr>))}</tbody>
            </table>
          </div>

          <details>
            <summary className="small">Daily table and definitions</summary>
            <table className="small" style={{ width: "100%" }}>
              <thead><tr><th style={{ textAlign: "left" }}>Day</th><th>Players</th><th>New</th><th>Returning</th><th>Votes</th><th>Changed calls</th><th>Telegram</th><th>Website</th></tr></thead>
              <tbody>{[...data.daily].reverse().map((d) => <tr key={d.day}><td>{d.day}</td><td align="right">{d.players}</td><td align="right">{d.new}</td><td align="right">{d.returning}</td><td align="right">{d.votes}</td><td align="right">{d.changes}</td><td align="right">{d.telegram}</td><td align="right">{d.web}</td></tr>)}</tbody>
            </table>
            <pre className="small muted" style={{ whiteSpace: "pre-wrap" }}>{data.definitions}</pre>
          </details>
        </div>
      )}
    </Card>
  );
}
