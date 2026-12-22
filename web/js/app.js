// App shell: pick a match, load it, build the header + tabs, create the shared Player,
// mount the Viewer and any views registered in views/registry.js.
//
// URL parameters:
//   ?match=<id>      which data/<id>/match.json to load (default: first from /api/matches)
//   ?view=<id>       open a tab
//   ?t=<s>           seek to this match time; ?rally=<id> to this rally (when there is no t)
//   ?playlist=<id>   install a named playlist (a Highlights reel), paused (ui/urlstate.js)
//   ?video=<url>     play another video file (dev aid; e.g. a proxy with another name)
//   ?video_offset=<s> match time of that file's first frame (dev aid: a short excerpt for QA)
//   ?worker=0        load the match and compute the analyses on the main thread (QA aid)

import { openMatch } from "./analyses/client.js";
import * as config from "./config.js";
import { h } from "./ui/dom.js";
import { toast } from "./ui/toast.js";
import { createStore } from "./ui/store.js";
import { renderScoreboard } from "./ui/scoreboard.js";
import { Player } from "./viewer/player.js";
import { Viewer } from "./viewer/viewer.js";
import { bindKeys } from "./viewer/keyboard.js";
import { parseUrlState, buildUrl, videoUrl } from "./ui/urlstate.js";
import { createTabs } from "./ui/tabs.js";
import { createViewHost } from "./ui/viewhost.js";
import { matchSwitcher, firstReady } from "./ui/matchswitch.js";

const params = new URLSearchParams(location.search);
const root = document.getElementById("app");

async function listMatches() {
  try {
    const res = await fetch("/api/matches");
    if (res.ok) return await res.json();
  } catch { /* static hosting without the API */ }
  return [{ id: "synthetic", title: "synthetic" }];
}

async function loadViews() {
  try {
    const mod = await import("./views/registry.js");
    return { list: (mod.views ?? mod.default ?? []).filter((v) => v && v.id && v.mount), aliases: mod.viewAliases ?? {}, groupStarts: mod.tabGroupStarts ?? [] };
  } catch (err) {
    // Missing registry is normal early on; a broken one is worth a console line.
    if (!/Failed to fetch|Importing a module script failed|404/.test(String(err))) console.warn("views/registry.js:", err);
    return { list: [], aliases: {}, groupStarts: [] };
  }
}

function fatal(title, detail) {
  root.replaceChildren(h("div.fatal", h("h1", title), h("p", detail)));
}

const LAST_MATCH = "padel.lastMatch";
// Start-up runs in several tasks, so no single one blocks the page for long (the match arrives
// in a message; building the Viewer, the views' tabs and the first layout come after).
const nextTask = () => new Promise((res) => setTimeout(res, 0));

