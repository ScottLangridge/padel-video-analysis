// Overlay: a canvas over the video, aligned to the displayed video rectangle.
//
// Everything is drawn in SOURCE pixel space (match.video.source, e.g. 1920x1080), which
// is what event `px` and track `bx/by/u/v` use. One transform maps source px to the
// letterboxed video rect on screen, so layers never deal with scaling.
//
// Add a layer: push an object onto LAYERS (or call registerLayer) with
//   { id, label, key?, default: bool, draw(g, f) }
// where g is the CanvasRenderingContext2D (already transformed to source px) and f is
// the frame: { t, match, rally, scale (screen px per source px), names, px(court), px3(xyz) }.
// px/px3 go through the model's lens-aware projection, so straight court lines come out
// curved like the picture: draw long lines as densified polylines (see densify()).

import * as model from "../model.js";
import { eventsBetween, sampleTrack, trackSamples, pxFromCourt } from "../model.js";
import { COURT } from "../config.js";
import { alpha, stackLabels } from "../ui/dom.js";
import { isConfident, ballWindow } from "../ballpath.js";
import { shortName } from "../ui/names.js";

const BALL = "#e4f25c";         // optic yellow: the ball and nothing else
let FONT = "sans-serif";      // set from the CSS --font-ui variable by Overlay
const IN = "#5fd39a", OUT = "#ff5d5d", UNKNOWN = "#b9c4c2";

// Keep gaps explicit. sampleTrack fills a missing endpoint from its neighbour,
// which would freeze the ball or interpolate between unrelated trajectories.
export function ballTrail(match, t, start) {
  const step = 1 / match.tracks?.ball?.rate_hz;
  const pts = [];
  if (!Number.isFinite(step)) return pts;
  const eps = 1e-7;
  let prev;
  for (const s of trackSamples(match, "ball", "ball", Math.max(t - 1, start) - eps, t + step + eps)) {
    if (!Number.isFinite(s.u) || !Number.isFinite(s.v)) { prev = null; continue; }
    const run = s.image_run ?? s.flight;
    const join = !!prev && s.t - prev.t <= step + eps && run === prev.run;
    const pt = { t: s.t, u: s.u, v: s.v, conf: s.image_conf ?? s.conf, run, join };
    if (s.t > t + eps) {
      if (join && prev.t < t - eps) {
        const w = (t - prev.t) / (s.t - prev.t);
        pts.push({ ...pt, t, u: prev.u + (s.u - prev.u) * w, v: prev.v + (s.v - prev.v) * w,
                   conf: Math.min(prev.conf ?? 1, pt.conf ?? 1) });
      }
      break;
    }
    pts.push(pt);
    prev = pt;
  }
  return pts;
}

