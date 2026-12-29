import { request } from "../../api/client";
import { useApi } from "../../api/useApi";
import { EntityChip } from "./RadarGraph";
import { when } from "./RadarPanels";

/** R8, the Catalyst Radar (owner, 2026-12-01 overnight): upcoming financial events, official sources first (the Fed's FOMC calendar, the
 *  BEA's releases), then regulatory and promised deadlines from the claim tracker, dated exchange events and reported earnings dates; the
 *  narratives each touches; what was expected (claims and narratives, never a licensed consensus) and what followed. */

export type Catalyst = { id: number; key: string; kind: string; title: string; at: string; source: string; source_url: string | null; official: boolean;
  entities: { key: string; name: string }[]; narrative_ids: number[]; status: string; claim_id: number | null;
  expectation: { claims?: { id: number; speaker: string; claim: string; status: string; source?: string }[]; narratives?: string[] };
  outcome: { reports?: { key: string; title: string; source: string; at: string }[]; moves_pct?: Record<string, number>; expectations?: { claim: string; status: string }[] } };
type CatalystView = { upcoming: Catalyst[]; recent: Catalyst[]; next_48h: Catalyst[] };

const KIND: Record<string, string> = { central_bank: "Central bank", economic: "Economic release", regulatory: "Regulatory deadline", deadline: "Promised date",
  crypto: "Crypto event", earnings: "Earnings" };

export function CatalystRow({ c, onEntity, onOpen }: { c: Catalyst; onEntity?: (k: string) => void; onOpen?: (k: string) => void }) {
  const exp = c.expectation ?? {};
  const out = c.outcome ?? {};
  return (
    <li className="rd-claim rd-catalyst">
      <div className="rd-cx-top">
        <span className="rd-cat-when">{when(c.at)}</span>
        <span className={`rd-kind k-cat-${c.kind}`}>{KIND[c.kind] ?? c.kind}</span>
        <strong>{c.title}</strong>
        <span className="t2-grow" />
        <span className="t2-meta">{c.official ? "official: " : ""}{c.source_url ? <a href={c.source_url} target="_blank" rel="noreferrer">{c.source}</a> : c.source}</span>
      </div>
      {c.entities.length > 0 && <p className="rd-ents">{c.entities.map((e) => <EntityChip key={e.key} k={e.key} name={e.name} onEntity={onEntity} />)}</p>}
      {(exp.narratives?.length ?? 0) > 0 && <p className="t2-fine">Narratives: {exp.narratives!.join(" · ")}</p>}
      {(exp.claims?.length ?? 0) > 0 && <p className="t2-fine">Expected: {exp.claims!.map((x) => `${x.speaker}: “${x.claim}”`).join(" · ")}</p>}
      {c.status === "done" && (
        <p className="t2-fine">What followed: {Object.entries(out.moves_pct ?? {}).map(([k, v]) => `${k} ${v >= 0 ? "+" : ""}${v}%`).join(" · ") || "no measured move"}
          {(out.reports?.length ?? 0) > 0 && <> · {out.reports!.slice(0, 2).map((r) => onOpen ? <button key={r.key} className="t2-link" onClick={() => onOpen(r.key)}>{r.title} ({r.source})</button> : `${r.title} (${r.source})`)}</>}
          {(out.expectations?.length ?? 0) > 0 && <> · expectations: {out.expectations!.map((x) => x.status).join(", ")}</>}</p>
      )}
    </li>
  );
}

export function CatalystsTab({ onEntity, onOpen }: { onEntity?: (k: string) => void; onOpen?: (k: string) => void }) {
  const { data, error } = useApi(() => request<CatalystView>("/terminal/radar/catalysts?days=60"), 300_000);
  if (!data) return <p className="t2-meta">{error ? `Can't load the calendar: ${error}` : "Loading the calendar…"}</p>;
  return (
    <div className="rd-claims">
      <section>
        <h3 className="rd-h">Next 48 hours <span className="t2-meta">{data.next_48h.length}</span></h3>
        {data.next_48h.length === 0 ? <p className="t2-meta">Nothing scheduled in the next two days.</p> : <ol className="rd-vlist">{data.next_48h.map((c) => <CatalystRow key={c.id} c={c} onEntity={onEntity} onOpen={onOpen} />)}</ol>}
      </section>
      <section>
        <h3 className="rd-h">Coming up <span className="t2-meta">next 60 days</span></h3>
        <ol className="rd-vlist">{data.upcoming.filter((c) => !data.next_48h.some((n) => n.id === c.id)).slice(0, 30).map((c) => <CatalystRow key={c.id} c={c} onEntity={onEntity} onOpen={onOpen} />)}</ol>
      </section>
      {data.recent.length > 0 && (
        <section>
          <h3 className="rd-h">Recently: expected vs what followed</h3>
          <ol className="rd-vlist">{data.recent.map((c) => <CatalystRow key={c.id} c={c} onEntity={onEntity} onOpen={onOpen} />)}</ol>
        </section>
      )}
      <p className="t2-fine">Official calendars: the Federal Reserve (FOMC) and the BEA. Deadlines come from the claim tracker; earnings dates reported in the news are marked unofficial. Expectations are claims and narratives, never a licensed consensus.</p>
    </div>
  );
}
