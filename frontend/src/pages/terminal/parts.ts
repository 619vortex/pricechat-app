/** Terminal › Settings has five tabs (owner, 2026-12-08). A settings component that spans several of them takes `part` and renders only the
 *  cards of that tab; without `part` (its own admin page) it renders everything, as before. */
export type SettingsPart = "general" | "limits" | "sources" | "pictures" | "diagnostics";

/** Whether a card of tab `p` shows: always on the component's own page, otherwise only in its tab. */
export const shows = (part: SettingsPart | undefined, p: SettingsPart) => !part || part === p;