export const LAYERS = [
  {
    id: "court", label: "Court lines", key: "1", default: false,
    draw(g, f) {
      if (!f.match.calibration) return;
      const W = COURT.halfWidth, L = COURT.halfLength, S = COURT.serviceLine;
      const lines = [
        [[-W, -L], [W, -L], [W, L], [-W, L], [-W, -L]],
        [[-W, S], [W, S]], [[-W, -S], [W, -S]], [[0, -S], [0, S]],
      ];
      g.lineWidth = 2 / f.scale;
      g.strokeStyle = "rgba(255,255,255,0.55)";
      for (const ln of lines) strokePath(g, densify(ln).map(f.px));
      g.strokeStyle = "rgba(255,255,255,0.85)";
      g.lineWidth = 3 / f.scale;
      strokePath(g, densify([[-W - 0.3, 0], [W + 0.3, 0]]).map(f.px));
      // Net tape at its real height, when the calibration has a 3D camera.
      const tape = densify([[-W, 0], [W, 0]]).map(([x]) => f.px3?.([x, 0, COURT.netHeightCentre + (COURT.netHeightPost - COURT.netHeightCentre) * Math.abs(x) / W]));
      if (tape.every(Boolean)) { g.lineWidth = 2 / f.scale; strokePath(g, tape); }
    },
  },
  {
    id: "boxes", label: "Player boxes", key: "2", default: false,
    draw(g, f) {
      for (const p of f.match.players) {
        const s = sampleTrack(f.match, "players", p.id, f.t);
        if (!s || !Number.isFinite(s.bx) || !Number.isFinite(s.bw)) continue;
        g.strokeStyle = alpha(p.colour, 0.9);
        g.lineWidth = 2 / f.scale;
        cornerBox(g, s.bx, s.by, s.bw, s.bh, Math.min(s.bw, s.bh) * 0.25);
      }
    },
  },
  {
    id: "players", label: "Player labels", key: "3", default: true,
    draw(g, f) {
      const labels = [];
      for (const p of f.match.players) {
        const s = sampleTrack(f.match, "players", p.id, f.t);
        if (!s) continue;
        let foot;
        if (Number.isFinite(s.bx) && Number.isFinite(s.bw)) foot = [s.bx + s.bw / 2, s.by + s.bh];
        else if (Number.isFinite(s.x)) foot = f.px([s.x, s.y]);
        if (!foot) continue;
        const r = 7 / f.scale;
        g.fillStyle = "rgba(0,0,0,0.35)";
        g.beginPath(); g.ellipse(foot[0], foot[1], r * 2.2, r * 0.9, 0, 0, Math.PI * 2); g.fill();
        g.fillStyle = p.colour;
        g.beginPath(); g.ellipse(foot[0], foot[1], r * 1.4, r * 0.6, 0, 0, Math.PI * 2); g.fill();
        const top = Number.isFinite(s.by) ? s.by : foot[1] - 120;
        const text = shortName(f.match, p.id, 18);
        labels.push({ text, colour: p.colour, x: foot[0], y: top - 8 / f.scale, ...labelSize(g, text, f.scale) });
      }
      // Players close together in depth (often the far pair) would hide each other's names.
      const ys = stackLabels(labels, 2 / f.scale);
      labels.forEach((l, i) => label(g, l.text, l.x, ys[i], l.colour, f.scale));
    },
  },
  {
    id: "trail", label: "Ball trail", key: "4", default: true,
    draw(g, f) {
      const win = ballWindow(f.match, f.t);         // the ball only during play (ballpath.js)
      if (!win) return;
      const pts = ballTrail(f.match, f.t, win.t0);
      if (!pts.length) return;
      // Butt caps: round caps of translucent neighbours overlap and read as beads.
      g.lineCap = "butt";
      // Samples below conf 0.5 are uncertain estimates (docs/BALL.md):
      // drawn dashed and paler, and the ball as a ring, so the picture never claims a sighting.
      const seen = (s) => isConfident({ conf: Number.isFinite(s.conf) ? s.conf : null });
      for (let i = 1; i < pts.length; i++) {
        const a = pts[i - 1], b = pts[i];
        if (!b.join) continue;
        const age = f.t - b.t;
        const sure = seen(a) && seen(b);
        g.setLineDash(sure ? [] : [5 / f.scale, 4 / f.scale]);
        g.strokeStyle = alpha(BALL, Math.max(0, (sure ? 0.85 : 0.5) * (1 - age)));
        g.lineWidth = (sure ? 2 + 4 * (1 - age) : 1.5 + 2 * (1 - age)) / f.scale;
        g.beginPath(); g.moveTo(a.u, a.v); g.lineTo(b.u, b.v); g.stroke();
      }
      g.setLineDash([]);
      const cur = pts[pts.length - 1];
      if (Math.abs(f.t - cur.t) < 1e-7) {
        const { u, v } = cur;
        if (seen(cur)) {
          g.fillStyle = BALL;
          g.shadowColor = BALL; g.shadowBlur = 12 / f.scale;
          g.beginPath(); g.arc(u, v, 6 / f.scale, 0, Math.PI * 2); g.fill();
          g.shadowBlur = 0;
        } else {
          g.strokeStyle = alpha(BALL, 0.85); g.lineWidth = 2 / f.scale;
          g.beginPath(); g.arc(u, v, 6 / f.scale, 0, Math.PI * 2); g.stroke();
        }
      }
    },
  },
  {
    id: "bounces", label: "Bounces", key: "5", default: true,
    draw(g, f) {
      const LIFE = 1.6;
      for (const e of eventsBetween(f.match, f.t - LIFE, f.t, ["bounce"])) {
        const px = eventPx(e, f);
        if (!px) continue;
        const age = (f.t - e.t) / LIFE;
        const c = e.in === true ? IN : e.in === false ? OUT : UNKNOWN;
        const a = 1 - age;
        g.strokeStyle = alpha(c, a);
        g.lineWidth = 2.5 / f.scale;
        // Ground-plane ring: flattened like a spot on the floor.
        const r = (10 + 16 * Math.min(1, age * 3)) / f.scale;
        g.beginPath(); g.ellipse(px[0], px[1], r, r * 0.45, 0, 0, Math.PI * 2); g.stroke();
        g.fillStyle = alpha(c, a);
        g.beginPath(); g.ellipse(px[0], px[1], 4 / f.scale, 2 / f.scale, 0, 0, Math.PI * 2); g.fill();
        if (e.in === false && age < 0.8) label(g, "OUT", px[0], px[1] - 14 / f.scale, OUT, f.scale);
      }
    },
  },
  {
    id: "hits", label: "Hits", key: "6", default: true,
    draw(g, f) {
      const LIFE = 0.9;
      for (const e of eventsBetween(f.match, f.t - LIFE, f.t, ["hit"])) {
        const px = eventPx(e, f);
        if (!px) continue;
        const p = f.match.index.players.get(e.player);
        const c = p?.colour ?? "#ffffff";
        const age = (f.t - e.t) / LIFE;
        g.strokeStyle = alpha(c, 1 - age);
        g.lineWidth = 3 / f.scale;
        const r = (8 + 22 * age) / f.scale;
        g.beginPath(); g.arc(px[0], px[1], r, 0, Math.PI * 2); g.stroke();
        const shot = e.shot_id ? f.match.index.shots.get(e.shot_id) : null;
        const text = [p ? shortName(f.match, p.id, 18) : e.player ?? "?", shot?.type && shot.type !== "unknown" ? shot.type : null]
          .filter(Boolean).join("  ");
        // Below the contact point: the player's name label already sits above their head.
        if (age < 0.85) label(g, text, px[0], px[1] + r + 24 / f.scale, c, f.scale, 1 - age * 0.6);
      }
    },
  },
];

