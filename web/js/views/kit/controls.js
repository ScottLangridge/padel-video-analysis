// Layout atoms and controls for the views: sections, tiles, empty notes, legends, filter chips and
// the CSV export bar.

import { download } from "../../ui/share.js";
import { ralliesCSV, shotsCSV, playerStatsCSV, csvName } from "../../ui/csv.js";
import { hAttr } from "./dom.js";

/**
 * A row of toggle chips.
 * options: [{id, label, colour?}] ; value: id (single) or Set of ids (multi)
 * onChange(newValue). The returned element has setValue(v) to show a value set elsewhere.
 */
export function chips(label, options, value, onChange, { multi = false } = {}) {
  const wrap = hAttr("div.pv-chips", { role: "group", "aria-label": label }, label ? hAttr("span.pv-chips-label", label) : null);
  const render = () => {
    for (const b of wrap.querySelectorAll("button")) {
      const on = multi ? value.has(b.dataset.id) : value === b.dataset.id;
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", on);
    }
  };
  for (const o of options) {
    const b = hAttr("button.pv-chip", { type: "button", dataset: { id: o.id } },
      o.colour ? hAttr("i.pv-dot", { style: { background: o.colour } }) : null, o.label);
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
  wrap.setValue = (v) => { value = v; render(); };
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
  return hAttr("div.pv-export", hAttr("span.pv-export-label", "Download CSV:"), kinds.filter((k) => make[k]).map((k) => {
    const [label, fn, what] = make[k];
    const b = hAttr("button.pv-btn.pv-btn-sm", { type: "button", title: `Download ${label.toLowerCase()} as CSV`, dataset: { export: k } }, label);
    b.addEventListener("click", () => download(csvName(match, what), fn()));
    return b;
  }));
}

export function section(title, ...children) {
  return hAttr("section.pv-section", title ? hAttr("h3.pv-h3", title) : null, ...children);
}

export function empty(msg) { return hAttr("div.pv-empty", msg); }

export function tile(label, value, sub) {
  return hAttr("div.pv-tile", hAttr("div.pv-tile-label", label), hAttr("div.pv-tile-value", value), sub ? hAttr("div.pv-tile-sub", sub) : null);
}

export function legend(items) {
  return hAttr("div.pv-legend", items.map((it) => hAttr("span.pv-legend-item",
    it.svg ?? (it.colour ? hAttr("i.pv-dot", { style: { background: it.colour } }) : null), it.label)));
}
