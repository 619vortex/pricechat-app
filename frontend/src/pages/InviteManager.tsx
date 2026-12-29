import { useEffect, useState } from "react";
import { request } from "../api/client";
import { Badge, PageHeader } from "../components/ui";

/** Community › Invite Manager (owner, 2026-11-29): the Price Chat Invite Manager desktop app, in the admin panel. The app keeps running
 *  its Telegram accounts on the owner's PC; this page shows its own interface (public/invite-manager-app, built from
 *  C:\AI\price-chat-invite-manager\ui with VITE_API_BASE=/api/invite-manager/relay), whose every call goes through the Price Chat server
 *  to the PC (backend app/invite_manager/relay.py, desktop app/panel_link.py). Same rules as the desktop window: consent check, limits,
 *  pauses and Telegram's cooldowns are enforced by the app itself. Nothing works while the app on the PC is closed. */

type Status = { online: boolean; last_seen: number | null; agent: { version?: string; port?: string; accounts?: string }; waiting: number };

export function InviteManagerPage() {
  const [st, setSt] = useState<Status | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    const load = () => request<Status>("/invite-manager/status").then((s) => { if (live) { setSt(s); setFailed(false); } }).catch(() => live && setFailed(true));
    load();
    const t = window.setInterval(load, 10_000);
    return () => { live = false; window.clearInterval(t); };
  }, []);
  const seen = st?.last_seen ? new Date(st.last_seen * 1000) : null;
  return (
    <div className="im-page">
      <PageHeader title="Growth" subtitle="Your Price Chat Invite Manager, running on your PC: Telegram accounts, groups, members, invitations and conversations."
        actions={st ? <Badge tone={st.online ? "good" : "warn"}>{st.online ? "PC connected" : "PC offline"}</Badge> : null} />
      {failed && <div className="banner banner-error">Couldn't check the connection to your PC.</div>}
      {st && !st.online && (
        <div className="banner banner-warn">
          The Invite Manager on your PC isn't connected{seen ? ` (last seen ${seen.toLocaleString()})` : ""}. Open <b>Price Chat Invite Manager</b> on the PC
          (desktop shortcut); this page connects within a few seconds. Everything stays on the PC: Telegram logins and contacts never leave it.
        </div>
      )}
      {st?.online && (
        <p className="muted small">Connected{st.agent.accounts ? ` · ${st.agent.accounts} accounts` : ""}. Actions here run on your PC with the app's own rules (consent check, daily limits, pauses).</p>
      )}
      {/* only while the PC is connected: the app's own screens poll every few seconds, and with the PC closed every poll was a 503
          (2026-11-29: ~1,200 an hour). Offline, nothing is loaded; it appears within 10 s of the app opening. */}
      {st?.online && <iframe className="im-frame" title="Price Chat Invite Manager" src="/invite-manager-app/index.html" />}
    </div>
  );
}
