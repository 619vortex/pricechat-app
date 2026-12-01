/**
 * pricechat.live/earn/gummy: GUMMY on life support (owner, 2026-12-01). One compact retro Windows 98 page: the mascot reacts to
 * real DEX trading, the token's live market figures from DEX Screener, a chart of our own price samples, the Kiwi Passport and the
 * Kiwi rank ladder. Verified data only: a figure that is null is not shown at all, and nothing is ever invented.
 */
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { useHead } from "../website/useHead";
import { WalletWin, useGummyWallet } from "./GummyWallet";
import { Ecg, Mascot } from "./Mascot";
import { NO_SIGNAL_QUIP, fmtCount, fmtPct, fmtPrice, fmtUsd, hhmm, quipFor } from "./format";
import { MOODS, type EarnGummyState, type GummyLife, type GummyMarket, type GummyWalletState, type Mood } from "./types";
import "./gummy.css";

export const POLL_MS = 30_000;

// --- data ---------------------------------------------------------------------------------------------------------

export interface EarnGummyLive {
  data: EarnGummyState | null;
  failed: boolean;
  syncedAt: number | null;
  paused: boolean;
}

/** Polls GET /api/earn/gummy every 30 s while the tab is visible. No fallback data of any kind: on failure the page says so. */
export function useEarnGummy(): EarnGummyLive {
  const [data, setData] = useState<EarnGummyState | null>(null);
  const [failed, setFailed] = useState(false);
  const [syncedAt, setSyncedAt] = useState<number | null>(null);
  const [paused, setPaused] = useState(() => typeof document !== "undefined" && document.visibilityState === "hidden");

  const load = useCallback(async () => {
    try {
      const r = await fetch("/api/earn/gummy", { headers: { Accept: "application/json" } });
      if (!r.ok) throw new Error(String(r.status));
      setData((await r.json()) as EarnGummyState);
      setSyncedAt(Date.now());
      setFailed(false);
    } catch {
      setFailed(true); // keep the last real reading (if any); the badge says the signal is lost
    }
  }, []);

  useEffect(() => {
    let timer = 0;
    const start = () => {
      window.clearInterval(timer);
      void load();
      timer = window.setInterval(() => void load(), POLL_MS);
    };
    const onVisibility = () => {
      if (document.visibilityState === "hidden") {
        window.clearInterval(timer);
        setPaused(true);
      } else {
        setPaused(false);
        start();
      }
    };
    if (document.visibilityState === "hidden") setPaused(true);
    else start();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [load]);

  return { data, failed, syncedAt, paused };
}

function useNow(ms: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), ms);
    return () => window.clearInterval(t);
  }, [ms]);
  return now;
}

// --- chrome -------------------------------------------------------------------------------------------------------

function Win({ id, title, icon, children }: { id: string; title: string; icon: string; children: ReactNode }) {
  return (
    <section className="gm-win" aria-labelledby={`${id}-t`}>
      <header className="gm-win__bar">
        <span className="gm-win__icon" aria-hidden>{icon}</span>
        <h2 id={`${id}-t`} className="gm-win__title">{title}</h2>
        <span className="gm-win__btns" aria-hidden><i>_</i><i>□</i><i>×</i></span>
      </header>
      <div className="gm-win__body">{children}</div>
    </section>
  );
}

function LiveBadge({ live, snapshotAt }: { live: EarnGummyLive; snapshotAt?: string }) {
  const now = useNow(1000);
  let text: string, cls: string;
  if (snapshotAt) { text = `SNAPSHOT ${snapshotAt}`; cls = "is-paused"; }
  else if (live.paused) { text = "PAUSED"; cls = "is-paused"; }
  else if (live.failed) { text = "SIGNAL LOST"; cls = "is-lost"; }
  else if (live.syncedAt) { text = `LIVE · ${Math.max(0, Math.round((now - live.syncedAt) / 1000))}s ago`; cls = "is-live"; }
  else { text = "CONNECTING"; cls = "is-paused"; }
  return <span className={`gm-live ${cls}`} data-testid="gm-live"><span className="gm-live__dot" aria-hidden />{text}</span>;
}

// --- sections -----------------------------------------------------------------------------------------------------

/** Preview-only mood switcher: a typical hour's trades for each mood, so the beat matches the mascot. */
const PREVIEW_BEAT: Record<Mood, number> = { asleep: 1, stirring: 6, awake: 20, partying: 55 };

const MOOD_LABEL: Record<Mood, string> = { asleep: "ASLEEP", stirring: "STIRRING", awake: "AWAKE", partying: "PARTYING" };