export function registerLayer(layer) {
  const i = LAYERS.findIndex((l) => l.id === layer.id);
  if (i >= 0) LAYERS[i] = layer; else LAYERS.push(layer);
}

// --- drawing helpers ------------------------------------------------------------

/** Source px of an event: stored px, else its court position projected (with its height
 *  when known). Fused events often have court coordinates only. */
function eventPx(e, f) {
  if (e.px) return e.px;
  if (!e.court) return null;
  if (Number.isFinite(e.z) && e.z > 0 && f.px3) return f.px3([e.court[0], e.court[1], e.z]) ?? f.px(e.court);
  return f.px(e.court);
}

function strokePath(g, pts) {
  g.beginPath();
  pts.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)));
  g.stroke();
}

/** Split court-space polylines into short pieces so the projection stays smooth. */
function densify(pts, step = 0.5) {
  const out = [pts[0]];
  for (let i = 1; i < pts.length; i++) {
    const [ax, ay] = pts[i - 1], [bx, by] = pts[i];
    const n = Math.max(1, Math.ceil(Math.hypot(bx - ax, by - ay) / step));
    for (let k = 1; k <= n; k++) out.push([ax + ((bx - ax) * k) / n, ay + ((by - ay) * k) / n]);
  }
  return out;
}

function cornerBox(g, x, y, w, h, c) {
  g.beginPath();
  g.moveTo(x, y + c); g.lineTo(x, y); g.lineTo(x + c, y);
  g.moveTo(x + w - c, y); g.lineTo(x + w, y); g.lineTo(x + w, y + c);
  g.moveTo(x + w, y + h - c); g.lineTo(x + w, y + h); g.lineTo(x + w - c, y + h);
  g.moveTo(x + c, y + h); g.lineTo(x, y + h); g.lineTo(x, y + h - c);
  g.stroke();
}

/** Width and height of label(text) in image px. */
function labelSize(g, text, scale) {
  const fs = 12 / scale;
  g.font = `600 ${fs}px ${FONT}`;
  return { w: g.measureText(text).width + 10 / scale, h: fs + 6 / scale };
}

