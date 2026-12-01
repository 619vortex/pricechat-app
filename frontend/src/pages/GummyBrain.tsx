import { useState } from "react";
import { request } from "../api/client";
import { useApi } from "../api/useApi";
import { ApiErrorBanner, Badge, Card, Empty, Loading, PageHeader, Stat } from "../components/ui";

/** Admin › GUMMY Brain (owner, 2026-12-02): GUMMY's memory, today's decisions, what he does next, what the PC wrote for him (accepted or
 *  refused) and manual overrides. An override only changes his next scheduled step; nothing here posts anything. */

interface AiRow { id: number; key: string; kind: string | null; status: string; by: string | null; raw: string | null; accepted: string | null; refused: boolean; at: string | null }
interface Upcoming { at: string; step: string; what: string; done: boolean; next: boolean }
interface Proposal { i: number; text: string; status: string }
export interface Brain {
  modes: { game: string; story: string; wallet: string };
  paused: boolean;
  now_dubai: string;
  game: { stage: string; condition: string; stats: Record<string, number>; deaths: number; revives: number; feed: string[] };
  today: { job: { key: string; title: string } | null; adventure: { key: string; title: string } | null; goals: { keys: string[]; result: number | null } | null;
           challenge: { text: string } | null; done: string[] };
  upcoming: Upcoming[];
  ambition: { text: string } | null;
  ambitions_done: string[];
  memory: string[];
  diary: string[];
  shadow_log: string[];
  proposals: Proposal[];
  overrides: Record<string, string>;
  overridable: Record<string, string>;
  jobs: string[];
  adventures: string[];
  friends: Record<string, string>;
  ai: AiRow[];
  wallet: { address: string; paper: { value_usd: number; pnl_usd: number; pnl_pct: number } | null } | null;
  tips: {
    mode: string;
    config: { amount: number; per_day: number; cooldown_days: number; min_days: number; max_share: number };
    history: { name: string; amount: number; at: string; status: string; sig: string | null; to: string }[];
    skipped: { why: string } | null;
  };
}

const BASE = "/gummy-brain";
const post = <T,>(path: string, body: unknown = {}) => request<T>(path, { method: "POST", body: JSON.stringify(body) });
const MODE_TONE: Record<string, "good" | "warn" | "neutral"> = { live: "good", shadow: "warn", preview: "warn", paper: "warn", off: "neutral" };

export function GummyBrainPage() {
  const b = useApi(() => request<Brain>(BASE));
  const [err, setErr] = useState<unknown>(null);
  const d = b.data;
  async function act(fn: () => Promise<Brain>) {
    setErr(null);
    try { b.setData(await fn()); } catch (e) { setErr(e); }
  }
  return (
    <div className="page">
      <PageHeader title="GUMMY Brain" subtitle="What GUMMY remembers, decided and will do next, what the PC wrote for him, and your overrides." />
      <ApiErrorBanner error={b.failure ?? err} />
      {!d ? <Loading /> : (
        <>
          <Card title={<>Modes {Object.entries(d.modes).map(([k, v]) => <Badge key={k} tone={MODE_TONE[v] ?? "neutral"}>{k} {v}</Badge>)}</>}
                actions={<button className="btn btn-sm" onClick={() => void act(() => post<Brain>(`${BASE}/pause`, { paused: !d.paused }))}>
                  {d.paused ? "Resume his story" : "Pause his story"}</button>}>
            <p className="muted small">Modes are set on Railway (GUMMY_LIFE_MODE, GUMMY_STORY_MODE, GUMMY_WALLET_MODE). Shadow: his day is decided and written,
              only logged. Pause stops his story only; the game carries on. It's {d.now_dubai} in Dubai.</p>
            <div className="stats">
              <Stat label="Stage" value={d.game.stage} hint={d.game.condition} />
              {Object.entries(d.game.stats).map(([k, v]) => <Stat key={k} label={k} value={v} />)}
              <Stat label="Died / revived" value={`${d.game.deaths} / ${d.game.revives}`} />
              <Stat label="Friends" value={Object.keys(d.friends).length} hint={Object.values(d.friends).slice(0, 4).join(", ") || "none yet"} />
            </div>
          </Card>

          <Card title="Today and what's next">
            <p className="small">Job: <b>{d.today.job?.title ?? "–"}</b> · Adventure: <b>{d.today.adventure?.title ?? "–"}</b> · Ambition: <b>{d.ambition?.text ?? "–"}</b>
              {d.today.goals?.result != null && <> · Goals {d.today.goals.result}/{d.today.goals.keys.length}</>}</p>
            {d.today.challenge && <p className="small muted">{d.today.challenge.text}</p>}
            <table className="table"><thead><tr><th>Dubai</th><th>Step</th><th /></tr></thead>
              <tbody>{d.upcoming.map((u) => (
                <tr key={u.step}><td>{u.at}</td><td>{u.what}</td>
                  <td>{u.done ? <Badge tone="good">done</Badge> : u.next ? <Badge tone="warn">next</Badge> : <Badge tone="neutral">later</Badge>}</td></tr>
              ))}</tbody></table>
          </Card>

          <Overrides d={d} onChange={(fn) => void act(fn)} />

          <Card title={`Mission proposals (${d.proposals.filter((p) => p.status === "proposed").length} waiting)`}>
            {d.proposals.length === 0 ? <Empty>No proposals yet. He proposes one every morning.</Empty> : (
              <ul className="list">{d.proposals.slice().reverse().map((p) => (
                <li key={p.i}>{p.text} <Badge tone={p.status === "approved" ? "good" : p.status === "rejected" ? "bad" : "neutral"}>{p.status}</Badge>
                  {p.status === "proposed" && <span className="rwa-actions">
                    <button className="btn btn-sm" onClick={() => void act(() => post<Brain>(`${BASE}/proposal/${p.i}/approve`))}>Approve for tomorrow</button>
                    <button className="btn btn-sm" onClick={() => void act(() => post<Brain>(`${BASE}/proposal/${p.i}/reject`))}>Reject</button></span>}
                </li>))}</ul>)}
          </Card>

          <Card title={<>Tips (real GUMMY) <Badge tone={MODE_TONE[d.tips.mode] ?? "neutral"}>{d.tips.mode}</Badge></>}>
            <p className="muted small">Every night with the leaderboard: up to {d.tips.config.per_day} of the day's top caretakers with a Kiwi Passport and a
              verified wallet get {d.tips.config.amount.toLocaleString()} GUMMY each (one per member every {d.tips.config.cooldown_days} days, never
              more than {Math.round(d.tips.config.max_share * 100)}% of his balance a day). Earned, never random.</p>
            {d.tips.skipped && <p className="small">Last skip: {d.tips.skipped.why}</p>}
            {d.tips.history.length === 0 ? <Empty>No tips yet.</Empty> : (
              <table className="table"><thead><tr><th>When</th><th>Who</th><th>Amount</th><th>Status</th></tr></thead>
                <tbody>{d.tips.history.map((t, i) => (
                  <tr key={i}><td className="small">{t.at.slice(0, 16).replace("T", " ")}</td><td>{t.name} <span className="muted small">{t.to}</span></td>
                    <td>{t.amount.toLocaleString()}</td>
                    <td>{t.sig ? <a href={`https://solscan.io/tx/${t.sig}`} target="_blank" rel="noreferrer">{t.status}</a> : t.status}</td></tr>
                ))}</tbody></table>)}
          </Card>

          <Card title="What the PC wrote for him">
            {d.ai.length === 0 ? <Empty>Nothing yet (the PC writes his diary at 06:30 and his money report at 17:30, Dubai).</Empty> : (
              <table className="table"><thead><tr><th>Job</th><th>By</th><th>Text</th><th /></tr></thead>
                <tbody>{d.ai.map((a) => (
                  <tr key={a.id}><td className="small">{a.kind ?? a.key}</td><td>{a.by ?? a.status}</td>
                    <td className="small">{a.accepted ?? a.raw ?? "–"}</td>
                    <td>{a.refused ? <Badge tone="bad" title="digits, links, @mentions or advice words: a template was used">refused</Badge>
                      : a.accepted ? <Badge tone="good">used</Badge> : <Badge tone="neutral">{a.status}</Badge>}</td></tr>
                ))}</tbody></table>)}
          </Card>

          <Memory d={d} onChange={(fn) => void act(fn)} />

          <Card title="Diary and the shadow log">
            <ul className="list small">{d.diary.slice().reverse().map((x, i) => <li key={`d${i}`}>📔 {x}</li>)}</ul>
            {d.shadow_log.length > 0 && <><p className="muted small">Shadow (decided, not posted):</p>
              <ul className="list small">{d.shadow_log.slice().reverse().map((x, i) => <li key={`s${i}`}>{x}</li>)}</ul></>}
          </Card>
        </>
      )}
    </div>
  );
}