function LifeSupport({ mood, market, now, override }: { mood: Mood | null; market: GummyMarket | null; now: number; override?: boolean }) {
  const trades = market?.trades_1h;
  const quip = market && mood ? quipFor(mood, override ? null : trades, now) : NO_SIGNAL_QUIP;
  return (
    <Win id="gm-life" title="LIFE_SUPPORT.EXE" icon="🫀">
      <div className="gm-life">
        <div className="gm-life__bed"><Mascot mood={market ? mood : null} /></div>
        <blockquote className="gm-quip" aria-live="polite"><p>“{quip}”</p><cite>GUMMY, bed 404</cite></blockquote>
      </div>
      <div className="gm-monitor">
        <div className="gm-monitor__row">
          <span className="gm-monitor__label">PATIENT: GUMMY</span>
          {market && mood && <span className={`gm-moodbadge gm-moodbadge--${mood}`} data-testid="gm-mood">{MOOD_LABEL[mood]}</span>}
        </div>
        <Ecg trades1h={!market ? null : override && mood ? PREVIEW_BEAT[mood] : trades} mood={market ? mood : null} />
        {market && trades != null && !override && (
          <p className="gm-monitor__note">{fmtCount(trades)} real DEX trade{trades === 1 ? "" : "s"} in the last hour. Fewer trades, deeper sleep.</p>
        )}
      </div>
    </Win>
  );
}

