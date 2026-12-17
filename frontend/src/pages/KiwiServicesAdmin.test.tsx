import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { locate } from "../components/nav";
import { KiwiServicesAdminPage, funnelText, type KiwiReport } from "./KiwiServicesAdmin";

/** TEST FIXTURES only: a fake Kiwi Services admin API. */
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const flush = async () => { for (let i = 0; i < 4; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };

const TOOLS = ["vpn", "ai", "stocks", "sec", "images", "video", "audio", "docs"];
const report = (): KiwiReport => ({
  settings: { mode: "preview", statuses: Object.fromEntries(TOOLS.map((k) => [k, k === "vpn" ? "available" : "soon"])) as KiwiReport["settings"]["statuses"],
    handlers: ["account", "vpn"], allowances: { member: { ai: { limit: 10, period: "day" } }, plus: {}, pro: {} },
    tiers: { member: { name: "Member", active: true, entitlement: null } }, costs: { gpu_usd_per_hour: null }, vpn_cost_per_gb: null, rest_days: [6] },
  registered: { total: 3, in_group: 2, per_day: [{ day: "2026-12-17", new: 1, active: 2 }] },
  active: { dau: 2, wau: 3, mau: 3 },
  services: TOOLS.map((k) => ({ service: k, name: k === "vpn" ? "KiwiVPN" : k === "ai" ? "AI Assistant" : k, users_30d: k === "vpn" ? 3 : 0, jobs_month: 0,
    units_month: 0, cost_month: 0, unpriced_jobs: 0, gpu_seconds_month: 0, limited_14d: 0, failed_month: 0 })),
  vpn: { month_gb: 1.5, servers: [], cap_gb: 50, cost_per_gb: null, connected_now: 1 },
  cost: { days: [], gpu_seconds_14d: 0, has_data: false },
  limits: {},
  promo: { funnel: [{ slot: "vpn", posts: 2, clicks: 5, people: 4, registered: 2, first_use: 1 }, { slot: "services", posts: 1, clicks: 0, people: 0, registered: 0, first_use: 0 }], plus_interest: 0 },
  notify: { ai: { waiting: 4, sent: 0 } },
  health: [{ service: "vpn", name: "KiwiVPN", status: "available", built: true, state: "up", up: 2, servers: 2 }],
  vortex: { customer_token_set: false, customer_online: false, public_on_owner_token: true },
});

let calls: string[] = [];
function serve(handler: (key: string) => [number, unknown]) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${input}`;
    calls.push(`${key} ${init?.body ?? ""}`.trim());
    const [status, body] = handler(key);
    return new Response(JSON.stringify(body), { status });
  }));
}

describe("Admin › Kiwi Services", () => {
  it("is in the admin navigation", () => {
    expect(locate("/kiwi-services").page.label).toBe("Kiwi Services");
  });

  it("shows real numbers, no-data states, demand and the funnel", async () => {
    serve(() => [200, report()]);
    const { container } = render(<KiwiServicesAdminPage />);
    await flush();
    const text = container.textContent ?? "";
    expect(text).toMatch(/Registered3/);
    expect(text).toMatch(/Used Kiwi today2/);
    expect(text).toMatch(/No data yet/);
    expect(text).toMatch(/4 waiting · 0 sent/);
    expect(text).toMatch(/2 posts → 5 clicks → 2 sign-ups → 1 first use/);
    expect(text).toMatch(/Preview/);
    expect(text).not.toMatch(/free/i);
  });

  it("can't open a service that isn't built, and saves allowances", async () => {
    serve((key) => (key.startsWith("PUT") ? [200, report().settings] : [200, report()]));
    render(<KiwiServicesAdminPage />);
    await flush();
    const open = screen.getAllByRole("button", { name: "Open" });
    expect(open.every((b) => (b as HTMLButtonElement).disabled)).toBe(true);
    fireEvent.change(screen.getByLabelText("ai limit"), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await flush();
    expect(calls.some((c) => c.startsWith("PUT /api/kiwi/admin/settings") && c.includes('"ai":{"limit":5,"period":"day"}'))).toBe(true);
  });

  it("formats a funnel", () => {
    expect(funnelText({ slot: "services", posts: 0, clicks: 0, people: 0, registered: 0, first_use: 0 })).toBe("0 posts → 0 clicks → 0 sign-ups → 0 first use");
  });
});
