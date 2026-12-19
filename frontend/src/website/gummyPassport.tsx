import { useEffect, useState } from "react";
import { memberApi, type Rank } from "./members";
import { RankKiwi } from "./RankKiwi";
import "./gummyPassport.css";

/** GUMMY on the Kiwi Passport (backend app/members/gummy_passport.py, behind GUMMY_PASSPORT_MODE).
 *  - GummyProfile: GUMMY's official character page at /u/GUMMY. He's an autonomous character, not a member: labelled as such,
 *    a frame only he has, and never on a leaderboard or in a reward pool (the server keeps him out; the page says so).
 *  - GummyPassportPanel: a member's own GUMMY section on their Passport (caretaker record, GUMMY badges, today's game XP).
 *  Every number comes from the server; nothing here is invented. */

export interface GummyCharacter {
  official: true;
  label: string;
  name: string;
  tagline?: string;
  about: string;
  companion: {
    rank: Rank; stage: number; stage_name: string; evo_xp: number; next_stage_name: string | null; next_at: number | null;
    progress: number; stages: string[];
  };
  state: {
    alive: boolean; condition: string | null; cause: string | null; age_days: number; deaths: number; revives: number;
    stats: Partial<Record<"health" | "food" | "happy" | "iq", number>>; feed: string[]; picture: string; play_url: string;
  };
  milestones: { key: string; name: string; description: string; done: boolean }[];
  history: { day: string; caretakers: number; actions: number; items: { kind: string; emoji: string; label: string; count: number }[] }[];
  story: { personality?: string; diary: string[]; adventure_today: string | null; ambition: string | null; job_today: string | null;
    job?: { title: string; quip: string | null } | null; ambitions_achieved?: number; adventures: string[]; memories: string[] };
  goals?: string[];
  card_url?: string | null;
  friends?: { name: string; username: string | null; points: number }[];
  community?: { deaths: number; revives: number; bosses_beaten: number; evolutions: number; group_hugs: number; caretakers: number | null };
  wallet: {
    address: string; explorer: string; mode: string; note: string; report: string | null;
    balances: { sol: number | null; gummy: number | null; checked_at: string | null };
    paper: { notional_usd: number; value_usd: number; hodl_usd: number; fees_usd: number; pnl_usd: number; pnl_pct: number; il_pct: number;
      opened_at: string | null; history: [number, number, number][] } | null;
  } | null;
  caretakers: { players: number; returning: number; passport_players: number; actions: number; points: number;
    top: { username: string; points: number; title: string | null }[] };
  cosmetics: { frame: string; name: string; note: string };
  welcome: { amount: number; url: string } | null;
  excluded: string[];
}

export interface GummyPublicProfile {
  username: string;
  joined_at: string;
  rank: Rank;
  official: true;
  character: GummyCharacter;
}

