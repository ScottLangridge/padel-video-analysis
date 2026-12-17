// DOM and SVG builders for the analysis views.
//
// hAttr() is NOT the shell's ui/dom.js h(), and s() is not its svg(): the two kits differ (kept apart so
// no view's markup changes):
//   hAttr() here sets every attribute with setAttribute (a non-string value is stringified; true -> "")
//   and assigns a style object with Object.assign(el.style), so "--custom" keys do nothing.
//   ui/dom.js h() sets a non-string value as a DOM *property* when the element has one
//   (checked, value, selected, tabIndex...) and supports "--custom" / hyphenated style keys.
//   s() here skips false values and accepts on: {event: fn}; ui/dom.js svg() sets false as
//   "false" and has no on:.

/** hAttr("div.a.b", {attrs, on: {click}}, ...children): attributes via setAttribute (see above). */
export function hAttr(spec, attrs, ...children) {
  const [, tag = "div", rest = ""] = /^([a-z0-9-]*)(.*)$/i.exec(spec);
  const el = document.createElement(tag || "div");
  for (const part of rest.match(/[.#][^.#]+/g) ?? []) {
    if (part[0] === ".") el.classList.add(part.slice(1)); else el.id = part.slice(1);
  }
  if (attrs == null || typeof attrs !== "object" || attrs instanceof Node || Array.isArray(attrs)) {
    if (attrs != null) children.unshift(attrs);
    attrs = {};
  }
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "on") for (const [ev, fn] of Object.entries(v)) el.addEventListener(ev, fn);
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k === "dataset") Object.assign(el.dataset, v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  appendAll(el, children);
  return el;
}

const SVGNS = "http://www.w3.org/2000/svg";
/** s("circle", {cx, cy, r, on: {click}}, ...children) */
export function s(tag, attrs = {}, ...children) {
  const el = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs ?? {})) {
    if (v == null || v === false) continue;
    if (k === "on") for (const [ev, fn] of Object.entries(v)) el.addEventListener(ev, fn);
    else el.setAttribute(k, v);
  }
  appendAll(el, children);
  return el;
}

function appendAll(el, children) {
  for (const c of children.flat(Infinity)) {
    if (c == null || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
}

/** Enter or Space on a focusable element runs fn(e), like a click (no default action). */
export function onActivateKey(el, fn) {
  el.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); fn(e); } });
}

export const clear = (el) => { while (el.firstChild) el.firstChild.remove(); return el; };
