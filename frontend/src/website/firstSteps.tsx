import { useState } from "react";
import { TelegramButton } from "./socialButtons";
import { InviteModal } from "./invite";
import type { Passport, XPRuleInfo } from "./members";
import { COMMUNITY_URL } from "../telegram";

/**
 * "Start here" on a new Kiwi Passport: the three steps that turn a sign-up into an active member, in order, with the one
 * button for the next one. Most Passports were made with Google and never connected Telegram, and Telegram messages only
 * earn XP once Telegram is connected (from that moment on), so the chat is where XP really comes from for the community.
 * Shown only until all three are done; the XP numbers are the server's own rules (nothing is promised that isn't configured).
 */
export function FirstSteps({ p, rules }: { p: Passport; rules: XPRuleInfo[] }) {
  const [invite, setInvite] = useState(false);
  const xp = (k: string) => {
    const r = rules.find((x) => x.event_type === k && x.enabled && x.xp > 0);
    return r ? r.xp : 0;
  };
  const tg = p.telegram ?? null;
  const chatted = (tg?.messages_total ?? 0) > 0 || (tg?.messages_today ?? 0) > 0;
  const steps = [
    { key: "name", done: p.member.username_chosen, title: "Pick your name", reward: xp("website.profile_completed") },
    { key: "telegram", done: !!tg, title: "Connect Telegram", reward: xp("identity.telegram_linked") },
    { key: "chat", done: !!tg && chatted, title: "Say something in the Price Chat Telegram", reward: xp("telegram.message") },
  ];
  if (steps.every((s) => s.done)) return null;
  const next = steps.find((s) => !s.done)!;
  const done = steps.filter((s) => s.done).length;
  const cap = tg?.daily_cap || null;
  return (
    <section className="pp-first" aria-labelledby="pp-first-title">
      <div className="pp-first-head">
        <h2 id="pp-first-title">Start here</h2>
        <span className="pp-first-count">{done} / {steps.length} done</span>
      </div>
      <ol className="pp-first-list">
        {steps.map((s) => (
          <li key={s.key} className={s.done ? "is-done" : s === next ? "is-next" : ""}>
            <span className="pp-first-mark" aria-hidden>{s.done ? "✓" : steps.indexOf(s) + 1}</span>
            <span className="pp-first-text">
              <b>{s.title}</b>
              {s === next && s.key === "name" && <small>Just above: it's how the community sees you.</small>}
              {s === next && s.key === "telegram" && <small>The account you chat with. After that, your messages there earn XP by themselves.</small>}
              {s === next && s.key === "chat" && <small>A question, a take, a reply.{s.reward ? ` +${s.reward} XP a message${cap ? `, up to ${cap} a day` : ""}, counted by itself.` : ""}</small>}
            </span>
            {s.done ? <span className="pp-first-xp is-done">Done</span> : s.reward ? <span className="pp-first-xp">+{s.reward} XP</span> : null}
          </li>
        ))}
      </ol>
      <div className="pp-first-go">
        {next.key === "name" && (
          <button type="button" className="site-button" onClick={() => document.querySelector<HTMLInputElement>(".pp-name input")?.focus()}>Pick your name</button>
        )}
        {next.key === "telegram" && (
          <TelegramButton purpose="link" available className="site-button pp-first-tg" label="Connect Telegram"
                          onDone={() => location.assign("/passport?linked=telegram")} />
        )}
        {next.key === "chat" && (
          <a className="site-button" href={COMMUNITY_URL} target="_blank" rel="noopener noreferrer">Open the Price Chat Telegram</a>
        )}
        {done >= 2 && <button type="button" className="site-textbutton" onClick={() => setInvite(true)}>👥 Bring a friend too</button>}
      </div>
      {invite && <InviteModal onClose={() => setInvite(false)} />}
    </section>
  );
}
