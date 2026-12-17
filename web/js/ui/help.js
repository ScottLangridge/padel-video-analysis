// Keyboard shortcut sheet (opened with "?").
import { h } from "./dom.js";

export const SHORTCUTS = [
  ["Space / K", "Play or pause"],
  ["← / →", "Back / forward 5 s"],
  ["J / L", "Back / forward 10 s"],
  [", / .", "Previous / next frame"],
  ["↑ / ↓", "Faster / slower (0.25× to 2×)"],
  ["S", "Slow motion (0.25×) on / off"],
  ["N / P", "Next / previous rally"],
  ["A / B", "Set or confirm who won the rally on screen"],
  ["C", "Condensed or full video"],
  ["1 – 6", "Toggle overlay layers"],
  ["M", "Mute"],
  ["F", "Fullscreen"],
  ["Esc", "Close this sheet, clear a clip playlist"],
  ["?", "Show shortcuts"],
];

let dlg = null;
export function toggleHelp(force) {
  if (!dlg) {
    dlg = h("dialog.help", { "aria-label": "Keyboard shortcuts" },
      h("header", h("h2", "Keyboard shortcuts"),
        h("button.icon", { "aria-label": "Close", on: { click: () => dlg.close() } }, "×")),
      h("dl", SHORTCUTS.map(([k, v]) => [h("dt", k.split(" / ").map((x, i) => [i ? " " : "", h("kbd", x)])), h("dd", v)])));
    dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
    document.body.append(dlg);
  }
  const open = force ?? !dlg.open;
  if (open && !dlg.open) dlg.showModal(); else if (!open && dlg.open) dlg.close();
}
export const helpOpen = () => Boolean(dlg?.open);