const usd = (v: number) => `${v < 0 ? "−" : ""}$${Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const pct = (v: number) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(2)}%`;
const shortAddr = (a: string) => (a.length > 12 ? `${a.slice(0, 5)}…${a.slice(-5)}` : a);
const day = (iso: string) => new Date(`${iso}T12:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
const MOOD: Record<string, string> = {
  dead: "💀 Dead", sleeping: "😴 Asleep", boss: "⚔️ Fighting a boss", sick: "🤒 Feeling sick", hungry: "🍬 Hungry", sad: "😢 Sad",
  happy: "😄 Happy", ok: "🙂 Fine", thriving: "🤩 Thriving",
};
const mood = (c: string | null) => (c ? MOOD[c] ?? c[0].toUpperCase() + c.slice(1) : "Unknown");
const STAT_LABEL: Record<string, string> = { health: "Health", food: "Food", happy: "Happy", iq: "IQ" };
const STAT_TOP: Record<string, number> = { health: 100, food: 100, happy: 100, iq: 250 };

function Spark({ points }: { points: [number, number, number][] }) {
  if (points.length < 2) return null;
  const vals = points.flatMap((p) => [p[1], p[2]]);
  const lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1;
  const line = (i: 1 | 2) => points.map((p, k) => `${(k / (points.length - 1)) * 100},${36 - ((p[i] - lo) / span) * 32 - 2}`).join(" ");
  return (
    <svg className="gp-spark" viewBox="0 0 100 36" preserveAspectRatio="none" role="img" aria-label="Paper position value vs just holding, daily">
      <polyline points={line(2)} className="gp-spark-hodl" />
      <polyline points={line(1)} className="gp-spark-value" />
    </svg>
  );
}

/** GUMMY's official character page (rendered by PublicProfilePage when the profile is his). */
export function GummyProfile({ p, onShare, shared }: { p: GummyPublicProfile; onShare?: () => void; shared?: boolean }) {
  const c = p.character;
  const comp = c.companion;
  const done = c.milestones.filter((m) => m.done).length;
  const name = c.name; // GUMMY or BAKED: the same page for both characters
  return (
    <div className="gp" data-frame={c.cosmetics.frame}>
      <section className="gp-card" aria-label={`${name}'s Kiwi Passport`}>
        <div className="gp-art">
          <img className="gp-gummy" src={c.state.picture} width={160} height={160} alt={`${name}, ${comp.stage_name}, ${c.state.alive ? c.state.condition ?? "" : "dead"}`} />
          <div className="gp-companion" title={`His Kiwi companion: ${comp.rank.name}`}>
            <RankKiwi art={comp.rank.art} rankKey={comp.rank.key} size={76} label={`${name}'s Kiwi companion, ${comp.rank.name}`} />
          </div>
        </div>
        <div className="gp-body">
          <p className="gp-official"><span aria-hidden>🤖</span> {c.label}</p>
          <h1 className="gp-name">{c.name}<small>@{p.username}</small></h1>
          {c.tagline && <p className="gp-tagline">{c.tagline}</p>}
          <p className="gp-about">{c.story.personality ?? c.about}</p>
          <dl className="gp-facts">
            <div><dt>Mood</dt><dd>{mood(c.state.condition)}</dd></div>
            <div><dt>Stage</dt><dd>{comp.stage_name}</dd></div>
            <div><dt>Game XP</dt><dd>{comp.evo_xp.toLocaleString("en-US")}</dd></div>
            <div><dt>Kiwi companion</dt><dd>{comp.rank.name}</dd></div>
            <div><dt>Day</dt><dd>{c.state.age_days}</dd></div>
          </dl>
          {c.story.job && <p className="gp-job">💼 Today he works as {c.story.job.title}.{c.story.job.quip ? ` ${c.story.job.quip}` : ""}</p>}
          <div className="gp-evo" aria-label="Evolution">
            <div className="gp-bar"><i style={{ width: `${Math.round(comp.progress * 100)}%` }} /></div>
            <small>{comp.next_stage_name ? `${(comp.next_at! - comp.evo_xp).toLocaleString("en-US")} game XP to ${comp.next_stage_name}` : "Fully evolved"}</small>
          </div>
          <div className="gp-actions">
            <a className="gp-btn" href={c.state.play_url} target="_blank" rel="noopener noreferrer">Look after {name}</a>
            {onShare && <button type="button" className="gp-btn gp-btn-quiet" onClick={onShare}>{shared ? "Link copied ✓" : "Share"}</button>}
          </div>
          {c.card_url && <p><a className="gp-textlink" href={c.card_url} target="_blank" rel="noopener noreferrer">His card of the day →</a></p>}
          <p className="gp-excluded">Not a person: never on leaderboards or member counts, never in rewards. ({c.excluded.join(" · ")})</p>
        </div>
      </section>

      {c.welcome && (
        <a className="gp-welcome" href={c.welcome.url}>
          <span aria-hidden>🥝</span>
          <span><strong>Claim your Kiwi +{c.welcome.amount} GUMMY.</strong> Make your free Kiwi Passport with Telegram: your caretaker points come with you.</span>
          <span aria-hidden>→</span>
        </a>
      )}

      <div className="gp-grid">
        <section className="gp-panel" aria-labelledby="gp-now">
          <h2 id="gp-now">Right now</h2>
          {!c.state.alive && <p className="gp-dead">💀 Dead{c.state.cause ? `: ${c.state.cause}` : ""}. Three caretakers can revive him.</p>}
          <ul className="gp-stats">
            {Object.entries(c.state.stats).map(([k, v]) => (
              <li key={k}><span>{STAT_LABEL[k] ?? k}</span><span className="gp-bar"><i style={{ width: `${Math.min(100, ((v ?? 0) / (STAT_TOP[k] ?? 100)) * 100)}%` }} /></span><b>{v}</b></li>
            ))}
          </ul>
          {c.state.feed.length > 0 && <ul className="gp-feed">{c.state.feed.map((l, i) => <li key={i}>{l}</li>)}</ul>}
        </section>

        <section className="gp-panel" aria-labelledby="gp-ach">
          <h2 id="gp-ach">Achievements <small>{done} / {c.milestones.length}</small></h2>
          <ul className="gp-ach">
            {c.milestones.map((m) => <li key={m.key} className={m.done ? "is-done" : ""} title={m.description}>{m.done ? "🏅" : "🔒"} {m.name}</li>)}
          </ul>
          {c.community && (
            <ul className="gp-community" aria-label="Community milestones">
              <li><b>{c.community.deaths}</b> deaths</li>
              <li><b>{c.community.revives}</b> revives</li>
              <li><b>{c.community.bosses_beaten}</b> bosses beaten</li>
              <li><b>{c.community.evolutions}</b> evolutions</li>
              <li><b>{c.community.group_hugs}</b> group hugs</li>
              {c.community.caretakers != null && <li><b>{c.community.caretakers}</b> caretakers</li>}
            </ul>
          )}
        </section>

        {((c.goals ?? []).length > 0 || c.story.ambition) && (
          <section className="gp-panel gp-wide" aria-labelledby="gp-goals">
            <h2 id="gp-goals">Ambitions & goals{c.story.ambitions_achieved ? <small>{c.story.ambitions_achieved} achieved</small> : null}</h2>
            {c.story.ambition && <p>🌟 {c.story.ambition}</p>}
            {(c.goals ?? []).length > 0 && <ul className="gp-feed">{c.goals!.map((g, i) => <li key={i}>{g}</li>)}</ul>}
          </section>
        )}

        <section className="gp-panel gp-wide" aria-labelledby="gp-diary">
          <h2 id="gp-diary">Diary & adventures</h2>
          {(c.story.job_today || c.story.adventure_today || c.story.ambition) && (
            <p className="gp-today">
              {c.story.job_today && <>💼 Working as {c.story.job_today}. </>}
              {c.story.adventure_today && <>🎒 Today: {c.story.adventure_today}. </>}
            </p>
          )}
          {c.story.diary.length ? <ol className="gp-diary">{c.story.diary.map((d, i) => <li key={i}>{d}</li>)}</ol>
            : <p className="gp-muted">His diary starts on his next morning.</p>}
          {c.story.adventures.length > 0 && <p className="gp-muted">Past adventures: {c.story.adventures.join(" · ")}</p>}
        </section>

        <section className="gp-panel gp-wide" aria-labelledby="gp-hist">
          <h2 id="gp-hist">Activity</h2>
          {c.history.length ? (
            <ul className="gp-history">
              {c.history.map((h) => (
                <li key={h.day}>
                  <span className="gp-day">{day(h.day)}</span>
                  <span>{h.items.length ? h.items.map((it) => `${it.emoji} ${it.label}${it.count > 1 ? ` ×${it.count}` : ""}`).join("  ·  ") : "A quiet day"}</span>
                  <span className="gp-muted">{h.caretakers} caretaker{h.caretakers === 1 ? "" : "s"} · {h.actions} actions</span>
                </li>
              ))}
            </ul>
          ) : <p className="gp-muted">Nothing recorded yet.</p>}
        </section>

        {c.wallet && (
          <section className="gp-panel gp-wide" aria-labelledby="gp-money">
            <h2 id="gp-money">Wallet & money <small>{c.wallet.mode}</small></h2>
            <p>Public Solana wallet: <a className="gp-mono" href={c.wallet.explorer} target="_blank" rel="noopener noreferrer">{shortAddr(c.wallet.address)}</a>
              {c.wallet.balances.gummy != null && <> · {c.wallet.balances.gummy.toLocaleString("en-US")} GUMMY</>}
              {c.wallet.balances.sol != null && <> · {c.wallet.balances.sol.toLocaleString("en-US", { maximumFractionDigits: 4 })} SOL</>}</p>
            {c.wallet.paper && (
              <div className="gp-paper">
                <dl className="gp-facts">
                  <div><dt>Paper position</dt><dd>{usd(c.wallet.paper.value_usd)}</dd></div>
                  <div><dt>If he'd held</dt><dd>{usd(c.wallet.paper.hodl_usd)}</dd></div>
                  <div><dt>Fees (est.)</dt><dd>{usd(c.wallet.paper.fees_usd)}</dd></div>
                  <div><dt>P&L</dt><dd className={c.wallet.paper.pnl_usd < 0 ? "is-neg" : "is-pos"}>{usd(c.wallet.paper.pnl_usd)} ({pct(c.wallet.paper.pnl_pct)})</dd></div>
                </dl>
                <Spark points={c.wallet.paper.history} />
              </div>
            )}
            {c.wallet.report && <p className="gp-quote">“{c.wallet.report}”</p>}
            <p className="gp-muted">{c.wallet.note}</p>
          </section>
        )}

        {(c.friends ?? []).length > 0 && (
          <section className="gp-panel gp-wide" aria-labelledby="gp-friends">
            <h2 id="gp-friends">Friends & favourite caretakers</h2>
            <ul className="gp-friends">
              {c.friends!.map((f, i) => (
                <li key={`${f.name}-${i}`}>{f.username ? <a href={`/u/${encodeURIComponent(f.username)}`}>{f.username}</a> : <span>{f.name}</span>}<small>{f.points} pts</small></li>
              ))}
            </ul>
            <p className="gp-muted">Only caretakers who said yes to being his friend.</p>
          </section>
        )}

        <section className="gp-panel gp-wide" aria-labelledby="gp-care">
          <h2 id="gp-care">His caretakers</h2>
          <dl className="gp-facts">
            <div><dt>Caretakers</dt><dd>{c.caretakers.players.toLocaleString("en-US")}</dd></div>
            <div><dt>Came back</dt><dd>{c.caretakers.returning.toLocaleString("en-US")}</dd></div>
            <div><dt>With a Passport</dt><dd>{c.caretakers.passport_players.toLocaleString("en-US")}</dd></div>
            <div><dt>Care actions</dt><dd>{c.caretakers.actions.toLocaleString("en-US")}</dd></div>
          </dl>
          {c.caretakers.top.length > 0 && (
            <ol className="gp-top" aria-label="Top caretakers with a public Passport">
              {c.caretakers.top.map((t) => (
                <li key={t.username}><a href={`/u/${encodeURIComponent(t.username)}`}>{t.username}</a>{t.title && <small>{t.title}</small>}<b>{t.points}</b></li>
              ))}
            </ol>
          )}
          <p className="gp-muted">Top caretakers: Passport members with a public profile only.</p>
        </section>
      </div>
    </div>
  );
}

