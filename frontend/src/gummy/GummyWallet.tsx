/**
 * GUMMY_WALLET.EXE on /earn/gummy: GUMMY's own public Solana wallet and his PAPER liquidity position (simulated, nothing is sent).
 * A transparency window only: no call to action of any kind. If GET /api/earn/gummy/wallet is missing (404) or fails, nothing renders.
 */
import { useCallback, useEffect, useState } from "react";
import { fmtPct, fmtPrice, fmtUsd } from "./format";
import type { GummyWalletState } from "./types";

export const WALLET_POLL_MS = 60_000;
export const WALLET_URL = "/api/earn/gummy/wallet";

/** Only accept something shaped like the wallet answer; anything else is treated as "no wallet". */
export function isWallet(v: unknown): v is GummyWalletState {
  const w = v as GummyWalletState | null;
  return !!w && typeof w === "object" && typeof w.address === "string" && !!w.address && typeof w.explorer === "string"
    && !!w.balances && typeof w.balances === "object";
}

/** Polls the wallet every 60 s while the tab is visible. Returns null until (and whenever) it answers with a real wallet. */
export function useGummyWallet(): GummyWalletState | null {
  const [wallet, setWallet] = useState<GummyWalletState | null>(null);

  const load = useCallback(async () => {
    try {
      const r = await fetch(WALLET_URL, { headers: { Accept: "application/json" } });
      if (!r.ok) throw new Error(String(r.status));
      const body: unknown = await r.json();
      setWallet(isWallet(body) ? body : null);
    } catch {
      setWallet(null); // 404 / down: the window disappears
    }
  }, []);

  useEffect(() => {
    let timer = 0;
    const start = () => {
      window.clearInterval(timer);
      void load();
      timer = window.setInterval(() => void load(), WALLET_POLL_MS);
    };
    const onVisibility = () => {
      if (document.visibilityState === "hidden") window.clearInterval(timer);
      else start();
    };
    if (document.visibilityState !== "hidden") start();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [load]);

  return wallet;
}

// --- formatting ---------------------------------------------------------------------------------------------------

/** $104.23 under $1,000 (cents matter on a small paper position), compact above. */
export function fmtMoney(v: number): string {
  if (!Number.isFinite(v)) return "";
  return Math.abs(v) < 1000 ? `$${Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : fmtUsd(Math.abs(v));
}

/** +$1.23 / −$0.45 / $0.00 */
export function fmtSignedMoney(v: number): string {
  const s = fmtMoney(v);
  return v > 0 && s !== "$0.00" ? `+${s}` : v < 0 && s !== "$0.00" ? `−${s}` : s;
}

/** Small percentages keep a few significant digits: 0.0123%, 1.5%. */
export function fmtShare(v: number): string {
  if (!Number.isFinite(v)) return "";
  if (v === 0) return "0%";
  const a = Math.abs(v);
  return `${a >= 1 ? v.toFixed(2).replace(/\.?0+$/, "") : Number(v.toPrecision(3)).toString()}%`;
}

export function fmtAmount(v: number, maxDecimals: number): string {
  return v.toLocaleString("en-US", { maximumFractionDigits: maxDecimals });
}

export function shortAddr(a: string): string {
  return a.length > 12 ? `${a.slice(0, 4)}…${a.slice(-4)}` : a;
}

export function agoText(iso: string, now: number): string {
  const t = new Date(iso).getTime();
  if (!Number.isFinite(t)) return "";
  const min = Math.max(0, Math.round((now - t) / 60_000));
  if (min < 1) return "checked just now";
  if (min < 60) return `checked ${min} min ago`;
  const h = Math.round(min / 60);
  return `checked ${h} h ago`;
}

const signClass = (v: number) => (v > 0 ? "is-up" : v < 0 ? "is-down" : "");

function useNow(ms: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), ms);
    return () => window.clearInterval(t);
  }, [ms]);
  return now;
}

// --- pieces -------------------------------------------------------------------------------------------------------

type History = [number, number, number, number][];

/** value_usd vs hodl_usd, hourly. Two lines and a legend, no library; sized to its box. */
function PaperChart({ history }: { history: History }) {
  const pts = history.filter((p) => Number.isFinite(p[0]) && Number.isFinite(p[1]) && Number.isFinite(p[2]));
  if (pts.length < 2) return <p className="gm-small" data-testid="gw-chart-warmup">Chart warming up: one point an hour.</p>;
  const W = 480, H = 120;
  const t0 = pts[0][0], t1 = pts[pts.length - 1][0];
  const all = pts.flatMap((p) => [p[1], p[2]]);
  const lo = Math.min(...all), hi = Math.max(...all);
  const pad = (hi - lo) * 0.12;
  const x = (t: number) => (t1 > t0 ? ((t - t0) / (t1 - t0)) * W : 0);
  const y = (v: number) => (hi === lo ? H / 2 : H - 6 - ((v - lo + pad) / (hi - lo + 2 * pad)) * (H - 12));
  const line = (i: 1 | 2) => pts.map((p) => `${x(p[0]).toFixed(1)},${y(p[i]).toFixed(1)}`).join(" ");
  const last = pts[pts.length - 1];
  const day = (t: number) => new Date(t * 1000).toLocaleDateString("en-US", { month: "short", day: "numeric" });
  return (
    <figure className="gm-chart gw-chart" data-testid="gw-chart">
      <figcaption className="gm-chart__cap">
        <span className="gw-legend">
          <span><i className="gw-key gw-key--value" aria-hidden /> position</span>
          <span><i className="gw-key gw-key--hodl" aria-hidden /> if he'd just held</span>
        </span>
      </figcaption>
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img"
        aria-label={`Paper position value from ${day(t0)} to now: ${fmtMoney(pts[0][1])} to ${fmtMoney(last[1])}. If he'd just held: ${fmtMoney(pts[0][2])} to ${fmtMoney(last[2])}.`}>
        <polyline points={line(2)} className="gw-line gw-line--hodl" />
        <polyline points={line(1)} className="gm-chart__line gw-line--value" />
      </svg>
      <div className="gm-chart__axis" aria-hidden><span>{day(t0)}</span><span>now {fmtMoney(last[1])} vs {fmtMoney(last[2])}</span></div>
    </figure>
  );
}

