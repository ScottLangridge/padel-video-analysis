// Tiny DOM + formatting helpers shared by the shell and the viewer.
// h() / svg() here are the shell's builders; the analysis views use views/kit/dom.js hAttr() / s(),
// which set attributes instead of properties (the header there lists the differences).

/** h("div.cls#id", {attrs, on: {click}}, ...children) -> HTMLElement */
export function h(spec, attrs = {}, ...children) {
  const [, tag = "div", rest = ""] = /^([a-z0-9-]*)(.*)$/i.exec(spec);
  const el = document.createElement(tag || "div");
  for (const part of rest.match(/[.#][^.#]+/g) ?? []) {
    if (part[0] === ".") el.classList.add(part.slice(1)); else el.id = part.slice(1);
  }
  // A non-object second argument is the first child (including 0 and "", which are falsy).
  if (attrs === false || (attrs != null && (typeof attrs !== "object" || attrs instanceof Node || Array.isArray(attrs)))) {
    children.unshift(attrs); attrs = {};
  }
  for (const [k, v] of Object.entries(attrs ?? {})) {
    if (v == null || v === false) continue;
    if (k === "on") for (const [ev, fn] of Object.entries(v)) el.addEventListener(ev, fn);
    else if (k === "style" && typeof v === "object") {
      for (const [sk, sv] of Object.entries(v)) {
        if (sv == null) continue;
        if (sk.startsWith("--") || sk.includes("-")) el.style.setProperty(sk, sv); else el.style[sk] = sv;
      }
    }
    else if (k === "dataset") Object.assign(el.dataset, v);
    else if (k in el && typeof v !== "string") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  append(el, children);
  return el;
}

function append(el, children) {
  for (const c of children.flat(Infinity)) {
    if (c == null || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
}

const SVGNS = "http://www.w3.org/2000/svg";
/** svg("circle", {cx, cy, r}) -> SVGElement */
export function svg(tag, attrs = {}, ...children) {
  const el = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null) el.setAttribute(k, v);
  append(el, children);
  return el;
}

/** 754.3 -> "12:34" (or "1:02:34"); withTenths adds ".3". */
export function fmtTime(t, withTenths = false) {
  if (t == null || !Number.isFinite(t)) return "--:--";
  const neg = t < 0; t = Math.abs(t);
  const hh = Math.floor(t / 3600), mm = Math.floor((t % 3600) / 60), ss = Math.floor(t % 60);
  const pad = (n) => String(n).padStart(2, "0");
  let s = hh ? `${hh}:${pad(mm)}:${pad(ss)}` : `${mm}:${pad(ss)}`;
  if (withTenths) s += `.${Math.floor((t % 1) * 10)}`;
  return (neg ? "-" : "") + s;
}

/** 9.4 -> "9.4 s", 75 -> "1:15" */
export function fmtDuration(d) {
  if (d == null || !Number.isFinite(d)) return "?";
  return d < 60 ? `${d.toFixed(1)} s` : fmtTime(d);
}

export const clamp = (v, a, b) => Math.min(b, Math.max(a, v));

/**
 * Load a stylesheet once, in the browser (a no-op in Node): a <link data-<marker>> in <head>,
 * href resolved against `base` (the caller's import.meta.url).
 */
export function ensureStylesheet(relUrl, base, marker) {
  if (typeof document === "undefined" || document.querySelector(`link[data-${marker}]`)) return;
  const link = document.createElement("link");
  link.rel = "stylesheet";
  link.href = new URL(relUrl, base).href;
  link.setAttribute(`data-${marker}`, "");
  document.head.append(link);
}

/** Is the keyboard focus in a text field (so global shortcuts must stay quiet)? */
export function isTyping(target = document.activeElement) {
  if (!target) return false;
  const tag = target.tagName;
  return target.isContentEditable || tag === "TEXTAREA" || tag === "SELECT" ||
    (tag === "INPUT" && !["checkbox", "radio", "range", "button"].includes(target.type));
}

/** Hex colour + alpha -> rgba() string. */
export function alpha(hex, a) {
  const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})/i.exec(hex ?? "");
  if (!m) return `rgba(200,200,200,${a})`;
  return `rgba(${parseInt(m[1], 16)},${parseInt(m[2], 16)},${parseInt(m[3], 16)},${a})`;
}

/**
 * Lift overlapping labels so none hides another (pure). boxes: [{x, y, w, h}] with x the centre
 * and y the bottom edge, in one unit. Returns the new bottom y per box, input order. The lowest
 * label on screen keeps its place; each other one moves up just above the label it would cover.
 */
export function stackLabels(boxes, gap = 2) {
  const order = boxes.map((b, i) => i).sort((a, b) => boxes[b].y - boxes[a].y);
  const ys = boxes.map((b) => b.y), placed = [];
  const hits = (i, j) => Math.abs(boxes[i].x - boxes[j].x) < (boxes[i].w + boxes[j].w) / 2 + gap &&
    ys[i] > ys[j] - boxes[j].h - gap && ys[j] > ys[i] - boxes[i].h - gap;
  for (const i of order) {
    for (let k = 0; k < placed.length; k++) {
      const j = placed.find((p) => hits(i, p));
      if (j === undefined) break;
      ys[i] = ys[j] - boxes[j].h - gap;
    }
    placed.push(i);
  }
  return ys;
}
