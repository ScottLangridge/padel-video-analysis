// Shot Explorer: filter the shots (hitter, type, zone of contact, outcome, rally phase) and draw
// every matching ball flight on a top-down court, with the bounce points. Hover a path (or a row
// of the list) for its details; click to play it (hit − 1 s .. bounce + 1 s); "Play all" plays the
// filtered set as a playlist. Flights come from the ball track (docs/BALL.md); shots without one
// are drawn as a straight dashed line from the contact to the bounce.
// Colour by hitter, height or outcome. "Outcome" is the old Shots (placement) tab folded in: the
// landing point (bounce, or the first wall/fence contact of a direct out) is drawn with the
// outcome's shape and colour, and the Breakdown under the court gives outcome counts, depth and
// lane of the rally shots that landed in, and a per-hitter depth table (shotdata.js breakdown).

import { hAttr, clear } from "./kit/dom.js";
import { fmtTime, fmtNum } from "./kit/format.js";
import { playerName, playerColour, playerTag } from "./kit/labels.js";
import { play, playable } from "./kit/play.js";
import { chips, section, empty, tile, legend } from "./kit/controls.js";
import { markerSwatch } from "./kit/court.js";
import { shotRecords, filterRecords, summarise, breakdown, mirrored, PHASES, OUTCOMES, ZONES, NO_ZONE } from "./shotdata.js";
import { COURT, OUTCOME_LABELS, BALL_COLOURS } from "../config.js";
import { isConfident } from "../ballpath.js";
import { alpha } from "../ui/dom.js";

const { in: IN, out: OUT, unknown: UNK } = BALL_COLOURS;
const MAX_ROWS = 300;
/** Height colour ramp, 0 m .. HEIGHT_MAX m: a hue ramp that stays bright on the blue court. */
const HEIGHT_MAX = 5;
const RAMP = ["#3fd0c9", "#9be15d", "#e4f25c", "#ffb03b", "#ff6b6b", "#e85bd6"];
const COLOUR_BY = [{ id: "hitter", label: "Hitter" }, { id: "outcome", label: "Outcome" }, { id: "height", label: "Height" }];
/** Outcome colours: the views.css --pv-o-* variables (read once per mount), else these. */
const OUTCOME_FALLBACK = { in: "#c9d6d3", winner: "#5fd39a", out: "#ff5d5d", net: "#f18a59", unknown: "#8ea4a0" };
const OUTCOME_VAR = { in: "--pv-o-in", winner: "--pv-o-win", out: "--pv-o-out", net: "--pv-o-net", unknown: "--pv-muted" };

const shortOutcome = (o) => o.label.replace(" (left/right/back) or serve fault", " / fault");

export function heightColour(z) {
  if (!Number.isFinite(z)) return "#8a8f8e";
  const f = Math.max(0, Math.min(0.9999, z / HEIGHT_MAX)) * (RAMP.length - 1);
  const i = Math.floor(f), w = f - i;
  const c = (hex) => [1, 3, 5].map((k) => parseInt(hex.slice(k, k + 2), 16));
  const a = c(RAMP[i]), b = c(RAMP[i + 1]);
  return `#${a.map((v, k) => Math.round(v + (b[k] - v) * w).toString(16).padStart(2, "0")).join("")}`;
}

