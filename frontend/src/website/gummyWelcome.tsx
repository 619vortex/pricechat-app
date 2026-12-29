import { useCallback, useEffect, useRef, useState } from "react";
import { memberApi } from "./members";
import { openLogin } from "./emailLogin";
import { TelegramButton } from "./socialButtons";
import "./gummyWelcome.css";

/** GUMMY Welcome: a one-time 100 GUMMY (Solana) welcome reward for Kiwi Passport members. Every state comes from the server
 *  (GET /members/gummy-welcome): who qualifies, the verified wallet, the claim. The wallet step only signs a message the
 *  server wrote, which proves the address is the member's: no transaction, never a key or seed phrase. Payouts are sent by
 *  hand by the team after review, and nothing moves until the owner opens claims. */

export type GummyWelcomeState = "sign_in" | "ineligible" | "need_wallet" | "ready" | "reserved" | "pending" | "approved" | "sent" | "rejected";
export interface GummyWelcomeStatus {
  visible: boolean;
  mode: "off" | "preview" | "live";
  amount: number;
  token: string;
  mint: string;
  claims_open: boolean;
  state: GummyWelcomeState;
  reasons: string[];
  progress: { messages: number; messages_needed: number; days: number; days_needed: number; linked_telegram: boolean } | null;
  wallet: { address: string; verified_at: string } | null;
  claim: { id: string; status: "PENDING" | "APPROVED" | "FULFILLED" | "REJECTED"; created_at: string; tx: string | null; explorer: string | null } | null;
  existing_member: boolean;
}

const PATH = "/members/gummy-welcome";

/** The campaign for this viewer: undefined while loading, null when it couldn't be read (treated as hidden). */
export function useGummyWelcome(): [GummyWelcomeStatus | null | undefined, (s: GummyWelcomeStatus) => void, () => Promise<void>] {
  const [s, setS] = useState<GummyWelcomeStatus | null | undefined>(undefined);
  const load = useCallback(async () => {
    try {
      setS(await memberApi<GummyWelcomeStatus>(PATH));
    } catch {
      setS(null);
    }
  }, []);
  useEffect(() => { void load(); }, [load]);
  return [s, setS, load];
}

export const short = (a: string, head = 4, tail = 4) => (a.length > head + tail + 1 ? `${a.slice(0, head)}…${a.slice(-tail)}` : a);

// --- Solana wallets ---------------------------------------------------------------------------------------------------

interface SolKey { toBase58?: () => string; toString: () => string }
export interface SolProvider {
  isPhantom?: boolean;
  isSolflare?: boolean;
  isBackpack?: boolean;
  publicKey?: SolKey | null;
  connect: () => Promise<unknown>;
  signMessage: (message: Uint8Array, display?: string) => Promise<unknown>;
}
export interface SolWallet { name: string; provider: SolProvider }

const usable = (p: unknown): p is SolProvider =>
  !!p && typeof (p as SolProvider).connect === "function" && typeof (p as SolProvider).signMessage === "function";

/** Solana wallets in this browser: Phantom (window.phantom.solana, or the older window.solana), Solflare, Backpack. */
export function solanaWallets(): SolWallet[] {
  if (typeof window === "undefined") return [];
  const w = window as unknown as { phantom?: { solana?: unknown }; solana?: unknown; solflare?: unknown; backpack?: unknown };
  const out: SolWallet[] = [];
  const add = (name: string, p: unknown) => {
    if (usable(p) && !out.some((o) => o.provider === p)) out.push({ name, provider: p });
  };
  const phantom = w.phantom?.solana ?? w.solana;
  if (usable(phantom)) add(phantom.isPhantom ? "Phantom" : phantom.isSolflare ? "Solflare" : phantom.isBackpack ? "Backpack" : "Solana wallet", phantom);
  add("Solflare", w.solflare);
  add("Backpack", w.backpack);
  return out;
}

const keyText = (k: SolKey | null | undefined): string | null => (k ? (typeof k.toBase58 === "function" ? k.toBase58() : k.toString()) : null);

/** signMessage answers { signature: Uint8Array } (Phantom, Backpack) or the bytes themselves (some Solflare versions). */
export function signatureBytes(result: unknown): Uint8Array {
  const raw = result && typeof result === "object" && "signature" in result ? (result as { signature: unknown }).signature : result;
  const bytes = raw instanceof Uint8Array ? raw : Array.isArray(raw) ? Uint8Array.from(raw as number[]) : null;
  if (!bytes || bytes.length !== 64) throw new Error("The wallet didn't return a signature. Please try again.");
  return bytes;
}