function Tile({ label, value, className = "", testId }: { label: string; value: string; className?: string; testId?: string }) {
  return (
    <div className={`gm-tile ${className}`} data-testid={testId}>
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}

function MarketWin({ m, source, live, snapshotAt }: { m: GummyMarket; source: EarnGummyState["source"]; live: EarnGummyLive; snapshotAt?: string }) {
  const ch = m.change_24h_pct;
  const sides = m.buys_24h != null && m.sells_24h != null ? { b: m.buys_24h, s: m.sells_24h } : null;
  const total = sides ? sides.b + sides.s : 0;
  return (
    <Win id="gm-market" title="MARKET.EXE" icon="📟">
      <dl className="gm-tiles">
        {m.price_usd != null && <Tile label="Price" value={fmtPrice(m.price_usd)} className="gm-tile--big" testId="gm-price" />}
        {ch != null && <Tile label="24h change" value={fmtPct(ch)} className={ch > 0 ? "is-up" : ch < 0 ? "is-down" : ""} testId="gm-change" />}
        {m.market_cap_usd != null && <Tile label="Market cap" value={fmtUsd(m.market_cap_usd)} testId="gm-mcap" />}
        {m.liquidity_usd != null && <Tile label="DEX liquidity" value={fmtUsd(m.liquidity_usd)} testId="gm-liq" />}
        {m.volume_24h_usd != null && <Tile label="24h volume" value={fmtUsd(m.volume_24h_usd)} testId="gm-vol" />}
        {m.holders != null && <Tile label="Holders" value={fmtCount(m.holders)} testId="gm-holders" />}
      </dl>
      {sides && (
        <div className="gm-sides" data-testid="gm-sides">
          <div className="gm-sides__labels"><span>Buys 24h <b>{fmtCount(sides.b)}</b></span><span><b>{fmtCount(sides.s)}</b> Sells 24h</span></div>
          <div className="gm-sides__bar" role="img" aria-label={`In the last 24 hours: ${sides.b} buys and ${sides.s} sells`}>
            {total > 0 ? <>
              <span className="gm-sides__b" style={{ width: `${(sides.b / total) * 100}%` }} />
              <span className="gm-sides__s" style={{ width: `${(sides.s / total) * 100}%` }} />
            </> : <span className="gm-sides__none">no trades yet today</span>}
          </div>
        </div>
      )}
      {m.stale && <p className="gm-stale" data-testid="gm-stale">⚠ DEX Screener isn't answering: last good reading {hhmm(m.updated_at)}.</p>}
      <div className="gm-credit">
        <span>Data: <a href={source.url} target="_blank" rel="noopener noreferrer">{source.name}</a>{m.pairs > 1 ? ` · ${m.pairs} pairs` : m.dex ? ` · ${m.dex}` : ""}</span>
        <LiveBadge live={live} snapshotAt={snapshotAt} />
      </div>
    </Win>
  );
}

function ChartWin({ points }: { points: [number, number][] }) {
  const pts = points.filter((p) => Number.isFinite(p[0]) && Number.isFinite(p[1]));
  if (pts.length < 2) {
    return (
      <Win id="gm-chart" title="CHART.EXE" icon="📈">
        <p className="gm-warmup" data-testid="gm-warmup">Chart warming up: one heartbeat a minute.</p>
      </Win>
    );
  }
  const W = 480, H = 120;
  const t0 = pts[0][0], t1 = pts[pts.length - 1][0];
  const prices = pts.map((p) => p[1]);
  const lo = Math.min(...prices), hi = Math.max(...prices);
  const pad = (hi - lo) * 0.12;
  const x = (t: number) => (t1 > t0 ? ((t - t0) / (t1 - t0)) * W : 0);
  const y = (v: number) => (hi === lo ? H / 2 : H - 6 - ((v - lo + pad) / (hi - lo + 2 * pad)) * (H - 12));
  const line = pts.map(([t, v]) => `${x(t).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  const last = pts[pts.length - 1];
  return (
    <Win id="gm-chart" title="CHART.EXE" icon="📈">
      <figure className="gm-chart" data-testid="gm-chart">
        <figcaption className="gm-chart__cap"><span>GUMMY / USD</span><span>high {fmtPrice(hi)} · low {fmtPrice(lo)}</span></figcaption>
        <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img"
          aria-label={`Price from ${hhmm(t0)} to ${hhmm(t1)}: ${fmtPrice(pts[0][1])} to ${fmtPrice(last[1])}, low ${fmtPrice(lo)}, high ${fmtPrice(hi)}.`}>
          <polyline points={`0,${H} ${line} ${W},${H}`} className="gm-chart__area" />
          <polyline points={line} className="gm-chart__line" />
          <circle cx={x(last[0])} cy={y(last[1])} r="4" className="gm-chart__dot" />
        </svg>
        <div className="gm-chart__axis" aria-hidden><span>{hhmm(t0)}</span><span>now {fmtPrice(last[1])}</span></div>
      </figure>
      <p className="gm-small">Our own readings, one a minute, from when the monitor was plugged in. No made-up history.</p>
    </Win>
  );
}

/** The community's GUMMY from the Telegram game: the same picture (the bot's GIF) and the same numbers. */
function LifeWin({ life }: { life: GummyLife }) {
  const bars: [string, number, number][] = [["Health", life.stats.health, 100], ["Food", life.stats.food, 100], ["Mood", life.stats.happy, 100], ["IQ", life.stats.iq, 250]];
  return (
    <Win id="gm-life" title="GUMMY_LIFE_SUPPORT.EXE" icon="🎮">
      <div className="gm-lifewin" data-testid="gm-lifewin">
        <img src={`/api/earn/gummy/life.gif?${encodeURIComponent(life.look)}`} alt={`GUMMY, ${life.stage_name}, ${life.dead ? "dead" : life.condition}`}
             width={168} height={168} style={{ imageRendering: "pixelated" }} />
        <div>
          <p><b>{life.stage_name}</b> · day {life.age_days}{life.dead ? " · 💀 dead" : life.asleep ? " · 💤 asleep" : ""}</p>
          {bars.map(([k, v, top]) => (
            <div key={k} className="gm-lifebar"><span>{k}</span><meter min={0} max={top} value={v} aria-label={k} /><span>{v}</span></div>
          ))}
          <p className="gm-lifenote">Died {life.deaths}x · revived {life.revives}x{life.boss ? ` · ${life.boss.emoji} ${life.boss.name} ${life.boss.hp}/${life.boss.max} HP` : ""}</p>
          {life.mission && <p className="gm-lifenote">🎯 {life.mission.text}: {life.mission.done ? "done" : `${life.mission.progress}/${life.mission.goal}`}</p>}
          <a className="gm-btn" href={life.play_url} target="_blank" rel="noopener noreferrer">Keep him alive in Telegram</a>
        </div>
      </div>
    </Win>
  );
}

function PassportWin() {
  return (
    <Win id="gm-passport" title="PASSPORT.EXE" icon="🪪">
      <div className="gm-passport">
        <p>Every GUMMY needs a wristband. Yours is a Kiwi Passport: free, takes a minute, works with Telegram.</p>
        <a className="gm-btn gm-btn--big" href="/join">🥝 Claim your Kiwi Passport</a>
      </div>
    </Win>
  );
}

/** The Kiwi ranks (backend/app/members/catalog.py RANKS). */
export const KIWI_RANKS: [string, number][] = [
  ["The Egg", 0], ["Kiwi Chick", 50], ["Kiwi", 150], ["Scout Kiwi", 400], ["Warrior Kiwi", 900],
  ["Knight Kiwi", 1800], ["Royal Kiwi", 3500], ["Golden Kiwi", 6000], ["Kiwi Legend", 10000], ["Mythic Kiwi", 16000],
];

function EarnWin() {
  return (
    <Win id="gm-earn" title="EARN_GUMMY.EXE" icon="🍬">
      <p className="gm-earn__lede"><b>Earn GUMMY through Kiwi progression.</b> Take part in Price Chat, earn XP, and your Kiwi climbs the ladder.</p>
      <ol className="gm-ladder" aria-label="Kiwi ranks and the XP each needs">
        {KIWI_RANKS.map(([name, xp], i) => (
          <li key={name} className="gm-ladder__step">
            <span className="gm-ladder__lv" aria-hidden>{i + 1}</span>
            <span className="gm-ladder__name">{name}</span>
            <span className="gm-ladder__xp">{fmtCount(xp)} XP</span>
          </li>
        ))}
      </ol>
      <p className="gm-note">How much GUMMY each rank earns will be announced by the team.</p>
      <p><a href="/passport">See how to earn XP →</a></p>
    </Win>
  );
}

// --- the page -----------------------------------------------------------------------------------------------------

export interface PreviewInfo {
  label: string; // "PREVIEW · real DEX Screener snapshot from …"
  snapshotAt: string;
  mood?: Mood | null; // preview-only: start on this mood
}

export function EarnGummyView({ live, preview, wallet }: { live: EarnGummyLive; preview?: PreviewInfo; wallet?: GummyWalletState | null }) {
  const now = useNow(60_000);
  const [moodOverride, setMoodOverride] = useState<Mood | null>(preview?.mood ?? null);
  const d = live.data;
  const m = d?.market ?? null;
  const mood = m ? (moodOverride ?? d?.mood ?? null) : null;
  const links = d?.token.links ?? {};
  return (
    <div className={`gm-root gm-mood-${mood ?? "nosignal"}`} data-testid="gm-root">
      {preview && <div className="gm-ribbon" role="note" data-testid="gm-preview-ribbon">{preview.label}</div>}
      {/* the way back into Price Chat, drawn as a Win98 taskbar so the ward keeps its own look */}
      <nav className="gm-taskbar" aria-label="Price Chat">
        <a className="gm-taskbar__start" href="/">🥝 Price Chat</a>
        <a href="/passport">Passport</a>
        <a href="/earn">Earn</a>
        <a href="/predictions">Predictions</a>
        <a href="/leaderboard">Leaderboard</a>
      </nav>
      <header className="gm-mast">
        <h1 className="gm-wordart">GUMMY</h1>
        <p className="gm-mast__sub">A gummy bear on life support. His heartbeat is real trading on Solana: quiet market, sleepy bear.</p>
      </header>
      <main className="gm-desk">
        <LifeSupport mood={mood} market={m} now={now} override={moodOverride !== null} />
        {d && m && <MarketWin m={m} source={d.source} live={live} snapshotAt={preview?.snapshotAt} />}
        {d && m && <ChartWin points={d.chart} />}
        {d?.life && <LifeWin life={d.life} />}
        {wallet && <WalletWin w={wallet} />}
        {!m && <p className="gm-nosignal" role="status">{d || live.failed ? "No market reading right now. The nurses are on it." : "Connecting to the ward…"}</p>}
        <PassportWin />
        <EarnWin />
      </main>
      <footer className="gm-foot">
        <nav className="gm-links" aria-label="GUMMY links">
          {links.website && <a href={links.website} target="_blank" rel="noopener noreferrer">Website</a>}
          {links.x && <a href={links.x} target="_blank" rel="noopener noreferrer">X</a>}
          {links.telegram && <a href={links.telegram} target="_blank" rel="noopener noreferrer">Telegram</a>}
          {links.dexscreener && <a href={links.dexscreener} target="_blank" rel="noopener noreferrer">DEX Screener</a>}
        </nav>
        <p>Market data, not advice.</p>
        <p><a href="/">made with 🥝 by Price Chat</a></p>
      </footer>
      {preview && m && (
        <fieldset className="gm-preview-ctl">
          <legend>PREVIEW ONLY · mood</legend>
          {MOODS.map((md) => (
            <label key={md}><input type="radio" name="gm-mood" checked={mood === md} onChange={() => setMoodOverride(md)} /> {md}</label>
          ))}
        </fieldset>
      )}
    </div>
  );
}

/** The /earn/gummy route. */
export function EarnGummyPage() {
  const live = useEarnGummy();
  const wallet = useGummyWallet(); // GET /api/earn/gummy/wallet, every 60 s; null (no window) on 404 or failure
  useHead({
    title: "GUMMY on life support · Price Chat",
    description: "GUMMY the gummy bear wakes up when real trading does. Live DEX figures for GUMMY on Solana, and how to earn GUMMY with a Kiwi Passport.",
    path: "/earn/gummy",
    siteUrl: null,
  });
  return <EarnGummyView live={live} wallet={wallet} />;
}

export default EarnGummyPage;
