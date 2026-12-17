// The views' hover tooltip: one shared `.pv-tip` element that follows the pointer (offset below
// right of it, flipped at the window edges). The first line is the title.
//
// Not the shell's ui/tooltip.js (`.tooltip`, used by the rally ribbon), which is centred above an
// anchor and takes one content node; the two look and place differently, so they stay apart.

import { hAttr, clear } from "./dom.js";

let tipEl = null;
export function showTip(evt, lines) {
  if (!tipEl) { tipEl = hAttr("div.pv-tip", { role: "tooltip" }); document.body.append(tipEl); }
  clear(tipEl);
  for (const [i, l] of (Array.isArray(lines) ? lines : [lines]).entries()) tipEl.append(hAttr(i ? "div" : "div.pv-tip-title", l));
  tipEl.style.display = "block";
  const pad = 14, r = tipEl.getBoundingClientRect();
  let x = evt.clientX + pad, y = evt.clientY + pad;
  if (x + r.width > innerWidth - 4) x = evt.clientX - r.width - pad;
  if (y + r.height > innerHeight - 4) y = evt.clientY - r.height - pad;
  tipEl.style.left = `${Math.max(4, x)}px`;
  tipEl.style.top = `${Math.max(4, y)}px`;
}
export function hideTip() { if (tipEl) tipEl.style.display = "none"; }
/** Attach hover tooltip lines (array or function returning one) to an element. */
export function tip(el, lines) {
  el.addEventListener("pointerenter", (e) => showTip(e, typeof lines === "function" ? lines() : lines));
  el.addEventListener("pointermove", (e) => showTip(e, typeof lines === "function" ? lines() : lines));
  el.addEventListener("pointerleave", hideTip);
  return el;
}
