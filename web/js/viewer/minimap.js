// Court minimap: a top-down SVG of the court, synced to the clock.
//
// SVG user units are metres. Screen x = court x, screen y = -court y, so the near half
// (the camera end) sits at the bottom, matching the video. Static geometry comes from
// config.js (COURT, ZONES); dynamic marks: players (track sample), ball (track, else
// interpolated between the rally's events), the current rally's shot path so far, and
// recent bounces.

import { COURT, ZONES, BALL_COLOURS } from "../config.js";
import { shortName } from "../ui/names.js";
import { sampleTrack } from "../model.js";
import { ballWindow } from "../ballpath.js";
import { svg, alpha } from "../ui/dom.js";

const { ball: BALL, in: IN, out: OUT, unknown: UNKNOWN } = BALL_COLOURS;
const M = 1.1;   // margin around the court, metres
const P = (c) => [c[0], -c[1]];

export class Minimap {
  constructor(el, match, state) {
    this.match = match;
    this.state = state;
    const W = COURT.halfWidth, L = COURT.halfLength;
    this.svg = svg("svg", {
      class: "minimap", viewBox: `${-W - M} ${-L - M} ${2 * (W + M)} ${2 * (L + M)}`,
      role: "img", "aria-label": "Top-down court view",
    });
    this.svg.append(this._court());
    this.pathG = svg("g", { class: "mm-path" });
    this.pathLine = svg("polyline", { class: "mm-shotline" });
    this.marksG = svg("g");
    this.pathG.append(this.pathLine, this.marksG);
    this.playersG = svg("g");
    this.ball = svg("circle", { r: 0.22, fill: BALL, class: "mm-ball" });
    this.svg.append(this.pathG, this.playersG, this.ball);
    el.append(this.svg);

    this._buildPlayers();
    state.on("players", () => this._buildPlayers());
    this._rallyId = null;
    this._nMarks = -1;
    this._lastT = NaN;
  }

  _court() {
    const W = COURT.halfWidth, L = COURT.halfLength, S = COURT.serviceLine;
    const g = svg("g", { class: "mm-court" });
    g.append(svg("rect", { class: "mm-surface", x: -W, y: -L, width: 2 * W, height: 2 * L }));
    // Depth zones (faint bands from the net outwards), both halves.
    let prev = 0;
    ZONES.forEach((z, i) => {
      const max = Math.min(z.max, L);
      if (i % 2 === 0) {
        for (const s of [1, -1]) {
          const y0 = s > 0 ? -max : prev, y1 = s > 0 ? -prev : max;
          g.append(svg("rect", { class: "mm-zone", x: -W, y: y0, width: 2 * W, height: y1 - y0 }));
        }
      }
      prev = max;
    });
    const line = (a, b, cls = "mm-line") => {
      const [x1, y1] = P(a), [x2, y2] = P(b);
      g.append(svg("line", { class: cls, x1, y1, x2, y2 }));
    };
    line([-W, S], [W, S]); line([-W, -S], [W, -S]); line([0, -S], [0, S]);
    // Walls: back glass, side glass (|y| 6..10), mesh in the middle.
    const [g0] = COURT.sideGlassLow;
    for (const s of [1, -1]) {
      line([-W, s * L], [W, s * L], "mm-glass");
      for (const x of [-W, W]) line([x, s * g0], [x, s * L], "mm-glass");
    }
    for (const x of [-W, W]) line([x, -g0], [x, g0], "mm-mesh");
    // Net + posts.
    line([-W - 0.25, 0], [W + 0.25, 0], "mm-net");
    for (const x of [-W - 0.25, W + 0.25]) g.append(svg("circle", { class: "mm-post", cx: x, cy: 0, r: 0.14 }));
    // End labels.
    const lbl = (y, text) => g.append(svg("text", { class: "mm-end", x: 0, y, "text-anchor": "middle" }, text));
    lbl(-L - 0.35, "far");
    lbl(L + 0.8, "near (camera)");
    return g;
  }

  _buildPlayers() {
    this.playersG.replaceChildren();
    this.playerEls = this.match.players.map((p) => {
      const g = svg("g", { class: "mm-player", visibility: "hidden" });
      g.append(
        svg("circle", { r: 0.42, fill: p.colour, stroke: "#0b1418", "stroke-width": 0.08 }),
        svg("text", { class: "mm-plabel", y: 0.2, "text-anchor": "middle" }, p.id.replace("P", "")),
      );
      const name = svg("text", { class: "mm-pname", y: -0.62, "text-anchor": "middle" }, shortName(this.match, p.id, 12));
      g.append(name);
      this.playersG.append(g);
      return { p, g };
    });
    this._lastT = NaN;
  }

