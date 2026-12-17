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
import { parseUrlState, buildUrl } from "./ui/urlstate.js";
import { createTabs } from "./ui/tabs.js";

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
  if (!matches.length) return fatal("No matches yet", "Put a match in data/<id>/match.json (see docs/SCHEMA.md), then reload.");
  const explicit = params.get("match");
  const id = explicit ?? (guess && matches.some((m) => m.id === guess) ? guess : matches[0].id);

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
  const player = new Player(video, match, state, { videoOffset: Number(params.get("video_offset")) || 0 });

  // --- shell ------------------------------------------------------------------------
  const tabsEl = h("nav.tabs", { role: "tablist" });
  const scoreEl = h("div.scoreboard", { "aria-label": "Score" });
  const picker = h("select.match-picker", {
    "aria-label": "Match",
    on: { change: (e) => { location.href = buildUrl(location.href, { match: e.target.value, t: null, rally: null, playlist: null }); } },
  }, matches.map((m) => h("option", { value: m.id, selected: m.id === id }, m.title ?? m.id)));
  const header = h("header.app-head",
    h("div.brand", { title: "Padel Video Coach" }, h("span.brand-mark", { "aria-hidden": "true" }), h("span", "Padel Video Coach")),
    h("div.match-meta", picker, match.ext?.synthetic ? h("span.badge", { title: "Generated test data, not a real match" }, "Synthetic data") : null),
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
  const app = { showView };
  const ctx = { match, player: player.facade(app), config, state, analyses };
  const { list: viewList, aliases: viewAliases, groupStarts } = await viewsP;
  await nextTask();
  const views = [{ id: "viewer", title: "Viewer", builtin: true }, ...viewList];
  const panes = new Map([["viewer", viewerPane]]);
  let active = null;
  let tabs = null;
  let mountToken = 0;

  function showView(vid) {
    const v = views.find((x) => x.id === (viewAliases[vid] ?? vid)) ?? views[0];
    if (active?.id === v.id) return;
    if (active && !active.builtin) {
      try { active.unmount?.(); } catch (err) { console.error(err); }
      panes.get(active.id)?.replaceChildren();
    }
    if (active?.builtin && !v.builtin) player.pause();
    for (const [pid, pane] of panes) pane.hidden = pid !== v.id;
    const token = ++mountToken;
    if (!v.builtin) {
      let pane = panes.get(v.id);
      if (!pane) { pane = h("section.pane.view", { role: "tabpanel", id: `pane-${v.id}` }); panes.set(v.id, pane); main.append(pane); }
      pane.hidden = false;
      // Show the tab and a "Computing…" note first; mount once the view's analyses are memoised
      // (`needs`, computed by the analysis worker; analyses/client.js), on the next frame.
      pane.replaceChildren(h("div.view-loading", { role: "status" }, h("span.view-spinner", { "aria-hidden": "true" }), `Computing ${v.title}…`));
      const mount = () => {
        if (token !== mountToken) return;   // another tab was opened meanwhile
        pane.replaceChildren();
        const t0 = performance.now();
        try { v.mount(pane, ctx); } catch (err) {
          console.error(err);
          pane.replaceChildren(h("div.fatal", h("h1", `${v.title} failed to open`), h("p", String(err.message ?? err))));
        }
        const ms = performance.now() - t0;
        if (ms > 300) console.info(`view ${v.id}: mounted in ${ms.toFixed(0)} ms`);
      };
      const keys = typeof v.needs === "function" ? v.needs(match) : v.needs ?? [];
      analyses.ready(keys).catch((err) => console.error(err))
        .then(() => { if (token === mountToken) requestAnimationFrame(() => setTimeout(mount, 0)); });
    }
    viewer.setHidden(!v.builtin);
    active = v;
    tabs?.select(v.id);
    state.set("view", v.id);
    const u = new URL(location.href);
    if (v.id === "viewer") u.searchParams.delete("view"); else u.searchParams.set("view", v.id);
    history.replaceState(null, "", u);
  }

  tabs = createTabs(tabsEl, views, { onSelect: showView, groupStarts: new Set(groupStarts) });
  if (views.length < 2) { tabsEl.classList.add("single"); document.body.classList.add("one-view"); }
  showView(params.get("view") ?? "viewer");

  bindKeys({ player, state, viewer, isViewerActive: () => active?.id === "viewer" });
  // Renames reach the worker; without one, the analyses are computed in idle time while the
  // video is paused (prewarm.js), so opening a stats tab later is instant.
  analyses.bind(state, { canRun: () => player.paused });
  // A deep link's playlist waits for the Highlights analysis; the seek waits for the playlist.
  const st = parseUrlState(location.search);
  const restoring = restoreMoment(match, analyses, player, st);
  if (!st.playlist) await restoring;

  // Video last: the UI is usable before the (big) proxy starts loading.
  const proxy = match.video.proxy?.path ?? null;
  player.clock.load(params.get("video") ?? (proxy ? `/${proxy}` : null));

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
      const [{ run }, { playlistLabel }] = await Promise.all([import("./analyses/index.js"), import("./analyses/highlights.js"), analyses.ready(["highlights"])]);
      const pl = run(match, "highlights")?.byId?.[st.playlist];
      if (pl?.rallyIds?.length) player.playlist(pl.rallyIds, { label: playlistLabel(match, pl), id: pl.id, autoplay: false });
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
