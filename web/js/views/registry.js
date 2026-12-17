// Analysis views shown by the shell as tabs.
//   export const views = [{ id, title, mount(el, ctx), unmount?() }]
// ctx = { match, player: { seek, play, currentTime, on, playlist }, config, state }
// Each view module exports a factory so a view keeps its own filter state between mounts.
// Styles: web/css/views.css (the shell links it).
import insightsView from "./insights.js";
import statsView from "./stats.js";
import servesView from "./serves.js";
import heatmapsView from "./heatmaps.js";
import shotsView from "./shots.js";
import ralliesView from "./rallies.js";
import momentumView from "./momentum.js";
import highlightsView from "./highlights.js";
import playerCardView from "./playercard.js";
import replayView from "./replay.js";
import explorerView from "./explorer.js";

export const views = [insightsView(), statsView(), servesView(), heatmapsView(), shotsView(), explorerView(), replayView(), ralliesView(), momentumView(), highlightsView(), playerCardView()];
export const viewsById = Object.fromEntries(views.map((v) => [v.id, v]));

// The shell links only app.css; load the views' stylesheet once, in the browser.
if (typeof document !== "undefined" && !document.querySelector("link[data-pv-views]")) {
  const link = document.createElement("link");
  link.rel = "stylesheet";
  link.href = new URL("../../css/views.css", import.meta.url).href;
  link.dataset.pvViews = "";
  document.head.append(link);
}
