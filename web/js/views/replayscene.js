// Rally Replay: scene data (pure) and the canvas renderer.
//
// rallyScene(match, rally) gathers everything one rally needs (ball runs split by confidence,
// contact events, hits); drawScene(g, cam, scene, t, opts) paints one frame with a painter's
// algorithm: hall floor, court, lines, far glass, shadows, contacts, ball path, players and the
// ball sorted by depth, then the edges of the glass nearest the camera.

import { COURT, BALL_COLOURS } from "../config.js";
import { sampleTrack } from "../model.js";
import { ballSamples, ballRuns, confidencePieces, ballAt, isConfident, inBallWindow } from "../ballpath.js";
import { projectSegment, projectPolygon } from "./camera3d.js";
import { alpha, stackLabels } from "../ui/dom.js";
import { shortName } from "../ui/names.js";

export const COLOURS = {
  hall: "#0b1418", apron: "#12262d", court: "#1e4c63", line: "rgba(240,248,246,0.85)",
  glassFill: "rgba(150,210,235,0.07)", glassEdge: "rgba(170,225,245,0.55)", mesh: "rgba(170,190,195,0.35)",
  net: "rgba(225,235,232,0.9)", ball: BALL_COLOURS.ball, in: BALL_COLOURS.in, out: BALL_COLOURS.out, unknown: BALL_COLOURS.unknown,
  wall: BALL_COLOURS.wall, netHit: BALL_COLOURS.netHit, text: "#eef4f2",
};

/** Seconds of bright trail behind the ball. */
export const TRAIL_S = 1.4;
const BALL_R = 0.12;         // drawn ball radius (m): 3x the real 3.3 cm, so it reads at any zoom
const PLAYER_R = 0.26, PLAYER_H = 1.8;
const CONTACTS = ["bounce", "wall", "net", "out"];
const fin = Number.isFinite;

/** Everything the renderer needs for one rally (computed once per rally). */
export function rallyScene(match, rally) {
  const t0 = rally.start_t - 1, t1 = rally.end_t + 1;
  const samples = ballSamples(match, t0, t1);
  const runs = ballRuns(samples).map((run) => ({ run, pieces: confidencePieces(run) }));
  const events = (match.events ?? []).filter((e) => e.rally_id === rally.id && CONTACTS.includes(e.type)
    && Array.isArray(e.court) && fin(e.court[0]) && fin(e.court[1]) && !e.pre_serve);
  const hits = (rally.shots ?? []).filter((s) => fin(s.t)).map((s) => ({ t: s.t, player: s.player, type: s.type, shot: s }));
  const players = (match.players ?? []).filter((p) => match.tracks?.players?.entities?.includes(p.id));
  const nConf = samples.filter(isConfident).length;
  return { rally, t0, t1, samples, runs, events, hits, players, hasBall: samples.length > 0,
           confidentShare: samples.length ? nConf / samples.length : null };
}

/** The ball at t within the scene: null outside its runs and outside the rally's ball window
 *  (ballpath.js ballWindow: the same rule as the video overlay and the minimap). */
export function sceneBall(match, scene, t) {
  if (!scene.hasBall || !inBallWindow(scene.rally, t)) return null;
  const b = ballAt(match, t);
  if (!b) return null;
  // Do not interpolate across a gap: t must lie inside a run.
  const inRun = scene.runs.some(({ run }) => t >= run[0].t - 0.02 && t <= run[run.length - 1].t + 0.02);
  return inRun ? b : null;
}

/** The current shot (last hit at or before t), or null. */
export function shotAt(scene, t) {
  let cur = null;
  for (const h of scene.hits) if (h.t <= t + 1e-6) cur = h;
  return cur;
}

// ---------------------------------------------------------------------------
// Static court geometry (court metres, z up)
// ---------------------------------------------------------------------------

const W = COURT.halfWidth, L = COURT.halfLength, S = COURT.serviceLine;

