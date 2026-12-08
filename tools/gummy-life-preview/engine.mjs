// GUMMY Life Support: a line-by-line JavaScript copy of backend/app/gummy_game/engine.py for the interactive preview.
// backend/tests/test_gummy_life_*.py replays one scripted session through both and compares every result, so a change to the
// Python engine that isn't copied here fails the tests. RULES is backend/app/gummy_game/rules.json, passed in by the caller.

export function makeEngine(RULES) {
  const STATS = ["health", "food", "happy", "iq"];
  const DAY = 86400, HOUR = 3600, GENTLE_FLOOR = 15;

  class Rnd {
    constructor(seed) { this.a = seed >>> 0; }
    next() {
      this.a = (this.a + 0x6D2B79F5) >>> 0;
      let t = this.a;
      t = Math.imul(t ^ (t >>> 15), t | 1) >>> 0;
      t = (t ^ ((t + (Math.imul(t ^ (t >>> 7), t | 61) >>> 0)) >>> 0)) >>> 0;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    }
    int(lo, hi) { return lo + Math.floor(this.next() * (hi - lo + 1)); }
    pick(items) { return items[Math.floor(this.next() * items.length)]; }
  }

  const fmt = (t, o) => t.replace(/\{(\w+)\}/g, (_, k) => String(o[k]));
  const local = (now) => now + RULES.night.tz_offset_hours * HOUR;
  const dayKey = (now) => Math.floor(local(now) / DAY);
  const weekKey = (now) => Math.floor((dayKey(now) + 3) / 7);
  const hourOf = (now) => ((local(now) % DAY) + DAY) % DAY / HOUR;
  const isNight = (now) => { const h = hourOf(now); return RULES.night.from_hour <= h && h < RULES.night.to_hour; };
  const dayStart = (now) => dayKey(now) * DAY - RULES.night.tz_offset_hours * HOUR;
  const r2 = (v) => Math.floor(v * 100 + 0.5) / 100;
  const r0 = (v) => Math.floor(v + 0.5);

  function newState(now, rnd) {
    const s = { born_at: now, stats: { ...RULES.start }, dead: false, died_at: null, cause: null, deaths: 0, revives: 0, revive_votes: [],
      evo_xp: 0, stage: 0, last_tick: now, next_event_at: null, boss: null, boss_plan: null, mission: null, feed: [], rev: 0 };
    planEvent(s, now, rnd);
    return s;
  }
  const newPlayer = (name) => ({ name, points: 0, day: null, day_points: 0, week: null, week_points: 0, counts: {}, last: {}, achievements: [], boss_wins: 0 });
  function clamp(s, k) { s.stats[k] = r2(Math.max(0, Math.min(RULES.max[k], s.stats[k]))); }
  function apply(s, eff) { for (const [k, v] of Object.entries(eff)) if (k in s.stats) { s.stats[k] += v; clamp(s, k); } }
  function say(s, line) { s.feed = [line, ...s.feed].slice(0, 3); s.rev += 1; }
  function planEvent(s, now, rnd) { const [lo, hi] = RULES.events.every_minutes; s.next_event_at = now + rnd.int(lo, hi) * 60; }
  const stageFor = (xp) => Math.max(...RULES.evolutions.filter((e) => xp >= e.xp).map((e) => e.stage));
  function xp(s, amount, out) {
    s.evo_xp += amount;
    const stage = stageFor(s.evo_xp);
    if (stage > s.stage) { s.stage = stage; const line = fmt(RULES.evolve_line, { name: RULES.evolutions[stage].name }); say(s, line); out.push(line); }
  }
  function die(s, now, cause, out, boss = "") {
    s.dead = true; s.died_at = now; s.revive_votes = []; s.deaths += 1;
    s.cause = fmt(RULES.death_causes[cause], { boss }); s.stats.health = 0;
    const line = fmt(RULES.death_lines[0], { cause: s.cause, needed: RULES.revive.needed }); say(s, line); out.push(line);
  }
  function missionFor(day) {
    const m = RULES.missions.list[day % RULES.missions.list.length];
    return { day, key: m.key, action: m.action, goal: m.goal, text: fmt(m.text, { goal: m.goal }), progress: 0, people: [], done: false };
  }
  function newDay(s, now, rnd) {
    const d = dayKey(now);
    if (!s.mission || s.mission.day !== d) s.mission = missionFor(d);
    if (!s.boss_plan || s.boss_plan.day !== d) {
      const [lo, hi] = RULES.boss.spawn_hour;
      const b = rnd.pick(RULES.boss.list);
      s.boss_plan = { day: d, at: dayStart(now) + rnd.int(lo * 60, hi * 60) * 60, key: b.key, spawned: false };
    }
  }
  const bossDef = (key) => RULES.boss.list.find((b) => b.key === key);

  function tick(s, now, rnd, market = null) {
    const out = [];
    let t = s.last_tick;
    let wasNight = isNight(t);
    while (t < now) {
      const step = Math.min(600, now - t);
      const mid = t + step / 2;
      t += step;
      newDay(s, t, rnd);
      if (isNight(mid) || s.dead) { wasNight = isNight(mid); continue; }
      if (wasNight) { const line = rnd.pick(RULES.wake_lines); say(s, line); out.push(line); }
      wasNight = false;
      const h = step / HOUR, st = s.stats, before = st.health;
      for (const [k, per] of Object.entries(RULES.decay_per_hour)) { st[k] -= per * h; clamp(s, k); }
      if (st.food <= 0) st.health -= RULES.starving_health_per_hour * h;
      if (st.happy <= 0) st.health -= RULES.miserable_health_per_hour * h;
      if (st.food > 60 && st.happy > 60) st.health += RULES.thriving_health_per_hour * h;
      clamp(s, "health");
      if (s.gentle) st.health = Math.max(st.health, Math.min(before, GENTLE_FLOOR));
      if (st.health <= 0) { die(s, t, st.food <= 0 ? "food" : st.happy <= 0 ? "happy" : "health", out); continue; }
      if (s.next_event_at !== null && t >= s.next_event_at) {
        const ev = (market === "partying" || market === "asleep") && rnd.next() < 0.5 ? RULES.events["market_" + market] : rnd.pick(RULES.events.list);
        const hp = s.stats.health;
        apply(s, ev.effects);
        if (s.gentle) s.stats.health = Math.max(s.stats.health, Math.min(hp, GENTLE_FLOOR));
        say(s, "📰 " + ev.text); out.push("📰 " + ev.text); planEvent(s, t, rnd);
        if (s.stats.health <= 0) { die(s, t, "health", out); continue; }
      }
      const plan = s.boss_plan;
      if (plan && !plan.spawned && t >= plan.at && !s.boss) {
        const b = bossDef(plan.key);
        plan.spawned = true;
        s.boss = { key: b.key, hp: b.hp, max: b.hp, ends_at: t + RULES.boss.duration_hours * HOUR, hits: {} };
        const line = `${b.emoji} BOSS: ${b.name}! ${b.intro}`; say(s, line); out.push(line);
      }
      if (s.boss && t >= s.boss.ends_at) {
        const b = bossDef(s.boss.key);
        const hp = s.stats.health; apply(s, b.steal); if (s.gentle) s.stats.health = Math.max(s.stats.health, Math.min(hp, GENTLE_FLOOR));
        const stole = Object.entries(b.steal).map(([k, v]) => `took ${Math.abs(v)} ${k}`).join(", ");
        const line = fmt(RULES.boss.lose_line, { boss: b.name, stole });
        s.boss = null; say(s, line); out.push(line);
        if (s.stats.health <= 0) die(s, t, "boss", out, b.name);
      }
    }
    newDay(s, now, rnd);
    s.last_tick = now;
    return out;
  }

  function rollPlayer(p, now) {
    if (p.day !== dayKey(now)) { p.day = dayKey(now); p.day_points = 0; }
    if (p.week !== weekKey(now)) { p.week = weekKey(now); p.week_points = 0; }
  }
  function award(p, points, now) {
    rollPlayer(p, now);
    if (!p.days) p.days = [];
    if (!p.days.includes(dayKey(now))) { p.days.push(dayKey(now)); p.days.splice(0, Math.max(0, p.days.length - 60)); }
    const got = Math.min(points, Math.max(0, RULES.daily_point_cap - p.day_points));
    p.points += got; p.day_points += got; p.week_points += got;
    return got;
  }
  function need(p, k) {
    if (k === "points") return p.points;
    if (k === "boss_wins") return p.boss_wins;
    if (k === "member") return p.member ? 1 : 0;
    if (k === "days") return (p.days || []).length;
    return p.counts[k] || 0;
  }
  function achievementsDue(p) {
    const have = [];
    for (const [key, a] of Object.entries(RULES.achievements)) {
      if (p.achievements.includes(key)) continue;
      if (Object.entries(a.need).every(([k, n]) => need(p, k) >= n)) have.push(key);
    }
    return have;
  }
  const levelOf = (points) => RULES.levels.filter((x) => points >= x).length;
  const titleOf = (p) => (p.achievements.length ? RULES.achievements[p.achievements[p.achievements.length - 1]].title : null);
  const fail = (toast, announce) => ({ ok: false, toast, points: 0, announce, new_achievements: [] });

  function act(s, players, uid, name, action, now, rnd) {
    const announce = tick(s, now, rnd);
    if (!players[uid]) players[uid] = newPlayer(name);
    const p = players[uid];
    p.name = name;
    const a = RULES.actions[action];
    if (!a) return fail("?", announce);
    if (s.dead && action !== "revive") return fail(rnd.pick(RULES.dead_lines), announce);
    if (!s.dead && action === "revive") return fail("GUMMY is alive. Please don't defibrillate the living.", announce);
    const last = p.last[action], cd = RULES.cooldown_minutes * 60;
    if (last !== undefined && last !== null && now - last < cd && action !== "revive")
      return fail(fmt(RULES.cooldown_line, { action: a.label.toLowerCase(), minutes: Math.ceil((cd - (now - last)) / 60) }), announce);
    let points = a.points, line, toast;
    if (action === "revive") {
      const votes = s.revive_votes.filter((v) => now - v.at <= RULES.revive.window_minutes * 60);
      if (votes.some((v) => v.uid === uid)) return fail("You're already doing CPR. Someone else has to help!", announce);
      votes.push({ uid, name, at: now });
      s.revive_votes = votes;
      line = fmt(rnd.pick(a.lines), { name }) + ` (${votes.length}/${RULES.revive.needed})`;
      if (votes.length >= RULES.revive.needed) {
        const r = RULES.revive;
        s.dead = false; s.died_at = null; s.cause = null;
        Object.assign(s.stats, { health: r.health, food: r.food, happy: r.happy });
        s.stats.iq = Math.max(0, s.stats.iq - r.iq_penalty);
        s.revives += 1;
        const names = votes.map((v) => v.name).join(", ");
        s.revive_votes = [];
        line = fmt(RULES.revived_line, { names, iq: r.iq_penalty });
        announce.push(line);
        planEvent(s, now, rnd);
      }
      say(s, line); toast = line;
    } else {
      const st = s.stats;
      const healthBefore = st.health;
      if (action === "feed" && st.food >= a.overfed_at) {
        apply(s, a.effects); apply(s, a.overfed_effects);
        s.stats.health = Math.max(s.stats.health, Math.min(a.overfed_floor, healthBefore));
        line = fmt(rnd.pick(a.overfed_lines), { name });
      }
      else if (action === "heal" && st.health >= a.useless_above) { apply(s, a.useless_effects); line = fmt(rnd.pick(a.useless_lines), { name }); points = 0; }
      else {
        apply(s, a.effects);
        if (action === "slap") { const [lo, hi] = a.happy_range; apply(s, { happy: rnd.int(lo, hi) }); }
        line = fmt(rnd.pick(isNight(now) && a.night_lines ? a.night_lines : a.lines), { name });
      }
      say(s, line); toast = line;
      if (s.boss && a.boss_damage) {
        const b = s.boss;
        b.hp = Math.max(0, b.hp - a.boss_damage);
        b.hits[uid] = (b.hits[uid] || 0) + a.boss_damage;
        points += 1;
        if (b.hp <= 0) {
          const bd = bossDef(b.key), hitters = Object.keys(b.hits);
          for (const h of hitters) if (players[h]) {
            players[h].boss_wins += 1;
            if (h !== uid) players[h].achievements.push(...achievementsDue(players[h]));
          }
          const l2 = fmt(RULES.boss.win_line, { boss: bd.name, count: hitters.length, xp: RULES.boss.win_xp });
          s.boss = null; say(s, l2); announce.push(l2); xp(s, RULES.boss.win_xp, announce);
        }
      }
      if (s.stats.health <= 0) die(s, now, "health", announce);
    }
    p.counts[action] = (p.counts[action] || 0) + 1;
    p.last[action] = now;
    const g = RULES.group_hug;
    const recent = [...(s.recent || []).filter((r) => now - r[1] <= g.minutes * 60 && r[0] !== uid), [uid, now]];
    s.recent = recent;
    if (recent.length >= g.people && now - (s.hug_at || 0) >= g.cooldown_minutes * 60 && !s.dead) {
      s.hug_at = now; apply(s, g.effects);
      const l4 = fmt(g.line, { count: recent.length }); say(s, l4); announce.push(l4);
    }
    const got = award(p, points, now);
    xp(s, got * RULES.xp_per_point, announce);
    const m = s.mission;
    if (m && !m.done && m.day === dayKey(now)) {
      if (m.action === "*people") { if (!m.people.includes(uid)) m.people.push(uid); m.progress = m.people.length; }
      else if (m.action === action) m.progress += 1;
      if (m.progress >= m.goal) {
        m.done = true;
        const l3 = fmt(RULES.missions.win_line, { mission: m.text, xp: RULES.missions.win_xp });
        say(s, l3); announce.push(l3); xp(s, RULES.missions.win_xp, announce);
      }
    }
    const fresh = achievementsDue(p);
    p.achievements.push(...fresh);
    return { ok: true, toast, points: got, announce, new_achievements: fresh };
  }

  function chainBuy(s, usd, now, rnd) {
    tick(s, now, rnd);
    if (s.dead || usd <= 0) return null;
    const c = RULES.chain_buy, hour = Math.floor(now / HOUR);
    if (s.chain_hour !== hour) { s.chain_hour = hour; s.chain_lines = 0; }
    if ((s.chain_lines || 0) >= c.hour_cap) return null;
    s.chain_lines = (s.chain_lines || 0) + 1;
    const line = fmt(rnd.pick(c.lines), { usd: Math.round(usd).toLocaleString("en-US") });
    say(s, line);
    return line;
  }

  // fair rankings (engine.standing / engine.ranked): points, then kinds of care that day, then who got there first; never names or ids
  function standing(p, day) {
    const pts = p.day === day ? p.day_points : 0, tie = p.tie || {}, same = tie.day === day, at = same ? tie.at : null;
    return [pts, same ? (tie.kinds || []).length : 0, at ? -at : -Infinity];
  }
  const cmpKey = (a, b) => { for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return a[i] > b[i] ? -1 : 1; return 0; };
  const sameKey = (a, b) => cmpKey(a, b) === 0;
  function ranked(items) {
    const sorted = [...items].sort((x, y) => (x[1] < y[1] ? -1 : x[1] > y[1] ? 1 : 0)).sort((x, y) => cmpKey(x[0], y[0]));
    const out = [];
    sorted.forEach(([k, nm, uid], i) => out.push([out.length && sameKey(out[out.length - 1][1], k) ? out[out.length - 1][0] : i + 1, k, nm, uid]));
    return out;
  }

  function crown(s, players, day) {
    if (s.crowned === day) return null;
    s.crowned = day;
    const best = ranked(Object.entries(players).filter(([, p]) => p.day === day && p.day_points > 0).map(([k, p]) => [standing(p, day), p.name, k]));
    if (!best.length) return null;
    const line = fmt(RULES.crown_line, { name: best.filter((x) => x[0] === 1).map((x) => x[2]).join(" & "), points: best[0][1][0] });
    say(s, line);
    return line;
  }

  function condition(s, now) {
    const st = s.stats;
    if (s.dead) return "dead";
    if (isNight(now)) return "sleeping";
    if (s.boss) return "boss";
    if (st.health < 30) return "sick";
    if (st.food < 25) return "hungry";
    if (st.happy < 30) return "sad";
    if (st.happy > 75 && st.health > 60) return "happy";
    return "ok";
  }
  const bar = (v, top = 100) => { const n = Math.max(0, Math.min(8, r0(v / top * 8))); return "▰".repeat(n) + "▱".repeat(8 - n); };
  const ageDays = (s, now) => Math.floor((now - s.born_at) / DAY);
  const esc = (t) => t.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

  function caption(s, now) {
    const st = s.stats;
    const lines = [`🍬 <b>GUMMY Life Support</b> · ${RULES.evolutions[s.stage].name} · day ${ageDays(s, now) + 1}`];
    if (s.dead) lines.push(`💀 <b>DEAD</b>: ${s.cause}. Revive ${s.revive_votes.length}/${RULES.revive.needed}`);
    else if (isNight(now)) lines.push("💤 GUMMY is asleep (he still feels everything). Every button works: tap away.");
    lines.push(`❤️ Health ${bar(st.health)} ${r0(st.health)}`, `🍔 Food   ${bar(st.food)} ${r0(st.food)}`,
      `😊 Mood   ${bar(st.happy)} ${r0(st.happy)}`, `🧠 IQ ${r0(st.iq)} · ☠️ died ${s.deaths}x · ⚡ revived ${s.revives}x`);
    if (s.boss) {
      const b = s.boss, bd = bossDef(b.key), left = Math.max(0, Math.ceil((b.ends_at - now) / 60));
      lines.push(`${bd.emoji} <b>${bd.name}</b> ${bar(b.hp, b.max)} ${b.hp}/${b.max} HP · ${Math.floor(left / 60)}h${String(left % 60).padStart(2, "0")} left`);
    }
    const m = s.mission;
    if (m) lines.push(`🎯 ${m.text}: ${m.done ? "done ✅" : `${m.progress}/${m.goal}`}`);
    const nxt = RULES.evolutions.find((e) => e.xp > s.evo_xp);
    lines.push(`✨ Evolution ${Math.floor(s.evo_xp)}` + (nxt ? `/${nxt.xp} → ${nxt.name}` : " (final form)"));
    if (s.feed.length) { lines.push(""); lines.push(...s.feed.map(esc)); }
    return lines.join("\n");
  }

  function buttons(s, prefix = "gg:") {
    const a = RULES.actions;
    if (s.dead) return [[{ text: `${a.revive.emoji} Revive (${s.revive_votes.length}/${RULES.revive.needed})`, callback_data: prefix + "revive" }],
      [{ text: "🏆 Top", callback_data: prefix + "top" }, { text: "❓ How", callback_data: prefix + "help" }]];
    const row = (ks) => ks.map((k) => ({ text: `${a[k].emoji} ${a[k].label}`, callback_data: prefix + k }));
    return [row(["feed", "slap", "heal"]), [...row(["educate", "exercise"]), { text: "🏆 Top", callback_data: prefix + "top" }]];
  }

  function leaderboard(players, now, uid = null, n = 5) {
    const d = dayKey(now), w = weekKey(now);
    const today = ranked(Object.entries(players).filter(([, p]) => standing(p, d)[0] > 0).map(([k, p]) => [standing(p, d), p.name, k])).slice(0, n);
    const wk = (p) => (p.week === w ? p.week_points : 0);
    const week = ranked(Object.entries(players).filter(([, p]) => wk(p) > 0).map(([k, p]) => [[wk(p)], p.name, k])).slice(0, 3);
    const out = ["Today: " + (today.map((x) => `${x[0]}.${x[2].slice(0, 10)} ${x[1][0]}`).join(" · ") || "nobody yet"),
      "Week: " + (week.map((x) => `${x[0]}.${x[2].slice(0, 10)} ${x[1][0]}`).join(" · ") || "nobody yet")];
    if (uid && players[uid]) { const p = players[uid]; out.push(`You: ${p.day === d ? p.day_points : 0} today, level ${levelOf(p.points)}`); }
    return out.join("\n").slice(0, 200);
  }

  const HELP = ("Keep GUMMY alive together. Tap a button: 🍬 food, 💉 health, 🏋️ health (costs food), 📚 IQ (he hates it), 👋 mood (risky). " +
    "Dead? 3 people tap Revive. He naps 00-07 Dubai but plays 24/7.").slice(0, 200);

  return { Rnd, STATS, crown, chainBuy, newState, newPlayer, tick, act, condition, caption, buttons, leaderboard, levelOf, titleOf, isNight, dayKey, HELP };
}
