import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { locate } from "../components/nav";
import { KiwiServicesAdminPage, TestRequestCard, CostPanel, FailuresPanel, GpuPanel, JobsPanel, PopularityPanel, QueuePanel, VpnUsagePanel, WorkerPanel, ago, costText, funnelText, secs,
  type JobStats, type KiwiReport, type Ops, type WorkerView } from "./KiwiServicesAdmin";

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
  services: TOOLS.map((k) => ({ service: k, name: k === "vpn" ? "Vortex VPN" : k === "ai" ? "AI Assistant" : k, users_30d: k === "vpn" ? 3 : 0, jobs_month: 0,
    units_month: 0, cost_month: 0, unpriced_jobs: 0, gpu_seconds_month: 0, limited_14d: 0, failed_month: 0 })),
  vpn: { month_gb: 1.5, servers: [], cap_gb: 50, cost_per_gb: null, connected_now: 1 },
  cost: { days: [], gpu_seconds_14d: 0, has_data: false },
  limits: {},
  promo: { funnel: [{ slot: "vpn", posts: 2, clicks: 5, people: 4, registered: 2, first_use: 1 }, { slot: "services", posts: 1, clicks: 0, people: 0, registered: 0, first_use: 0 }], plus_interest: 0 },
  notify: { ai: { waiting: 4, sent: 0 } },
  health: [{ service: "vpn", name: "Vortex VPN", status: "available", built: true, state: "up", up: 2, servers: 2 }],
  vortex: { customer_token_set: false, customer_online: false, public_on_owner_token: true },
  jobs: [job()],
  worker: worker(),
  ops: ops(),
});
const DAYS14 = Array.from({ length: 14 }, (_, i) => `2026-12-${String(4 + i).padStart(2, "0")}`);
const zeros = () => Array(14).fill(0) as number[];
/** An empty system: what production shows before anyone has used anything. */
const ops = (over: Partial<Ops> = {}): Ops => ({
  generated_at: "2026-12-17T12:00:00Z", days: DAYS14,
  active: { d1: { any: 2, ai: 0, vpn: 2 }, d7: { any: 3, ai: 1, vpn: 2 }, d30: { any: 3, ai: 1, vpn: 3 } },
  requests: [{ service: "ai", name: "AI Assistant", per_day: zeros(), total: 0, today: 0, refused: 0 }],
  queue: { queued: 0, running: 0, oldest_queued_s: null, oldest_running_s: null, jobs: [] },
  failures: { days: 7, done: 0, failed: 0, expired: 0, other: {}, rate: null, reasons: [], recent: [] },
  timings: { done: 0, run_p50_ms: null, run_p95_ms: null, total_p50_ms: null, total_p95_ms: null },
  gpu: { today_s: 0, d7_s: 0, month_s: 0, per_day: zeros(), jobs_reported: 0, jobs_not_reported: 0, name: null, mem_used_mb: null, mem_total_mb: null,
    util_pct: null, mem_peak_today_mb: null, mem_peak_7d_mb: null },
  estimate: { month: "2026-12", uses_defaults: true, total_usd: 48.65, gpu_usd_per_job: null,
    inputs: { spark_load_watts: { value: 200, default: true }, spark_idle_watts: { value: 40, default: true }, usd_per_kwh: { value: 0.15, default: true } },
    lines: [{ key: "gpu", label: "GPU work (this month so far)", usd: 0, formula: "0.0 GPU-s × 200 W ÷ 3,600,000 = 0.0000 kWh × $0.15/kWh" },
      { key: "spark_baseline", label: "Spark baseline (full month)", usd: 4.38, formula: "40 W × 730 h ÷ 1000 = 29.2 kWh × $0.15/kWh" },
      { key: "vpn_servers", label: "VPN servers (full month)", usd: 44.27, formula: "default: Hetzner list prices", default: true, items: [{ name: "hel1", usd: 15.09 }] }] },
  vpn: { registered: 3, active: { d1: 2, d7: 2, d30: 3 }, connected_now: 1, month: "2026-12", month_gb: 0, allowance_gb: 50, cap_set: false,
    accounts_with_traffic: 0, median_gb: null, top_gb: [], over_80pct: 0, at_allowance: 0 },
  worker: { ever: false, last_at: null, age_s: null, online: false, secure: false, kinds_online: [] },
  ...over,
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

describe("Admin › Vortex AI Services", () => {
  it("is in the admin navigation", () => {
    expect(locate("/kiwi-services").page.label).toBe("Vortex AI Services");
  });

  it("shows real numbers, no-data states, demand and the funnel", async () => {
    serve(() => [200, report()]);
    const { container } = render(<KiwiServicesAdminPage />);
    await flush();
    const text = container.textContent ?? "";
    expect(text).toMatch(/Registered3/);
    expect(text).toMatch(/Active today2/);
    expect(text).toMatch(/AI 0 · VPN 2/);
    expect(text).toMatch(/No data yet/);
    expect(text).toMatch(/No requests yet/);
    expect(text).toMatch(/queue is empty/);
    expect(text).toMatch(/No finished jobs yet/);
    expect(text).toMatch(/Spark workerNever connected/);
    expect(text).toMatch(/GPU memory nownot reported/);
    expect(text).toMatch(/No VPN data used this month yet/);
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

  it("sets how often the promotion runs, planned prices, and shows what is opening", async () => {
    const puts: unknown[] = [];
    const r = report();
    Object.assign(r.settings, { promo_every_days: 1, prices: { plus: null, pro: null }, launch: { ai: { stage: "open", detail: "answered a real request end to end" } } });
    vi.stubGlobal("fetch", vi.fn(async (_u: string, init?: RequestInit) => {
      if (init?.method === "PUT") puts.push(JSON.parse(String(init.body)));
      return new Response(JSON.stringify(r), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    render(<KiwiServicesAdminPage />);
    await flush();
    expect(screen.getByLabelText("Launch progress").textContent).toContain("ai: open");
    fireEvent.change(screen.getByLabelText("Promotion frequency"), { target: { value: "0" } });
    await flush();
    fireEvent.change(screen.getByLabelText("plus price"), { target: { value: "4.99" } });
    fireEvent.click(screen.getByText("Save prices"));
    await flush();
    expect(puts).toEqual([{ promo_every_days: 0 }, { prices: { plus: 4.99, pro: null } }]);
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

  it("offers Preview for every AI service, Document Analysis included, and never 'Open' to everyone", async () => {
    // Production's handlers (registry.HANDLERS) and the backend's AI list (registry.KINDS): owner 2026-12-18, "Admin does not allow me
    // to change the three AI services to Preview" (Document Analysis only had an Open button, refused without public confirmation).
    for (const aiList of [["ai", "audio", "docs", "images", "sec"], undefined]) {  // undefined: an older backend without ai_services
      calls.length = 0;
      const r = report();
      r.settings.handlers = ["account", "ai", "audio", "docs", "images", "sec", "vpn"];
      r.settings.ai_services = aiList;
      serve((key) => (key.startsWith("PUT") ? [200, r.settings] : [200, r]));
      render(<KiwiServicesAdminPage />);
      await flush();
      const rowOf = (name: string) => screen.getAllByRole("row").find((row) => row.querySelector("td")?.textContent === name)!;
      for (const name of ["AI Assistant", "sec", "docs"]) {
        const buttons = Array.from(rowOf(name).querySelectorAll("button")).map((b) => b.textContent);
        expect(buttons).toEqual(["Preview"]);
      }
      for (const key of ["ai", "sec", "docs"]) {
        const name = key === "ai" ? "AI Assistant" : key;
        fireEvent.click(rowOf(name).querySelector("button")!);
        await flush();
        expect(calls.some((c) => c.startsWith("PUT /api/kiwi/admin/settings") && c.includes(`"status":{"${key}":"preview"}`) && !c.includes("confirm_public"))).toBe(true);
      }
      cleanup();
    }
  });

  it("draws requests per service per day and the open queue with ages", () => {
    const per = zeros(); per[12] = 3; per[13] = 5;
    const o = ops({ requests: [{ service: "ai", name: "AI Assistant", per_day: per, total: 8, today: 5, refused: 1 }],
      queue: { queued: 1, running: 1, oldest_queued_s: 95, oldest_running_s: 40, jobs: [
        { id: "abcd1234", service: "sec", status: "queued", age_s: 95, running_s: null, lease_left_s: null, attempts: 0, worker_id: "" },
        { id: "ef567890", service: "images", status: "leased", age_s: 200, running_s: 40, lease_left_s: 170, attempts: 1, worker_id: "spark-kiwi-1" }] } });
    const pop = render(<PopularityPanel o={o} />);
    const row = pop.container.querySelector("tbody tr")?.textContent ?? "";
    expect(row).toMatch(/AI Assistant581/);
    expect(screen.getByLabelText("AI Assistant requests per day").children).toHaveLength(14);
    cleanup();
    const q = render(<QueuePanel o={o} workerOnline={false} />);
    const rows = Array.from(q.container.querySelectorAll("tbody tr")).map((r) => r.textContent ?? "");
    expect(rows[0]).toMatch(/abcd1234secqueued2 min—0—/);
    expect(rows[1]).toMatch(/running3 min40 s1spark-kiwi-1/);
    expect(q.container.textContent).toMatch(/worker is offline/);
    expect(ago(3700)).toBe("1 h 2 min");
  });

  it("shows failures with reasons and rate, timings, GPU only as reported", () => {
    const o = ops({ failures: { days: 7, done: 5, failed: 2, expired: 1, canceled: 3, other: {}, rate: 0.375,
      reasons: [{ service: "images", status: "expired", error: "no_worker", count: 1 }, { service: "ai", status: "failed", error: "timeout", count: 2 }],
      recent: [{ at: "2026-12-17T10:00:00Z", service: "ai", status: "failed", error: "timeout", attempts: 2, worker_id: "spark-kiwi-1" }] },
      timings: { done: 5, run_p50_ms: 3000, run_p95_ms: 10000, total_p50_ms: 3500, total_p95_ms: 10500 },
      gpu: { ...ops().gpu, today_s: 7.5, d7_s: 20, month_s: 31, per_day: [...zeros().slice(1), 7.5], jobs_reported: 4, jobs_not_reported: 1,
        name: "GB10", mem_used_mb: 12288, mem_total_mb: 122880, util_pct: 30, mem_peak_today_mb: 30720, mem_peak_7d_mb: null } });
    const f = render(<FailuresPanel o={o} />);
    expect(f.container.textContent).toMatch(/38% failure rate/);
    expect(f.container.textContent).toMatch(/5 done · 2 failed · 1 expired/);
    expect(f.container.textContent).toMatch(/3 cancelled by the customer while queued \(not failures, not in the rate\)/);
    expect(screen.getByLabelText("Failure reasons").textContent).toMatch(/no_worker no worker claimed it in 5 min1/);
    cleanup();
    const g = render(<GpuPanel o={o} />);
    const t = g.container.textContent ?? "";
    expect(t).toMatch(/3\.0 s · 10\.0 s/);
    expect(t).toMatch(/12\.0 GB of 120\.0 GB/);
    expect(t).toMatch(/Peak GPU memory30\.0 GBtoday · 7 days: not reported/);
    expect(t).toMatch(/1 finished job\(s\) this month came back without GPU seconds/);
  });

  it("labels the cost estimate, its formula and its defaults", () => {
    const c = render(<CostPanel o={ops()} />);
    const t = c.container.textContent ?? "";
    expect(t).toMatch(/estimate · uses defaults/);
    expect(t).toMatch(/load 200 W \(default\)/);
    expect(t).toMatch(/40 W × 730 h ÷ 1000/);
    expect(t).toMatch(/Total this month.*\$48\.65/);
    expect(screen.getAllByText("default").length).toBe(1);
  });

  it("shows Vortex VPN data against the allowance", () => {
    const v = render(<VpnUsagePanel o={ops({ vpn: { ...ops().vpn, month_gb: 47, accounts_with_traffic: 2, median_gb: 2, top_gb: [45, 2], over_80pct: 1 } })} />);
    const t = v.container.textContent ?? "";
    expect(t).toMatch(/Allowance50 GB a month/);
    expect(t).toMatch(/no cap set/);
    expect(t).toMatch(/top 45 GB, 2 GB · 1 at 80%\+ of the allowance/);
    expect(t).toMatch(/47\.0% of the active accounts' allowance used/);
  });

  it("formats a funnel", () => {
    expect(funnelText({ slot: "services", posts: 0, clicks: 0, people: 0, registered: 0, first_use: 0 })).toBe("0 posts → 0 clicks → 0 sign-ups → 0 first use");
  });
});

describe("Send a test request", () => {
  it("is disabled for a closed service and posts the owner's request for an open one", async () => {
    const calls: { url: string; body: string }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url: String(url), body: String(init?.body ?? "") });
      return new Response(JSON.stringify({ queued: true, detail: "Queued. AI Assistant's answer comes to your Telegram." }), { status: 200, headers: { "content-type": "application/json" } });
    }));
    const sent = vi.fn();
    const { rerender } = render(<TestRequestCard statuses={{ ai: "soon", sec: "soon", docs: "soon" }} onSent={sent} />);
    expect((screen.getByRole("button", { name: "Send to my Telegram" }) as HTMLButtonElement).disabled).toBe(true);
    rerender(<TestRequestCard statuses={{ ai: "preview", sec: "soon", docs: "soon" }} onSent={sent} />);
    fireEvent.click(screen.getByRole("button", { name: "Send to my Telegram" }));
    await flush();
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toContain("/kiwi/admin/test");
    expect(JSON.parse(calls[0].body)).toMatchObject({ service: "ai" });
    expect(sent).toHaveBeenCalled();
    expect(screen.getByText(/answer comes to your Telegram/)).toBeTruthy();
  });
});
