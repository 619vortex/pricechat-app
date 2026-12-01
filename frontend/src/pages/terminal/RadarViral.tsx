import { request } from "../../api/client";
import { useApi } from "../../api/useApi";
import { when } from "./RadarPanels";

/** R6, the Viral Radar (owner, 2026-12-01): viral and accelerating price-related posts on X, ranked by engagement velocity, relative account
 *  performance, financial relevance, originality and discussion, small accounts included. Each post says what kind it is (news, opinion,
 *  prediction, rumour) and whether an on-the-record source backs it: virality never does. Drafts are internal. The cost panel shows what X
 *  costs now and under each discovery plan, before any read is expanded. Shadow: nothing here posts. */

type Growth = [string, number][];
export type ViralPost = { id: number; post_id: string; handle: string; followers: number | null; url: string; text: string; posted_at: string; source: string;
  tier: string; sector: string; entities: string[]; cashtags: string[]; score: number; kind: string; story: string | null; claims: string[]; read_by: string | null;
  scores: { velocity_per_h?: number; acceleration?: number | null; relative?: number; relevance?: number; originality?: number; discussion?: number;
    engagement?: number; small_account?: boolean; accelerating?: boolean; copy_of?: string | null; research?: boolean };
  verification: { status?: string; why?: string; sources?: { name: string; url?: string | null }[] }; narrative_id: number | null; thread_id: number | null;
  draft: { text?: string; label?: string; attribution?: { handle: string; url: string; posted_at: string }; status?: string }; growth: Growth };
type Topic = { subject: string; key: string; posts: number; accounts: number; velocity_per_h: number; last_6h: number; prev_6h: number; growing: boolean;
  small_accounts: number; verified: number };
type Plan = { name: string; posts_per_day: number; users_per_day: number; usd_day: number; usd_month: number; fits_today: boolean; note: string };
type Costs = { x_budget: { daily_usd: number; monthly_usd: number; spent_today: number; spent_month: number; posting_reserve_day: number; headroom_today: number;
  refusal_now: string | null }; reads: string; cap_usd_day: number; plans: Plan[]; spent_today: number;
  coverage: { watchlist_posts_24h: number; sectors: string[]; small_accounts: string } };
type ViralView = { posts: ViralPost[]; small_accounts: ViralPost[]; research?: ViralPost[]; ready?: ViralPost[]; drafts: ViralPost[]; topics: Topic[]; costs: Costs; counts: Record<string, number>;
  verification: Record<string, number> };

const KIND: Record<string, string> = { news: "News", opinion: "Opinion", prediction: "Prediction", rumour: "Rumour", unclassified: "Unread" };
const VER: Record<string, string> = { verified: "Verified on the record", unverified: "Unverified", disputed: "Disputed", pending: "Not checked yet" };
const usd = (v: number) => `$${v.toFixed(2)}`;
const n = (v: number | null | undefined) => (v == null ? "—" : v >= 1000 ? `${(v / 1000).toFixed(v >= 10_000 ? 0 : 1)}k` : `${Math.round(v)}`);

export function Spark({ growth }: { growth: Growth }) {
  if (growth.length < 2) return <span className="rd-spark-none t2-meta">one reading</span>;
  const vals = growth.map((g) => g[1]);
  const lo = Math.min(...vals), hi = Math.max(...vals) || 1;
  const pts = vals.map((v, i) => `${(i / (vals.length - 1)) * 60},${18 - ((v - lo) / (hi - lo || 1)) * 16}`).join(" ");
  return <svg className="rd-spark" viewBox="0 0 60 20" width="60" height="20" aria-label={`engagement ${n(vals[0])} to ${n(vals[vals.length - 1])}`}><polyline points={pts} /></svg>;
}

function PostCard({ p }: { p: ViralPost }) {
  const s = p.scores ?? {};
  const st = p.verification?.status ?? "pending";
  return (
    <li className="rd-claim rd-viral">
      <div className="rd-cx-top">
        <span className="rd-vscore" title="Viral Radar score">{Math.round(p.score)}</span>
        <span className={`rd-vkind k-${p.kind}`}>{KIND[p.kind] ?? p.kind}</span>
        <span className={`rd-vver v-${st}`} title={p.verification?.why}>{VER[st] ?? st}</span>
        <a href={p.url} target="_blank" rel="noreferrer" className="rd-vhandle">@{p.handle}</a>
        <span className="t2-meta">{p.followers != null ? `${n(p.followers)} followers` : p.tier ? `watchlist ${p.tier}` : ""}{s.small_account ? " · small account" : ""}{s.research ? " · research" : ""}</span>
        <span className="t2-grow" />
        <Spark growth={p.growth} />
      </div>
      <p className="rd-claim-text">{p.story ?? p.text}</p>
      <p className="t2-meta">{n(s.velocity_per_h)}/h{s.accelerating ? " · accelerating" : ""} · {n(s.engagement)} engagement · relevance {Math.round((s.relevance ?? 0) * 100)}%
        {s.copy_of ? " · a copy of an earlier post" : ""}{(s.discussion ?? 0) >= 0.5 ? " · lots of discussion" : ""} · {when(p.posted_at)}{p.read_by === "pc" ? " · read by your PC" : ""}</p>
      {st !== "verified" && p.kind === "news" && <p className="t2-fine">{p.verification?.why ?? "No on-the-record source yet."} Its reach is not evidence.</p>}
      {st === "verified" && (p.verification?.sources?.length ?? 0) > 0 && <p className="t2-fine">Backed by {p.verification!.sources!.map((x) => x.name).join(", ")}.</p>}
    </li>
  );
}

