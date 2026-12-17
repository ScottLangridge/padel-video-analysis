// Layout atoms and controls for the views: sections, tiles, empty notes, legends, filter chips and
// the CSV export bar.

import { download } from "../../ui/share.js";
import { ralliesCSV, shotsCSV, playerStatsCSV, csvName } from "../../ui/csv.js";
import { h } from "./dom.js";

/**
 * A row of toggle chips.
 * options: [{id, label, colour?}] ; value: id (single) or Set of ids (multi)
 * onChange(newValue)
 */
export function chips(label, options, value, onChange, { multi = false } = {}) {
  const wrap = h("div.pv-chips", { role: "group", "aria-label": label }, label ? h("span.pv-chips-label", label) : null);
  const render = () => {
    for (const b of wrap.querySelectorAll("button")) {
      const on = multi ? value.has(b.dataset.id) : value === b.dataset.id;
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", on);
    }
  };
  for (const o of options) {
    const b = h("button.pv-chip", { type: "button", dataset: { id: o.id } },
      o.colour ? h("i.pv-dot", { style: { background: o.colour } }) : null, o.label);
    b.addEventListener("click", () => {
      if (multi) {
        const next = new Set(value);
        if (next.has(o.id)) next.delete(o.id); else next.add(o.id);
        if (!next.size) return;                 // keep at least one selected
        value = next;
      } else value = o.id;
      render();
      onChange(value);
    });
    wrap.append(b);
  }
  render();
  return wrap;
}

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
  return h("div.pv-export", h("span.pv-export-label", "Download CSV:"), kinds.filter((k) => make[k]).map((k) => {
    const [label, fn, what] = make[k];
    const b = h("button.pv-btn.pv-btn-sm", { type: "button", title: `Download ${label.toLowerCase()} as CSV`, dataset: { export: k } }, label);
    b.addEventListener("click", () => download(csvName(match, what), fn()));
    return b;
  }));
}

export function section(title, ...children) {
  return h("section.pv-section", title ? h("h3.pv-h3", title) : null, ...children);
}

export function empty(msg) { return h("div.pv-empty", msg); }

export function tile(label, value, sub) {
  return h("div.pv-tile", h("div.pv-tile-label", label), h("div.pv-tile-value", value), sub ? h("div.pv-tile-sub", sub) : null);
}

export function legend(items) {
  return h("div.pv-legend", items.map((it) => h("span.pv-legend-item",
    it.svg ?? (it.colour ? h("i.pv-dot", { style: { background: it.colour } }) : null), it.label)));
}
