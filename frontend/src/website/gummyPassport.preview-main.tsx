/**
 * Standalone preview of GUMMY on the Kiwi Passport (npm run build:gummy-passport-preview): the REAL components (gummyPassport.tsx)
 * with SAMPLE data (gummyPassport.sample.ts) and GUMMY's real pixel art (the build embeds a GIF made by backend/app/gummy_game/sprite.py,
 * file in GUMMY_GIF). No router, no API calls. Never part of the production site.
 */
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "../styles.css";
import "./website.css";
import "./rankDeco.css";
import { GummyPassportPanel, GummyProfile } from "./gummyPassport";
import { SAMPLE_GUMMY, SAMPLE_PANEL } from "./gummyPassport.sample";

declare const __GUMMY_GIF__: string;

const p = { ...SAMPLE_GUMMY, character: { ...SAMPLE_GUMMY.character, state: { ...SAMPLE_GUMMY.character.state, picture: __GUMMY_GIF__ } } };
const withWelcome = new URLSearchParams(location.search).get("welcome") === "1";
if (withWelcome) p.character = { ...p.character, welcome: { amount: 100, url: "#" } };

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <div className="site" style={{ maxWidth: 1080, margin: "0 auto", padding: "16px" }}>
      <p style={{ margin: "0 0 16px", padding: "8px 12px", borderRadius: 10, background: "#3a2a00", color: "#ffd479", fontWeight: 700 }}>
        PREVIEW · sample data (made-up numbers and names) · GUMMY_PASSPORT_MODE=preview: only the owner/admins see this · <a style={{ color: "inherit" }}
          href={withWelcome ? "?" : "?welcome=1"}>{withWelcome ? "hide" : "show"} the +100 GUMMY card (shown only once the campaign is live and activated)</a>
      </p>
      <h2 style={{ color: "#858d88", font: "700 13px system-ui", letterSpacing: ".08em", textTransform: "uppercase" }}>pricechat.live/u/GUMMY</h2>
      <GummyProfile p={p} onShare={() => undefined} />
      <h2 style={{ color: "#858d88", font: "700 13px system-ui", letterSpacing: ".08em", textTransform: "uppercase", marginTop: 40 }}>
        A member's Passport: the new GUMMY section</h2>
      <div className="pp-flow"><GummyPassportPanel data={SAMPLE_PANEL} /></div>
    </div>
  </StrictMode>,
);