export function toBase64(bytes: Uint8Array): string {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s);
}

const rejected = (e: unknown) => {
  const m = e instanceof Error ? e.message : String(e ?? "");
  return /reject|denied|cancel|declin/i.test(m) || (e as { code?: number } | null)?.code === 4001;
};

/** Connect → the server's message → sign it → verify. Returns the new status. */
export async function verifyWallet(provider: SolProvider): Promise<GummyWelcomeStatus> {
  let connected: unknown;
  try {
    connected = await provider.connect();
  } catch (e) {
    throw new Error(rejected(e) ? "The wallet connection was cancelled." : "Couldn't connect the wallet. Please try again.");
  }
  const address = keyText(provider.publicKey) ?? keyText((connected as { publicKey?: SolKey } | null)?.publicKey);
  if (!address) throw new Error("The wallet didn't share an address. Please try again.");
  const ch = await memberApi<{ challenge_id: number; message: string; expires_at: string }>(`${PATH}/wallet/challenge`, {
    method: "POST", body: JSON.stringify({ address }),
  });
  let signed: unknown;
  try {
    signed = await provider.signMessage(new TextEncoder().encode(ch.message), "utf8");
  } catch (e) {
    throw new Error(rejected(e) ? "Signing was cancelled. Nothing was sent." : "The wallet couldn't sign the message. Please try again.");
  }
  return memberApi<GummyWelcomeStatus>(`${PATH}/wallet/verify`, {
    method: "POST", body: JSON.stringify({ challenge_id: ch.challenge_id, signature: toBase64(signatureBytes(signed)) }),
  });
}

const isPhone = () => typeof navigator !== "undefined" && /Android|iPhone|iPad|iPod/i.test(navigator.userAgent);

function WalletStep({ onDone, again }: { onDone: (s: GummyWelcomeStatus) => void; again?: boolean }) {
  const [wallets] = useState(solanaWallets);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  async function go(w: SolWallet) {
    setBusy(w.name);
    setErr(null);
    try {
      onDone(await verifyWallet(w.provider));
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setBusy(null);
    }
  }
  const here = typeof location !== "undefined" ? `${location.origin}/earn` : "https://pricechat.live/earn";
  return (
    <div className="gw-wallet">
      {wallets.length ? (
        <div className="gw-actions">
          {wallets.map((w) => (
            <button key={w.name} type="button" className={again ? "gw-btn gw-btn-quiet" : "gw-btn"} disabled={!!busy} onClick={() => void go(w)}>
              {busy === w.name ? "Check your wallet…" : `${again ? "Use another" : "Connect"} ${w.name}`}
            </button>
          ))}
        </div>
      ) : !again && (
        <div className="gw-nowallet">
          <p>No Solana wallet found in this browser. Install one, then come back:</p>
          <div className="gw-actions">
            <a className="gw-btn gw-btn-quiet" href="https://phantom.com/download" target="_blank" rel="noopener noreferrer">Get Phantom</a>
            <a className="gw-btn gw-btn-quiet" href="https://solflare.com/download" target="_blank" rel="noopener noreferrer">Get Solflare</a>
          </div>
          <p className="gw-fine">
            On a phone? Open pricechat.live/earn inside the wallet app's own browser.
            {isPhone() && <> {" "}
              <a className="site-link" href={`https://phantom.app/ul/browse/${encodeURIComponent(here)}?ref=${encodeURIComponent(here)}`}>Open in Phantom</a>
              {" · "}
              <a className="site-link" href={`https://solflare.com/ul/v1/browse/${encodeURIComponent(here)}?ref=${encodeURIComponent(here)}`}>Open in Solflare</a>
            </>}
          </p>
        </div>
      )}
      {err && <p className="gw-err" role="alert">{err}</p>}
      {!again && <p className="gw-fine">You only sign a message. It costs nothing and moves no funds. We will never ask for your seed phrase or private key.</p>}
    </div>
  );
}

// --- the card -----------------------------------------------------------------------------------------------------------

