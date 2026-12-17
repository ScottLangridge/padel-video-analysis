// Analysis views shown by the shell as tabs.
//   export const views = [{ id, title, mount(el, ctx), unmount?() }]
// ctx = { match, player (the Player facade: seek, play, currentTime, on, playlist, ...), config, state, analyses }
// Each view module exports a factory so a view keeps its own filter state between mounts.
// Styles: web/css/views.css, loaded below (the shell links only app.css).
//
// What each view listens to while mounted. The sets are not uniform; they are kept as built, so
// change one only deliberately. "players"/"results" are state signals
// (a rename, a corrected rally); the others are Player events.
//   insights, playercard   re-render on players + results (kit/lifecycle.js rerenderOn)
//   highlights             re-render on players + results; rally (marks the reel on screen)
//   review                 players (head + item), results (item), muted
//   explorer               players (redraw everything)
//   replay                 frame, source, play, pause; state rate (speed chips), players (redraw)
//   rallies                rally (highlights the row on screen)
//   momentum               frame (playhead, at most every 250 ms)
//   serves                 source (draws the frame gallery once the video is known)
//   stats, heatmaps, pipeline   nothing: a remount picks up renames and corrections
import { ensureStylesheet } from "../ui/dom.js";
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
/** First tab of each group after the Viewer: the shell leaves a small gap before it. */
export const tabGroupStarts = ["insights", "replay", "rallies", "pipeline"];
/** Retired tab ids -> the tab that replaced them, for old ?view= deep links. */
export const viewAliases = { shots: "explorer" };

// Load the views' stylesheet once, in the browser.
ensureStylesheet("../../css/views.css", import.meta.url, "pv-views");