/** Glass and mesh panels: {pts (quad), kind: glass|mesh, centre}. */
export function wallPanels() {
  const out = [];
  const quad = (a, b, z0, z1) => [[a[0], a[1], z0], [b[0], b[1], z0], [b[0], b[1], z1], [a[0], a[1], z1]];
  const add = (pts, kind) => out.push({ pts, kind, centre: pts.reduce((c, p) => [c[0] + p[0] / 4, c[1] + p[1] / 4, c[2] + p[2] / 4], [0, 0, 0]) });
  for (const sy of [-1, 1]) {
    add(quad([-W, sy * L], [W, sy * L], 0, COURT.backGlassHeight), "glass");
    for (const sx of [-1, 1]) {
      add(quad([sx * W, sy * COURT.sideGlassTall[0]], [sx * W, sy * COURT.sideGlassTall[1]], 0, 3), "glass");
      add(quad([sx * W, sy * COURT.sideGlassLow[0]], [sx * W, sy * COURT.sideGlassLow[1]], 0, 2), "glass");
      add(quad([sx * W, 0], [sx * W, sy * COURT.sideGlassLow[0]], 0, 3), "mesh");
    }
  }
  return out;
}
const PANELS = wallPanels();

const netTop = (x) => COURT.netHeightCentre + (COURT.netHeightPost - COURT.netHeightCentre) * Math.abs(x) / W;

/** A circle of radius r around c in the plane spanned by unit vectors u, v. */
function circle3(c, r, u, v, n = 20) {
  const pts = [];
  for (let i = 0; i < n; i++) {
    const a = (i / n) * Math.PI * 2;
    pts.push([c[0] + r * (Math.cos(a) * u[0] + Math.sin(a) * v[0]), c[1] + r * (Math.cos(a) * u[1] + Math.sin(a) * v[1]),
              c[2] + r * (Math.cos(a) * u[2] + Math.sin(a) * v[2])]);
  }
  return pts;
}

// ---------------------------------------------------------------------------
// Drawing helpers
// ---------------------------------------------------------------------------

function poly(g, pts) {
  if (!pts) return false;
  g.beginPath();
  pts.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)));
  g.closePath();
  return true;
}

function line3(g, cam, a, b) {
  const s = projectSegment(cam, a, b);
  if (!s) return;
  g.beginPath(); g.moveTo(s[0][0], s[0][1]); g.lineTo(s[1][0], s[1][1]); g.stroke();
}

function fillPoly3(g, cam, pts, fill, stroke) {
  if (!poly(g, projectPolygon(cam, pts))) return;
  if (fill) { g.fillStyle = fill; g.fill(); }
  if (stroke) { g.strokeStyle = stroke; g.stroke(); }
}

function pill(g, text, x, y, colour, font) {
  g.font = `600 12px ${font}`;
  const w = g.measureText(text).width + 12, hgt = 18;
  g.fillStyle = "rgba(9,18,22,0.82)";
  g.beginPath(); g.roundRect(x - w / 2, y - hgt, w, hgt, 4); g.fill();
  g.fillStyle = colour; g.fillRect(x - w / 2, y - hgt, 3, hgt);
  g.fillStyle = COLOURS.text; g.textAlign = "center"; g.textBaseline = "middle";
  g.fillText(text, x + 1.5, y - hgt / 2 + 0.5);
}

// ---------------------------------------------------------------------------
// The frame
// ---------------------------------------------------------------------------

/**
 * Paint one frame. opts: { match, fullPath, labels, font, dpr }.
 * The context must already be scaled so 1 unit = 1 CSS pixel; cam is in CSS pixels.
 */
