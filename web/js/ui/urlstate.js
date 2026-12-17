// Deep links: the URL state ?match=&view=&t=&rally=&playlist= (pure, no DOM).
//
//   match     data/<id>
//   view      the open tab (absent = the Viewer)
//   t         match time in seconds (0.1 s precision)
//   rally     a rally id; seeks to its start when there is no t
//   playlist  a named playlist (a Highlights reel id, e.g. "best", "winners-P2")
//
// Other parameters (video, video_offset: dev aids) are kept as they are.

export const URL_KEYS = ["match", "view", "t", "rally", "playlist"];
const ID = /^[\w.+:-]{1,80}$/;   // ids we accept from a URL (match, view, rally, playlist)

/** Parse a query string (or URLSearchParams) into { match, view, t, rally, playlist }; bad values -> null. */
export function parseUrlState(search) {
  const p = search instanceof URLSearchParams ? search : new URLSearchParams(search ?? "");
  const id = (k) => { const v = p.get(k); return v != null && ID.test(v) ? v : null; };
  const tRaw = p.get("t");
  const t = tRaw != null && tRaw.trim() !== "" && Number.isFinite(Number(tRaw)) && Number(tRaw) >= 0 ? Number(tRaw) : null;
  return { match: id("match"), view: id("view"), t, rally: id("rally"), playlist: id("playlist") };
}

/**
 * A URL with `state` applied over `base` (a URL or string): null / undefined / "" removes a
 * key, view "viewer" is the default and is dropped, t is rounded to 0.1 s. Other parameters
 * stay. Returns a string.
 */
export function buildUrl(base, state = {}) {
  const u = new URL(String(base));
  for (const k of URL_KEYS) {
    if (!(k in state)) continue;
    let v = state[k];
    if (k === "view" && v === "viewer") v = null;
    if (k === "t") v = Number.isFinite(v) ? String(Math.round(v * 10) / 10) : null;
    if (v == null || v === "") u.searchParams.delete(k); else u.searchParams.set(k, String(v));
  }
  return u.toString();
}

/**
 * The video the app plays for a match: the proxy (match.video.proxy.path), unless the dev aids
 * ?video=<url> / ?video_offset=<s> say otherwise. Returns { url (null without a proxy), offset }.
 */
export function videoUrl(match, search) {
  const p = search instanceof URLSearchParams ? search : new URLSearchParams(search ?? "");
  const proxy = match.video?.proxy?.path ?? null;
  return { url: p.get("video") ?? (proxy ? `/${proxy}` : null), offset: Number(p.get("video_offset")) || 0 };
}

/** The link to the moment on screen: match, view, t, the rally on screen and the playlist playing. */
export function momentUrl(base, { match, view, t, rally, playlist }) {
  return buildUrl(base, { match, view: view ?? "viewer", t, rally: rally ?? null, playlist: playlist ?? null });
}
