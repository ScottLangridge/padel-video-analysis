// Momentum view: running point differential (Team A minus Team B) as a step
// line, one marker per decided rally (colour + side of the line = who won),
// crosshair tooltip, click a marker to play that rally, and a playhead that
// follows the video.
import { run } from "../analyses/index.js";
import { END_REASON_LABELS } from "../config.js";
import { hAttr, s, clear } from "./kit/dom.js";
import { fmtTime, fmtNum } from "./kit/format.js";
import { teamName, teamColour } from "./kit/labels.js";
import { showTip, hideTip } from "./kit/tooltip.js";
import { play } from "./kit/play.js";
import { chips, section, empty, legend } from "./kit/controls.js";
import { listen } from "./kit/lifecycle.js";
import { setOf, rallyLineup, lineupKey, pairName, rallyTeamLabel, setsLabel } from "../analyses/lineups.js";
import { isTentative, winnerConfidence, confText } from "../confidence.js";

export default function momentumView() {
  let root = null, offs = [];
  const state = { axis: "time" };
  let playhead = null, xOfT = null;

  function render(ctx) {
    const { match } = ctx;
    clear(root);
    const R = run(match, "momentum");
    if (R.error) { root.append(empty(`Momentum unavailable: ${R.error}`)); return; }
    if (!R.points.length) { root.append(empty("No decided rallies yet, so there is no momentum to plot.")); return; }

    // Tiles per line-up segment, under the pairs' names: "Team A" is a different pair in each.
    const rotating = R.rotates;
    const pairOf = (seg, t) => (rotating ? pairName(match, seg.teams[t]) : teamName(match, t));
    for (const seg of R.segments) {
      const run_ = seg.longestRun;
      root.append(hAttr("div.pv-mom-seg",
        rotating ? hAttr("div.pv-mom-seg-title", `${setsLabel(seg.sets) || "Line-up"}: ${pairOf(seg, "A")} vs ${pairOf(seg, "B")}`) : null,
        hAttr("div.pv-tiles",
          tile(`${pairOf(seg, "A")} points`, fmtNum(seg.pointsWon.A.v), teamColour("A")),
          tile(`${pairOf(seg, "B")} points`, fmtNum(seg.pointsWon.B.v), teamColour("B")),
          tile(`Biggest lead, ${pairOf(seg, "A")}`, fmtNum(seg.maxLead.A.v)),
          tile(`Biggest lead, ${pairOf(seg, "B")}`, fmtNum(seg.maxLead.B.v)),
          tile("Longest run", run_ ? `${run_.n} (${pairOf(seg, run_.team)})` : "n/a"),
          tile("Lead changes", fmtNum(seg.leadChanges.v)))));
    }
    root.append(hAttr("div.pv-toolbar", chips("X axis", [{ id: "time", label: "Match time" }, { id: "rally", label: "Point number" }], state.axis,
      (v) => { state.axis = v; render(ctx); })));

    const W = 960, H = 320, padL = 44, padR = 16, padT = 18, padB = 34;
    const pts = R.series;
    const xs = state.axis === "time" ? pts.map((p) => p.t) : pts.map((_, i) => i);
    const x0 = Math.min(...xs), x1 = Math.max(...xs) || x0 + 1;
    const lim = Math.max(2, ...pts.map((p) => Math.abs(p.diff)));
    const X = (v) => padL + ((v - x0) / (x1 - x0 || 1)) * (W - padL - padR);
    const Y = (d) => padT + ((lim - d) / (2 * lim)) * (H - padT - padB);
    xOfT = state.axis === "time" ? (t) => (t >= x0 && t <= x1 ? X(t) : null) : null;

    const svgEl = s("svg", { viewBox: `0 0 ${W} ${H}`, class: "pv-chart pv-momentum", role: "img", "aria-label": "Point differential over the match" });
    // gridlines at integer leads (sparse)
    const step = lim > 8 ? Math.ceil(lim / 4) : lim > 4 ? 2 : 1;
    for (let d = -Math.floor(lim / step) * step; d <= lim; d += step) {
      svgEl.append(s("line", { x1: padL, x2: W - padR, y1: Y(d), y2: Y(d), class: d === 0 ? "pv-axis" : "pv-grid" }));
      svgEl.append(s("text", { x: padL - 8, y: Y(d) + 4, class: "pv-axis-text", "text-anchor": "end" }, d > 0 ? `+${d}` : String(d)));
    }
    // Who is up / down, per line-up segment (the differential restarts at each line-up change).
    R.segments.forEach((seg, k) => {
      const i0 = pts.findIndex((p) => p.start && p.segment === k);
      const xa = X(xs[i0]), next = pts.findIndex((p, i) => i > i0 && p.start);
      const xb = next > 0 ? X(xs[next]) : W - padR, wide = xb - xa > 180;
      const label = (t, dir) => `${pairOf(seg, t)} ahead ${dir}`;
      svgEl.append(s("text", { x: xa + 4, y: padT - 4, class: "pv-axis-text" }, wide ? label("A", "↑") : "↑"));
      svgEl.append(s("text", { x: xa + 4, y: H - padB - 6, class: "pv-axis-text" }, wide ? label("B", "↓") : "↓"));
    });
    // Set boundaries.
    let prevSet = null, prevLu = null;
    pts.forEach((p, i) => {
      if (p.start) return;
      const r = match.index.rallies.get(p.rally_id);
      const set = setOf(r), lu = r ? lineupKey(rallyLineup(match, r)) : null;
      if (prevSet != null && set != null && set !== prevSet) {
        const x = X(xs[i - 1] + (xs[i] - xs[i - 1]) / 2);
        svgEl.append(s("line", { x1: x, x2: x, y1: padT, y2: H - padB, class: "pv-set-line" }));
        // Labels sit right of the line, or left of it near the right edge.
        const right = x > W - 120, tx = right ? x - 6 : x + 6, anchor = right ? "end" : "start";
        svgEl.append(s("text", { x: tx, y: padT + 12, class: "pv-axis-text pv-set-text", "text-anchor": anchor }, `Set ${set}${rotating && lu !== prevLu ? " · new partners" : ""}`));
      }
      if (set != null) prevSet = set;
      prevLu = lu;
    });
    // x ticks
    const nT = 6;
    for (let i = 0; i <= nT; i++) {
      const v = x0 + ((x1 - x0) * i) / nT;
      svgEl.append(s("text", { x: X(v), y: H - 8, class: "pv-axis-text", "text-anchor": i === 0 ? "start" : i === nT ? "end" : "middle" },
        state.axis === "time" ? fmtTime(v) : String(Math.round(v))));
    }
    // step line + area tinted by who leads
    let d = "", area = "";
    pts.forEach((p, i) => {
      const x = X(xs[i]), y = Y(p.diff);
      if (p.start) {
        if (i) area += `V${Y(0)}Z`;
        d += `M${x} ${y}`; area += `M${x} ${Y(0)}L${x} ${y}`;
      } else { d += `H${x}V${y}`; area += `H${x}V${y}`; }
    });
    area += `V${Y(0)}Z`;
    const clipA = `pvA${Math.random().toString(36).slice(2, 8)}`, clipB = `${clipA}b`;
    svgEl.append(s("defs", {},
      s("clipPath", { id: clipA }, s("rect", { x: 0, y: 0, width: W, height: Y(0) })),
      s("clipPath", { id: clipB }, s("rect", { x: 0, y: Y(0), width: W, height: H }))));
    svgEl.append(s("path", { d: area, fill: teamColour("A"), class: "pv-area", "clip-path": `url(#${clipA})` }));
    svgEl.append(s("path", { d: area, fill: teamColour("B"), class: "pv-area", "clip-path": `url(#${clipB})` }));
    svgEl.append(s("path", { d, class: "pv-line-series" }));

    // markers
    const markers = s("g");
    pts.forEach((p, i) => {
      if (p.start) return;
      const r = match.index.rallies.get(p.rally_id);
      const unsure = isTentative(r);
      markers.append(s("circle", unsure
        ? { cx: X(xs[i]), cy: Y(p.diff), r: 3.4, fill: teamColour(p.winner), "fill-opacity": 0.2, color: teamColour(p.winner), class: "pv-point pv-point-unsure" }
        : { cx: X(xs[i]), cy: Y(p.diff), r: 4, fill: teamColour(p.winner), class: "pv-point" }));
    });
    svgEl.append(markers);
    playhead = s("line", { x1: 0, x2: 0, y1: padT, y2: H - padB, class: "pv-playhead", visibility: "hidden" });
    const cross = s("line", { x1: 0, x2: 0, y1: padT, y2: H - padB, class: "pv-crosshair", visibility: "hidden" });
    const focus = s("circle", { r: 7, class: "pv-focus", visibility: "hidden" });
    svgEl.append(playhead, cross, focus);

    // hover layer: nearest point by x
    const hit = s("rect", { x: padL, y: 0, width: W - padL - padR, height: H, class: "pv-hit" });
    const nearest = (evt) => {
      const r = svgEl.getBoundingClientRect();
      const vx = ((evt.clientX - r.left) / r.width) * W;
      let best = -1, bd = Infinity;
      pts.forEach((p, i) => { if (!p.start) { const dd = Math.abs(X(xs[i]) - vx); if (dd < bd) { bd = dd; best = i; } } });
      return best;
    };
    hit.addEventListener("pointermove", (evt) => {
      const i = nearest(evt);
      if (i < 0) return;
      const p = pts[i], x = X(xs[i]);
      for (const el of [cross]) { el.setAttribute("x1", x); el.setAttribute("x2", x); el.setAttribute("visibility", "visible"); }
      focus.setAttribute("cx", x); focus.setAttribute("cy", Y(p.diff)); focus.setAttribute("visibility", "visible");
      const r = match.index.rallies.get(p.rally_id);
      showTip(evt, [`Rally ${p.index ?? "?"} · ${fmtTime(p.t)}`, `Won by ${rallyTeamLabel(match, r, p.winner)} (${END_REASON_LABELS[p.end_reason] ?? p.end_reason ?? "?"})`,
                    isTentative(r) ? `Unsure result (${confText(winnerConfidence(r))} sure)` : null,
                    `Differential ${p.diff > 0 ? "+" : ""}${p.diff}`, "Click to play"].filter(Boolean));
    });
    hit.addEventListener("pointerleave", () => { cross.setAttribute("visibility", "hidden"); focus.setAttribute("visibility", "hidden"); hideTip(); });
    hit.addEventListener("click", (evt) => { const i = nearest(evt); if (i >= 0) play(ctx, [pts[i].clip], `Rally ${pts[i].index}`); });
    svgEl.append(hit);

    root.append(section("Point differential",
      hAttr("div.pv-card", svgEl,
        legend([{ colour: teamColour("A"), label: rotating ? "the first pair of the line-up won the point" : `${teamName(match, "A")} won the point` },
                { colour: teamColour("B"), label: rotating ? "the second pair won it" : `${teamName(match, "B")} won the point` },
                { svg: s("svg", { viewBox: "-6 -6 12 12", width: 12, height: 12 }, s("circle", { r: 3.5, fill: "none", stroke: "currentColor", "stroke-width": 1.6 })), label: "unsure result" }]),
        hAttr("p.pv-note", rotating
          ? "Partners changed during the match, so the differential restarts at 0 for each line-up (the labels above each part say which pair is up and which is down). "
          : `Up a step = ${teamName(match, "A")} won the point, down = ${teamName(match, "B")}. `,
          `Only points count: lets, rallies that were not a point and unknown winners are skipped. Hover for details, click to play the rally.${state.axis === "time" ? " The vertical line follows the video." : ""}`))));
    updatePlayhead(ctx.player?.currentTime?.());
  }

  function updatePlayhead(t) {
    if (!playhead) return;
    const x = xOfT && typeof t === "number" ? xOfT(t) : null;
    if (x == null) { playhead.setAttribute("visibility", "hidden"); return; }
    playhead.setAttribute("x1", x); playhead.setAttribute("x2", x); playhead.setAttribute("visibility", "visible");
  }

  return {
    id: "momentum",
    needs: ["momentum"],   // analyses/jobs.js keys; the shell waits for them
    title: "Momentum",
    mount(el, ctx) {
      root = hAttr("div.pv-view.pv-momentum-view"); el.append(root); render(ctx);
      let last = 0;
      offs.push(listen(ctx, "frame", (t) => { const now = performance.now(); if (now - last > 250) { last = now; updatePlayhead(t); } }));
    },
    unmount() { offs.forEach((f) => f()); offs = []; root?.remove(); root = null; playhead = null; },
  };
}

function tile(label, value, colour) {
  return hAttr("div.pv-tile", hAttr("div.pv-tile-label", colour ? hAttr("i.pv-dot.pv-dot-sq", { style: { background: colour } }) : null, label), hAttr("div.pv-tile-value", value));
}