function Overrides({ d, onChange }: { d: Brain; onChange: (fn: () => Promise<Brain>) => void }) {
  const [kind, setKind] = useState<string>("diary");
  const [value, setValue] = useState("");
  const choices = kind === "job" ? d.jobs : kind === "adventure" ? d.adventures : null;
  return (
    <Card title="Overrides (his next step only)">
      {Object.keys(d.overrides).length > 0 && <p className="small">Waiting: {Object.entries(d.overrides).map(([k, v]) => (
        <span key={k}><b>{k}</b> “{v}” <button className="btn btn-sm btn-ghost" onClick={() => onChange(() => post<Brain>(`${BASE}/override`, { kind: k, value: null }))}>clear</button> </span>))}</p>}
      <form className="rwa-actions" onSubmit={(e) => { e.preventDefault(); onChange(() => post<Brain>(`${BASE}/override`, { kind, value })); setValue(""); }}>
        <select className="input" value={kind} onChange={(e) => { setKind(e.target.value); setValue(""); }} aria-label="What to override">
          {Object.entries(d.overridable).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
        </select>
        {choices ? (
          <select className="input" value={value} onChange={(e) => setValue(e.target.value)} aria-label="Choice">
            <option value="">choose…</option>{choices.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        ) : (
          <input className="input" value={value} onChange={(e) => setValue(e.target.value)} maxLength={220} placeholder="GUMMY's words (no digits, links or advice)" aria-label="Text" />
        )}
        <button className="btn btn-primary" type="submit" disabled={!value}>Set</button>
      </form>
    </Card>
  );
}

function Memory({ d, onChange }: { d: Brain; onChange: (fn: () => Promise<Brain>) => void }) {
  const [text, setText] = useState("");
  return (
    <Card title={`Memories (${d.memory.length})`}>
      {d.memory.length === 0 ? <Empty>No memories yet.</Empty> : (
        <ul className="list small">{d.memory.map((m, i) => (
          <li key={i}>{m} <button className="btn btn-sm btn-ghost" aria-label={`Forget ${m}`} onClick={() => onChange(() => post<Brain>(`${BASE}/memory`, { remove: i }))}>forget</button></li>))}</ul>)}
      <form className="rwa-actions" onSubmit={(e) => { e.preventDefault(); onChange(() => post<Brain>(`${BASE}/memory`, { add: text })); setText(""); }}>
        <input className="input" value={text} onChange={(e) => setText(e.target.value)} maxLength={120} placeholder="Give him a memory" aria-label="New memory" />
        <button className="btn" type="submit" disabled={!text.trim()}>Remember</button>
      </form>
    </Card>
  );
}
