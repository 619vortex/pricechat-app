import { request } from "../../api/client";
import { useApi } from "../../api/useApi";
import { relativeTime } from "../../components/ui";

/** Is the Terminal running (owner, 2026-12-02): PC uptime, the model on it, the last publication and the next scheduled one. */
export type OpsData = {
  pc: { set_up: boolean; online: boolean; last_seen_at: string | null; boot_at: string | null; uptime_s: number | null; model: boolean; ollama_restarts: number; version: string };
  last: { telegram: { at: string; headline: string; url: string | null } | null; x: { at: string; headline: string } | null };
  next: { at: string | null; dubai: string | null; open: string | null; stopped: string | null; flow?: boolean };
  lanes?: Lane[];
};
/** One publishing lane's state, with its reason in plain words (owner, 2026-12-05). */
export type Lane = { name: string; state: "running" | "paused" | "failing" | "stopped" | "off" | "dry_run" | "preview"; why: string; today?: number; limit?: number;
  waiting?: number; spent_usd?: number; cap_usd?: number; last_check?: string | null };
const STATE_WORD: Record<Lane["state"], string> = { running: "Running", paused: "Paused", failing: "Failing", stopped: "Stopped", off: "Off", dry_run: "Dry run", preview: "Preview" };

function useOps() {
  return useApi(() => request<OpsData>("/terminal/ops"), 60_000); // a minute is plenty for health; actions reload the page itself
}

/** Every lane on one line each: state, reason, today against its limit, what waits for the owner. */
export function LaneBoard({ lanes }: { lanes?: Lane[] }) {
  const { data } = useOps();
  const rows = lanes ?? data?.lanes;
  if (!rows?.length) return null;
  return (
    <ul className="t2-lanes" aria-label="Publishing lanes" data-testid="lane-board">{rows.map((l) => (
      <li key={l.name} className={`t2-lane-row st-${l.state}`}>
        <span className="t2-lane-name">{l.name}</span>
        <span className="t2-lane-state"><span className="t2-pip" />{STATE_WORD[l.state] ?? l.state}</span>
        <span className="t2-lane-why" title={l.why}>{l.why}</span>
        <span className="t2-lane-num">
          {l.limit != null && <span title="News posts in the last 24 hours against the owner's daily limit">{l.today ?? 0}/{l.limit} today</span>}
          {l.cap_usd != null && <span title="X spend today (UTC) against the daily cap">${(l.spent_usd ?? 0).toFixed(2)} of ${l.cap_usd.toFixed(2)}</span>}
          {!!l.waiting && <span className="t2-lane-wait">{l.waiting} awaiting you</span>}
        </span>
      </li>))}</ul>
  );
}

export function span(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const d = Math.floor(m / 1440);
  const h = Math.floor((m % 1440) / 60);
  return d ? `${d}d ${h}h` : h ? `${h}h ${m % 60}m` : `${m}m`;
}
const dubai = (iso: string) => new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Dubai" });

export function OpsStrip() {
  const { data } = useOps();
  if (!data?.pc || !data.last || !data.next) return null;
  const { pc, last, next } = data;
  const tg = last.telegram;
  const newest = [tg && { ...tg, on: "Telegram" }, last.x && { ...last.x, on: "X" }].filter((p) => !!p).sort((a, b) => Date.parse(b.at) - Date.parse(a.at))[0];
  const inMin = next.at ? Math.max(0, Math.round((Date.parse(next.at) - Date.now()) / 60_000)) : null;
  return (
    <>
    <div className="ed-health ops" aria-label="Terminal operations" data-testid="ops-strip">
      <div><span className="ed-k">PC</span>
        <strong className={pc.online ? "" : "bad"}>{!pc.set_up ? "Not set up" : !pc.online ? "Offline" : pc.uptime_s != null ? `Up ${span(pc.uptime_s)}` : "Online"}</strong>
        <span className="t2-meta">{pc.online ? (pc.boot_at ? `started ${dubai(pc.boot_at)} Dubai` : "start time unknown") : pc.last_seen_at ? `last seen ${relativeTime(pc.last_seen_at)}` : ""}</span></div>
      <div><span className="ed-k">Local model</span>
        <strong className={pc.model ? "" : "bad"}>{pc.model ? "Available" : "Unavailable"}</strong>
        <span className="t2-meta">{pc.ollama_restarts ? `restarted ${pc.ollama_restarts}× by its watchdog` : pc.model ? "no recovery needed" : "its watchdog restarts it"}</span></div>
      <div title={newest?.headline}><span className="ed-k">Last publication</span>
        <strong>{newest ? `${newest.on}, ${relativeTime(newest.at)}` : "None yet"}</strong>
        <span className="t2-meta">{tg ? `Telegram ${dubai(tg.at)}` : "Telegram none"} · {last.x ? `X ${dubai(last.x.at)}` : "X none"} Dubai</span></div>
      <div><span className="ed-k">Next publication</span>
        <strong className={next.stopped ? "bad" : ""}>{next.stopped ? `Stopped: ${next.stopped}` : next.flow ? "When a story is ready" : next.at && inMin != null ? `${next.dubai} Dubai, in ${span(inMin * 60)}` : "—"}</strong>
        <span className="t2-meta">{next.open ? `${next.open} slot still open` : next.stopped ? "" : next.flow ? "flexible pacing, within the daily limit" : "scheduled slot; breaking news any time"}</span></div>
    </div>
    <LaneBoard lanes={data.lanes} />
    </>
  );
}
