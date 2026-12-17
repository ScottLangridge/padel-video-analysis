// The tab host: one pane per tab, the built-in Viewer first. show(id) unmounts the open view,
// shows the new pane with a "Computing…" note, waits for the view's analyses (its `needs`,
// computed by the analysis worker; analyses/client.js), then mounts it on the next frame. A newer
// show() cancels a pending mount (mount token). The URL keeps ?view (none for the Viewer).
import { h } from "./dom.js";

/**
 * views: [{id, title, builtin?, needs?, mount(el, ctx), unmount?()}], the Viewer first (builtin).
 * Returns { show(id), active() -> the open view, setTabs(tabs) }.
 */
export function createViewHost({ main, views, aliases, viewerPane, viewer, player, state, analyses, match, ctx }) {
  const panes = new Map([["viewer", viewerPane]]);
  let active = null;
  let tabs = null;
  let mountToken = 0;

  function show(vid) {
    const v = views.find((x) => x.id === (aliases[vid] ?? vid)) ?? views[0];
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

  return { show, active: () => active, setTabs(t) { tabs = t; } };
}