export function drawScene(g, cam, scene, t, opts) {
  const { match, fullPath = true, labels = true, font = "sans-serif" } = opts;
  const { width, height } = cam;
  g.save();
  const bg = g.createLinearGradient(0, 0, 0, height);
  bg.addColorStop(0, "#0a1216"); bg.addColorStop(1, "#13232a");
  g.fillStyle = bg; g.fillRect(0, 0, width, height);
  g.lineJoin = "round"; g.lineCap = "round";

  // Floor: the hall, the court, the lines.
  fillPoly3(g, cam, [[-W - 1.5, -L - 1.5, 0], [W + 1.5, -L - 1.5, 0], [W + 1.5, L + 1.5, 0], [-W - 1.5, L + 1.5, 0]], COLOURS.apron);
  fillPoly3(g, cam, [[-W, -L, 0], [W, -L, 0], [W, L, 0], [-W, L, 0]], COLOURS.court);
  g.strokeStyle = COLOURS.line; g.lineWidth = 1.6;
  for (const sy of [-1, 1]) line3(g, cam, [-W, sy * S, 0], [W, sy * S, 0]);
  line3(g, cam, [0, -S, 0], [0, S, 0]);
  for (const sy of [-1, 1]) line3(g, cam, [-W, sy * L, 0], [W, sy * L, 0]);
  for (const sx of [-1, 1]) line3(g, cam, [sx * W, -L, 0], [sx * W, L, 0]);

  // Glass: every fill now (translucent, so order barely matters), far edges now, near edges last.
  const centreDepth = cam.toCam([0, 0, 1])[2];
  const panels = PANELS.map((p) => ({ ...p, depth: cam.toCam(p.centre)[2] })).sort((a, b) => b.depth - a.depth);
  for (const p of panels) fillPoly3(g, cam, p.pts, p.kind === "glass" ? COLOURS.glassFill : "rgba(170,190,195,0.03)");
  const edges = (p) => {
    g.lineWidth = p.kind === "glass" ? 1.3 : 1;
    g.strokeStyle = p.kind === "glass" ? COLOURS.glassEdge : COLOURS.mesh;
    if (p.kind === "glass") { if (poly(g, projectPolygon(cam, p.pts))) g.stroke(); return; }
    // Mesh: posts every 2 m and the top rail.
    const [a, b] = [p.pts[0], p.pts[1]];
    line3(g, cam, p.pts[3], p.pts[2]);
    const n = Math.round(Math.abs(b[1] - a[1]) / 2);
    for (let i = 0; i <= n; i++) {
      const y = a[1] + ((b[1] - a[1]) * i) / n;
      line3(g, cam, [a[0], y, 0], [a[0], y, 3]);
    }
  };
  for (const p of panels) if (p.depth >= centreDepth) edges(p);

  // Net: translucent mesh, tape, posts.
  const netPts = [[-W, 0, 0], [W, 0, 0], [W, 0, netTop(W)], [0, 0, netTop(0)], [-W, 0, netTop(-W)]];
  fillPoly3(g, cam, netPts, "rgba(10,16,18,0.45)");
  g.strokeStyle = COLOURS.net; g.lineWidth = 2;
  line3(g, cam, [-W, 0, netTop(-W)], [0, 0, netTop(0)]); line3(g, cam, [0, 0, netTop(0)], [W, 0, netTop(W)]);
  g.lineWidth = 2.5;
  for (const sx of [-1, 1]) line3(g, cam, [sx * W, 0, 0], [sx * W, 0, netTop(W) + 0.03]);

  const ball = sceneBall(match, scene, t);

  // Shadows (floor): players and ball.
  const playerPos = [];
  for (const p of scene.players) {
    const s = sampleTrack(match, "players", p.id, t);
    if (!s || !fin(s.x) || !fin(s.y)) continue;
    playerPos.push({ p, x: s.x, y: s.y });
    fillPoly3(g, cam, circle3([s.x, s.y, 0.002], 0.36, [1, 0, 0], [0, 1, 0], 18), "rgba(0,0,0,0.32)");
  }
  if (ball && ball.z != null) {
    const a = 0.55 / (1 + ball.z / 1.5);
    fillPoly3(g, cam, circle3([ball.x, ball.y, 0.003], 0.11 + ball.z * 0.02, [1, 0, 0], [0, 1, 0], 16), `rgba(0,0,0,${a.toFixed(3)})`);
  }

  // Contacts up to t (and later ones, faint, with the full path).
  for (const e of scene.events) {
    const age = t - e.t;
    if (age < 0 && !fullPath) continue;
    drawContact(g, cam, e, age);
  }

  drawBallPath(g, cam, scene, t, ball, fullPath);

  // Players and the ball, far to near.
  const items = playerPos.map((it) => ({ kind: "player", ...it, depth: cam.toCam([it.x, it.y, 1])[2] }));
  if (ball) items.push({ kind: "ball", depth: cam.toCam([ball.x, ball.y, ball.z ?? 0])[2] });
  items.sort((a, b) => b.depth - a.depth);
  const cur = shotAt(scene, t);
  // The ball is drawn last, over labels and nearer players: it is small and it is the subject.
  for (const it of items) {
    if (it.kind === "player") drawPlayer(g, cam, it, cur && cur.player === it.p.id && t - cur.t < 0.6 ? 1 - (t - cur.t) / 0.6 : 0);
  }
  if (labels) {
    const pills = [];
    for (const it of items) {
      if (it.kind !== "player") continue;
      const top = cam.project([it.x, it.y, PLAYER_H + 0.25]);
      if (!top) continue;
      const text = shortName(match, it.p.id, 14);
      g.font = `600 12px ${font}`;
      pills.push({ text, colour: it.p.colour ?? "#ccc", x: top[0], y: top[1], w: g.measureText(text).width + 12, h: 18 });
    }
    const ys = stackLabels(pills);
    pills.forEach((l, i) => pill(g, l.text, l.x, ys[i], l.colour, font));
  }
  if (ball) drawBall(g, cam, ball);

  for (const p of panels) if (p.depth < centreDepth) edges(p);
  g.restore();
  return { ball };
}

