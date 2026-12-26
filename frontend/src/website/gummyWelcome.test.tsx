import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { GummyWelcomeCard, GummyWelcomeChip, GummyWelcomeView, signatureBytes, solanaWallets, toBase64, type GummyWelcomeStatus } from "./gummyWelcome";
import { JoinPage } from "./community";
import { refreshSession } from "./members";

/** TEST FIXTURES: shaped like GET /api/members/gummy-welcome (made-up wallet and claim). */
const MINT = "H7bTHGb5Cvo5fGe5jBDNDPUv8KykQnzyZA3qZ8sH7yxw";
const WALLET = "9xQeWvG816bUx9EPjHmaT23yvVM2ZWbrrpZb9PusVFin";
const status = (over: Partial<GummyWelcomeStatus> = {}): GummyWelcomeStatus => ({
  visible: true, mode: "live", amount: 100, token: "GUMMY", mint: MINT, claims_open: false, state: "sign_in", reasons: [], progress: null,
  wallet: null, claim: null, existing_member: false, ...over,
});
const verified = { address: WALLET, verified_at: "2026-12-01T10:00:00Z" };

let calls: { key: string; body?: string }[] = [];
function serve(routes: Record<string, [number, unknown]>) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${input.split("?")[0]}`;
    calls.push({ key, body: init?.body as string | undefined });
    const hit = routes[key] ?? [404, { detail: "nope" }];
    return new Response(JSON.stringify(hit[1]), { status: hit[0] });
  }));
}
const settle = async () => { for (let i = 0; i < 4; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const view = (s: GummyWelcomeStatus, onChange = vi.fn()) => render(<GummyWelcomeView s={s} onChange={onChange} reload={async () => {}} />);

beforeEach(() => { refreshSession(); });
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  const w = window as unknown as Record<string, unknown>;
  delete w.phantom; delete w.solana; delete w.solflare; delete w.backpack;
  window.history.replaceState(null, "", "/");
});

describe("GUMMY Welcome card", () => {
  it("renders nothing when the server says it isn't visible", async () => {
    serve({ "GET /api/members/gummy-welcome": [200, status({ visible: false, mode: "off" })] });
    const { container } = render(<GummyWelcomeCard />);
    await settle();
    expect(container.innerHTML).toBe("");
    expect(view(status({ visible: false })).container.innerHTML).toBe("");
  });

  it("renders nothing when the request fails", async () => {
    serve({});
    const { container } = render(<GummyWelcomeCard />);
    await settle();
    expect(container.innerHTML).toBe("");
  });

  it("sign_in: the Kiwi, +100 GUMMY, and an honest note that claims aren't open", async () => {
    serve({ "GET /api/members/gummy-welcome": [200, status()] });
    const { container } = render(<GummyWelcomeCard />);
    await settle();
    expect(screen.getByText("Your Passport is waiting!")).toBeTruthy();
    expect(container.querySelector(".gw-pill")!.textContent).toBe("+100 GUMMY");
    expect(container.querySelector("img.gw-kiwi")!.getAttribute("src")).toBe("/brand/kiwi.webp");
    expect(screen.getByText("Create my free Passport")).toBeTruthy();
    expect(screen.getByText(/Claims aren't open yet/)).toBeTruthy();
    expect(container.querySelector("#gummy-welcome")).toBeTruthy();
  });

  it("ineligible: reasons, progress and a Link Telegram button", () => {
    view(status({ state: "ineligible", reasons: ["Send 5 messages in the Price Chat Telegram."],
      progress: { messages: 3, messages_needed: 5, days: 1, days_needed: 2, linked_telegram: false } }));
    expect(screen.getByText("Send 5 messages in the Price Chat Telegram.")).toBeTruthy();
    expect(screen.getByText("3 of 5 messages")).toBeTruthy();
    expect(screen.getByText("1 of 2 days")).toBeTruthy();
    expect(screen.getByText("Link Telegram")).toBeTruthy();
  });

  it("need_wallet without a wallet: install links, the phone note and the reassurance", () => {
    view(status({ state: "need_wallet", existing_member: true }));
    expect(screen.getByText("You qualify for 100 GUMMY!")).toBeTruthy();
    expect(screen.getByText("Get Phantom")).toBeTruthy();
    expect(screen.getByText("Get Solflare")).toBeTruthy();
    expect(screen.getByText(/inside the wallet app's own browser/)).toBeTruthy();
    expect(screen.getByText(/You only sign a message. It costs nothing and moves no funds./)).toBeTruthy();
    expect(screen.getByText(/this one is yours too/)).toBeTruthy();
  });

  it("ready: the Claim button posts the claim and shows the new state", async () => {
    serve({ "POST /api/members/gummy-welcome/claim": [200, status({ state: "pending", wallet: verified, claims_open: true,
      claim: { id: "c1", status: "PENDING", created_at: "2026-12-01T10:00:00Z", tx: null, explorer: null } })] });
    const onChange = vi.fn();
    view(status({ state: "ready", claims_open: true, wallet: verified }), onChange);
    expect(screen.getByText("Your 100 GUMMY is ready")).toBeTruthy();
    expect(screen.getByText("9xQe…VFin")).toBeTruthy();
    await act(async () => { fireEvent.click(screen.getByText("Claim 100 GUMMY")); });
    await settle();
    expect(calls.map((c) => c.key)).toContain("POST /api/members/gummy-welcome/claim");
    expect(onChange.mock.calls[0][0].state).toBe("pending");
  });

  it("shows the server's message when the claim is refused", async () => {
    serve({ "POST /api/members/gummy-welcome/claim": [409, { detail: "Claims aren't open yet." }] });
    view(status({ state: "ready", claims_open: true, wallet: verified }));
    await act(async () => { fireEvent.click(screen.getByText("Claim 100 GUMMY")); });
    await settle();
    expect(screen.getByRole("alert").textContent).toBe("Claims aren't open yet.");
  });

  it.each([
    ["reserved", "Your 100 GUMMY is reserved", /Claims open soon/],
    ["pending", "Claim received", /checks each claim by hand/],
    ["approved", "Claim approved", /sends the GUMMY to your wallet by hand/],
    ["rejected", "Claim not approved", /wasn't approved/],
  ] as const)("%s", (state, head, line) => {
    view(status({ state, wallet: verified }));
    expect(screen.getByText(head)).toBeTruthy();
    expect(screen.getByText(line)).toBeTruthy();
    expect(screen.queryByText(/^Claim 100 GUMMY$/)).toBeNull();
  });

  it("sent: links the transaction on the explorer", () => {
    view(status({ state: "sent", wallet: verified, claims_open: true,
      claim: { id: "c1", status: "FULFILLED", created_at: "2026-12-01T10:00:00Z", tx: "5sig", explorer: "https://solscan.io/tx/5sig" } }));
    expect(screen.getByText("100 GUMMY sent 🎉")).toBeTruthy();
    expect(screen.getByText(/View the transaction/).getAttribute("href")).toBe("https://solscan.io/tx/5sig");
  });

  it("preview mode says only admins see it", () => {
    view(status({ mode: "preview" }));
    expect(screen.getByText("Admin preview: members don't see this yet.")).toBeTruthy();
  });
});

describe("Solana wallet verify", () => {
  const sig = Uint8Array.from({ length: 64 }, (_, i) => i);

  it("connects, signs the server's message and posts the base64 signature", async () => {
    const signMessage = vi.fn<(m: Uint8Array, d?: string) => Promise<{ signature: Uint8Array }>>(async () => ({ signature: sig }));
    (window as unknown as Record<string, unknown>).phantom = { solana: { isPhantom: true, publicKey: null,
      connect: vi.fn(async function (this: { publicKey: unknown }) { this.publicKey = { toBase58: () => WALLET }; return { publicKey: this.publicKey }; }), signMessage } };
    serve({
      "POST /api/members/gummy-welcome/wallet/challenge": [200, { challenge_id: 42, message: "Price Chat GUMMY Welcome\nnonce abc", expires_at: "2026-12-01T10:10:00Z" }],
      "POST /api/members/gummy-welcome/wallet/verify": [200, status({ state: "reserved", wallet: verified })],
    });
    const onChange = vi.fn();
    view(status({ state: "need_wallet" }), onChange);
    await act(async () => { fireEvent.click(screen.getByText("Connect Phantom")); });
    await settle();
    expect(JSON.parse(calls.find((c) => c.key.endsWith("/challenge"))!.body!)).toEqual({ address: WALLET });
    expect(new TextDecoder().decode(signMessage.mock.calls[0][0])).toBe("Price Chat GUMMY Welcome\nnonce abc");
    expect(signMessage.mock.calls[0][1]).toBe("utf8");
    const body = JSON.parse(calls.find((c) => c.key.endsWith("/verify"))!.body!);
    expect(body).toEqual({ challenge_id: 42, signature: toBase64(sig) });
    expect(atob(body.signature).length).toBe(64);
    expect(onChange.mock.calls[0][0].state).toBe("reserved");
  });

  it("accepts a bare Uint8Array signature (Solflare) and finds Solflare and Backpack", () => {
    expect(signatureBytes(sig)).toBe(sig);
    expect(signatureBytes({ signature: sig })).toBe(sig);
    expect(() => signatureBytes(new Uint8Array(10))).toThrow();
    const p = () => ({ connect: async () => true, signMessage: async () => sig });
    Object.assign(window, { solflare: p(), backpack: p() });
    expect(solanaWallets().map((w) => w.name)).toEqual(["Solflare", "Backpack"]);
  });

  it("a cancelled signature shows a plain message and posts nothing to verify", async () => {
    (window as unknown as Record<string, unknown>).solflare = { isSolflare: true, publicKey: { toString: () => WALLET },
      connect: async () => true, signMessage: async () => { throw new Error("User rejected the request."); } };
    serve({ "POST /api/members/gummy-welcome/wallet/challenge": [200, { challenge_id: 1, message: "m", expires_at: "" }] });
    view(status({ state: "need_wallet" }));
    await act(async () => { fireEvent.click(screen.getByText("Connect Solflare")); });
    await settle();
    expect(screen.getByRole("alert").textContent).toBe("Signing was cancelled. Nothing was sent.");
    expect(calls.some((c) => c.key.endsWith("/verify"))).toBe(false);
  });
});

describe("Passport chip", () => {
  it("links to the card on /earn, and hides once sent", async () => {
    serve({ "GET /api/members/gummy-welcome": [200, status({ state: "reserved", wallet: verified })] });
    const { container, unmount } = render(<GummyWelcomeChip />);
    await settle();
    expect(container.querySelector("a.gw-chip")!.getAttribute("href")).toBe("/earn#gummy-welcome");
    expect(container.textContent).toContain("Your 100 GUMMY is reserved");
    unmount();
    serve({ "GET /api/members/gummy-welcome": [200, status({ state: "sent", wallet: verified })] });
    const again = render(<GummyWelcomeChip />);
    await settle();
    expect(again.container.innerHTML).toBe("");
  });
});

describe("Join page banner (/join?offer=gummy)", () => {
  const providers = { google: { available: true, note: "", callback: "" }, x: { available: false, note: "", callback: "" },
    telegram: { available: true, note: "", bot: "pricechat_bot", mode: "deeplink" } };
  const join = async (search: string, s: GummyWelcomeStatus) => {
    window.history.replaceState(null, "", `/join${search}`);
    serve({
      "GET /api/members/session": [200, { signed_in: false, member: null }],
      "GET /api/members/auth/providers": [200, providers],
      "GET /api/members/gummy-welcome": [200, s],
      "POST /api/members/auth/telegram/start": [200, { request: 7, link: "https://t.me/pricechat_bot?start=pc_abc", expires_at: "" }],
    });
    const r = render(<MemoryRouter><JoinPage /></MemoryRouter>);
    await settle();
    return r;
  };

  it("shows the +100 GUMMY banner above the sign-in buttons, Telegram first", async () => {
    const { container } = await join("?via=telegram&offer=gummy&src=group", status());
    const banner = container.querySelector(".gw-join")!;
    expect(banner.textContent).toContain("+100 GUMMY");
    expect(banner.textContent).toContain("Create your free Price Chat Passport and claim 100 real GUMMY tokens.");
    const panel = container.querySelector(".lg-panel")!;
    expect(banner.compareDocumentPosition(panel) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(container.querySelector(".lg-social .site-provider")!.textContent!.trim()).toBe("Continue with Telegram");
  });

  it("no banner without offer=gummy (and no campaign request)", async () => {
    const { container } = await join("?via=telegram", status());
    expect(container.querySelector(".gw-join")).toBeNull();
    expect(calls.some((c) => c.key.includes("gummy-welcome"))).toBe(false);
  });

  it("no banner when the campaign isn't visible", async () => {
    const { container } = await join("?via=telegram&offer=gummy", status({ visible: false, mode: "off" }));
    expect(container.querySelector(".gw-join")).toBeNull();
  });
});
