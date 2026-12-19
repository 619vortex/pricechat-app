import { request } from "../../api/client";
import { useApi } from "../../api/useApi";

function ago(iso: string, now = Date.now()): string {
  const m = Math.max(0, Math.round((now - Date.parse(iso)) / 60_000));
  if (!Number.isFinite(m)) return "";
  if (m < 1) return "just now";
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  return h < 24 ? `${h}h ago` : `${Math.floor(h / 24)}d ago`;
}

/** The Terminal's front-page AI editor band (owner, 2026-11-30: "Show live editor activity and learning progress prominently in
 *  Terminal"). Live: what the editor just decided, released or read from a primary source. Progress: the shadow week, judged decisions,
 *  coverage, precision, speed, original stories and lessons, each against its target. Shadow: nothing here posts. */

export type EditorActivity = { at: string; kind: string; title: string; lane: string; why?: string | null; confidence?: number | null; id?: number | null;
  urgency?: string | null; draft_status?: string | null };
export type EditorLiveData = { mode: string; publish_switch: string; shadow_days: number; shadow_needed: number; model: string; waiting: number;
  today: { decided: number; would_publish: number; signals: number };
  progress: { judged: number; judged_target: number; coverage_pct: number | null; coverage_target: number; precision_pct: number | null; precision_target: number;
    speed_min: number | null; speed_target: number; originals: number; lessons_active: number; lessons_helping: number };
  activity: EditorActivity[];
  availability?: { pc: boolean; cloud: boolean; cloud_key: boolean; alert_open: boolean };
  usage?: { today: { pc: number; cloud: number; unanswered: number }; last_hour: { decided: number; seconds_pc: number | null; seconds_cloud: number | null };
    pending: { total: number; waiting_for_model: number; to_retry: number; oldest_min: number | null };
    cost: { spent_usd: number; cap_usd: number; decisions: number; per_decision_usd: number; left_usd: number; intel_today_usd: number | null; intel_cap_usd: number | null } };
  evaluation?: { started_at: string | null; up_since: string | null; outage_since: string | null; outage_why: string | null; resets: { at: string; why: string }[];
    reliable_for_min: number; reset_after_min: number };
  trend?: { verdict: string | null; why: string | null } };

const KIND: Record<string, { label: string; tone: string }> = {
  publish: { label: "Publish", tone: "ok" }, watch: { label: "Watch", tone: "cool" }, skip: { label: "Skip", tone: "mute" },
  release: { label: "Would post", tone: "hot" }, signal: { label: "Signal", tone: "amber" },
};
const LANE: Record<string, string> = { filing: "SEC filing", exchange: "Exchange", market: "Market move", anomaly: "Anomaly", record: "Record",
  cross: "Cross-asset", lead: "Lead", news: "News" };
const MODEL: Record<string, string> = { pc: "Deciding on your PC", cloud: "Deciding in the cloud", none: "No model: waiting for your PC" };

function Bar({ label, value, target, unit = "%", lowerIsBetter = false, shown }: { label: string; value: number | null; target: number; unit?: string;
  lowerIsBetter?: boolean; shown?: string }) {
  const ratio = value == null ? 0 : lowerIsBetter ? (value <= 0 ? 1 : Math.min(1, target / value)) : Math.min(1, value / target);
  const met = value != null && (lowerIsBetter ? value <= target : value >= target);
  return (
    <div className="ed-bar" title={`Target ${lowerIsBetter ? "≤" : "≥"} ${target}${unit}`}>
      <div className="ed-bar-top"><span>{label}</span><strong className={met ? "met" : ""}>{shown ?? (value == null ? "—" : `${value}${unit}`)}</strong></div>
      <div className="ed-track"><div className={`ed-fill ${met ? "met" : ""}`} style={{ width: `${Math.round(ratio * 100)}%` }} /></div>
      <span className="ed-target">target {lowerIsBetter ? "≤" : "≥"} {target}{unit}</span>
    </div>
  );
}