export interface GummyPanel {
  rewards?: GameRewardsView | null;
  visible: boolean;
  mode?: string;
  linked_telegram?: boolean;
  caretaker?: { points: number; level: number; next_level_at: number | null; title: string | null; counts: Record<string, number> } | null;
  badges?: { key: string; achievement: string; name: string; title: string; earned: boolean; description: string }[];
  xp_today?: number;
  xp_cap?: number;
  xp_per_tap?: number;
  play_url?: string;
  profile?: string | null;
  welcome?: { amount: number; state: string; url: string } | null;
}

/** The member's GUMMY section on their Passport. Hidden unless the server says it's visible to them. */
export interface GameRewardsView { balance: number; claims: number; min_withdraw: number; live: boolean; pending: number; waiting: string | null;
  paid: { amount: number; sig: string | null; at: string }[] }

/** The balance from the daily care goals, and its withdrawal to the wallet verified on the Passport. */
function GameRewards({ r, who }: { r: GameRewardsView; who: "GUMMY" | "BAKED" }) {
  const [v, setV] = useState(r);
  const [msg, setMsg] = useState("");
  async function withdraw() {
    try {
      const out = await memberApi<{ message: string; rewards: GameRewardsView }>(`/members/game-rewards/${who.toLowerCase()}/withdraw`, { method: "POST" });
      setV(out.rewards);
      setMsg(out.message);
    } catch (e) { setMsg(e instanceof Error ? e.message : "That didn't work. Try again."); }
  }
  return (
    <div className="gp-rewards">
      <p className="gp-mine-rec"><strong>{v.balance} {who}</strong> from daily goals · {v.claims} claimed</p>
      {v.pending > 0 ? <p className="gp-muted">{v.pending} {who} on the way in the next daily batch.{v.waiting ? ` ${v.waiting}` : ""}</p>
        : v.live && v.balance >= v.min_withdraw ? <button type="button" className="gp-btn" onClick={() => void withdraw()}>Withdraw {v.balance} {who}</button>
          : <p className="gp-muted">{v.live ? `Withdraw from ${v.min_withdraw} ${who}: one small transaction instead of many.` : "Claims open when the reward treasury is funded."}</p>}
      {v.paid.map((p) => <p key={p.at} className="gp-muted">Paid {p.amount} {who} {p.sig && <a href={`https://solscan.io/tx/${p.sig}`} target="_blank" rel="noopener noreferrer">transaction</a>}</p>)}
      {msg && <p className="gp-muted" role="status">{msg}</p>}
    </div>
  );
}