function CopyButton({ text }: { text: string }) {
  const [state, setState] = useState<"idle" | "ok" | "fail">("idle");
  useEffect(() => {
    if (state === "idle") return;
    const t = window.setTimeout(() => setState("idle"), 2000);
    return () => window.clearTimeout(t);
  }, [state]);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setState("ok");
    } catch {
      setState("fail");
    }
  };
  return (
    <>
      <button type="button" className="gm-btn gw-copy" onClick={() => void copy()} aria-label="Copy GUMMY's wallet address">
        {state === "ok" ? "Copied" : "Copy"}
      </button>
      <span className="gw-sr" role="status" aria-live="polite">{state === "ok" ? "Address copied" : state === "fail" ? "Copy failed" : ""}</span>
    </>
  );
}

// --- the window ---------------------------------------------------------------------------------------------------

export function WalletWin({ w }: { w: GummyWalletState }) {
  const now = useNow(30_000);
  const b = w.balances;
  const p = w.paper;
  const pool = w.pool;
  return (
    <section className="gm-win" aria-labelledby="gm-wallet-t" data-testid="gw-wallet">
      <header className="gm-win__bar">
        <span className="gm-win__icon" aria-hidden>👛</span>
        <h2 id="gm-wallet-t" className="gm-win__title">GUMMY_WALLET.EXE</h2>
        <span className="gm-win__btns" aria-hidden><i>_</i><i>□</i><i>×</i></span>
      </header>
      <div className="gm-win__body">
        <p className="gw-lede">GUMMY's own public Solana wallet. Anyone can look; nobody here asks you for anything.</p>

        <div className="gw-addr">
          <span className="gw-addr__label" id="gw-addr-l">Address</span>
          <code className="gw-addr__value" title={w.address} aria-labelledby="gw-addr-l" data-testid="gw-address">{shortAddr(w.address)}</code>
          <CopyButton text={w.address} />
          <a className="gw-addr__link" href={w.explorer} target="_blank" rel="noopener noreferrer">View on Solscan</a>
        </div>

        <dl className="gm-tiles gw-tiles">
          {b.sol != null && <div className="gm-tile" data-testid="gw-sol"><dt>SOL</dt><dd>{fmtAmount(b.sol, 4)}</dd></div>}
          {b.gummy != null && <div className="gm-tile" data-testid="gw-gummy"><dt>GUMMY</dt><dd>{fmtAmount(b.gummy, 0)}</dd></div>}
        </dl>
        {(b.checked_at || b.error) && (
          <p className="gm-small gw-checked">
            {b.checked_at && <span data-testid="gw-checked">Real balances, {agoText(b.checked_at, now)}.</span>}
            {b.error && <span className="gw-err" data-testid="gw-error"> ⚠ {b.error}</span>}
          </p>
        )}

        {p && (
          <div className="gw-paper" data-testid="gw-paper">
            <h3 className="gw-paper__head">
              Liquidity position <span className="gw-badge" data-testid="gw-paper-badge" title="Simulated position: no real funds, no transactions">PAPER</span>
            </h3>
            {pool && (
              <p className="gw-pool" data-testid="gw-pool">
                <a href={pool.url} target="_blank" rel="noopener noreferrer">{pool.pair} on {pool.dex}</a>
                {pool.liquidity_usd != null && <> · pool liquidity {fmtUsd(pool.liquidity_usd)}</>}
                {pool.volume_24h_usd != null && <> · 24h volume {fmtUsd(pool.volume_24h_usd)}</>}
                {pool.price_usd != null && <> · GUMMY {fmtPrice(pool.price_usd)}</>}
              </p>
            )}
            <dl className="gm-tiles">
              <div className="gm-tile gm-tile--big" data-testid="gw-value"><dt>Position value</dt><dd>{fmtMoney(p.value_usd)}</dd></div>
              <div className="gm-tile" data-testid="gw-hodl"><dt>If he'd just held</dt><dd>{fmtMoney(p.hodl_usd)}</dd></div>
              <div className={`gm-tile ${signClass(p.pnl_usd)}`} data-testid="gw-pnl">
                <dt>P&amp;L</dt><dd>{fmtSignedMoney(p.pnl_usd)} <span className="gw-sub">({fmtPct(p.pnl_pct)})</span></dd>
              </div>
              <div className={`gm-tile ${signClass(p.il_pct)}`} data-testid="gw-il"><dt>Impermanent loss</dt><dd>{fmtPct(p.il_pct)}</dd></div>
              <div className="gm-tile" data-testid="gw-fees"><dt>Fees (estimate)</dt><dd>{fmtMoney(p.fees_usd)}</dd></div>
              <div className="gm-tile" data-testid="gw-share"><dt>Pool share</dt><dd>{fmtShare(p.pool_share_pct)}</dd></div>
            </dl>
            <p className="gm-small">
              Started with {fmtMoney(p.notional_usd)} on {new Date(p.opened_at).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" })}
              {" "}at {fmtPrice(p.entry_price)}; GUMMY now {fmtPrice(p.price)}; fee tier {fmtShare(p.fee_rate * 100)}.
            </p>
            <PaperChart history={p.history ?? []} />
          </div>
        )}

        {w.report && (
          <blockquote className="gm-quip gw-report" data-testid="gw-report"><p>💬 “{w.report}”</p><cite>GUMMY's 18:00 money report</cite></blockquote>
        )}
        {w.note && <p className="gm-small" data-testid="gw-note">{w.note}</p>}
      </div>
    </section>
  );
}

/** Fetches and shows the wallet window; renders nothing until the endpoint answers with a wallet. */
export function GummyWallet() {
  const w = useGummyWallet();
  return w ? <WalletWin w={w} /> : null;
}

export default GummyWallet;
