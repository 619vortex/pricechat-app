/**
 * Standalone preview of /earn/gummy (npm run build:gummy-preview): renders a REAL DEX Screener snapshot that the build reads from
 * GUMMY_SNAPSHOT_DIR (vite.gummy-preview.config.ts). No router, no API calls. Never part of the production site.
 */
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { EarnGummyView } from "./EarnGummyPage";
import { MOODS, type EarnGummyState, type Mood } from "./types";

declare const __GUMMY_SNAPSHOT__: { state: EarnGummyState; captured_at: string };

const snap = __GUMMY_SNAPSHOT__;
const at = new Date(snap.captured_at);
const asked = new URLSearchParams(location.search).get("mood");
const mood = MOODS.includes(asked as Mood) ? (asked as Mood) : null; // ?mood=asleep opens the preview on that mood
const label = `${at.toISOString().slice(0, 16).replace("T", " ")} UTC`;

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <EarnGummyView
      live={{ data: snap.state, failed: false, syncedAt: at.getTime(), paused: false }}
      preview={{ label: `PREVIEW · real DEX Screener snapshot from ${label}`, snapshotAt: label.slice(11), mood }}
    />
  </StrictMode>,
);
