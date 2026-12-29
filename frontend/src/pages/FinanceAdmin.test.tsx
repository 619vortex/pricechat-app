import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { FinanceAdminPage, usd, type FinanceData } from "./FinanceAdmin";

/** TEST FIXTURES only: a fake Finance API with made-up costs, wallets, readings and prices. */
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });
const flush = async () => { for (let i = 0; i < 4; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };

const WALLET = "9xQeWvG816bUx9EPjHmaT23yvVM2ZWbrrpZb9PusVFin";
const options: FinanceData["options"] = {
  categories: { hosting: "Hosting", vpn_servers: "VPN servers", subscriptions: "Subscriptions", ai: "AI" },
  projects: { price_chat: "Price Chat", kiwi_vpn: "Vortex VPN", shared: "Shared" },
  currencies: ["USD", "EUR", "SOL"], cadences: { monthly: "Monthly", yearly: "Yearly", usage: "Usage", one_off: "One-off" },
  readings: { "": "None", hetzner: "Hetzner Cloud API" }, statuses: ["active", "cancelled"],
};
const data = (over: Partial<FinanceData> = {}): FinanceData => ({
  summary: {
    run_rate_usd: 44.27, by_project: { kiwi_vpn: 44.27 }, by_category: { vpn_servers: 44.27 }, live_usd: {},
    missing_amount: ["Railway", "GitHub Pro"], not_counted_no_price: [], one_off: [], renewals: [
      { id: 3, vendor: "Apple Developer Program", date: "2026-12-10", amount: null, currency: "USD", days: 8, overdue: false }],
    wallets_usd: 310, wallets_partly_unpriced: false, months: { this_month_measured_usd: 1.25, last_month_measured_usd: 9.5 },
  },
  costs: [
    { id: 1, vendor: "Hetzner Cloud: ash1 (kiwi-ash1)", category: "vpn_servers", project: "kiwi_vpn", amount: 21.09, currency: "USD", cadence: "monthly",
      next_renewal: null, status: "active", notes: "cpx11", billing_url: "https://console.hetzner.cloud/", reading: "hetzner", seeded: true, monthly_usd: 21.09, counted: "amount" },
    { id: 2, vendor: "Railway", category: "hosting", project: "price_chat", amount: null, currency: "USD", cadence: "usage", next_renewal: null,
      status: "active", notes: "", billing_url: "", reading: "railway", seeded: true, monthly_usd: null, counted: "unknown" },
    { id: 4, vendor: "Old thing", category: "subscriptions", project: "shared", amount: 5, currency: "USD", cadence: "monthly", next_renewal: null,
      status: "cancelled", notes: "", billing_url: "", reading: "", seeded: false, monthly_usd: null, counted: "cancelled" },
  ],
  wallets: [{ id: 7, label: "Ops wallet", chain: "solana", address: WALLET, source: "added", purpose: "fees", sol: 2, gummy: 5000, sol_usd: 300,
    gummy_usd: 10, total_usd: 310, read_at: "2026-12-02T10:00:00Z", error: null, explorer: `https://solscan.io/account/${WALLET}` }],
  readings: [
    { key: "hetzner", label: "Hetzner Cloud (Vortex VPN servers)", status: "not_connected", read_at: null, error: null, note: "Set HCLOUD_TOKEN on Railway",
      this_month_usd: null, last_month_usd: null, monthly_usd: null, basis: null, details: {} },
    { key: "vercel", label: "Vercel (website and admin)", status: "error", read_at: null, error: "Couldn't read Vercel (HTTP 403).", note: null,
      this_month_usd: null, last_month_usd: null, monthly_usd: null, basis: null, details: {} },
    { key: "ai", label: "AI (Anthropic / OpenAI calls on the ledger)", status: "ok", read_at: "2026-12-02T10:00:00Z", error: null, note: null,
      this_month_usd: 1.25, last_month_usd: 9.5, monthly_usd: 9.5, basis: "last month's actual", details: { by_purpose: { "intel.analyze": { this_month: 1.25, last_month: 9.5 } } } },
  ],
  revenue: [{ key: "kiwi_revenue", label: "Vortex VPN payments received", status: "ok", read_at: "2026-12-02T10:00:00Z", error: null, note: null,
    this_month_usd: 0, last_month_usd: 12, monthly_usd: null, basis: null, details: {} }],
  prices: { SOL: 150, GUMMY: 0.002, EUR: 1.1, errors: [] },
  options,
  generated_at: "2026-12-02T10:00:00Z",
  ...over,
});

let calls: { key: string; body?: string }[] = [];
function serve(d: FinanceData, fail?: Record<string, [number, string]>) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${input}`;
    calls.push({ key, body: init?.body as string | undefined });
    if (fail?.[key]) return new Response(JSON.stringify({ detail: fail[key][1] }), { status: fail[key][0] });
    if (key.startsWith("GET")) return new Response(JSON.stringify(d), { status: 200 });
    return new Response(JSON.stringify({ ok: true, id: 99 }), { status: 200 });
  }));
}

describe("Admin › System › Finance", () => {
  it("leads with the run-rate, then the breakdowns, costs without an amount, wallets and readings with their errors", async () => {
    serve(data());
    render(<FinanceAdminPage />);
    await flush();
    expect(screen.getByText("Monthly run-rate")).toBeTruthy();
    expect(screen.getAllByText("$44.27").length).toBeGreaterThan(0);
    expect(screen.getByText(/Set the amount for: Railway, GitHub Pro/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "set the amount" })).toBeTruthy();
    expect(screen.queryByText("Old thing")).toBeNull();  // cancelled items are folded away
    expect(screen.getByText("Apple Developer Program · 2026-12-10")).toBeTruthy();
    const link = screen.getByTitle(WALLET) as HTMLAnchorElement;
    expect(link.href).toBe(`https://solscan.io/account/${WALLET}`);
    expect(screen.getByText("Couldn't read Vercel (HTTP 403).")).toBeTruthy();
    expect(screen.getByText(/Set HCLOUD_TOKEN/)).toBeTruthy();
    expect(screen.getByText("intel.analyze")).toBeTruthy();
    expect(usd(1234.5)).toBe("$1,234.50");
  });

  it("adds a cost with an unknown amount as null, and cancels one", async () => {
    serve(data());
    render(<FinanceAdminPage />);
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Add a cost" }));
    const form = screen.getByRole("form", { name: "New cost" });
    fireEvent.change(within(form).getByLabelText("Vendor"), { target: { value: "  EDIS hel2 " } });
    fireEvent.change(within(form).getByLabelText("Currency"), { target: { value: "EUR" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    await flush();
    const post = calls.find((c) => c.key === "POST /api/finance/costs")!;
    expect(JSON.parse(post.body!)).toMatchObject({ vendor: "EDIS hel2", currency: "EUR", amount: null, next_renewal: null });

    const row = screen.getByText("Hetzner Cloud: ash1 (kiwi-ash1)").closest("tr")!;
    fireEvent.click(within(row).getByRole("button", { name: "Cancel" }));
    await flush();
    const patch = calls.find((c) => c.key === "PATCH /api/finance/costs/1")!;
    expect(JSON.parse(patch.body!)).toEqual({ status: "cancelled" });
  });

  it("edits an amount and refuses a negative one before sending", async () => {
    serve(data());
    render(<FinanceAdminPage />);
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "set the amount" }));
    const form = screen.getByRole("form", { name: "Edit Railway" });
    fireEvent.change(within(form).getByLabelText("Amount"), { target: { value: "-3" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    await flush();
    expect(within(form).getByRole("alert").textContent).toMatch(/0 or more/);
    expect(calls.some((c) => c.key.startsWith("PATCH"))).toBe(false);
    fireEvent.change(within(form).getByLabelText("Amount"), { target: { value: "5" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    await flush();
    expect(JSON.parse(calls.find((c) => c.key === "PATCH /api/finance/costs/2")!.body!)).toMatchObject({ amount: 5, vendor: "Railway" });
  });

  it("tracks a wallet, shows the server's refusal, and reads again on request", async () => {
    serve(data(), { "POST /api/finance/wallets": [400, "That isn't a Solana wallet address."] });
    render(<FinanceAdminPage />);
    await flush();
    const form = screen.getByRole("form", { name: "Track a wallet" });
    fireEvent.change(within(form).getByLabelText("Name"), { target: { value: "Treasury 2" } });
    fireEvent.change(within(form).getByLabelText("Solana address"), { target: { value: "0x" + "1".repeat(40) } });
    fireEvent.click(within(form).getByRole("button", { name: "Track wallet" }));
    await flush();
    expect(within(form).getByRole("alert").textContent).toMatch(/isn't a Solana wallet address/);

    fireEvent.click(screen.getByRole("button", { name: "Read again" }));
    await flush();
    expect(calls.some((c) => c.key === "GET /api/finance?refresh=true")).toBe(true);
  });
});