function Bar({ label, have, need }: { label: string; have: number; need: number }) {
  const p = need > 0 ? Math.min(1, have / need) : 1;
  return (
    <div className="gw-bar">
      <span>{Math.min(have, need)} of {need} {label}</span>
      <span className="gw-bar-track" role="progressbar" aria-valuemin={0} aria-valuemax={need} aria-valuenow={Math.min(have, need)} aria-label={label}>
        <i style={{ width: `${p * 100}%` }} />
      </span>
    </div>
  );
}

const HEAD: Record<GummyWelcomeState, (amount: number, token: string) => string> = {
  sign_in: () => "Your Passport is waiting!",
  ineligible: (a, t) => `Almost there: your ${a} ${t} is waiting`,
  need_wallet: (a, t) => `You qualify for ${a} ${t}!`,
  ready: (a, t) => `Your ${a} ${t} is ready`,
  reserved: (a, t) => `Your ${a} ${t} is reserved`,
  pending: () => "Claim received",
  approved: () => "Claim approved",
  sent: (a, t) => `${a} ${t} sent 🎉`,
  rejected: () => "Claim not approved",
};

/** The full card (top of /earn): every state, with the action that moves it forward. */
export function GummyWelcomeView({ s, onChange, reload }: { s: GummyWelcomeStatus; onChange: (s: GummyWelcomeStatus) => void; reload: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  if (!s.visible) return null;
  const { amount, token } = s;
  async function claim() {
    setBusy(true);
    setErr(null);
    try {
      onChange(await memberApi<GummyWelcomeStatus>(`${PATH}/claim`, { method: "POST", body: "{}" }));
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }
  const wallet = s.wallet && (
    <p className="gw-walletline">Wallet <span className="gw-mono" title={s.wallet.address}>{short(s.wallet.address)}</span> <span className="gw-ok">verified ✓</span></p>
  );
  const notOpen = !s.claims_open && ["sign_in", "ineligible", "need_wallet"].includes(s.state) && (
    <p className="gw-note">Claims aren't open yet. You can get everything ready now.</p>
  );
  let body: React.ReactNode = null;
  switch (s.state) {
    case "sign_in":
      body = <>
        <p>Create your free Price Chat Passport and claim {amount} real {token} tokens. A one-time welcome reward.</p>
        <div className="gw-actions"><button type="button" className="gw-btn" onClick={openLogin}>Create my free Passport</button></div>
        <p className="gw-fine">Already have a Passport? Sign in: members get the same welcome reward.</p>
      </>;
      break;
    case "ineligible": {
      const pr = s.progress;
      body = <>
        {s.reasons.length > 0 && <ul className="gw-reasons">{s.reasons.map((r) => <li key={r}>{r}</li>)}</ul>}
        {pr && (
          <div className="gw-progress">
            {pr.messages_needed > 0 && <Bar label="messages" have={pr.messages} need={pr.messages_needed} />}
            {pr.days_needed > 0 && <Bar label="days" have={pr.days} need={pr.days_needed} />}
          </div>
        )}
        {pr && !pr.linked_telegram && (
          <div className="gw-actions">
            <TelegramButton purpose="link" available label="Link Telegram" className="gw-btn" onDone={() => void reload()} />
          </div>
        )}
      </>;
      break;
    }
    case "need_wallet":
      body = <>
        <p>Connect the Solana wallet that should receive your {amount} {token}.{s.existing_member ? " Thanks for being a Passport member: this one is yours too." : ""}</p>
        <WalletStep onDone={onChange} />
      </>;
      break;
    case "ready":
      body = <>
        {wallet}
        <div className="gw-actions">
          <button type="button" className="gw-btn" disabled={busy} onClick={() => void claim()}>{busy ? "Claiming…" : `Claim ${amount} ${token}`}</button>
        </div>
        <p className="gw-fine">The team checks each claim and sends it to this wallet by hand.</p>
        <WalletStep onDone={onChange} again />
      </>;
      break;
    case "reserved":
      body = <>
        <p>Claims open soon. When they do, a Claim button appears right here. Nothing else to do for now.</p>
        {wallet}
        <WalletStep onDone={onChange} again />
      </>;
      break;
    case "pending":
      body = <>
        <p>The team checks each claim by hand, then sends the {token} to your wallet. Nothing else to do.</p>
        {wallet}
      </>;
      break;
    case "approved":
      body = <>
        <p>Your claim is approved. The team sends the {token} to your wallet by hand, and the transaction link shows up here once it's done.</p>
        {wallet}
      </>;
      break;
    case "sent":
      body = <>
        <p>{amount} {token} went to your wallet{s.wallet ? <> <span className="gw-mono">{short(s.wallet.address)}</span></> : null}.</p>
        {s.claim?.explorer ? (
          <div className="gw-actions"><a className="gw-btn gw-btn-quiet" href={s.claim.explorer} target="_blank" rel="noopener noreferrer">View the transaction ↗</a></div>
        ) : s.claim?.tx ? <p className="gw-fine">Transaction <span className="gw-mono">{short(s.claim.tx, 8, 8)}</span></p> : null}
      </>;
      break;
    case "rejected":
      body = <>
        <p>This claim wasn't approved.{s.reasons.length ? "" : " Questions? Ask the team in the Price Chat Telegram."}</p>
        {s.reasons.length > 0 && <ul className="gw-reasons">{s.reasons.map((r) => <li key={r}>{r}</li>)}</ul>}
      </>;
      break;
  }
  return (
    <section id="gummy-welcome" className={`gw gw-${s.state}`} aria-labelledby="gw-title">
      <img className="gw-kiwi" src="/brand/kiwi.webp" alt="" width={96} height={81} />
      <div className="gw-main">
        <span className="gw-pill">+{amount} {token}</span>
        <h2 id="gw-title" className="gw-title">{HEAD[s.state](amount, token)}</h2>
        {body}
        {notOpen}
        {err && <p className="gw-err" role="alert">{err}</p>}
        <p className="gw-meta">
          {token} on Solana · <a className="site-link" href={`https://solscan.io/token/${s.mint}`} target="_blank" rel="noopener noreferrer">mint {short(s.mint)}</a>
          {s.mode === "preview" && <> · <strong>Admin preview: members don't see this yet.</strong></>}
        </p>
      </div>
    </section>
  );
}

/** The card, loading its own state. Renders nothing until the server says it's visible. */
export function GummyWelcomeCard() {
  const [s, setS, reload] = useGummyWelcome();
  const scrolled = useRef(false);
  useEffect(() => {  // /earn#gummy-welcome (the Passport chip): the card shows after the page, so the browser can't scroll by itself
    if (!s?.visible || scrolled.current || typeof location === "undefined" || location.hash !== "#gummy-welcome") return;
    scrolled.current = true;
    window.setTimeout(() => document.getElementById("gummy-welcome")?.scrollIntoView?.({ block: "start" }), 0);
  }, [s]);
  if (!s || !s.visible) return null;
  return <GummyWelcomeView s={s} onChange={setS} reload={reload} />;
}

const CHIP: Partial<Record<GummyWelcomeState, (a: number, t: string) => string>> = {
  ineligible: (a, t) => `Your welcome ${a} ${t}: see what's left`,
  need_wallet: (a, t) => `Connect a wallet to get your ${a} ${t}`,
  ready: (a, t) => `Claim your ${a} ${t}`,
  reserved: (a, t) => `Your ${a} ${t} is reserved`,
  pending: (_a, t) => `Your ${t} claim is with the team`,
  approved: (_a, t) => `Your ${t} claim is approved`,
};

/** The compact Passport version: one line linking to the card on /earn (hidden once sent or rejected). */
export function GummyWelcomeChip() {
  const [s] = useGummyWelcome();
  const text = s?.visible ? CHIP[s.state] : undefined;
  if (!s || !text) return null;
  return (
    <a className="gw-chip" href="/earn#gummy-welcome">
      <img src="/brand/kiwi.webp" alt="" width={28} height={24} />
      <span className="gw-pill">+{s.amount} {s.token}</span>
      <span className="gw-chip-text">{text(s.amount, s.token)}</span>
      <span aria-hidden>→</span>
    </a>
  );
}

/** /join?offer=gummy (the Telegram bot's link): a small banner above the sign-in buttons, only while the campaign shows. */
export function GummyJoinBanner() {
  const [s] = useGummyWelcome();
  if (!s?.visible) return null;
  return (
    <div className="gw-join" role="note">
      <img src="/brand/kiwi.webp" alt="" width={48} height={40} />
      <div>
        <span className="gw-pill">+{s.amount} {s.token}</span>
        <p>Create your free Price Chat Passport and claim {s.amount} real {s.token} tokens.</p>
      </div>
    </div>
  );
}