export default function explorerView() {
  const f = { players: null, types: null, zones: null, groups: null, phases: null };
  const opt = { mirror: true, colour: "hitter", after: false };
  let teardown = null;

  function mount(el, ctx) {
    const { match } = ctx;
    const root = hAttr("div.pv-view.pv-explorer");
    el.append(root);
    const recs = shotRecords(match);
    if (!recs.length) { root.append(empty("No shots in this match yet.")); teardown = () => root.remove(); return; }

    const pids = [...new Set(recs.map((r) => r.player).filter(Boolean))].sort();
    const types = [...new Set(recs.map((r) => r.type))].sort((a, b) => (a === "unknown") - (b === "unknown") || a.localeCompare(b));
    const all = (ids) => new Set(ids);
    f.players ??= all(pids); f.types ??= all(types); const zoneOpts = [...ZONES.map((z) => ({ id: z.id, label: z.label })), ...(recs.some((r) => r.zone === NO_ZONE) ? [{ id: NO_ZONE, label: "No position" }] : [])];
    f.zones ??= all(zoneOpts.map((z) => z.id));
    f.groups ??= all(OUTCOMES.map((o) => o.id)); f.phases ??= all(PHASES.map((p) => p.id));

    const base = hAttr("canvas.pv-explorer-base"), over = hAttr("canvas.pv-explorer-over");
    const courtWrap = hAttr("div.pv-explorer-court", base, over);
    const tiles = hAttr("div.pv-tiles.pv-explorer-tiles");
    const detail = hAttr("div.pv-card.pv-explorer-detail");
    const listWrap = hAttr("div.pv-table-wrap.pv-explorer-list");
    const playAll = hAttr("button.pv-btn", { type: "button" }, "Play all");
    const countNote = hAttr("p.pv-note");
    const breakdownEl = hAttr("div.pv-explorer-breakdown");
    const inOutLegend = legend([{ colour: IN, label: "Bounce in" }, { colour: OUT, label: "Bounce out" }, { colour: UNK, label: "In/out unknown" }]);
    const outcomeLegend = legend(OUTCOMES.map((o) => ({ svg: markerSwatch(o.shape, o.cls), label: shortOutcome(o) })));
    const css = getComputedStyle(root);
    const OC = Object.fromEntries(OUTCOMES.map((o) => [o.id, css.getPropertyValue(OUTCOME_VAR[o.id]).trim() || OUTCOME_FALLBACK[o.id]]));
    const heightLegend = hAttr("div.pv-explorer-ramp", hAttr("span", "0 m"), hAttr("i", { style: { background: `linear-gradient(90deg, ${RAMP.join(",")})` } }), hAttr("span", `${HEIGHT_MAX}+ m`));

    const rerender = () => { shown = filterRecords(recs, f); renderAll(); };
    const check = (label, key, title) => hAttr("label.pv-check", { title }, hAttr("input", { type: "checkbox", checked: opt[key] || null,
      on: { change: (e) => { opt[key] = e.target.checked; renderAll(); } } }), label);
    root.append(
      hAttr("div.pv-toolbar",
        chips("Hitter", pids.map((p) => ({ id: p, label: playerName(match, p), colour: playerColour(match, p) })), f.players, (v) => { f.players = v; rerender(); }, { multi: true }),
        chips("Phase", PHASES, f.phases, (v) => { f.phases = v; rerender(); }, { multi: true }),
        chips("Contact", zoneOpts, f.zones, (v) => { f.zones = v; rerender(); }, { multi: true })),
      hAttr("div.pv-toolbar",
        chips("Type", types.map((t) => ({ id: t, label: t })), f.types, (v) => { f.types = v; rerender(); }, { multi: true })),
      hAttr("div.pv-toolbar",
        chips("Outcome", OUTCOMES.map((o) => ({ id: o.id, label: shortOutcome(o) })), f.groups, (v) => { f.groups = v; rerender(); }, { multi: true }),
        check("Hitter at near end", "mirror", "Rotate far-end shots so every shot travels up the court"),
        check("After the bounce", "after", "Also draw the flight after the first bounce, faint"),
        chips("Colour", COLOUR_BY, opt.colour, (v) => { opt.colour = v; renderAll(); })),
      hAttr("div.pv-explorer-main",
        section(null, hAttr("div.pv-court-card", courtWrap,
          hAttr("div.pv-explorer-legends", inOutLegend, outcomeLegend, heightLegend),
          countNote)),
        hAttr("div.pv-explorer-side", tiles, hAttr("div.pv-explorer-actions", playAll), detail, section("Shots", listWrap))),
      section("Breakdown", breakdownEl));

    let shown = filterRecords(recs, f);
    let hover = null, size = { w: 1, h: 1, dpr: 1 }, xf = null, drawn = [];

    // Court metres -> canvas CSS px (far end at the top, like every court in the app).
    function layout() {
      const dpr = window.devicePixelRatio || 1;
      const W = Math.max(200, courtWrap.clientWidth);
      const mx = 1.2, my = 1.2, cw = 2 * COURT.halfWidth + 2 * mx, ch = 2 * COURT.halfLength + 2 * my;
      const H = Math.min(Math.round(W * ch / cw), Math.round(window.innerHeight * 0.78));
      const s = Math.min(W / cw, H / ch);
      xf = { s, ox: W / 2, oy: H / 2 };
      size = { w: W, h: H, dpr };
      for (const c of [base, over]) {
        c.width = Math.round(W * dpr); c.height = Math.round(H * dpr);
        c.style.width = `${W}px`; c.style.height = `${H}px`;
      }
      courtWrap.style.height = `${H}px`;
    }
    const P = (pt) => [xf.ox + pt[0] * xf.s, xf.oy - pt[1] * xf.s];
    const ptOf = (rec, p) => (opt.mirror ? mirrored(rec, p) : p);

    function drawCourt(g) {
      const W = COURT.halfWidth, L = COURT.halfLength, S = COURT.serviceLine;
      g.clearRect(0, 0, size.w, size.h);
      const [ax, ay] = P([-W - 1, L + 1]), [bx, by] = P([W + 1, -L - 1]);
      g.fillStyle = "#12262d"; g.beginPath(); g.roundRect(ax, ay, bx - ax, by - ay, 6); g.fill();
      const [x0, y0] = P([-W, L]), [x1, y1] = P([W, -L]);
      g.fillStyle = "#1e4c63"; g.fillRect(x0, y0, x1 - x0, y1 - y0);
      g.strokeStyle = "rgba(235,244,242,0.7)"; g.lineWidth = 1.3;
      const ln = (a, b) => { const p = P(a), q = P(b); g.beginPath(); g.moveTo(p[0], p[1]); g.lineTo(q[0], q[1]); g.stroke(); };
      for (const sy of [-1, 1]) ln([-W, sy * S], [W, sy * S]);
      ln([0, -S], [0, S]);
      g.strokeStyle = "rgba(160,215,235,0.8)"; g.lineWidth = 2.5;
      for (const sy of [-1, 1]) {
        ln([-W, sy * L], [W, sy * L]);
        for (const sx of [-1, 1]) ln([sx * W, sy * COURT.sideGlassLow[0]], [sx * W, sy * L]);
      }
      g.strokeStyle = "rgba(170,190,195,0.55)"; g.lineWidth = 1.5; g.setLineDash([4, 3]);
      for (const sx of [-1, 1]) ln([sx * W, -COURT.sideGlassLow[0]], [sx * W, COURT.sideGlassLow[0]]);
      g.setLineDash([]);
      g.strokeStyle = "rgba(240,248,246,0.95)"; g.lineWidth = 3; ln([-W - 0.3, 0], [W + 0.3, 0]);
      g.fillStyle = "rgba(142,164,160,0.9)"; g.font = "12px sans-serif"; g.textAlign = "center";
      g.fillText(opt.mirror ? "target end" : "far end", size.w / 2, P([0, L])[1] - 8);
      g.fillText(opt.mirror ? "hitter's end" : "near end (camera)", size.w / 2, P([0, -L])[1] + 18);
    }

    function pathColour(rec) { return opt.colour === "outcome" ? OC[rec.group] : playerColour(match, rec.player); }

    function strokeRec(g, rec, { a = 0.5, width = 1.4, highlight = false } = {}) {
      const pts = rec.path;
      const out = [];
      if (rec.tracked) {
        const end = rec.iBounce > 0 && !opt.after && !highlight ? rec.iBounce + 1 : pts.length;
        for (let i = 1; i < end; i++) {
          const pa = P(ptOf(rec, [pts[i - 1].x, pts[i - 1].y])), pb = P(ptOf(rec, [pts[i].x, pts[i].y]));
          out.push(pa, pb);
          const post = rec.iBounce > 0 && i > rec.iBounce;
          const seen = isConfident(pts[i]) && isConfident(pts[i - 1]);
          const al = a * (seen ? 1 : 0.45) * (post ? 0.4 : 1);
          g.strokeStyle = opt.colour === "height" ? alpha(heightColour(pts[i].z), al) : alpha(pathColour(rec), al);
          g.lineWidth = post ? width * 0.7 : width;
          g.beginPath(); g.moveTo(pa[0], pa[1]); g.lineTo(pb[0], pb[1]); g.stroke();
        }
      } else if (rec.contact && rec.bounce) {
        const pa = P(ptOf(rec, rec.contact)), pb = P(ptOf(rec, rec.bounce.court));
        out.push(pa, pb);
        g.setLineDash([4, 4]);
        g.strokeStyle = alpha(pathColour(rec), a * 0.6); g.lineWidth = width;
        g.beginPath(); g.moveTo(pa[0], pa[1]); g.lineTo(pb[0], pb[1]); g.stroke();
        g.setLineDash([]);
      }
      return out;
    }

    // Colour by outcome: the landing point (bounce, else a direct out's first contact) with the
    // outcome's shape, so the encoding never relies on colour alone. Otherwise the bounce, in/out.
    function drawLanding(g, rec, r, a = 1) {
      if (opt.colour !== "outcome") return drawBounce(g, rec, r, a);
      if (!rec.landing) return;
      const [x, y] = P(ptOf(rec, rec.landing.court));
      const o = OUTCOMES.find((q) => q.id === rec.group) ?? OUTCOMES[OUTCOMES.length - 1];
      const c = alpha(OC[rec.group], a), k = r * 1.25;
      g.fillStyle = c; g.strokeStyle = c; g.lineWidth = 1.6;
      g.beginPath();
      if (o.shape === "diamond") { g.moveTo(x, y - k); g.lineTo(x + k, y); g.lineTo(x, y + k); g.lineTo(x - k, y); g.closePath(); }
      else if (o.shape === "triangle") { g.moveTo(x, y - k); g.lineTo(x + k, y + k * 0.7); g.lineTo(x - k, y + k * 0.7); g.closePath(); }
      else if (o.shape === "cross") { g.moveTo(x - r, y - r); g.lineTo(x + r, y + r); g.moveTo(x - r, y + r); g.lineTo(x + r, y - r); g.stroke(); return; }
      else g.arc(x, y, r, 0, Math.PI * 2);
      if (o.shape === "ring") { g.stroke(); return; }
      g.fill(); g.strokeStyle = `rgba(10,18,22,${0.8 * a})`; g.lineWidth = 1; g.stroke();
    }

    function drawBounce(g, rec, r, a = 1) {
      if (!rec.bounce) return;
      const [x, y] = P(ptOf(rec, rec.bounce.court));
      const c = rec.bounce.in === true ? IN : rec.bounce.in === false ? OUT : UNK;
      g.fillStyle = alpha(c, a); g.strokeStyle = `rgba(10,18,22,${0.8 * a})`; g.lineWidth = 1;
      g.beginPath(); g.arc(x, y, r, 0, Math.PI * 2); g.fill(); g.stroke();
    }

    function drawBase() {
      const g = base.getContext("2d");
      g.setTransform(size.dpr, 0, 0, size.dpr, 0, 0);
      g.lineCap = "round";
      drawCourt(g);
      const a = Math.max(0.12, Math.min(0.9, 7 / Math.sqrt(Math.max(1, shown.length))));
      drawn = shown.map((rec) => ({ rec, segs: strokeRec(g, rec, { a }) }));
      const r = shown.length > 400 ? 2.2 : 3;
      for (const rec of shown) drawLanding(g, rec, r, 0.85);
    }

    function drawOver() {
      const g = over.getContext("2d");
      g.setTransform(size.dpr, 0, 0, size.dpr, 0, 0);
      g.clearRect(0, 0, size.w, size.h);
      if (!hover) return;
      g.lineCap = "round";
      g.save(); g.shadowColor = "rgba(0,0,0,0.8)"; g.shadowBlur = 6;
      strokeRec(g, hover, { a: 1, width: 3.2, highlight: true });
      g.restore();
      drawLanding(g, hover, 5.5);
      if (hover.contact) {
        const [x, y] = P(ptOf(hover, hover.tracked ? [hover.path[0].x, hover.path[0].y] : hover.contact));
        g.strokeStyle = playerColour(match, hover.player); g.lineWidth = 2.5;
        g.beginPath(); g.arc(x, y, 6, 0, Math.PI * 2); g.stroke();
      }
    }

    function renderTiles() {
      const S = summarise(shown);
      clear(tiles).append(
        tile("Shots", String(S.n), `${S.tracked} with a ball flight`),
        tile("In", fmtNum(S.inShare, "pct"), S.nKnown ? `in or winner, of ${S.nKnown} with a known outcome` : "no known outcome"),
        tile("Avg depth", S.avgDepth != null ? `${S.avgDepth.toFixed(1)} m` : "n/a", S.nDepth ? `first bounce from the net, ${S.nDepth} in the opponents' half (not out)` : "no bounce in the opponents' half"),
        tile("Over the net", S.avgNetClear != null ? `${S.avgNetClear >= 0 ? "+" : ""}${S.avgNetClear.toFixed(2)} m` : "n/a",
          S.nNetZ ? `clearance over the tape (height ${S.avgNetZ.toFixed(2)} m), ${S.nNetZ} flights, ${S.nNetConfident} seen at the net` : "needs the ball height"));
      playAll.disabled = !shown.length;
      playAll.textContent = `Play all ${shown.length} shots`;
      const noPath = shown.filter((r) => !r.tracked && !(r.contact && r.bounce)).length;
      countNote.textContent = `${shown.length} of ${recs.length} shots. Solid lines are seen by the ball tracker, faint ones are physics filled between detections; dashed straight lines are shots without a ball flight (contact to bounce).${noPath ? ` ${noPath} shots have neither a flight nor a bounce and are not drawn.` : ""}${opt.colour === "outcome" ? " Markers are where the ball landed: the first bounce, or for a direct out the first glass or fence contact." : ""} Click a flight to play it.`;
    }

    // The placement breakdown of the filtered shots (the old Shots tab's side panel).
    function renderBreakdown() {
      const B = breakdown(shown);
      const outcomeRows = hAttr("table.pv-table.pv-compact", hAttr("tbody", B.outcomes.map((o) => hAttr("tr",
        hAttr("th", { scope: "row", title: o.label }, markerSwatch(o.shape, o.cls), ` ${shortOutcome(o)}`),
        playable(hAttr("td.pv-num", String(o.recs.length)), ctx, o.recs.map((r) => r.clip), `Shots: ${o.label}`),
        hAttr("td.pv-num.pv-muted", fmtNum(shown.length ? o.recs.length / shown.length : null, "pct"))))));
      const dist = (title, items) => hAttr("div.pv-dist", hAttr("div.pv-card-title", title), items.map((it) => hAttr("div.pv-hbar",
        hAttr("span.pv-hbar-label", it.label),
        hAttr("span.pv-hbar-track", hAttr("span.pv-hbar-fill", { style: { width: `${(it.f ?? 0) * 100}%` } })),
        playable(hAttr("span.pv-hbar-val", `${fmtNum(it.f, "pct")} (${it.recs.length})`), ctx, it.recs.map((r) => r.clip), `${title}: ${it.label}`))));
      const hitters = hAttr("table.pv-table.pv-compact",
        hAttr("thead", hAttr("tr", hAttr("th", { scope: "col" }, "Hitter (shots)"), ZONES.map((z) => hAttr("th.pv-num", { scope: "col" }, z.label)))),
        hAttr("tbody", B.hitters.map((x) => hAttr("tr", hAttr("th", { scope: "row" }, playerTag(match, x.player), hAttr("span.pv-muted", ` (${x.n})`)),
          ZONES.map((z) => { const st = x.depth[z.id]; return playable(hAttr("td.pv-num", fmtNum(st.f, "pct")), ctx, st.recs.map((r) => r.clip), `${playerName(match, x.player)}: landed in ${z.label}`); })))));
      clear(breakdownEl).append(
        hAttr("div.pv-card", hAttr("div.pv-card-title", "Outcome"), outcomeRows),
        hAttr("div.pv-card", dist("Depth of rally shots in the opponents' half", B.depth),
          hAttr("p.pv-note", `${B.rally.length} rally shots (not serves) that bounced in the opponents' half and were not called out.`)),
        hAttr("div.pv-card", dist("Lane (hitter's view)", B.lanes)),
        hAttr("div.pv-card", hAttr("div.pv-card-title", "Depth per hitter"), hAttr("div.pv-table-wrap", hitters)));
    }

    function renderDetail() {
      clear(detail);
      const r = hover;
      if (!r) { detail.append(hAttr("div.pv-card-title", "Hover a flight"), hAttr("p.pv-note", "Hover a path on the court, or a row of the list, for the shot's details. Click to play it.")); return; }
      const row = (k, v) => hAttr("div.pv-explorer-kv", hAttr("span", k), hAttr("span", v));
      detail.append(
        hAttr("div.pv-card-title", hAttr("i.pv-dot", { style: { background: playerColour(match, r.player) } }), ` ${playerName(match, r.player)}: ${r.type}`),
        row("Rally", `${r.rally.index ?? r.rally.id}, shot ${r.shot.index} at ${fmtTime(r.t)}`),
        row("Phase", PHASES.find((p) => p.id === r.phase)?.label ?? r.phase),
        row("Contact", ZONES.find((z) => z.id === r.zone)?.label ?? "no position"),
        row("Outcome", OUTCOME_LABELS[r.outcome] ?? r.outcome),
        row("Bounce", r.bounce ? (r.bounce.in === true ? "in" : r.bounce.in === false ? "out" : "in/out unknown") + (r.depth != null ? `, ${r.depth.toFixed(1)} m from the net` : "") : "none recorded"),
        row("Over the net", r.netZ != null ? `${r.netZ.toFixed(2)} m high (${r.netClear >= 0 ? "+" : ""}${r.netClear.toFixed(2)} m over the tape)${r.netConfident ? "" : ", inferred"}` : "n/a"),
        row("Ball flight", r.tracked ? `${Math.round(100 * r.path.filter(isConfident).length / r.path.length)}% seen` : "none"));
    }

    let rowsById = new Map();
    function renderList() {
      clear(listWrap);
      rowsById = new Map();
      const tbl = hAttr("table.pv-table.pv-compact");
      tbl.append(hAttr("thead", hAttr("tr", ["Rally", "Time", "Hitter", "Type", "Phase", "Contact", "Outcome", "Depth", "Net +"].map((c) => hAttr("th", { scope: "col" }, c)))));
      const body = hAttr("tbody");
      const sorted = [...shown].sort((a, b) => a.t - b.t).slice(0, MAX_ROWS);
      for (const r of sorted) {
        const tr = hAttr("tr.pv-play", { tabIndex: 0, title: "Play this shot" },
          hAttr("td", String(r.rally.index ?? r.rally.id)), hAttr("td", fmtTime(r.t)),
          hAttr("td", hAttr("span.pv-ptag", hAttr("i.pv-dot", { style: { background: playerColour(match, r.player) } }), playerName(match, r.player))),
          hAttr("td", r.type), hAttr("td", r.phase), hAttr("td", ZONES.find((z) => z.id === r.zone)?.label ?? "no position"),
          hAttr("td", OUTCOME_LABELS[r.outcome] ?? r.outcome),
          hAttr("td.pv-num", r.depth != null ? `${r.depth.toFixed(1)} m` : "n/a"),
          hAttr("td.pv-num", r.netClear != null ? `${r.netClear.toFixed(2)} m` : "n/a"));
        tr.addEventListener("pointerenter", () => setHover(r));
        tr.addEventListener("focus", () => setHover(r));
        tr.addEventListener("click", () => playRec(r));
        tr.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); playRec(r); } });
        rowsById.set(r.id, tr);
        body.append(tr);
      }
      tbl.append(body);
      listWrap.append(tbl);
      if (shown.length > MAX_ROWS) listWrap.append(hAttr("p.pv-note.pv-explorer-more", `First ${MAX_ROWS} of ${shown.length} shots by time. "Play all" plays every one.`));
    }

    function setHover(r) {
      if (hover === r) return;
      rowsById.get(hover?.id)?.classList.remove("pv-row-hl");
      hover = r;
      rowsById.get(r?.id)?.classList.add("pv-row-hl");
      drawOver(); renderDetail();
    }
    const playRec = (r) => play(ctx, [r.clip], `${playerName(match, r.player)} ${r.type} (rally ${r.rally.index ?? r.rally.id})`);

    function renderAll() {
      if (hover && !shown.includes(hover)) hover = null;
      heightLegend.hidden = opt.colour !== "height";
      outcomeLegend.hidden = opt.colour !== "outcome";
      inOutLegend.hidden = opt.colour === "outcome";
      layout(); drawBase(); drawOver(); renderTiles(); renderDetail(); renderList(); renderBreakdown();
    }

    // Hover: the nearest drawn flight within 8 px.
    function nearest(mx, my) {
      let best = null, bd = 8 * 8;
      for (const { rec, segs } of drawn) {
        for (let i = 0; i + 1 < segs.length; i += 2) {
          const d = segDist2(mx, my, segs[i], segs[i + 1]);
          if (d < bd) { bd = d; best = rec; }
        }
      }
      return best;
    }
    over.addEventListener("pointermove", (e) => {
      const r = over.getBoundingClientRect();
      const rec = nearest(e.clientX - r.left, e.clientY - r.top);
      over.style.cursor = rec ? "pointer" : "default";
      if (rec) setHover(rec);
    });
    over.addEventListener("click", (e) => {
      const r = over.getBoundingClientRect();
      const rec = nearest(e.clientX - r.left, e.clientY - r.top);
      if (rec) playRec(rec);
    });
    playAll.addEventListener("click", () => play(ctx, [...shown].sort((a, b) => a.t - b.t).map((r) => r.clip), `Shot Explorer: ${shown.length} shots`));

    let lastW = 0;
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(() => {
      if (Math.abs(courtWrap.clientWidth - lastW) < 2) return;
      lastW = courtWrap.clientWidth; layout(); drawBase(); drawOver();
    }) : null;
    ro?.observe(courtWrap);
    const offNames = ctx.state?.on?.("players", () => renderAll());
    renderAll();
    teardown = () => { ro?.disconnect(); if (typeof offNames === "function") offNames(); root.remove(); };
  }

  return { id: "explorer", title: "Shot explorer", mount, unmount() { teardown?.(); teardown = null; } };
}

function segDist2(px, py, a, b) {
  const dx = b[0] - a[0], dy = b[1] - a[1];
  const l2 = dx * dx + dy * dy;
  const t = l2 ? Math.max(0, Math.min(1, ((px - a[0]) * dx + (py - a[1]) * dy) / l2)) : 0;
  const x = a[0] + t * dx - px, y = a[1] + t * dy - py;
  return x * x + y * y;
}

