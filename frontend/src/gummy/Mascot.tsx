/** GUMMY (inline SVG, no image files) and his heart monitor. His mood comes from real DEX trades in the last hour. */
import type { Mood } from "./types";

const LOOK: Record<Mood, string> = {
  asleep: "asleep on the hospital bed, snoring little Zs",
  stirring: "one eye open, squinting at the heart monitor",
  awake: "sitting up on the bed, eyes open, smiling",
  partying: "bouncing in a party hat, surrounded by confetti",
};

const BAKED_LOOK: Record<Mood, string> = {
  asleep: "asleep on the couch, snoring little Zs",
  stirring: "one eye half open, not getting up",
  awake: "awake, eyelids at half mast, unimpressed",
  partying: "awake in a party hat he didn't ask for",
};

export function mascotLabel(mood: Mood | null, who: "gummy" | "baked" = "gummy"): string {
  if (who === "baked") return mood ? `BAKED the gummy bear, ${BAKED_LOOK[mood]}.` : "BAKED the gummy bear, asleep while nobody looks for the remote.";
  return mood ? `GUMMY the gummy bear, ${LOOK[mood]}.` : "GUMMY the gummy bear, asleep while the monitor looks for a signal.";
}

function Face({ mood }: { mood: Mood }) {
  const ink = "#2b2b2b";
  switch (mood) {
    case "asleep":
      return (
        <g fill="none" stroke={ink} strokeWidth="4" strokeLinecap="round">
          <path d="M74 68q8 6 16 0M110 68q8 6 16 0" />
          <path d="M94 92q6 4 12 0" strokeWidth="3" />
        </g>
      );
    case "stirring":
      return (
        <g>
          <path d="M74 68q8 6 16 0" fill="none" stroke={ink} strokeWidth="4" strokeLinecap="round" />
          <circle cx="118" cy="67" r="7" fill={ink} />
          <circle cx="120.5" cy="64.5" r="2.4" fill="#fff" />
          <path d="M112 56l14-4" stroke={ink} strokeWidth="3" strokeLinecap="round" />
          <ellipse cx="100" cy="94" rx="4" ry="5" fill={ink} />
        </g>
      );
    case "awake":
      return (
        <g>
          <circle cx="82" cy="68" r="7" fill={ink} />
          <circle cx="118" cy="68" r="7" fill={ink} />
          <circle cx="84.5" cy="65.5" r="2.4" fill="#fff" />
          <circle cx="120.5" cy="65.5" r="2.4" fill="#fff" />
          <path d="M88 89q12 10 24 0" fill="none" stroke={ink} strokeWidth="4" strokeLinecap="round" />
        </g>
      );
    default:
      return (
        <g>
          <circle cx="82" cy="66" r="10" fill={ink} />
          <circle cx="118" cy="66" r="10" fill={ink} />
          <path d="M85 60l1.6 3.4 3.4 1.6-3.4 1.6L85 70l-1.6-3.4L80 65l3.4-1.6zM121 60l1.6 3.4 3.4 1.6-3.4 1.6L121 70l-1.6-3.4L116 65l3.4-1.6z" fill="#fff" />
          <path d="M80 86q20 26 40 0z" fill={ink} />
          <path d="M90 99q10 6 20 0" fill="#ff7aa8" />
          <g fill="#ff7aa8" opacity="0.7"><ellipse cx="68" cy="86" rx="8" ry="5" /><ellipse cx="132" cy="86" rx="8" ry="5" /></g>
        </g>
      );
  }
}

