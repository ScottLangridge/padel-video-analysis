// The CSV export bar of the views (Stats, Rallies).

import { download } from "../../ui/share.js";
import { ralliesCSV, shotsCSV, playerStatsCSV, csvName } from "../../ui/csv.js";
import { hAttr } from "./dom.js";

/**
 * "Download CSV: ..." buttons. kinds: "stats" (needs the comparison result), "rallies", "shots".
 */
export function exportBar(ctx, kinds, { comparison } = {}) {
  const { match } = ctx;
  const make = {
    stats: ["Player stats", () => playerStatsCSV(match, comparison), "player_stats"],
    rallies: ["Rallies", () => ralliesCSV(match), "rallies"],
    shots: ["Shots", () => shotsCSV(match), "shots"],
  };
  return hAttr("div.pv-export", hAttr("span.pv-export-label", "Download CSV:"), kinds.filter((k) => make[k]).map((k) => {
    const [label, fn, what] = make[k];
    const b = hAttr("button.pv-btn.pv-btn-sm", { type: "button", title: `Download ${label.toLowerCase()} as CSV`, dataset: { export: k } }, label);
    b.addEventListener("click", () => download(csvName(match, what), fn()));
    return b;
  }));
}