/** A pill label centred above (x, y), sized in screen px. */
function label(g, text, x, y, colour, scale, a = 1) {
  const { w, h: hgt } = labelSize(g, text, scale);
  g.globalAlpha = a;
  g.fillStyle = "rgba(9,18,22,0.78)";
  roundRect(g, x - w / 2, y - hgt, w, hgt, 4 / scale); g.fill();
  g.fillStyle = colour;
  g.fillRect(x - w / 2, y - hgt, 2.5 / scale, hgt);
  g.fillStyle = "#eef4f2";
  g.textAlign = "center"; g.textBaseline = "middle";
  g.fillText(text, x + 1 / scale, y - hgt / 2 + 0.5 / scale);
  g.globalAlpha = 1;
}

function roundRect(g, x, y, w, h, r) {
  g.beginPath();
  g.moveTo(x + r, y); g.arcTo(x + w, y, x + w, y + h, r); g.arcTo(x + w, y + h, x, y + h, r);
  g.arcTo(x, y + h, x, y, r); g.arcTo(x, y, x + w, y, r); g.closePath();
}

// --- the overlay ------------------------------------------------------------------

export class Overlay {
  /**
   * @param {HTMLElement} stage  positioned container holding the <video> (object-fit: contain)
   * @param {object} match
   * @param {object} state  store; reads/writes state.layers
   */
  constructor(stage, match, state) {
    this.stage = stage;
    this.match = match;
    this.state = state;
    this.canvas = document.createElement("canvas");
    this.canvas.className = "overlay";
    stage.append(this.canvas);
    this.g = this.canvas.getContext("2d");
    this.rect = { x: 0, y: 0, w: 1, h: 1 };
    this._dirty = true;
    this._lastT = NaN;
    // Sized by the ResizeObserver (its first call comes before the first paint): measuring here
    // would force a layout of the page while it is being built.
    new ResizeObserver(() => this.resize()).observe(stage);
    state.on("layers", () => (this._dirty = true));
    state.on("players", () => (this._dirty = true));
  }

  isOn(layer) {
    const v = this.state.get("layers")?.[layer.id];
    return v ?? layer.default;
  }

  toggle(id, on) {
    const layer = LAYERS.find((l) => l.id === id);
    if (!layer) return;
    this.state.patch("layers", { [id]: on ?? !this.isOn(layer) });
  }

  /** Force the court layer on (used for the no-video placeholder). */
  setForce(ids) { this.force = new Set(ids); this._dirty = true; }

  resize() {
    FONT = getComputedStyle(document.body).getPropertyValue("--font-ui").trim() || FONT;
    const dpr = window.devicePixelRatio || 1;
    const { clientWidth: cw, clientHeight: ch } = this.stage;
    this.canvas.width = Math.round(cw * dpr);
    this.canvas.height = Math.round(ch * dpr);
    this.canvas.style.width = cw + "px";
    this.canvas.style.height = ch + "px";
    // Letterbox: the displayed video rect inside the stage (object-fit: contain).
    const src = this.match.video.source;
    const s = Math.min(cw / src.width, ch / src.height);
    const w = src.width * s, h = src.height * s;
    this.rect = { x: (cw - w) / 2, y: (ch - h) / 2, w, h, s, dpr };
    this._dirty = true;
  }

  draw(t, rally) {
    if (!this.rect.s) return;                 // not sized yet (the ResizeObserver has not run)
    if (!this._dirty && t === this._lastT) return;
    this._dirty = false;
    this._lastT = t;
    const { g, rect } = this;
    const src = this.match.video.source;
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.clearRect(0, 0, this.canvas.width, this.canvas.height);
    g.setTransform(rect.dpr * rect.s, 0, 0, rect.dpr * rect.s, rect.dpr * rect.x, rect.dpr * rect.y);
    g.save();
    g.beginPath(); g.rect(0, 0, src.width, src.height); g.clip();
    const f = {
      t, rally, match: this.match, scale: rect.s,
      px: (c) => pxFromCourt(this.match, c, [src.width, src.height]),
      // 3D court -> px; null when the model or the calibration has no camera model.
      px3: model.pxFromCourt3d ? (c) => model.pxFromCourt3d(this.match, c, [src.width, src.height]) : null,
    };
    for (const layer of LAYERS) {
      if (!this.isOn(layer) && !this.force?.has(layer.id)) continue;
      g.save();
      try { layer.draw(g, f); } catch (err) { console.error(`overlay layer ${layer.id}`, err); }
      g.restore();
    }
    g.restore();
  }
}
