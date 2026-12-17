// Analysis views shown by the shell as tabs.
//   export const views = [{ id, title, mount(el, ctx), unmount?() }]
// ctx = { match, player: { seek, play, currentTime, on, playlist }, config, state }
// Each view module exports a factory so a view keeps its own filter state between mounts.
// Styles: web/css/views.css (the shell links it).
import insightsView from "./insights.js";
import reviewView from "./review.js";
import statsView from "./stats.js";
import servesView from "./serves.js";
import heatmapsView from "./heatmaps.js";
import ralliesView from "./rallies.js";
import momentumView from "./momentum.js";
import highlightsView from "./highlights.js";
import playerCardView from "./playercard.js";
import replayView from "./replay.js";
import explorerView from "./explorer.js";
import pipelineView from "./pipeline.js";

// Tab order: overview first (Insights, Review queue, Stats, Player card), then watching play (Rally replay,
// Shot explorer, Serves, Heatmaps), then lists and timelines (Rallies, Momentum, Highlights),
// then tooling (Pipeline). The Viewer is the shell's built-in first tab.
export const views = [insightsView(), reviewView(), statsView(), playerCardView(), replayView(), explorerView(), servesView(), heatmapsView(),
  ralliesView(), momentumView(), highlightsView(), pipelineView()];
export const viewsById = Object.fromEntries(views.map((v) => [v.id, v]));
/** First tab of each group after the Viewer: the shell leaves a small gap before it. */
export const tabGroupStarts = ["insights", "replay", "rallies", "pipeline"];
/** Retired tab ids -> the tab that replaced them, for old ?view= deep links. */
export const viewAliases = { shots: "explorer" };

// The shell links only app.css; load the views' stylesheet once, in the browser.
if (typeof document !== "undefined" && !document.querySelector("link[data-pv-views]")) {
  const link = document.createElement("link");
  link.rel = "stylesheet";
  link.href = new URL("../../css/views.css", import.meta.url).href;
  link.dataset.pvViews = "";
  document.head.append(link);
}
