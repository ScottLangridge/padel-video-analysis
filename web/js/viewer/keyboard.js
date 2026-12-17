// Global keyboard shortcuts (the list shown by "?" lives in ui/help.js).
import { isTyping } from "../ui/dom.js";
import { toggleHelp, helpOpen } from "../ui/help.js";
import { SPEEDS, toggleFullscreen } from "./controls.js";
import { LAYERS } from "./overlay.js";
import { setResult } from "../ui/results.js";

export function bindKeys({ player, state, viewer, isViewerActive }) {
  window.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey || isTyping(e.target)) return;
    if (e.key === "?") { toggleHelp(); e.preventDefault(); return; }
    if (helpOpen()) return;
    if (e.key === "Escape" && player.custom) { player.clearPlaylist(); return; }
    if (!isViewerActive()) return;

    const k = e.key.length === 1 ? e.key.toLowerCase() : e.key;
    const speed = (dir) => {
      const i = SPEEDS.indexOf(state.get("rate"));
      state.set("rate", SPEEDS[Math.max(0, Math.min(SPEEDS.length - 1, (i < 0 ? 2 : i) + dir))]);
    };
    const actions = {
      " ": () => player.toggle(), k: () => player.toggle(),
      ArrowLeft: () => player.seek(player.t - 5), ArrowRight: () => player.seek(player.t + 5),
      j: () => player.seek(player.t - 10), l: () => player.seek(player.t + 10),
      ",": () => player.clock.step(-1), ".": () => player.clock.step(1),
      ArrowUp: () => speed(1), ArrowDown: () => speed(-1),
      n: () => player.nextRally(), p: () => player.prevRally(),
      c: () => state.set("condensed", !state.get("condensed")),
      m: () => state.set("muted", !state.get("muted")),
      f: () => toggleFullscreen(viewer.playerCol),
      // Correct (or confirm) the winner of the rally on screen.
      a: () => { const r = player.rallyNow(); if (r) setResult(viewer.match, state, r, { winner: "A" }); },
      b: () => { const r = player.rallyNow(); if (r) setResult(viewer.match, state, r, { winner: "B" }); },
    };
    const layer = LAYERS.find((l) => l.key === e.key);
    const fn = actions[k] ?? (layer ? () => viewer.overlay.toggle(layer.id) : null);
    if (!fn) return;
    // A held A / B must not go on to correct the next rally of an "Unsure only" playlist.
    if (e.repeat && (k === "a" || k === "b")) { e.preventDefault(); return; }
    e.preventDefault();
    // A focused button would also "click" on space; blur it so space means play/pause.
    if (document.activeElement?.tagName === "BUTTON") document.activeElement.blur();
    fn();
  });
}
