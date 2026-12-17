import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { locate } from "../components/nav";
import { KiwiServicesAdminPage, JobsPanel, WorkerPanel, costText, funnelText, secs, type JobStats, type KiwiReport, type WorkerView } from "./KiwiServicesAdmin";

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
  jobs: [job()],
  worker: worker(),
});
const job = (over: Partial<JobStats> = {}): JobStats => ({ service: "ai", kind: "ai.chat", name: "AI Assistant", today: 2, d7: 5, ok_7d: 4, failed_7d: 1,
  expired_7d: 0, open: 0, success_rate: 0.8, p50_ms: 8421, p95_ms: 12000, queue_p50_ms: 300, total_p50_ms: 9000, gpu_seconds_7d: 31.6,
  tokens_7d: 4000, cost_7d: null, unpriced_7d: 4, price_set: false, limit_hits_7d: 3, blocked_7d: 1, model: "gemma3:12b", ...over });
const worker = (over: Partial<WorkerView> = {}): WorkerView => ({ online: true, online_kinds: ["ai.chat"], accept_kinds: ["ai.chat"],
  price_chat_checks: { customer_token_set: "pass", tokens_distinct: "pass" },
  workers: [{ worker_id: "spark-kiwi-1", version: "1.0.0", at: "2026-12-17T10:00:00Z", age_s: 12, online: true, secure: true, kinds: ["ai.chat"],
    models: { "ai.chat": "gemma3:12b" }, gpu: { name: "GB10", util_pct: 12, mem_used_mb: 1234 },
    security: { passed: true, checked_at: "2026-12-17T10:00:00Z", summary: "all checks passed", checks: { no_inbound_ports: "pass", owner_data_mounted: "fail" } } }],
  ...over });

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

  it("shows the Spark worker: online, heartbeat, kinds, models, GPU and each security check", () => {
    const { container } = render(<WorkerPanel w={worker()} />);
    const text = container.textContent ?? "";
    expect(text).toMatch(/Online/);
    expect(text).toMatch(/last heartbeat 12 s ago/);
    expect(text).toMatch(/ai\.chat gemma3:12b/);
    expect(text).toMatch(/GPU: GB10 · 12% busy · 1234 MB used/);
    const checks = screen.getByLabelText("Security checks of spark-kiwi-1").textContent ?? "";
    expect(checks).toMatch(/no inbound ports\s*pass/);
    expect(checks).toMatch(/owner data mounted\s*fail/);
    expect(screen.getByLabelText("Price Chat checks").textContent).toMatch(/tokens distinct\s*pass/);
  });

  it("says plainly when no worker has been heard from", () => {
    const { container } = render(<WorkerPanel w={worker({ online: false, online_kinds: [], workers: [] })} />);
    expect(container.textContent).toMatch(/Offline/);
    expect(container.textContent).toMatch(/No heartbeat yet/);
  });

  it("shows per-service jobs, timings, GPU and an honest cost", () => {
    const { container } = render(<JobsPanel jobs={[job(), job({ service: "images", name: "Images", price_set: true, cost_7d: 0.0123, success_rate: null, p50_ms: null })]} />);
    const rows = Array.from(container.querySelectorAll("tbody tr")).map((r) => r.textContent ?? "");
    expect(rows[0]).toMatch(/AI Assistant25/);
    expect(rows[0]).toMatch(/80%8\.4 s12\.0 s0\.3 s31\.6no price set31gemma3:12b/);
    expect(rows[1]).toMatch(/—/);
    expect(rows[1]).toMatch(/\$0\.0123/);
    expect(secs(null)).toBe("—");
    expect(costText(job({ price_set: true, cost_7d: null }))).toBe("—");
  });

  it("previews a built AI service and asks before making it public", async () => {
    const r = report();
    r.settings.handlers = ["account", "vpn", "ai", "sec", "images", "audio"];
    r.settings.statuses.sec = "preview";
    serve((key) => (key.startsWith("PUT") ? [200, r.settings] : [200, r]));
    const confirm = vi.fn(() => true);
    vi.stubGlobal("confirm", confirm);
    render(<KiwiServicesAdminPage />);
    await flush();
    expect(screen.getAllByRole("button", { name: "Preview" })).toHaveLength(3);
    fireEvent.click(screen.getAllByRole("button", { name: "Preview" })[0]);
    await flush();
    expect(calls.some((c) => c.startsWith("PUT /api/kiwi/admin/settings") && c.includes('"status":{"ai":"preview"}') && !c.includes("confirm_public"))).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Make public" }));
    await flush();
    expect(confirm).toHaveBeenCalled();
    expect(calls.some((c) => c.includes('"status":{"sec":"available"},"confirm_public":true'))).toBe(true);
    expect(screen.getAllByText("Preview").length).toBeGreaterThan(0);  // the sec badge
  });

  it("formats a funnel", () => {
    expect(funnelText({ slot: "services", posts: 0, clicks: 0, people: 0, registered: 0, first_use: 0 })).toBe("0 posts → 0 clicks → 0 sign-ups → 0 first use");
  });
});
