// Brief status messages in the corner ("Saved", "Couldn't save...").
import { h } from "./dom.js";

let host = null;
export function toast(text, { kind = "info", ms = 2600 } = {}) {
  if (!host) { host = h("div.toasts", { "aria-live": "polite" }); document.body.append(host); }
  const t = h(`div.toast.${kind}`, text);
  host.append(t);
  setTimeout(() => { t.classList.add("out"); setTimeout(() => t.remove(), 300); }, ms);
}