function drawContact(g, cam, e, age) {
  const [x, y] = e.court;
  const future = age < 0;
  const pop = future ? 1 : Math.min(1, age / 0.25);
  const fade = future ? 0.22 : 1;
  let colour, c, u, v;
  if (e.type === "bounce") {
    colour = e.in === true ? COLOURS.in : e.in === false ? COLOURS.out : COLOURS.unknown;
    c = [x, y, 0.004]; u = [1, 0, 0]; v = [0, 1, 0];
  } else if (e.type === "net") {
    colour = COLOURS.netHit; c = [x, 0, fin(e.z) ? e.z : 0.5]; u = [1, 0, 0]; v = [0, 0, 1];
  } else if (e.type === "out") {
    colour = COLOURS.out; c = [x, y, fin(e.z) ? e.z : 0.004]; u = [1, 0, 0]; v = [0, 1, 0];
  } else {
    // Wall: in the plane of the wall it hit (back glass if at the back, else a side).
    colour = COLOURS.wall;
    const z = fin(e.z) ? e.z : 1;
    const back = e.wall === "back_glass" || (e.wall !== "side_glass" && e.wall !== "side_mesh" && Math.abs(y) / L > Math.abs(x) / W);
    if (back) { c = [x, Math.sign(y || 1) * (L - 0.01), z]; u = [1, 0, 0]; v = [0, 0, 1]; }
    else { c = [Math.sign(x || 1) * (W - 0.01), y, z]; u = [0, 1, 0]; v = [0, 0, 1]; }
  }
  const r = 0.2 * (0.4 + 0.6 * pop);
  g.lineWidth = 2;
  fillPoly3(g, cam, circle3(c, r, u, v), alpha(colour, 0.55 * fade), alpha(colour, fade));
  if (e.type === "out") {
    g.strokeStyle = alpha(colour, fade); g.lineWidth = 2.2;
    line3(g, cam, [c[0] - r, c[1] - r, c[2]], [c[0] + r, c[1] + r, c[2]]);
    line3(g, cam, [c[0] - r, c[1] + r, c[2]], [c[0] + r, c[1] - r, c[2]]);
  }
  // A ripple for the first half second.
  if (!future && age < 0.5) {
    g.lineWidth = 1.5;
    fillPoly3(g, cam, circle3(c, 0.2 + age * 1.4, u, v), null, alpha(colour, 0.8 * (1 - age / 0.5)));
  }
}

/**
 * The ball path: the bright trail (last TRAIL_S seconds) as a tube whose width follows depth;
 * the rest of the rally faint when fullPath is on. Physics-filled samples (conf < 0.5) are
 * dashed and paler, so it is always visible what was seen and what was inferred.
 */
