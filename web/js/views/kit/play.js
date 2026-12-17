// Playing clips from a view: stat cells and rows that play their rallies through the shell player.

import { isNum } from "./format.js";
import { hideTip } from "./tooltip.js";

/** Play clip windows [{t0,t1,rally_id}] through the shell player. Returns false if nothing to play. */
export function play(ctx, clips, label) {
  const list = (clips ?? []).filter((c) => c && isNum(c.t0) && isNum(c.t1) && c.t1 > c.t0);
  if (!list.length || !ctx?.player?.playlist) return false;
  hideTip();
  ctx.player.playlist(list, { label });
  return true;
}

/** Make an element play `clips` on click (and keyboard). No clips -> plain element. */
export function playable(el, ctx, clips, label) {
  const n = (clips ?? []).length;
  if (!n) return el;
  el.classList.add("pv-play");
  el.tabIndex = 0;
  el.setAttribute("role", "button");
  el.setAttribute("aria-label", `Play ${n} clip${n === 1 ? "" : "s"}: ${label}`);
  if (!el.title) el.title = `Play ${n} clip${n === 1 ? "" : "s"}`;
  const go = (e) => { e.stopPropagation(); play(ctx, clips, label); };
  el.addEventListener("click", go);
  el.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(e); } });
  return el;
}