async function main() {
  // Start everything that does not depend on anything else at once: the match we will most
  // likely open (?match, else the one opened last time; first, so the analysis worker that
  // loads it starts before the views' modules keep the page busy), the match list and the
  // views (their modules). The list only decides when there is no such guess.
  let guess = params.get("match");
  try { guess ??= localStorage.getItem(LAST_MATCH); } catch { /* private mode */ }
  const open = (mid) => openMatch(mid, { worker: params.get("worker") !== "0" });
  const guessP = guess ? open(guess).then((got) => ({ got }), (err) => ({ err })) : null;
  const matchesP = listMatches();
  const viewsP = loadViews();

  const matches = await matchesP;
  // Matches still being processed (no match.json) are listed for the switcher; the app opens a ready one.
  const ready = matches.filter((m) => m.ready !== false);
  if (!ready.length) {
    if (matches.length) { location.replace(`/wizard.html?match=${encodeURIComponent(matches[0].id)}`); return; }
    return fatal("No matches yet", h("span", "Add one: ", h("a", { href: "/wizard.html" }, "upload a match video"), " (or put a match in data/<id>/match.json, docs/SCHEMA.md)."));
  }
  const explicit = params.get("match");
  if (explicit && matches.find((m) => m.id === explicit)?.ready === false) { location.replace(`/wizard.html?match=${encodeURIComponent(explicit)}`); return; }
  const id = explicit ?? (guess && ready.some((m) => m.id === guess) ? guess : firstReady(matches).id);

  let match, analyses;
  try {
    const g = id === guess ? await guessP : null;
    if (g?.err) throw g.err;
    if (guessP && id !== guess) guessP.then((x) => x.got?.analyses.dispose());   // a guess we do not use
    ({ match, analyses } = g?.got ?? await open(id));
  } catch (err) {
    return fatal(`Couldn't load match "${id}"`, String(err.message ?? err));
  }
  try { localStorage.setItem(LAST_MATCH, id); } catch { /* private mode */ }
  await nextTask();
  document.title = `${match.title} | Padel Video Coach`;
  // Load problems the model survived (bad override layers, override keys that match
  // nothing, incomplete records skipped): never fatal, but say so.
  const warnings = match.warnings ?? [];
  if (warnings.length) {
    console.warn(`match ${id}: ${warnings.length} load warning(s)`, warnings);
    setTimeout(() => toast(`${warnings[0]}${warnings.length > 1 ? ` (+${warnings.length - 1} more, see console)` : ""}`,
                           { kind: "warn", ms: 8000 }), 0);
  }

  const state = createStore({ matchId: id });
  const video = h("video", { playsinline: true, preload: "auto", disablePictureInPicture: true });
  video.muted = state.get("muted");
  state.on("muted", (m) => { video.muted = m; });
  const player = new Player(video, match, state, { videoOffset: videoUrl(match, params).offset });

  // --- shell ------------------------------------------------------------------------
  const tabsEl = h("nav.tabs", { role: "tablist" });
  const scoreEl = h("div.scoreboard", { "aria-label": "Score" });
  const header = h("header.app-head",
    h("div.brand", { title: "Padel Video Coach" }, h("span.brand-mark", { "aria-hidden": "true" }), h("span", "Padel Video Coach")),
    h("div.match-meta", ...matchSwitcher(matches, id), match.ext?.synthetic ? h("span.badge", { title: "Generated test data, not a real match" }, "Synthetic data") : null),
    tabsEl,
    scoreEl);
  const main = h("main.app-main");
  root.replaceChildren(header, main);

  const viewerPane = h("section.pane.viewer", { role: "tabpanel", id: "pane-viewer" });
  main.append(viewerPane);
  const viewer = new Viewer(viewerPane, { match, player, state, video });
  await nextTask();
  renderScoreboard(scoreEl, match, player, state);

  // --- views ------------------------------------------------------------------------
  const app = { showView: (vid) => host.show(vid) };
  const ctx = { match, player: player.facade(app), config, state, analyses };
  const { list: viewList, aliases: viewAliases, groupStarts } = await viewsP;
  await nextTask();
  const views = [{ id: "viewer", title: "Viewer", builtin: true }, ...viewList];
  const host = createViewHost({ main, views, aliases: viewAliases, viewerPane, viewer, player, analyses, match, ctx });

  host.setTabs(createTabs(tabsEl, views, { onSelect: host.show, groupStarts: new Set(groupStarts) }));
  if (views.length < 2) { tabsEl.classList.add("single"); document.body.classList.add("one-view"); }
  host.show(params.get("view") ?? "viewer");

  bindKeys({ player, state, viewer, isViewerActive: () => host.active()?.id === "viewer" });
  // Renames recompute the analyses (in the worker when there is one); without a worker, the analyses are computed in idle time while the
  // video is paused (prewarm.js), so opening a stats tab later is instant.
  analyses.bind(state, { canRun: () => player.paused });
  // A deep link's playlist waits for the Highlights analysis; the seek waits for the playlist.
  const st = parseUrlState(location.search);
  const restoring = restoreMoment(match, analyses, player, st);
  if (!st.playlist) await restoring;

  // Video last: the UI is usable before the (big) proxy starts loading.
  player.clock.load(videoUrl(match, params).url);

  // Handy in the console.
  Object.assign(window, { padel: { match, player, state, ctx, viewer, analyses } });
}

/**
 * Deep link: install ?playlist (paused), then seek to ?t, else to ?rally. Afterwards the URL
 * keeps only match / view, plus playlist while that named playlist is installed: the Viewer's
 * "Copy link to this moment" button makes a full link.
 */
async function restoreMoment(match, analyses, player, st) {
  if (st.playlist) {
    try {
      const [{ run }, { resolvePlaylist }] = await Promise.all([import("./analyses/index.js"), import("./analyses/highlights.js"), analyses.ready(["highlights"])]);
      const pl = resolvePlaylist(match, st.playlist, run(match, "highlights"));
      if (pl) player.playlist(pl.rallyIds, { label: pl.label, id: pl.id, autoplay: false });
      else toast(`Playlist "${st.playlist}" is empty or not in this match`, { kind: "warn" });
    } catch (err) { console.error(err); }
  }
  if (st.t != null) player.seek(st.t);
  else if (st.rally) {
    if (match.index.rallies.get(st.rally)) player.seekRally(st.rally);
    else toast(`Rally "${st.rally}" is not in this match`, { kind: "warn" });
  }
  const sync = () => history.replaceState(null, "", buildUrl(location.href, { t: null, rally: null, playlist: player.custom?.id ?? null }));
  sync();
  player.on("playlist", sync);
}

main().catch((err) => { console.error(err); fatal("Something broke while starting", String(err.message ?? err)); });
