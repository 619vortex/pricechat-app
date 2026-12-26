import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { AlertsGoNowhere, TelegramLaunch, VpnAdminPage, type VpnOverview, type VpnTelegramReport } from "./VpnAdmin";

/** TEST FIXTURES only: a fake Kiwi VPN admin API. No real agents, tokens or certificates. */
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const flush = async () => { for (let i = 0; i < 4; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const open = async (name: RegExp) => { fireEvent.click(screen.getByRole("tab", { name })); await flush(); };

const SERVER = { id: 3, name: "Auckland 1", region: "New Zealand", country_code: "NZ", endpoint_host: "203.0.113.10", listen_port: 51820,
  agent_url: "https://203.0.113.10:8443", capacity: 250, enabled: true, online: true, last_seen: new Date().toISOString(), last_error: null,
  devices: 12, active_24h: 5, adblock: false };
const overview = (over: Partial<VpnOverview> = {}): VpnOverview => ({
  settings: { enabled: false, payments_enabled: false, max_devices: 3, monthly_cap_gb: 0 },
  servers: [SERVER], totals: { devices: 12, members: 9, active_24h: 5 }, ...over,
});

let calls: string[] = [];
function serve(handler: (key: string, body: string | undefined) => [number, unknown]) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${input}`;
    calls.push(`${key} ${init?.body ?? ""}`.trim());
    const [status, body] = handler(key, init?.body as string | undefined);
    return new Response(status === 204 ? null : JSON.stringify(body), { status });
  }));
}

describe("VPN admin: access, payments, customers and blocking", () => {
  const CUSTOMER = { id: 4, anonymous: true, label: "Anonymous #4", state: "active", paid_until: "2026-12-03T00:00:00Z", lapsed_at: null, has_card: false, payments: 1, paid_usd: 9.99,
    devices: [{ id: 8, name: "phone", server: "Helsinki 1", ip: "10.66.0.2", last_handshake: new Date().toISOString(), rx_bytes: 5, tx_bytes: 5 }] };
  const PAYMENT = { id: 2, provider: "nowpayments", network: "solana", amount_usd: 9.99, paid_usd: 9.99, status: "credited", days: 30, created_at: "2026-11-03T00:00:00Z", credited_at: "2026-11-03T00:00:00Z", account: "Anonymous #4" };
  const api = (key: string): [number, unknown] => {
    if (key.endsWith("/customers")) return [200, { items: [CUSTOMER] }];
    if (key.endsWith("/payments")) return [200, { items: [PAYMENT, { ...PAYMENT, id: 1, account: null }] }];
    if (key.includes("/block") || key.startsWith("DELETE")) return [200, { id: 4, status: "blocked", devices_removed: 1 }];
    return [200, overview({ settings: { enabled: false, payments_enabled: true, max_devices: 3, monthly_cap_gb: 0 } })];
  };
  const CAN_PAY = { paying: 1, anonymous: 2, revenue_30d_usd: 9.99, usdt: true, card: false };

  it("shows closed and free by default, and asks before opening it", async () => {
    const seen: string[] = [];
    vi.stubGlobal("confirm", (m: string) => { seen.push(m); return false; });
    serve(() => [200, overview({ billing: CAN_PAY })]);
    const { container } = render(<VpnAdminPage />);
    await flush();
    expect(container.textContent).toMatch(/Access.*Closed/);
    expect(container.textContent).toMatch(/Payments.*Off · free/);
    fireEvent.click(screen.getByLabelText("VPN open"));
    await flush();
    expect(seen[0]).toMatch(/Open Vortex VPN\? Anyone with a Passport can use it for free/);
    expect(calls.some((c) => c.startsWith("PUT"))).toBe(false);  // declined: nothing sent
  });

  it("says free means community members when the server limits it to them", async () => {
    const seen: string[] = [];
    vi.stubGlobal("confirm", (m: string) => { seen.push(m); return false; });
    const free = { payments_enabled: false, trial_enabled: false, max_devices: 3, monthly_cap_gb: 50, free_scope: "community" as const };
    serve(() => [200, overview({ billing: CAN_PAY, settings: { enabled: true, ...free } })]);
    const view = render(<VpnAdminPage />);
    await flush();
    expect(view.container.textContent).toMatch(/Community members can sign in at \/vpn and connect\./);
    view.unmount();
    serve(() => [200, overview({ billing: CAN_PAY, settings: { enabled: false, ...free } })]);
    render(<VpnAdminPage />);
    await flush();
    fireEvent.click(screen.getByLabelText("VPN open"));
    await flush();
    expect(seen[0]).toMatch(/Open Vortex VPN\? Price Chat community members \(a Passport linked to a Telegram account in the group\) can use it for free/);
  });

  it("turns payments on after warning who loses access, and it applies at once", async () => {
    let s = overview({ billing: CAN_PAY });
    const seen: string[] = [];
    vi.stubGlobal("confirm", (m: string) => { seen.push(m); return true; });
    serve((key, body) => {
      if (key === "PUT /api/vpn/admin/settings") { s = { ...s, settings: { ...s.settings, ...JSON.parse(body!) } }; return [200, s.settings]; }
      return [200, s];
    });
    const { container } = render(<VpnAdminPage />);
    await flush();
    fireEvent.click(screen.getByLabelText("Payments on"));
    await flush();
    expect(seen[0]).toMatch(/Anyone without paid time loses access within 5 minutes/);
    expect(calls).toContain('PUT /api/vpn/admin/settings {"payments_enabled":true}');
    expect(container.textContent).toMatch(/On · \$9\.99 for 30 days/);
  });

  it("in payments' test mode says only the owner and testers can pay, before and after", async () => {
    let s = overview({ billing: CAN_PAY, settings: { enabled: true, payments_enabled: false, payments_public: false, max_devices: 3, monthly_cap_gb: 0 } });
    const seen: string[] = [];
    vi.stubGlobal("confirm", (m: string) => { seen.push(m); return true; });
    serve((key, body) => {
      if (key === "PUT /api/vpn/admin/settings") { s = { ...s, settings: { ...s.settings, ...JSON.parse(body!) } }; return [200, s.settings]; }
      return [200, s];
    });
    const { container } = render(<VpnAdminPage />);
    await flush();
    fireEvent.click(screen.getByLabelText("Payments on"));
    await flush();
    expect(seen[0]).toMatch(/test mode.*Only you.*and named testers.*Nothing changes for anyone else/);
    expect(container.textContent).toMatch(/On · test: only you and testers/);
    expect(container.textContent).toMatch(/VPN_PAYMENTS_PUBLIC=true on the server, after the first real payment is verified/);
  });

  it("won't let payments be switched on with no way to take one", async () => {
    serve(() => [200, overview({ billing: { ...CAN_PAY, usdt: false } })]);
    const { container } = render(<VpnAdminPage />);
    await flush();
    expect((screen.getByLabelText("Payments on") as HTMLInputElement).disabled).toBe(true);
    expect(container.textContent).toMatch(/Add the NOWPayments keys/);
  });

  it("makes a device here and shows its config once", async () => {
    vi.stubGlobal("confirm", () => true);
    serve((key) => {
      if (key === "POST /api/vpn/admin/devices") return [201, { device: { id: 9, name: "My phone" }, config: "[Interface]\nPrivateKey = fixture-not-real\n", filename: "kiwi-my-phone.conf" }];
      return [200, overview()];
    });
    render(<VpnAdminPage />);
    await flush();
    const create = screen.getByRole("button", { name: "Create device" }) as HTMLButtonElement;
    expect(create.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Device name"), { target: { value: " My phone " } });
    fireEvent.click(create);
    await flush();
    expect(calls).toContain('POST /api/vpn/admin/devices {"name":"My phone","server_id":3}');
    expect(screen.getByRole("heading", { name: "My phone is ready" })).toBeTruthy();
    expect(document.body.textContent).toMatch(/Shown once/);
    expect(document.body.textContent).not.toContain("fixture-not-real");  // only in the QR code and the file
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    await flush();
    expect(screen.queryByRole("heading", { name: "My phone is ready" })).toBeNull();
  });

  it("lists a browser and revokes it after asking", async () => {
    vi.stubGlobal("confirm", () => true);
    serve((key) => {
      if (key.endsWith("/customers")) return [200, { items: [{ ...CUSTOMER, devices: [], browsers: [{ id: 5, server: "Helsinki 1", last_active: null, rx_bytes: 0, tx_bytes: 0 }] }] }];
      if (key.startsWith("DELETE")) return [204, null];
      return [200, overview()];
    });
    const { container } = render(<VpnAdminPage />);
    await flush();
    await open(/People/);
    expect(container.textContent).toMatch(/Browser · Helsinki 1/);
    fireEvent.click(screen.getByRole("button", { name: "Revoke browser" }));
    await flush();
    expect(calls.some((c) => c.startsWith("DELETE /api/vpn/admin/browsers/5"))).toBe(true);
  });

  it("says what to do first when no server is connected", async () => {
    serve(() => [200, overview({ servers: [] })]);
    const { container } = render(<VpnAdminPage />);
    await flush();
    expect(container.textContent).toMatch(/Get connected/);
    expect(container.textContent).toMatch(/Connect a server first/);
    expect(screen.queryByRole("button", { name: "Create device" })).toBeNull();
  });

  it("hides money from the people list while free, and doesn't offer to block your own devices", async () => {
    serve((key) => {
      if (key.endsWith("/customers")) return [200, { items: [{ ...CUSTOMER, id: 1, owner: true, anonymous: false, label: "Admin" }] }];
      return [200, overview()];
    });
    const { container } = render(<VpnAdminPage />);
    await flush();
    await open(/People/);
    expect(container.textContent).toMatch(/Admin/);
    expect(container.textContent).not.toMatch(/Paid until/);
    expect(screen.queryByRole("button", { name: "Block" })).toBeNull();
    expect(screen.getByRole("button", { name: "Revoke" })).toBeTruthy();
  });

  it("lists customers with status, devices and payments; older anonymous payments stay unlinked", async () => {
    serve(api);
    const { container } = render(<VpnAdminPage />);
    await flush();
    await open(/People/);
    let t = container.textContent!;
    expect(t).toMatch(/Anonymous #4/); expect(t).toMatch(/active/); expect(t).toMatch(/phone · Helsinki 1/); expect(t).toMatch(/connected/);
    expect(t).toMatch(/\$9\.99 \(1\)/);
    await open(/Payments/);
    t = container.textContent!;
    expect(t).toMatch(/USDT solana/); expect(t).toMatch(/30 days/); expect(t).toMatch(/unlinked after 7 days/);
  });

  it("blocks and revokes only after asking, and blocks a pasted key", async () => {
    let answer = false;
    vi.stubGlobal("confirm", () => answer);
    serve(api);
    render(<VpnAdminPage />);
    await flush();
    await open(/People/);
    fireEvent.click(screen.getByRole("button", { name: "Block" }));
    await flush();
    expect(calls.some((c) => c.includes("/block"))).toBe(false);
    answer = true;
    fireEvent.click(screen.getByRole("button", { name: "Block" }));
    await flush();
    expect(calls).toContain('POST /api/vpn/admin/accounts/4/block {"blocked":true}');
    fireEvent.click(screen.getByRole("button", { name: "Revoke" }));
    await flush();
    expect(calls.some((c) => c.startsWith("DELETE /api/vpn/admin/devices/8"))).toBe(true);
    fireEvent.change(screen.getByLabelText("Key to block"), { target: { value: "KIWI-AAAA-BBBB" } });
    fireEvent.click(screen.getByRole("button", { name: "Block key" }));
    await flush();
    expect(calls).toContain('POST /api/vpn/admin/block-key {"key":"KIWI-AAAA-BBBB"}');
  });

  it("edits a server and leaves the token alone unless a new one is typed", async () => {
    serve(api);
    render(<VpnAdminPage />);
    await flush();
    await open(/Servers/);
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("Edit capacity"), { target: { value: "50" } });
    fireEvent.change(screen.getByLabelText("Included traffic"), { target: { value: "1024" } });
    fireEvent.click(screen.getByRole("button", { name: "Save server" }));
    await flush();
    expect(calls).toContain('PATCH /api/vpn/admin/servers/3 {"name":"Auckland 1","region":"New Zealand","capacity":50,"traffic_included_gb":1024}');
  });
});

describe("traffic text", () => {
  it("shows the month's traffic against the allowance", async () => {
    const { trafficText } = await import("./VpnAdmin");
    expect(trafficText(812e9, 1024)).toBe("812 GB of 1,024 GB (79%)");
    expect(trafficText(2.5e9, 0)).toBe("2.5 GB this month");
    expect(trafficText(undefined, undefined)).toBe("0.0 GB this month");
  });
});

describe("VPN admin", () => {
  it("shows totals and the servers table", async () => {
    serve(() => [200, overview()]);
    const { container } = render(<VpnAdminPage />);
    await flush();
    expect(container.textContent).toContain("People with devices");
    await open(/Servers/);
    const row = container.querySelector("tbody tr")!.textContent!;
    expect(row).toContain("Auckland 1");
    expect(row).toContain("online");
    expect(row).toContain("12 / 250");
    expect(container.textContent).toMatch(/install-shared\.sh on a server with another tunnel/);
    expect(row).not.toContain("ad blocking");
  });

  it("marks ad-blocking servers", async () => {
    serve(() => [200, overview({ servers: [{ ...SERVER, adblock: true }] })]);
    const { container } = render(<VpnAdminPage />);
    await flush();
    await open(/Servers/);
    expect(container.querySelector("tbody tr")!.textContent).toContain("ad blocking");
  });

  it("has no rank setting", async () => {
    serve(() => [200, overview()]);
    render(<VpnAdminPage />);
    await flush();
    expect(screen.queryByLabelText("Minimum rank")).toBeNull();
  });

  it("saves the limits", async () => {
    let s = overview();
    serve((key, body) => {
      if (key === "PUT /api/vpn/admin/settings") { s = { ...s, settings: { ...s.settings, ...JSON.parse(body!) } }; return [200, s.settings]; }
      return [200, s];
    });
    render(<VpnAdminPage />);
    await flush();
    fireEvent.change(screen.getByLabelText("Max devices"), { target: { value: "5" } });
    fireEvent.change(screen.getByLabelText("Monthly cap GB"), { target: { value: "50" } });
    fireEvent.click(screen.getByRole("button", { name: "Save limits" }));
    await flush();
    expect(calls).toContain('PUT /api/vpn/admin/settings {"max_devices":5,"monthly_cap_gb":50}');
    expect(screen.getByText("Saved")).toBeTruthy();
  });

  it("saves the free trial guards, only what changed", async () => {
    const guards = { trial_guard_mode: "monitor" as const, trial_one_per_identity: true, trial_min_account_age_hours: 24, trial_min_xp: 0, trial_per_ip_day: 3, trial_per_network_day: 10, sync_enforce_limits: false, count_pc_once: false };
    let s = overview({ settings: { enabled: false, payments_enabled: false, max_devices: 3, monthly_cap_gb: 0, ...guards } });
    serve((key, body) => {
      if (key === "PUT /api/vpn/admin/settings") { s = { ...s, settings: { ...s.settings, ...JSON.parse(body!) } }; return [200, s.settings]; }
      return [200, s];
    });
    render(<VpnAdminPage />);
    await flush();
    expect((screen.getByLabelText("sync_enforce_limits") as HTMLInputElement).checked).toBe(false);
    fireEvent.change(screen.getByLabelText("trial_min_account_age_hours"), { target: { value: "48" } });
    fireEvent.click(screen.getByLabelText("count_pc_once"));
    fireEvent.click(screen.getByRole("button", { name: "Save trial rules" }));
    await flush();
    expect(calls).toContain('PUT /api/vpn/admin/settings {"trial_min_account_age_hours":48,"count_pc_once":true}');
  });

  it("shows the monitor counts and switches to enforce", async () => {
    const guards = { trial_guard_mode: "monitor" as const, trial_one_per_identity: true, trial_min_account_age_hours: 24, trial_min_xp: 0, trial_per_ip_day: 3, trial_per_network_day: 10, sync_enforce_limits: false, count_pc_once: false };
    const trial_signals = { counts: { account_too_new: { "7d": 4, "30d": 9 }, ip_limit: { "7d": 1, "30d": 2 } }, repeat_networks: 1, retention_days: 30,
      recent: [{ code: "ip_limit", at: new Date().toISOString(), member_id: 12 }] };
    let s = { ...overview({ settings: { enabled: false, payments_enabled: false, max_devices: 3, monthly_cap_gb: 0, ...guards } }), trial_signals };
    serve((key, body) => {
      if (key === "PUT /api/vpn/admin/settings") { s = { ...s, settings: { ...s.settings, ...JSON.parse(body!) } }; return [200, s.settings]; }
      return [200, s];
    });
    render(<VpnAdminPage />);
    await flush();
    const box = screen.getByLabelText("Trial guard signals").textContent!;
    expect(box).toContain("Passport too new: 4 / 9");
    expect(box).toContain("Networks seen more than once: 1");
    expect(box).toContain("(member #12)");
    fireEvent.change(screen.getByLabelText("trial_guard_mode"), { target: { value: "enforce" } });
    fireEvent.click(screen.getByRole("button", { name: "Save trial rules" }));
    await flush();
    expect(calls).toContain('PUT /api/vpn/admin/settings {"trial_guard_mode":"enforce"}');
  });

  it("hides the trial guards for a backend without them", async () => {
    serve(() => [200, overview()]);
    render(<VpnAdminPage />);
    await flush();
    expect(screen.queryByRole("button", { name: "Save trial rules" })).toBeNull();
  });

  it("adds a server and shows the agent error when it can't be verified", async () => {
    let servers = [SERVER];
    let fail = true;
    serve((key) => {
      if (key === "POST /api/vpn/admin/servers") {
        if (fail) return [400, { detail: "Couldn't verify the agent: certificate fingerprint mismatch" }];
        servers = [...servers, { ...SERVER, id: 4, name: "Frankfurt 1", country_code: "DE" }];
        return [201, servers[1]];
      }
      return [200, overview({ servers })];
    });
    const { container } = render(<VpnAdminPage />);
    await flush();
    await open(/Servers/);
    const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
    type("Name", "Frankfurt 1");
    type("Region", "Germany");
    type("Country code", "de");
    type("Agent URL", "https://198.51.100.7:8443");
    type("Agent token", "test-token-not-real");
    type("Cert SHA-256", "AB:CD:EF");
    type("Capacity", "200");
    fireEvent.click(screen.getByRole("button", { name: "Add server" }));
    await flush();
    expect(screen.getByRole("alert").textContent).toContain("certificate fingerprint mismatch");
    const post = calls.find((c) => c.startsWith("POST /api/vpn/admin/servers"))!;
    expect(JSON.parse(post.slice(post.indexOf("{")))).toEqual({
      name: "Frankfurt 1", region: "Germany", country_code: "DE", agent_url: "https://198.51.100.7:8443",
      agent_token: "test-token-not-real", cert_sha256: "abcdef", capacity: 200, testers_only: true,  // a new server starts hidden from members
    });
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Add server" }));
    await flush();
    expect(screen.getByText("Added Frankfurt 1.")).toBeTruthy();
    expect(container.querySelectorAll("tbody tr")).toHaveLength(2);
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("");
  });

  it("tests, disables and deletes (after confirming) a server", async () => {
    let servers = [SERVER];
    serve((key) => {
      if (key === "POST /api/vpn/admin/servers/3/test") return [200, { ok: false, error: "agent unreachable", peers: 0 }];
      if (key === "PATCH /api/vpn/admin/servers/3") { servers = [{ ...SERVER, enabled: false }]; return [200, servers[0]]; }
      if (key === "DELETE /api/vpn/admin/servers/3") { servers = []; return [204, null]; }
      return [200, overview({ servers })];
    });
    render(<VpnAdminPage />);
    await flush();
    await open(/Servers/);
    fireEvent.click(screen.getByRole("button", { name: "Test" }));
    await flush();
    expect(screen.getByText("agent unreachable")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("Enable Auckland 1"));
    await flush();
    expect(calls).toContain('PATCH /api/vpn/admin/servers/3 {"enabled":false}');
    vi.stubGlobal("confirm", vi.fn(() => false));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await flush();
    expect(calls.some((c) => c.startsWith("DELETE"))).toBe(false);
    vi.stubGlobal("confirm", vi.fn(() => true));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await flush();
    expect(calls).toContain("DELETE /api/vpn/admin/servers/3");
    expect(screen.getByText(/No servers yet/)).toBeTruthy();
  });
});

describe("VPN admin: support reports", () => {
  const REPORT = { id: 7, kind: "bug", source: "desktop", member: "kiwi", member_id: 1, created_at: new Date().toISOString(), app_version: "2.1.0",
    message: "Failover didn't move me", diagnostics: "service: running\nPrivateKey = [redacted]", done: false, done_at: null };
  it("lists reports with kind, member, version, message and expandable diagnostics, and marks one done", async () => {
    let items = [REPORT, { ...REPORT, id: 6, kind: "feedback", source: "web", app_version: null, message: "Nice app", diagnostics: null }];
    serve((key, body) => {
      if (key === "GET /api/vpn/admin/support") return [200, { items }];
      if (key === "POST /api/vpn/admin/support/7/done") { items = items.map((x) => x.id === 7 ? { ...x, done: JSON.parse(body!).done } : x); return [200, items[0]]; }
      return [200, overview()];
    });
    const { container } = render(<VpnAdminPage />);
    await flush();
    await open(/Support/);
    expect(container.textContent).toMatch(/Bug.*kiwi.*app 2\.1\.0/);
    expect(container.textContent).toMatch(/Feedback.*kiwi.*website/);
    expect(screen.getByText("Failover didn't move me")).toBeTruthy();
    expect(container.querySelectorAll("details")).toHaveLength(1);
    expect(screen.getByText("Diagnostics")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("Done: report 7"));
    await flush();
    expect(calls).toContain('POST /api/vpn/admin/support/7/done {"done":true}');
    fireEvent.click(screen.getByLabelText(/Hide done/));
    expect(screen.queryByText("Failover didn't move me")).toBeNull();
  });

  it("says when there are none", async () => {
    serve((key) => key === "GET /api/vpn/admin/support" ? [200, { items: [] }] : [200, overview()]);
    render(<VpnAdminPage />);
    await flush();
    await open(/Support/);
    expect(screen.getByText(/No reports yet/)).toBeTruthy();
  });
});

describe("VPN admin: owner alerts that go nowhere", () => {
  it("says loudly when server and backup alerts go nowhere, with a link to set the chat", async () => {
    serve((key) => key === "GET /api/system/alerts"
      ? [200, { enabled: true, telegram_chat: "", delivers: false, problem: "Owner alerts are not being delivered: no owner Telegram chat is set", recent: [] }]
      : [200, overview()]);
    const { container } = render(<MemoryRouter><AlertsGoNowhere /></MemoryRouter>);
    await flush();
    expect(container.textContent).toMatch(/Alerts are not being delivered\. no owner Telegram chat is set/);
    expect(screen.getByRole("link", { name: /Set the alert chat/ }).getAttribute("href")).toBe("/settings?tab=jobs");
  });

  it("offers a test alert when alerts are delivered", async () => {
    serve((key) => key === "GET /api/system/alerts"
      ? [200, { enabled: true, telegram_chat: "424242", delivers: true, problem: null, recent: [] }]
      : key === "POST /api/system/alerts/test" ? [200, { sent: true }] : [200, overview()]);
    const { container } = render(<MemoryRouter><AlertsGoNowhere /></MemoryRouter>);
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Send test alert" }));
    await flush();
    expect(calls.some((c) => c.startsWith("POST /api/system/alerts/test"))).toBe(true);
    expect(container.textContent).toMatch(/Test alert sent/);
  });
});

describe("VPN admin: Telegram launch", () => {
  const days = Array.from({ length: 14 }, (_, i) => ({ day: `2026-12-${String(4 + i).padStart(2, "0")}`, registrations: i === 13 ? 2 : 0, via_bot: i === 13 ? 2 : 0, active: i === 13 ? 1 : 0 }));
  const report = (over: Partial<VpnTelegramReport> = {}): VpnTelegramReport => ({
    mode: "preview", open: true, community_free: true, cap: { monthly_cap_gb: 50, cap_set: true, warning: null },
    registered: { total: 2, eligible: 2, via_bot: 2, per_day: days },
    active: { dau: 1, wau: 1, mau: 1, connected_now: 1 },
    bandwidth: { month: "2026-12", total_bytes: 4e9, servers: [{ id: 1, name: "Nuremberg", country_code: "DE", public: true, online: true, status: "healthy", devices: 1, capacity: 250, live: 1, traffic_month_bytes: 4e9, traffic_included_gb: 20000, traffic_share: 0.0002 }] },
    fleet: { advice: ["only 1 healthy public server(s): one more failure leaves members without a fallback"] },
    promo: { posts: 3, last_day: "2026-12-17" }, clicks: { total: 3, by_src: { promo: 1, group: 1, command: 1 } },
    funnel: { clicked: 2, registered: 2, first_setup: 1, first_connect: 1, click_to_registered: 1, registered_to_connected: 0.5 },
    internal: { accounts: 2, owner_telegram_known: true, active_today: 1 },
    conversion: { stages: [
      { stage: "opened", label: "Opened /vpn", people: 4, from_previous: null }, { stage: "registered", label: "Registered", people: 2, from_previous: 0.5 },
      { stage: "link", label: "Asked for a setup link", people: 2, from_previous: 1 }, { stage: "page", label: "Opened the setup page", people: 2, from_previous: 1 },
      { stage: "configured", label: "Got a config (device made)", people: 1, from_previous: 0.5 }, { stage: "connected", label: "Connected (first real handshake)", people: 1, from_previous: 1 }],
      per_day: [] },
    retention: { d1: { cohort: 2, returned: 1, rate: 0.5 }, d7: { cohort: 0, returned: 0, rate: null }, d30: { cohort: 0, returned: 0, rate: null },
      cohorts: [{ day: "2026-12-17", registered: 2, connected: 1, d1: 1, d7: null, d30: null }] },
    server_metrics: [{ id: 1, name: "Nuremberg", country_code: "DE", public: true, online: true, active_today: 1, connected_now: 1, live_tunnels: 2, devices: 3,
      capacity: 250, safe_devices: 150, devices_left: 147, safe_concurrent: 60, concurrent_left: 58, bytes_today: 2e9, bytes_month: 4e9, allowance_gb: 20000,
      allowance_assumed: true, allowance_share: 0.0002 }],
    readiness: { ready: false, checks: [{ key: "cap", label: "Monthly data cap", status: "fail", detail: "Not set (0 = unlimited)" },
      { key: "owner_test", label: "Your real-phone test", status: "warn", detail: "No handshake yet" }] }, ...over,
  });

  it("shows real usage, the 14 days, the funnel and the servers", async () => {
    serve(() => [200, report()]);
    const { container } = render(<TelegramLaunch />);
    await flush();
    expect(calls).toEqual(["GET /api/vpn/admin/telegram"]);
    const t = container.textContent ?? "";
    expect(t).toMatch(/Preview · you and testers only/);
    expect(t).toMatch(/Registered2/); expect(t).toMatch(/Used it today1/); expect(t).toMatch(/Connected now1/);
    expect(t).toMatch(/promo 1 · group 1 · command 1/); expect(t).toMatch(/promo posts 3/);
    expect(t).toMatch(/Opened \/vpn4/); expect(t).toMatch(/Connected \(first real handshake\)1/); expect(t).toMatch(/50% of the step before/);
    expect(t).toMatch(/Back on day 150%1 of 2 registered/); expect(t).toMatch(/too early to measure/);
    expect(t).toMatch(/147 of 150/); expect(t).toMatch(/20,000 GB \(assumed\)/); expect(t).toMatch(/Not ready/); expect(t).toMatch(/Monthly data cap/);
    expect(t).toMatch(/Not counted: 2 internal accounts/);
    expect(t).toMatch(/Nuremberg/); expect(t).toMatch(/4\.0 GB of 20,000 GB/); expect(t).toMatch(/one more failure/);
    expect(container.querySelectorAll(".vpna-day")).toHaveLength(14);
  });

  it("shows honest empty states before anyone has used it", async () => {
    serve(() => [200, report({ conversion: { stages: [{ stage: "opened", label: "Opened /vpn", people: 0, from_previous: null }], per_day: [] },
      retention: { d1: { cohort: 0, returned: 0, rate: null }, d7: { cohort: 0, returned: 0, rate: null }, d30: { cohort: 0, returned: 0, rate: null }, cohorts: [] } })]);
    const { container } = render(<TelegramLaunch />);
    await flush();
    const t = container.textContent ?? "";
    expect(t).toMatch(/Nobody has opened \/vpn yet/); expect(t).toMatch(/No registrations to measure yet/);
  });

  it("warns when the monthly cap isn't set", async () => {
    serve(() => [200, report({ mode: "live", cap: { monthly_cap_gb: 0, cap_set: false, warning: "Monthly data cap not set (Admin › Vortex VPN): members have no limit. The bot shows 50 GB." } })]);
    render(<TelegramLaunch />);
    await flush();
    expect(screen.getByRole("alert").textContent).toMatch(/cap not set/);
    expect(screen.getByText("Live · everyone")).toBeTruthy();
  });

  it("is a tab on the Vortex VPN page", async () => {
    serve((key) => (key.endsWith("/telegram") ? [200, report()] : [200, overview()]));
    render(<MemoryRouter><VpnAdminPage /></MemoryRouter>);
    await flush();
    await open(/Telegram/);
    expect(calls.some((c) => c === "GET /api/vpn/admin/telegram")).toBe(true);
  });
});
