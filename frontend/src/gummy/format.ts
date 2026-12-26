/** Number formatting and GUMMY's lines. The quips are about activity only: never price direction, holding or advice. */
import type { Mood } from "./types";

/** $0.0001878, $0.04213, $1.23, $1,234.56: tiny prices keep four significant digits, never scientific notation. */
export function fmtPrice(p: number): string {
  if (!Number.isFinite(p)) return "";
  if (p >= 1) return `$${p.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  if (p <= 0) return "$0";
  const decimals = Math.min(20, Math.max(2, -Math.floor(Math.log10(p)) + 3));
  return `$${p.toFixed(decimals).replace(/(\.\d*?[1-9])0+$/, "$1")}`;
}

const COMPACT = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });
/** $148.9K, $2.1K, $512 */
export function fmtUsd(v: number): string {
  return v < 1000 ? `$${Math.round(v).toLocaleString("en-US")}` : `$${COMPACT.format(v)}`;
}

export function fmtPct(v: number): string {
  return `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(Math.abs(v) < 10 ? 2 : 1)}%`;
}

export function fmtCount(v: number): string {
  return v.toLocaleString("en-US");
}

export function hhmm(iso: string | number): string {
  const d = typeof iso === "number" ? new Date(iso * 1000) : new Date(iso);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

/** `{n}` = real trades in the last hour. Lines without {n} are used when that number isn't known. */
export const QUIPS: Record<Mood, string[]> = {
  asleep: [
    "{n} trades in an hour. I've seen livelier jelly.",
    "Zzz… wake me when somebody clicks something.",
    "The monitor says I'm alive. Barely. Like a Monday.",
  ],
  stirring: [
    "{n} trades this hour. One eye open. The other one is negotiating.",
    "Something moved. Was it a trade or my stomach?",
    "I'm not awake. I'm just resting my eye.",
  ],
  awake: [
    "{n} trades in an hour! I'm sitting up. Nurse, my slippers.",
    "Vitals normal. Mood: suspiciously chewy.",
    "Fully conscious and slightly sticky. Hello, ward.",
  ],
  partying: [
    "{n} trades in an hour?! Somebody fetch the confetti. Oh, it's already here.",
    "The heart monitor is doing the macarena.",
    "Too much excitement for one gummy. Somebody adjust my IV.",
  ],
};

/** BAKED's lines: the same rules (activity only, never price direction, holding or advice). */
export const BAKED_QUIPS: Record<Mood, string[]> = {
  asleep: [
    "{n} trades in an hour. Finally, some peace.",
    "Do not disturb. I'm at a very delicate stage of doing nothing.",
    "I'd get up, but the couch and I have an agreement.",
  ],
  stirring: [
    "{n} trades this hour. Keep it down, some of us are horizontal.",
    "Something happened. I'm choosing not to investigate.",
    "One eye open. That's my cardio.",
  ],
  awake: [
    "{n} trades in an hour. I'm sitting up, and I'd like that noted.",
    "Fully awake. Emotionally, still on the couch.",
    "GUMMY would be panicking by now. I'm having a biscuit.",
  ],
  partying: [
    "{n} trades in an hour. Somebody put this hat on me and nobody will say who.",
    "There's confetti on the couch. This is how feuds start.",
    "Everyone's excited. I'm chilled at a higher volume.",
  ],
};

export const BAKED_NO_SIGNAL_QUIP = "No signal. Somebody's sitting on the remote. It's me. I'm not moving.";

export const NO_SIGNAL_QUIP = "The monitor lost signal. GUMMY is fine (probably). The nurses are jiggling the cable.";

/** One line for the mood; changes every few minutes so the page doesn't feel stuck. */
export function quipFor(mood: Mood, trades1h: number | null | undefined, now = Date.now(), quips = QUIPS): string {
  const lines = quips[mood].filter((l) => trades1h != null || !l.includes("{n}"));
  const line = lines[Math.floor(now / 180_000) % lines.length];
  const n = trades1h ?? 0;
  return line.replace("{n} trades", `${n} trade${n === 1 ? "" : "s"}`);
}
