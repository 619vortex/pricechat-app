import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EntitiesTab, EntityPanel, type EntityProfile } from "./RadarGraph";

/** TEST FIXTURES: made-up graph data (headlines are invented). */
const iso = (h: number) => new Date(Date.now() + h * 3_600_000).toISOString();
const profile: EntityProfile = { key: "country:Iran", name: "Iran", type: "country", first_at: iso(-200), last_at: iso(-1), mentions: 41, mentions_30d: 12,
  activity: [{ day: "2026-11-29", items: 3 }, { day: "2026-11-30", items: 9 }], sectors: { geo: 10 },
  latest: [{ key: "story:1", kind: "news", lane: "", title: "Oil jumps as Iran threatens Hormuz shipping", source: "Reuters", tier: 1, url: "https://news.test/1", at: iso(-2),
    sector: "geo", entities: [], on_record: true, hedged: false, denial: false, thread_id: 3 }],
  developments: [{ at: iso(-3), what: "first official / primary source: State Dept", thread: 3, thread_title: "Iran tensions" }],
  threads: [{ id: 3, title: "Iran tensions", state: "developing", items: 6, last_at: iso(-2) }], narratives: [], claims_by: [], track_record: null, claims_about: [],
  early_signals: [{ id: 5, label: "Emerging theme", title: "Iran + Oil", why: "4 items in 24 hours", status: "useful", detected_at: iso(-30) }], contradictions: [], viral: [],
  related: [{ key: "asset:OIL", name: "Oil", type: "asset", weight: 9, count: 7, kinds: { comention: 6, narrative: 1 }, first_at: iso(-200), last_at: iso(-2),
    examples: [{ key: "story:1", title: "Oil jumps as Iran threatens Hormuz shipping", source: "Reuters", at: iso(-2), url: null }] }] };
const dir = { entities: [{ key: "country:Iran", name: "Iran", type: "country", mentions: 41, mentions_7d: 12 }],
  connections: [{ a: { id: 1, title: "Iran parliament sets nuclear talks deadline", state: "emerging" }, b: { id: 2, title: "Brent extends gains as crude inventories fall", state: "emerging" },
    via: { from: "Iran", to: "Oil", from_key: "country:Iran", to_key: "asset:OIL", weight: 9, count: 7, examples: [] }, why: "Iran and Oil were named together in 7 reports" }] };
const calls: string[] = [];
function serve() {
  calls.length = 0;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    calls.push(url);
    return new Response(JSON.stringify(url.includes("/radar/entity?") ? profile : dir), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
}
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Intelligence Radar › knowledge graph", () => {
  it("an entity panel shows its history, related entities with evidence, developments and signals", async () => {
    serve();
    const onEntity = vi.fn();
    const onOpen = vi.fn();
    render(<EntityPanel entityKey="country:Iran" onClose={() => {}} onOpen={onOpen} onEntity={onEntity} />);
    await settle();
    const panel = screen.getByRole("dialog", { name: "Entity" });
    expect(within(panel).getByText("Iran")).toBeTruthy();
    expect(within(panel).getByText(/41 reports since/)).toBeTruthy();
    expect(within(panel).getByText(/6× named together · 1× same narrative/)).toBeTruthy();
    expect(within(panel).getByText(/first official \/ primary source: State Dept/)).toBeTruthy();
    expect(within(panel).getByText("Emerging theme")).toBeTruthy();
    fireEvent.click(within(panel).getByRole("button", { name: "Oil" }));
    expect(onEntity).toHaveBeenCalledWith("asset:OIL");
    fireEvent.click(within(panel).getAllByRole("button", { name: "Oil jumps as Iran threatens Hormuz shipping" })[0]);
    expect(onOpen).toHaveBeenCalledWith("story:1");
  });

  it("the Entities view lists entities and hidden connections between stories", async () => {
    serve();
    const onEntity = vi.fn();
    render(<EntitiesTab onEntity={onEntity} />);
    await settle();
    expect(screen.getByText("Hidden connections")).toBeTruthy();
    expect(screen.getByText(/Iran parliament sets nuclear talks deadline/)).toBeTruthy();
    expect(screen.getByText(/named together in 7 reports/)).toBeTruthy();
    fireEvent.click(screen.getByText("Country · 12 this week · 41 in all").closest("button")!);
    expect(onEntity).toHaveBeenCalledWith("country:Iran");
  });
});
