import { useEffect, useRef, useState, type RefObject } from "react";
import { request } from "../../api/client";
import type { Picture } from "./PicturePanel";

/** The picture on each post in the Terminal's feed (owner, 2026-12-01: "in the Terminal itself already add photos to the posts with option
 *  to regenerate"): a small thumbnail of the picture the post carries or will carry, or "Text only" when no relevant, licensed, verified
 *  photograph passed (never a drawn card). Loaded only when the row scrolls into view, two at a time, from the server's cached choice;
 *  kept for the page's life so the feed's refresh doesn't ask again. Regenerate picks a different eligible picture for a post not yet
 *  sent; the server pins it, so it is the one that publishes. */

export type PictureTarget = { kind: "topic" | "event"; id: number };

export const picturePath = (t: PictureTarget) => (t.kind === "topic" ? `/terminal/stories/${t.id}/picture` : `/terminal/events/${t.id}/picture`);

type Thumb = Pick<Picture, "kind" | "image" | "preview_image" | "title" | "why"> & { sent?: boolean; pinned?: boolean };

const cache = new Map<string, Thumb>();
const listeners = new Set<(path: string) => void>();
const MAX_AT_ONCE = 2;
let running = 0;
const waiting: (() => void)[] = [];

/** The panel tells the rows that a post's picture changed (Regenerate): its thumbnail is fetched again. */
export function pictureChanged(path: string, pic?: Partial<Picture> & { sent?: boolean }) {
  if (pic) cache.set(path, toThumb(pic));
  else cache.delete(path);
  listeners.forEach((fn) => fn(path));
}

/** TEST HOOK: forget every thumbnail. */
export function resetThumbs() {
  cache.clear();
  running = 0;
  waiting.length = 0;
}

function toThumb(p: Partial<Picture> & { sent?: boolean; pinned?: boolean }): Thumb {
  return { kind: String(p.kind ?? ""), image: String(p.image ?? ""), preview_image: String(p.preview_image ?? ""), title: String(p.title ?? ""),
    why: String(p.why ?? ""), sent: !!p.sent, pinned: !!p.pinned };
}

async function queued<T>(fn: () => Promise<T>): Promise<T> {
  if (running >= MAX_AT_ONCE) await new Promise<void>((r) => waiting.push(r));
  running += 1;
  try { return await fn(); } finally { running -= 1; waiting.shift()?.(); }
}

function useVisible<E extends Element>(): [RefObject<E | null>, boolean] {
  const ref = useRef<E | null>(null);
  const [seen, setSeen] = useState(typeof IntersectionObserver === "undefined");
  useEffect(() => {
    if (seen || !ref.current) return;
    const io = new IntersectionObserver((entries) => { if (entries.some((e) => e.isIntersecting)) { setSeen(true); io.disconnect(); } }, { rootMargin: "200px" });
    io.observe(ref.current);
    return () => io.disconnect();
  }, [seen]);
  return [ref, seen];
}

export function PostThumb({ target }: { target: PictureTarget }) {
  const path = picturePath(target);
  const [ref, visible] = useVisible<HTMLDivElement>();
  const [thumb, setThumb] = useState<Thumb | null>(() => cache.get(path) ?? null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    const fn = (p: string) => { if (p === path) { setThumb(cache.get(path) ?? null); setVersion((v) => v + 1); } };
    listeners.add(fn);
    return () => { listeners.delete(fn); };
  }, [path]);

  useEffect(() => {
    if (!visible) return;
    const hit = cache.get(path);
    if (hit) { setThumb(hit); return; }
    let live = true;
    setFailed(false);
    void queued(() => request<Partial<Picture> & { sent?: boolean }>(`${path}?thumb=true`))
      .then((got) => { const t = toThumb(got ?? {}); cache.set(path, t); if (live) setThumb(t); })
      .catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [visible, path, version]);

  async function regenerate() {
    setBusy(true); setNote(null);
    try {
      const got = await request<Partial<Picture> & { sent?: boolean }>(`${path}/regenerate`, { method: "POST", body: JSON.stringify({}) });
      // the row keeps a small copy; the full picture is in the story's panel
      const t = toThumb(got ?? {});
      cache.delete(path);
      setThumb(t);
      setNote(t.image || t.preview_image ? "New picture" : "No other picture: text only");
      void queued(() => request<Partial<Picture> & { sent?: boolean }>(`${path}?thumb=true`)).then((small) => {
        const s = toThumb(small ?? {});
        cache.set(path, s);
        setThumb(s);
      }).catch(() => undefined);
    } catch (e) {
      setNote(String((e as Error)?.message ?? e).replace(/^\d{3}:?\s*/, ""));
    } finally { setBusy(false); }
  }

  const src = thumb?.image || thumb?.preview_image || "";
  const label = thumb?.kind === "link_preview" ? "Article preview" : "Photo";
  return (
    <div className="t2-thumb" ref={ref}>
      <div className={`t2-thumb-frame ${thumb && !src ? "text" : ""}`} title={thumb?.why || undefined}>
        {!thumb && !failed && <span className="t2-thumb-wait" aria-label="Loading the picture" />}
        {failed && <span className="t2-thumb-tag">No picture info</span>}
        {thumb && src && <img src={src} alt={thumb.title || "The post's picture"} loading="lazy" referrerPolicy="no-referrer" />}
        {thumb && !src && <span className="t2-thumb-tag">Text only</span>}
      </div>
      {thumb && (
        thumb.sent ? <span className="t2-thumb-note" title="This post was already sent: Regenerate never edits a sent message.">Sent</span> : (
          <button className="t2-thumb-btn" disabled={busy} onClick={() => void regenerate()}
            title="Pick a different licensed, verified picture for this post (or text only if none passes). It's the one that publishes.">
            {busy ? "…" : "Regenerate"}
          </button>
        )
      )}
      {thumb && src && <span className="t2-sr">{label}{thumb.pinned ? " (your choice)" : ""}</span>}
      {note && <span className="t2-thumb-note" role="status">{note}</span>}
    </div>
  );
}