export function GummyPassportPanel({ data, who = "GUMMY" }: { data?: GummyPanel; who?: "GUMMY" | "BAKED" }) {
  const id = `gp-mine-title-${who.toLowerCase()}`;
  const [loaded, setLoaded] = useState<GummyPanel | null>(null);
  useEffect(() => {
    if (data) return;
    void memberApi<GummyPanel>(`/members/${who.toLowerCase()}-passport`).then(setLoaded).catch(() => setLoaded(null));
  }, [data, who]);
  const d = data ?? loaded;
  if (!d?.visible) return null;
  const earned = (d.badges ?? []).filter((b) => b.earned);
  const rec = d.caretaker;
  return (
    <section className="pp-section gp-mine site-reveal" aria-labelledby={id}>
      <h2 className="site-label" id={id}>{who === "BAKED" ? "💚 BAKED" : "🍬 GUMMY Life Support"}</h2>
      <div className="gp-mine-row">
        <div>
          {rec ? (
            <p className="gp-mine-rec"><strong>Caretaker level {rec.level}</strong>{rec.title ? ` · ${rec.title}` : ""} · {rec.points.toLocaleString("en-US")} points</p>
          ) : (
            <p className="gp-mine-rec">{d.linked_telegram ? `You haven't looked after ${who} yet.` : `Link your Telegram to bring your ${who} caretaker record here.`}</p>
          )}
          <p className="gp-muted">Caring for {who} in the Telegram game earns +{d.xp_per_tap} XP a tap that scores, up to {d.xp_cap} XP a day ·
            today {d.xp_today}/{d.xp_cap}. Buying {who} never earns XP.</p>
        </div>
        <div className="gp-mine-actions">
          {d.play_url && <a className="gp-btn" href={d.play_url} target="_blank" rel="noopener noreferrer">Play {who}</a>}
          {d.profile && <a className="gp-btn gp-btn-quiet" href={d.profile}>Visit {who}'s Passport</a>}
        </div>
      </div>
      {(d.badges ?? []).length > 0 && (
        <ul className="gp-badges" aria-label={`${who} badges`}>
          {(d.badges ?? []).map((b) => <li key={b.key} className={b.earned ? "is-done" : ""} title={b.description}>{b.earned ? "🏅" : "🔒"} {b.name}</li>)}
        </ul>
      )}
      <p className="gp-muted">{earned.length} of {(d.badges ?? []).length} {who} badges · they show on your public profile.</p>
      {d.rewards && <GameRewards r={d.rewards} who={who} />}
      {d.welcome && (
        <a className="gp-welcome" href={d.welcome.url}><span aria-hidden>🟢</span><span><strong>+{d.welcome.amount} GUMMY welcome reward</strong> · see Earn</span><span aria-hidden>→</span></a>
      )}
    </section>
  );
}
