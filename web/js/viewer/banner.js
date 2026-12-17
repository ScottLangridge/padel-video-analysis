// The banner over the picture: the custom playlist playing (or finished), condensed playback with
// nothing left to play, or the end of the condensed match, with the matching buttons.

import { h } from "../ui/dom.js";
import { DEFAULT_FILTERS } from "../ui/rallyfilter.js";

export function renderBanner(el, player, match, state) {
  const p = player, c = p.custom;
  const btn = (text, fn) => h("button", { on: { click: (e) => { e.stopPropagation(); fn(); } } }, text);
  const parts = [];
  if (c) {
    const n = p.clips.length;
    parts.push(h("span", h("b", c.label), p.ended ? " finished" : ` ${n} clip${n === 1 ? "" : "s"}`));
    if (p.ended) parts.push(btn("Play again", () => p.play()));
    parts.push(btn("Back to all rallies", () => p.clearPlaylist()));
  } else if (p.empty) {
    // Condensed mode with nothing to play: the whole video plays instead.
    parts.push(h("span", h("b", p.empty), ", playing the full video"));
    if (match.rallies.length) parts.push(btn("Clear filters", () => state.set("filters", { ...DEFAULT_FILTERS })));
  } else if (p.ended) {
    parts.push(h("span", h("b", "End of the condensed match")));
    parts.push(btn("Play again", () => p.play()));
  }
  el.hidden = !parts.length;
  el.replaceChildren(...parts);
}
