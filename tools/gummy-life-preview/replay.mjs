// The parity runner: node replay.mjs <rules.json> <script.json> prints what the JavaScript engine did at every step, as JSON.
// backend/tests/test_gummy_life_20261202.py runs the same script through the Python engine and compares the two.
import { readFileSync } from "node:fs";
import { makeEngine } from "./engine.mjs";

const RULES = JSON.parse(readFileSync(process.argv[2], "utf8"));
const script = JSON.parse(readFileSync(process.argv[3], "utf8"));
const E = makeEngine(RULES);
const rnd = new E.Rnd(script.seed);
const s = E.newState(script.start, rnd);
const players = {};
const out = [];
for (const st of script.steps) {
  let r;
  if (st.kind === "tick") r = { announce: E.tick(s, st.t, rnd, st.market ?? null) };
  else if (st.kind === "buy") r = { line: E.chainBuy(s, st.usd, st.t, rnd) };
  else r = E.act(s, players, st.uid, st.name, st.action, st.t, rnd);
  out.push({ r, caption: E.caption(s, st.t), buttons: E.buttons(s), condition: E.condition(s, st.t), top: E.leaderboard(players, st.t, st.uid ?? null) });
}
process.stdout.write(JSON.stringify({ steps: out, state: s, players }));