export function ViralTab() {
  const { data, error } = useApi(() => request<ViralView>("/terminal/radar/viral"), 120_000);
  if (!data) return <p className="t2-meta">{error ? `Can't load the Viral Radar: ${error}` : "Loading the Viral Radar…"}</p>;
  const c = data.costs;
  const b = c.x_budget;
  return (
    <div className="rd-claims">
      <section className="rd-vcost" aria-label="X costs and coverage">
        <h3 className="rd-h">X costs and coverage <span className="t2-meta">before any read is expanded</span></h3>
        <div className="rd-board rd-board-5">
          <div><span className="ed-k">Discovery reads</span><strong>{c.reads === "on" ? "On" : "Off"}</strong><span className="t2-meta">{c.reads === "on" ? `cap ${usd(c.cap_usd_day)} a day · ${usd(c.spent_today)} today` : "shadow: free posts only"}</span></div>
          <div><span className="ed-k">X today</span><strong>{usd(b.spent_today)}</strong><span className="t2-meta">of {usd(b.daily_usd)} a day</span></div>
          <div><span className="ed-k">X this month</span><strong>{usd(b.spent_month)}</strong><span className="t2-meta">of {usd(b.monthly_usd)}</span></div>
          <div><span className="ed-k">Room for reads today</span><strong>{usd(b.headroom_today)}</strong><span className="t2-meta">after the {usd(b.posting_reserve_day)} posting reserve</span></div>
          <div><span className="ed-k">Covered now</span><strong>{c.coverage.watchlist_posts_24h}</strong><span className="t2-meta">watchlist posts in 24 h</span></div>
        </div>
        <div className="rd-table-wrap">
          <table className="rd-table">
            <thead><tr><th>Plan</th><th>Posts / day</th><th>Author lookups</th><th>Per day</th><th>Per month</th><th>Fits today</th></tr></thead>
            <tbody>{c.plans.map((p) => (
              <tr key={p.name} title={p.note}><td><strong>{p.name}</strong><div className="t2-meta">{p.note}</div></td><td>{p.posts_per_day}</td><td>{p.users_per_day}</td>
                <td>{usd(p.usd_day)}</td><td>{usd(p.usd_month)}</td><td>{p.fits_today ? "yes" : "no"}</td></tr>))}</tbody>
          </table>
        </div>
        <p className="t2-fine">X prices: $0.005 a post read, $0.010 an author lookup (counted as if every read were new). Small accounts are only found with discovery on: {c.coverage.small_accounts}.{b.refusal_now ? ` Right now: ${b.refusal_now}.` : ""}</p>
      </section>

      {data.topics.length > 0 && (
        <section>
          <h3 className="rd-h">Emerging topics <span className="t2-meta">last 24 hours</span></h3>
          <div className="rd-records">{data.topics.map((t) => (
            <div key={t.key} className="rd-record rd-topic">
              <strong>{t.subject}{t.growing ? " ▲" : ""}</strong>
              <span className="rd-record-n">{n(t.velocity_per_h)}/h engagement</span>
              <span className="t2-meta">{t.posts} posts · {t.accounts} accounts · {t.last_6h} in 6 h (was {t.prev_6h}){t.small_accounts ? ` · ${t.small_accounts} small` : ""} · {t.verified} verified</span>
            </div>))}</div>
        </section>
      )}

      <section>
        <h3 className="rd-h">Trending posts <span className="t2-meta">{Object.entries(data.counts).map(([k, v]) => `${v} ${KIND[k]?.toLowerCase() ?? k}`).join(" · ")}</span></h3>
        {data.posts.length === 0 ? <p className="t2-meta">No price-related posts are moving yet.</p> : <ol className="rd-vlist">{data.posts.slice(0, 20).map((p) => <PostCard key={p.id} p={p} />)}</ol>}
      </section>

      {(data.research?.length ?? 0) > 0 && (
        <section>
          <h3 className="rd-h">Research from smaller accounts <span className="t2-meta">their own figures, charts or data</span></h3>
          <ol className="rd-vlist">{data.research!.map((p) => <PostCard key={`r-${p.id}`} p={p} />)}</ol>
        </section>
      )}

      {data.small_accounts.length > 0 && (
        <section>
          <h3 className="rd-h">From small accounts <span className="t2-meta">under 10k followers</span></h3>
          <ol className="rd-vlist">{data.small_accounts.map((p) => <PostCard key={`s-${p.id}`} p={p} />)}</ol>
        </section>
      )}

      <section>
        <h3 className="rd-h">News drafts <span className="t2-meta">internal: nothing posts · {data.ready?.length ?? 0} verified and ready for your review</span></h3>
        {data.drafts.length === 0 ? <p className="t2-meta">No drafts yet.</p> : (
          <ul className="rd-vdrafts">{data.drafts.map((p) => (
            <li key={`d-${p.id}`} className="rd-claim">
              <div className="rd-cx-top"><span className={`rd-vkind k-${p.draft.label === "verified news" ? "news" : p.kind}`}>{p.draft.label}</span>
                <span className="t2-meta">from <a href={p.draft.attribution?.url ?? p.url} target="_blank" rel="noreferrer">@{p.draft.attribution?.handle ?? p.handle}</a> · {when(p.draft.attribution?.posted_at ?? p.posted_at)}</span></div>
              <p className="rd-claim-text">{p.draft.text}</p>
            </li>))}</ul>
        )}
      </section>
      <p className="t2-fine">Verified news, opinions, predictions and rumours are kept apart. Only a major outlet or an official source can verify a post: likes, reposts and views never do.</p>
    </div>
  );
}