  /** Court position of the ball at t: track if it has x/y with a known height (the ground
   *  projection of an airborne ball is meaningless, SCHEMA.md §10), else interpolate rally events. */
  _ball(t, evs) {
    const s = sampleTrack(this.match, "ball", "ball", t);
    this._ballTracked = !!(s && Number.isFinite(s.x) && Number.isFinite(s.y) && Number.isFinite(s.z));
    if (this._ballTracked) return [s.x, s.y];
    if (!evs?.length || t < evs[0].t || t > evs[evs.length - 1].t) return null;
    let i = 0;
    while (i < evs.length - 1 && evs[i + 1].t <= t) i++;
    const a = evs[i], b = evs[i + 1];
    if (!b) return a.court;
    const w = (t - a.t) / Math.max(1e-6, b.t - a.t);
    return [a.court[0] + (b.court[0] - a.court[0]) * w, a.court[1] + (b.court[1] - a.court[1]) * w];
  }

  draw(t) {
    if (t === this._lastT) return;
    this._lastT = t;
    const m = this.match;

    for (const { p, g } of this.playerEls) {
      const s = sampleTrack(m, "players", p.id, t);
      if (s && Number.isFinite(s.x) && Number.isFinite(s.y)) {
        const [x, y] = P([s.x, s.y]);
        g.setAttribute("transform", `translate(${x.toFixed(2)} ${y.toFixed(2)})`);
        g.setAttribute("visibility", "visible");
      } else g.setAttribute("visibility", "hidden");
    }

    // The rally whose ball, path and marks are shown: the same window as the video overlay's
    // ball (play plus a short post-roll, ballpath.js ballWindow).
    const rally = ballWindow(m, t)?.rally ?? null;
    if ((rally?.id ?? null) !== this._rallyId) {
      this._rallyId = rally?.id ?? null;
      this._evs = rally
        ? m.events.filter((e) => e.rally_id === rally.id && e.court && ["hit", "bounce", "wall", "net"].includes(e.type))
        : [];
      this._nMarks = -1;
    }
    const evs = this._evs ?? [];
    let n = 0;
    while (n < evs.length && evs[n].t <= t) n++;

    const ball = rally ? this._ball(t, evs) : null;
    if (ball) {
      const [x, y] = P(ball);
      this.ball.setAttribute("cx", x.toFixed(2)); this.ball.setAttribute("cy", y.toFixed(2));
      this.ball.setAttribute("visibility", "visible");
      // Between hit positions (no ball track) it is only a guess: drawn hollow.
      this.ball.classList.toggle("est", !this._ballTracked);
    } else this.ball.setAttribute("visibility", "hidden");

    const pts = evs.slice(0, n).map((e) => P(e.court));
    if (ball && n > 0) pts.push(P(ball));
    this.pathLine.setAttribute("points", pts.map((q) => q.map((v) => v.toFixed(2)).join(",")).join(" "));

    // Event marks: rebuild only when one is added, then fade by age via opacity.
    if (n !== this._nMarks) {
      this._nMarks = n;
      this.marksG.replaceChildren(...evs.slice(0, n).map((e) => this._mark(e)));
    }
    for (const el of this.marksG.children) {
      const age = t - Number(el.dataset.t);
      if (el.dataset.kind === "bounce") el.setAttribute("opacity", age < 3 ? 1 : 0.45);
    }
  }

  _mark(e) {
    const [x, y] = P(e.court);
    if (e.type === "hit") {
      const c = this.match.index.players.get(e.player)?.colour ?? "#fff";
      const el = svg("circle", { cx: x, cy: y, r: 0.2, fill: "#0b1418", stroke: c, "stroke-width": 0.1 });
      el.dataset.t = e.t; el.dataset.kind = "hit";
      return el;
    }
    if (e.type === "bounce") {
      const c = e.in === true ? IN : e.in === false ? OUT : UNKNOWN;
      const g = svg("g", { class: "mm-bounce" });
      g.append(svg("circle", { cx: x, cy: y, r: 0.32, fill: alpha(c, 0.25), stroke: c, "stroke-width": 0.07 }),
               svg("circle", { cx: x, cy: y, r: 0.09, fill: c }));
      g.dataset.t = e.t; g.dataset.kind = "bounce";
      return g;
    }
    const el = svg("rect", { x: x - 0.14, y: y - 0.14, width: 0.28, height: 0.28, fill: "#9fb3b0",
                             transform: `rotate(45 ${x} ${y})` });
    el.dataset.t = e.t; el.dataset.kind = e.type;
    return el;
  }
}
