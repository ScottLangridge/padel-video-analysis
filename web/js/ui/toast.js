// Brief status messages in the corner ("Saved", "Couldn't save..."), optionally with one
// action button (e.g. Undo). A new action toast replaces the previous one: an old Undo
// would restore a state that is no longer the latest.
import { h } from "./dom.js";

let host = null;
export function toast(text, { kind = "info", ms = 2600, action = null } = {}) {
  if (!host) { host = h("div.toasts", { "aria-live": "polite" }); document.body.append(host); }
  const close = (el) => { el.classList.add("out"); setTimeout(() => el.remove(), 300); };
  if (action) for (const old of host.querySelectorAll(".toast.has-action")) close(old);
  const t = h(`div.toast.${kind}${action ? ".has-action" : ""}`, h("span", text),
    action ? h("button.toast-act", { on: { click: () => { close(t); action.fn(); } } }, action.label) : null);
  host.append(t);
  while (host.children.length > 3) host.firstElementChild.remove();
  setTimeout(() => close(t), ms);
}