export function EditorLive({ onOpen }: { onOpen?: () => void }) {
  const { data, failure } = useApi(() => request<EditorLiveData>("/terminal/editor/live"), 20_000);
  if (!data) return failure ? null : <section className="ed-live loading" aria-label="AI editor"><span className="t2-dot" /> AI editor…</section>;
  if (data.mode === "off" || !data.progress || !Array.isArray(data.activity)) return null;
  const p = data.progress;
  const shadowPct = Math.min(100, Math.round((100 * data.shadow_days) / data.shadow_needed));
  const ev = data.evaluation;
  const u = data.usage;
  const av = data.availability;
  const usd = (v: number | null | undefined) => (v == null ? "—" : `$${v.toFixed(2)}`);
  const evalText = !ev ? null : ev.started_at ? `Evaluation since ${ev.started_at.slice(5, 16).replace("T", " ")} UTC (reliable operation)`
    : ev.outage_since ? `Evaluation paused: ${ev.outage_why ?? "outage"} since ${ago(ev.outage_since)}; it restarts after ${ev.reliable_for_min} min of reliable operation`
    : `Evaluation starts after ${ev.reliable_for_min} min of reliable operation${ev.up_since ? ` (running ${ago(ev.up_since).replace(" ago", "")})` : ""}`;
  return (
    <section className="ed-live" aria-label="AI editor" data-testid="editor-live">
      <header className="ed-head">
        <span className="ed-title"><span className={`ed-pip m-${data.model}`} />AI Editor</span>
        <span className="ed-badge">{ev && !ev.started_at ? "SHADOW · evaluation not started" : `SHADOW · day ${Math.min(data.shadow_needed, Math.floor(data.shadow_days) + 1)} of ${data.shadow_needed}`}</span>
        <span className="t2-meta">{MODEL[data.model] ?? data.model}{data.waiting ? ` · ${data.waiting} waiting` : ""}</span>
        <span className="t2-grow" />
        <span className="t2-meta">Today: {data.today.decided} decided · {data.today.would_publish} would post · {data.today.signals} signals</span>
        {onOpen && <button className="t2-btn sm" onClick={onOpen}>Full record</button>}
      </header>
      <div className="ed-shadow" title="Publishing stays off until the shadow week is over and you approve it">
        <div className="ed-track"><div className="ed-fill shadow" style={{ width: `${shadowPct}%` }} /></div>
        <span className="t2-meta">{evalText ? `${evalText} · ` : ""}Never posts: publishing switch {data.publish_switch === "off" ? "off" : data.publish_switch}, X untouched</span>
      </div>
      {av && !av.pc && !av.cloud && (
        <div className="t2-alert bad ed-down" role="alert">
          <strong>No AI model available</strong>
          <span>Your PC is offline and {av.cloud_key ? "today's $1 cloud budget is used up" : "there is no cloud fallback key"}. Stories wait and none are lost (up to 24 h).
            {av.cloud_key ? "" : " Add the \"Terminal AI editor\" key in Admin › Settings › API keys."}{av.alert_open ? " You were alerted on Telegram." : ""}</span>
        </div>)}
      {u && (
        <div className="ed-health" aria-label="AI availability and usage">
          <div><span className="ed-k">Models</span><strong>PC {av?.pc ? "online" : "offline"} · cloud {av?.cloud ? "ready" : av?.cloud_key ? "budget used" : "no key"}</strong></div>
          <div><span className="ed-k">Pending</span><strong>{u.pending.total}</strong><span className="t2-meta">{u.pending.to_retry ? `${u.pending.to_retry} to retry` : "none to retry"}{u.pending.oldest_min != null ? ` · oldest ${u.pending.oldest_min} min` : ""}</span></div>
          <div><span className="ed-k">Speed (last hour)</span><strong>{u.last_hour.decided} decided</strong><span className="t2-meta">PC {u.last_hour.seconds_pc ?? "—"} s · cloud {u.last_hour.seconds_cloud ?? "—"} s</span></div>
          <div><span className="ed-k">Today</span><strong>{u.today.pc} PC · {u.today.cloud} cloud</strong><span className="t2-meta">{u.today.unanswered} unanswered (asked again)</span></div>
          <div><span className="ed-k">Cloud cost today</span><strong>{usd(u.cost.spent_usd)} of {usd(u.cost.cap_usd)}</strong><span className="t2-meta">~{usd(u.cost.per_decision_usd).replace(".00", "")} a decision{u.cost.intel_cap_usd != null ? ` · all AI ${usd(u.cost.intel_today_usd)} of ${usd(u.cost.intel_cap_usd)}` : ""}</span></div>
        </div>)}
      <div className="ed-grid">
        <div className="ed-progress" aria-label="Learning progress">
          <Bar label="Judged decisions" value={p.judged} target={p.judged_target} unit="" />
          <Bar label="Watcher.Guru coverage" value={p.coverage_pct} target={p.coverage_target} />
          <Bar label="Publish calls that mattered" value={p.precision_pct} target={p.precision_target} />
          <Bar label="Confirmation → release" value={p.speed_min} target={p.speed_target} unit=" min" lowerIsBetter />
          <div className="ed-mini">
            <span><strong>{p.originals}</strong> stories we had first</span>
            <span><strong>{p.lessons_active}</strong> lessons in use{p.lessons_active ? ` · ${p.lessons_helping} proven` : ""}</span>
            {data.trend?.verdict && <span title={data.trend.why ?? ""}>Day by day: <strong className="ed-trend">{data.trend.verdict}</strong></span>}
          </div>
        </div>
        <ol className="ed-feed" aria-label="Live editor activity">
          {data.activity.length === 0 ? <li className="t2-meta">Nothing yet: decisions appear here the moment the editor makes them.</li> :
            data.activity.slice(0, 8).map((a, i) => {
              const k = KIND[a.kind] ?? { label: a.kind, tone: "mute" };
              return (
                <li key={`${a.kind}-${a.id ?? i}-${a.at}`} className={`ed-item t-${k.tone}`}>
                  <span className="ed-kind">{k.label}</span>
                  <span className="ed-body">
                    <span className="ed-line">{a.title}</span>
                    <span className="t2-meta">{ago(a.at)} · {LANE[a.lane] ?? a.lane}{a.urgency === "breaking" ? " · breaking" : ""}
                      {a.confidence != null ? ` · ${Math.round(a.confidence * 100)}% sure` : ""}{a.why ? ` · ${a.why}` : ""}</span>
                  </span>
                </li>
              );
            })}
        </ol>
      </div>
    </section>
  );
}
