import { request } from "../../api/client";
import { useApi } from "../../api/useApi";
import { relativeTime } from "../../components/ui";

/** Is the Terminal running (owner, 2026-12-02): PC uptime, the model on it, the last publication and the next scheduled one. */
export type OpsData = {
  pc: { set_up: boolean; online: boolean; last_seen_at: string | null; boot_at: string | null; uptime_s: number | null; model: boolean; ollama_restarts: number; version: string };
  last: { telegram: { at: string; headline: string; url: string | null } | null; x: { at: string; headline: string } | null };
  next: { at: string | null; dubai: string | null; open: string | null; stopped: string | null };
};

export function span(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const d = Math.floor(m / 1440);
  const h = Math.floor((m % 1440) / 60);
  return d ? `${d}d ${h}h` : h ? `${h}h ${m % 60}m` : `${m}m`;
}
const dubai = (iso: string) => new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Dubai" });

export function OpsStrip() {
  const { data } = useApi(() => request<OpsData>("/terminal/ops"), 30_000);
  if (!data?.pc || !data.last || !data.next) return null;
  const { pc, last, next } = data;
  const tg = last.telegram;
  const newest = [tg && { ...tg, on: "Telegram" }, last.x && { ...last.x, on: "X" }].filter((p) => !!p).sort((a, b) => Date.parse(b.at) - Date.parse(a.at))[0];
  const inMin = next.at ? Math.max(0, Math.round((Date.parse(next.at) - Date.now()) / 60_000)) : null;
  return (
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
        <strong className={next.stopped ? "bad" : ""}>{next.stopped ? `Stopped: ${next.stopped}` : next.at && inMin != null ? `${next.dubai} Dubai, in ${span(inMin * 60)}` : "—"}</strong>
        <span className="t2-meta">{next.open ? `${next.open} slot still open` : next.stopped ? "" : "scheduled slot; breaking news any time"}</span></div>
    </div>
  );
}