function drawBallPath(g, cam, scene, t, ball, fullPath) {
  // Butt caps: round caps of translucent neighbours overlap and read as beads.
  g.lineCap = "butt";
  for (const { pieces } of scene.runs) {
    for (const piece of pieces) {
      const pts = piece.pts;
      if (pts.length < 2) continue;
      let dash = 0;
      for (let i = 1; i < pts.length; i++) {
        const a = pts[i - 1];
        let b = pts[i];
        if (a.t > t && !fullPath) break;
        let age;
        if (a.t >= t) age = -1;                                  // future
        else {
          if (b.t > t) {                                        // the segment the ball is on
            const w = (t - a.t) / (b.t - a.t);
            b = { ...b, x: a.x + (b.x - a.x) * w, y: a.y + (b.y - a.y) * w,
                  z: a.z == null || b.z == null ? null : a.z + (b.z - a.z) * w, t };
          }
          age = t - b.t;
        }
        const seg = projectSegment(cam, [a.x, a.y, a.z ?? 0], [b.x, b.y, b.z ?? 0]);
        if (!seg) continue;
        const len = Math.hypot(seg[1][0] - seg[0][0], seg[1][1] - seg[0][1]);
        let al, w;
        if (age >= 0 && age <= TRAIL_S) {
          const k = 1 - age / TRAIL_S;
          al = 0.25 + 0.75 * k;
          w = Math.max(1.5, Math.min(8, 0.06 * cam.scaleAt((seg[0][2] + seg[1][2]) / 2))) * (0.45 + 0.55 * k);
        } else if (fullPath) { al = age < 0 ? 0.2 : 0.36; w = 1.3; }
        else { dash += len; continue; }
        if (!piece.confident) { al *= 0.55; g.setLineDash([5, 5]); g.lineDashOffset = -dash; }
        else g.setLineDash([]);
        if (age >= 0 && age <= TRAIL_S && piece.confident) {
          g.strokeStyle = `rgba(40,48,10,${(al * 0.55).toFixed(3)})`; g.lineWidth = w + 2.2;
          g.beginPath(); g.moveTo(seg[0][0], seg[0][1]); g.lineTo(seg[1][0], seg[1][1]); g.stroke();
        }
        g.strokeStyle = alpha(COLOURS.ball, al); g.lineWidth = w;
        g.beginPath(); g.moveTo(seg[0][0], seg[0][1]); g.lineTo(seg[1][0], seg[1][1]); g.stroke();
        dash += len;
      }
    }
  }
  g.setLineDash([]);
  g.lineCap = "round";
  // A faint drop line from the ball to its shadow helps read the height.
  if (ball && ball.z != null && ball.z > 0.15) {
    g.setLineDash([3, 4]); g.strokeStyle = "rgba(228,242,92,0.35)"; g.lineWidth = 1;
    line3(g, cam, [ball.x, ball.y, ball.z], [ball.x, ball.y, 0]);
    g.setLineDash([]);
  }
}

function drawPlayer(g, cam, { p, x, y }, pulse) {
  const colour = p.colour ?? "#cccccc";
  const a = cam.project([x, y, PLAYER_R]), b = cam.project([x, y, PLAYER_H - PLAYER_R]);
  if (!a || !b) return;
  const w = 2 * PLAYER_R * cam.scaleAt((a[2] + b[2]) / 2);
  if (pulse > 0) {
    g.lineWidth = 2.5;
    fillPoly3(g, cam, circle3([x, y, 0.01], 0.45 + (1 - pulse) * 0.5, [1, 0, 0], [0, 1, 0]), null, alpha(colour, pulse));
  }
  g.lineCap = "round";
  g.strokeStyle = "rgba(0,0,0,0.55)"; g.lineWidth = w + 2;
  g.beginPath(); g.moveTo(a[0], a[1]); g.lineTo(b[0], b[1]); g.stroke();
  g.strokeStyle = colour; g.lineWidth = w;
  g.beginPath(); g.moveTo(a[0], a[1]); g.lineTo(b[0], b[1]); g.stroke();
  // Soft highlight down the left side for a rounded look.
  g.strokeStyle = "rgba(255,255,255,0.22)"; g.lineWidth = w * 0.28;
  const off = w * 0.2;
  g.beginPath(); g.moveTo(a[0] - off, a[1]); g.lineTo(b[0] - off, b[1]); g.stroke();
}

function drawBall(g, cam, ball) {
  const p = cam.project([ball.x, ball.y, ball.z ?? 0]);
  if (!p) return;
  const r = Math.max(4.5, BALL_R * cam.scaleAt(p[2]));
  const confident = isConfident(ball);
  g.save();
  g.shadowColor = COLOURS.ball; g.shadowBlur = confident ? 14 : 6;
  const grad = g.createRadialGradient(p[0] - r * 0.35, p[1] - r * 0.35, r * 0.1, p[0], p[1], r);
  grad.addColorStop(0, "#fbffd0"); grad.addColorStop(1, confident ? COLOURS.ball : "rgba(228,242,92,0.55)");
  g.fillStyle = grad;
  g.beginPath(); g.arc(p[0], p[1], r, 0, Math.PI * 2); g.fill();
  g.restore();
  if (!confident) {
    g.setLineDash([3, 3]); g.strokeStyle = "rgba(228,242,92,0.9)"; g.lineWidth = 1.2;
    g.beginPath(); g.arc(p[0], p[1], r + 3, 0, Math.PI * 2); g.stroke(); g.setLineDash([]);
  }
}