export function Mascot({ mood, who = "gummy" }: { mood: Mood | null; who?: "gummy" | "baked" }) {
  const m = mood ?? "asleep";
  return (
    <div className={`gm-mascot gm-mascot--${m}${who === "baked" ? " gm-mascot--baked" : ""}`} data-testid="gm-mascot">
      {m === "partying" && (
        <div className="gm-confetti" aria-hidden>
          {Array.from({ length: 16 }, (_, i) => (
            <i key={i} style={{ left: `${(i * 37) % 100}%`, animationDelay: `${(i % 6) * 0.35}s`,
              ["--gm-c" as string]: `var(--gm-candy-${i % 5})`, ["--gm-y" as string]: `${(i * 53) % 90}%` }} />
          ))}
        </div>
      )}
      {m === "asleep" && <div className="gm-zzz" aria-hidden><span>z</span><span>z</span><span>Z</span></div>}
      <svg viewBox="0 0 200 230" role="img" aria-label={mascotLabel(mood, who)} className="gm-mascot__svg">
        {/* the IV pole: GUMMY is still in the ward, whatever his mood */}
        {who === "baked" && (
          <g aria-hidden>
            <rect x="6" y="120" width="188" height="86" rx="22" fill="#6b4a3a" />
            <rect x="0" y="150" width="34" height="70" rx="14" fill="#7d5845" />
            <rect x="166" y="150" width="34" height="70" rx="14" fill="#7d5845" />
            <rect x="14" y="192" width="172" height="28" rx="10" fill="#8f6650" />
          </g>
        )}
        {who === "gummy" && <g className="gm-mascot__iv" aria-hidden>
          <path d="M184 18v204M172 222h24M170 18h28" stroke="#5a5a5a" strokeWidth="4" strokeLinecap="round" />
          <rect x="174" y="22" width="20" height="30" rx="5" fill="#e9fbff" stroke="#5a5a5a" strokeWidth="2" />
          <rect x="176" y="34" width="16" height="16" rx="3" className="gm-mascot__ivfluid" />
          <path d="M184 52c0 40-14 60-30 76" fill="none" stroke="#7fb6c4" strokeWidth="2.5" />
        </g>}
        <g className="gm-mascot__bear">
          <circle cx="60" cy="38" r="19" className="gm-bear" />
          <circle cx="140" cy="38" r="19" className="gm-bear" />
          <circle cx="60" cy="38" r="9" className="gm-bear-deep" />
          <circle cx="140" cy="38" r="9" className="gm-bear-deep" />
          <ellipse cx="100" cy="150" rx="54" ry="58" className="gm-bear" />
          <ellipse cx="46" cy="132" rx="16" ry="28" transform="rotate(24 46 132)" className="gm-bear" />
          <ellipse cx="154" cy="132" rx="16" ry="28" transform="rotate(-24 154 132)" className="gm-bear" />
          <ellipse cx="72" cy="206" rx="24" ry="17" className="gm-bear" />
          <ellipse cx="128" cy="206" rx="24" ry="17" className="gm-bear" />
          <ellipse cx="100" cy="74" rx="50" ry="44" className="gm-bear" />
          <ellipse cx="100" cy="88" rx="22" ry="15" className="gm-bear-deep" opacity="0.55" />
          <ellipse cx="100" cy="155" rx="32" ry="36" className="gm-bear-deep" opacity="0.35" />
          <ellipse cx="78" cy="50" rx="13" ry="7" transform="rotate(-25 78 50)" fill="#fff" opacity="0.45" />
          <ellipse cx="74" cy="122" rx="8" ry="16" transform="rotate(18 74 122)" fill="#fff" opacity="0.35" />
          <ellipse cx="100" cy="80" rx="7" ry="5" fill="#2b2b2b" />
          <Face mood={m} />
          {who === "baked" && (m === "awake" || m === "partying") && (
            <g className="gm-bear" aria-hidden>
              <rect x="70" y="54" width="24" height="11" rx="5" /><rect x="106" y="54" width="24" height="11" rx="5" />
            </g>
          )}
          {m === "asleep" && <path d="M50 30q50-26 100 0l-6 12q-44-20-88 0z" fill="#9ad4e6" opacity="0.85" aria-hidden />}
          {m === "partying" && <path d="M84 34l16-38 16 38z" fill="#ffd93b" stroke="#b8860b" strokeWidth="2" strokeLinejoin="round" aria-hidden />}
          {m === "partying" && <circle cx="100" cy="-6" r="6" fill="#ff4f9a" aria-hidden />}
        </g>
      </svg>
    </div>
  );
}

/** Heart rate on the monitor: follows real trades in the last hour. null = no signal (flat line). */
export function bpmFor(trades1h: number | null | undefined): number | null {
  if (trades1h == null) return null;
  return Math.min(170, Math.round(42 + Math.max(0, trades1h) * 3));
}

const BEAT = 100;
function beatPath(beats: number, amp: number): string {
  const y = (d: number) => (40 + d * amp).toFixed(1);
  let d = "M0 40";
  for (let i = 0; i < beats; i++) {
    const x = i * BEAT;
    d += ` L${x + 28} 40 Q${x + 33} ${y(-7)} ${x + 38} 40 L${x + 44} 40 L${x + 47} ${y(8)} L${x + 51} ${y(-32)} L${x + 55} ${y(22)} L${x + 59} 40 L${x + 70} 40 Q${x + 78} ${y(-12)} ${x + 86} 40 L${x + BEAT} 40`;
  }
  return d;
}

const AMP: Record<Mood, number> = { asleep: 0.45, stirring: 0.65, awake: 0.85, partying: 1 };

export function Ecg({ trades1h, mood }: { trades1h: number | null | undefined; mood: Mood | null }) {
  const bpm = bpmFor(trades1h);
  const flat = bpm === null;
  return (
    <div className={`gm-ecg${flat ? " is-flat" : ""}`} style={{ ["--gm-beat" as string]: flat ? "1s" : `${(60 / bpm).toFixed(3)}s` }}>
      <svg viewBox="0 0 400 80" preserveAspectRatio="none" aria-hidden className="gm-ecg__svg">
        <defs>
          <pattern id="gm-grid" width="20" height="20" patternUnits="userSpaceOnUse">
            <path d="M20 0H0V20" fill="none" stroke="#0f5a2a" strokeWidth="1" />
          </pattern>
        </defs>
        <rect width="400" height="80" fill="url(#gm-grid)" />
        {flat ? <path d="M0 40H400" className="gm-ecg__line" /> : (
          <g className="gm-ecg__scroll"><path d={beatPath(6, AMP[mood ?? "asleep"])} className="gm-ecg__line" /></g>
        )}
      </svg>
      <div className="gm-ecg__readout">
        {flat ? <span className="gm-ecg__beep">NO SIGNAL</span> : <span><span className="gm-ecg__heart" aria-hidden>♥</span> {bpm} bpm</span>}
      </div>
    </div>
  );
}
