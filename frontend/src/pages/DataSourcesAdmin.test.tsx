import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { locate } from "../components/nav";
import { DataSourcesAdminPage, filterSources, parseParams, type Detail, type ListResponse, type SourceSummary } from "./DataSourcesAdmin";

/** TEST FIXTURES only: a fake Data Sources admin API. */
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const flush = async () => { for (let i = 0; i < 5; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };

export const src = (over: Partial<SourceSummary> = {}): SourceSummary => ({
  key: "fred", name: "FRED", kind: "official", builtin: true, enabled: true, terms: "commercial_ok", licence_class: "cleared", owner_confirmed: false,
  health: { state: "ok", last_success_at: "2026-12-17T10:00:00Z", last_error: null, error_streak: 0, p50_ms: 210, rate_limited: false },
  series_count: 31, used_by: ["Originals discovery (growth.primary.fred)", "fact gate"], auth_type: "query", endpoints: 0, collectors: [], ...over,
});
export const list = (): ListResponse => ({
  sources: [
    src(),
    src({ key: "hyperliquid", name: "Hyperliquid", kind: "market", licence_class: "commercial_ok_unconfirmed", series_count: 423, used_by: ["Market Memory (growth.collect)", "market lane"],
      health: { state: "unknown", last_success_at: null, last_error: null, error_streak: 0, p50_ms: null, rate_limited: false }, auth_type: "none" }),
    src({ key: "rss:coindesk", name: "CoinDesk", kind: "news", terms: "non_commercial", licence_class: "non_commercial", series_count: 0, used_by: ["News Desk"],
      health: { state: "error", last_success_at: "2026-12-07T10:00:00Z", last_error: "HTTP 429", error_streak: 240, p50_ms: null, rate_limited: false }, auth_type: "none" }),
    src({ key: "yahoo", name: "Yahoo Finance", kind: "market", terms: "non_commercial", licence_class: "non_commercial", enabled: false, series_count: 0, used_by: [],
      health: { state: "unknown", last_success_at: null, last_error: null, error_streak: 0, p50_ms: null, rate_limited: false }, auth_type: "none" }),
  ],
  kinds: ["official", "market", "news", "discovery"], licence_classes: ["cleared", "commercial_ok_unconfirmed", "non_commercial", "licence_needed", "unknown"],
  env_confirmed: ["alternative_me", "eia", "exchange_announcements", "fred", "sec_edgar"], tools: 16,
});
export const detail = (over: Partial<Detail> = {}): Detail => ({
  ...src({ key: "hyperliquid", name: "Hyperliquid", kind: "market", licence_class: "commercial_ok_unconfirmed", series_count: 2, auth_type: "none", used_by: ["Market Memory (growth.collect)"] }),
  base_url: "https://api.hyperliquid.xyz/info", terms_url: "https://app.hyperliquid.xyz/terms", attribution: "Data: Hyperliquid", schedule_seconds: 0, rate_limit_per_min: 60,
  internal_use: true, endpoints_detail: [],
  auth: { type: "none", param: "", secret_name: "", configured: null, source: null, saved_at: null },
  health_detail: { state: "ok", last_success_at: "2026-12-17T10:00:00Z", error_streak: 0, calls: 12, errors: 1, p50_ms: 180, rate_limited: false,
    rate_limit: { last_429_at: "2026-12-17T09:00:00Z", retry_after_s: 60 }, recent: [{ at: "2026-12-17T10:00:00Z", ok: true, status: 200, ms: 180 }] },
  licence: { terms: "commercial_ok", licence_class: "commercial_ok_unconfirmed", note: "public info API; attribution 'Data: Hyperliquid'", terms_url: "https://app.hyperliquid.xyz/terms",
    attribution: "Data: Hyperliquid", publish_rule: "confirmed", owner_confirmed: false, confirmed_by: null, confirmed_at: null, env_confirmed: false,
    uses: { internal: { ok: true, reason: "terms permit it", licence_class: "commercial_ok_unconfirmed" }, detect: { ok: true, reason: "terms cleared", licence_class: "x" },
      publish: { ok: false, reason: "awaiting owner confirmation", licence_class: "x" }, investigate: { ok: true, reason: "private evidence only", licence_class: "x" } } },
  series: [{ key: "px:BTC:close", points: 1000, first_day: "2023-01-01", last_day: "2026-12-16" }, { key: "px:ETH:close", points: 1000, first_day: "2023-01-01", last_day: "2026-12-16" }],
  tools: [{ name: "market_memory.candles", description: "Price candles", source_key: "hyperliquid", licence_class: "commercial_ok_unconfirmed", available: true, why_not: null,
    parameters: { properties: { symbol: {}, interval: {}, start: {}, end: {} }, required: ["symbol"] } }],
  meta: {}, last_test: null, test_available: true, ...over,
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

describe("Admin › Data Sources", () => {
  it("is in the admin navigation under System", () => {
    const at = locate("/data-sources");
    expect(at.page.label).toBe("Data Sources");
    expect(at.area.key).toBe("system");
  });

  it("lists every source with licence, health, last success, series and used-by", async () => {
    serve(() => [200, list()]);
    render(<DataSourcesAdminPage />);
    await flush();
    const table = screen.getByRole("table", { name: "Data sources" });
    const text = table.textContent ?? "";
    expect(text).toMatch(/FRED/);
    expect(text).toMatch(/commercial OK · unconfirmed/);
    expect(text).toMatch(/240×/);
    expect(text).toMatch(/423/);
    expect(within(table).getAllByRole("img", { name: /health:/ })).toHaveLength(4);
    expect(screen.getByText(/confirmed on the server: alternative_me, eia/)).toBeTruthy();
    expect(within(table).getAllByText("never").length).toBe(2);  // honest: no success recorded
  });

  it("filters by kind, licence, enabled, health and text", () => {
    const rows = list().sources;
    const all = { kind: "all", licence: "all", enabled: "all", health: "all", q: "" };
    expect(filterSources(rows, { ...all, kind: "news" }).map((s) => s.key)).toEqual(["rss:coindesk"]);
    expect(filterSources(rows, { ...all, licence: "cleared" }).map((s) => s.key)).toEqual(["fred"]);
    expect(filterSources(rows, { ...all, enabled: "off" }).map((s) => s.key)).toEqual(["yahoo"]);
    expect(filterSources(rows, { ...all, health: "error" }).map((s) => s.key)).toEqual(["rss:coindesk"]);
    expect(filterSources(rows, { ...all, q: "market lane" }).map((s) => s.key)).toEqual(["hyperliquid"]);
  });

  it("opens a source: tools, health, series and the licence with the owner's confirmation", async () => {
    serve((key) => key.includes("/confirm") ? [200, { ...detail(), effect: "publishable: terms cleared and confirmed" }]
      : key.includes("/admin/datasources/hyperliquid") ? [200, detail()] : [200, list()]);
    vi.stubGlobal("confirm", vi.fn(() => true));
    render(<DataSourcesAdminPage />);
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Open Hyperliquid" }));
    await flush();
    expect(screen.getByText("This source needs no key.")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Endpoints" }));
    expect(screen.getByRole("table", { name: "Tools" }).textContent).toMatch(/market_memory\.candles.*symbol\*/);
    fireEvent.click(screen.getByRole("tab", { name: "Health" }));
    expect(document.body.textContent).toMatch(/12 requests · 1 errors/);
    fireEvent.click(screen.getByRole("tab", { name: "Series" }));
    expect(screen.getByRole("table", { name: "Series" }).textContent).toMatch(/px:BTC:close1000/);
    fireEvent.click(screen.getByRole("tab", { name: "Licence" }));
    expect(screen.getByRole("table", { name: "Uses" }).textContent).toMatch(/publishnoawaiting owner confirmation/);
    expect(screen.getByText("awaiting your confirmation")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Confirm for publication" }));
    await flush();
    expect(calls.some((c) => c.startsWith("POST /api/admin/datasources/hyperliquid/confirm") && c.includes('"confirmed":true'))).toBe(true);
    expect(screen.getByRole("status").textContent).toMatch(/publishable/);
  });

  it("saves a key without ever showing it, and runs a test", async () => {
    const keyed = detail({ key: "eia", name: "U.S. EIA", auth_type: "query",
      auth: { type: "query", param: "api_key", secret_name: "ds.eia.api_key", field: "api_key", configured: false, source: null, saved_at: null, env_name: "EIA_API_KEY" } });
    serve((key) => key.startsWith("PUT") ? [200, { auth: { ...keyed.auth, configured: true, source: "dashboard" } }]
      : key.includes("/test") ? [200, { ok: true, status: 200, ms: 321, url: "https://api.eia.gov/v2/seriesid/PET.RWTC.D?api_key=***", rows_count: 22, tool: "eia.series",
        sample: [{ date: "2026-12-15", value: 71.2 }], error: null }]
      : key.includes("/admin/datasources/eia") ? [200, keyed] : [200, { ...list(), sources: [src({ key: "eia", name: "U.S. EIA" })] }]);
    render(<DataSourcesAdminPage />);
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Open U.S. EIA" }));
    await flush();
    expect(screen.getByText("missing")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: "sekret-1" } });
    fireEvent.click(screen.getByRole("button", { name: "Save key" }));
    await flush();
    expect(calls.some((c) => c.startsWith("PUT /api/admin/datasources/eia/credential") && c.includes("sekret-1"))).toBe(true);
    expect(document.body.textContent).not.toMatch(/sekret-1/);
    fireEvent.click(screen.getByRole("tab", { name: "Test" }));
    fireEvent.click(screen.getByRole("button", { name: "Run test" }));
    await flush();
    expect(document.body.textContent).toMatch(/HTTP 200 · 321 ms · 22 rows · via eia\.series/);
    expect(screen.getByRole("table", { name: "Sample rows" }).textContent).toMatch(/2026-12-1571.2/);
  });

  it("adds an API from the form", async () => {
    serve((key) => key === "POST /api/admin/datasources" ? [200, detail({ key: "demo", name: "Demo" })] : key.includes("/admin/datasources/demo") ? [200, detail({ key: "demo", name: "Demo" })] : [200, list()]);
    render(<DataSourcesAdminPage />);
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "+ Add API" }));
    fireEvent.change(screen.getByLabelText("Key"), { target: { value: "demo" } });
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Demo" } });
    fireEvent.change(screen.getByLabelText("Base URL"), { target: { value: "https://api.example.com" } });
    fireEvent.change(screen.getByLabelText("Path"), { target: { value: "/v1/{id}" } });
    fireEvent.change(screen.getByLabelText("Parameters"), { target: { value: "id:string*\nstart:date" } });
    fireEvent.click(screen.getByRole("button", { name: "Add source" }));
    await flush();
    const post = calls.find((c) => c.startsWith("POST /api/admin/datasources "));
    expect(post).toMatch(/"key":"demo"/);
    expect(post).toMatch(/"params":\[\{"name":"id","type":"string","required":true\},\{"name":"start","type":"date","required":false\}\]/);
  });

  it("parses parameter lines", () => {
    expect(parseParams(" id*\nn:integer\n\n")).toEqual([{ name: "id", type: "string", required: true }, { name: "n", type: "integer", required: false }]);
  });

  it("says so when nothing matches", async () => {
    serve(() => [200, { ...list(), sources: [] }]);
    render(<DataSourcesAdminPage />);
    await flush();
    expect(screen.getByText("No source matches these filters.")).toBeTruthy();
  });
});
