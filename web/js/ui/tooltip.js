// One shared floating tooltip. tooltip.show(clientX, anchorTopY, content); tooltip.hide()
import { h } from "./dom.js";

let el = null;
export const tooltip = {
  show(x, top, content) {
    if (!el) { el = h("div.tooltip", { role: "tooltip" }); document.body.append(el); }
    el.replaceChildren(content);
    el.hidden = false;
    const w = el.offsetWidth, hgt = el.offsetHeight;
    const left = Math.min(window.innerWidth - w - 8, Math.max(8, x - w / 2));
    el.style.transform = `translate(${left}px, ${Math.max(8, top - hgt - 10)}px)`;
  },
  hide() { if (el) el.hidden = true; },
};
