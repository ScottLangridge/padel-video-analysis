// Serves view: every serve on one court (contact -> bounce), rotated so the
// server is always at the near end; 1-sigma spread ellipses per server and box;
// a bounce-density map per server; consistency and summary tables.
import { run } from "../analyses/index.js";
import { COURT } from "../config.js";
import {
  h, s, clear, court, P, chips, section, empty, tip, play, playable, playerName, playerColour, playerTag, teamColour,
  fmtStat, fmtNum, fracText, fmtTime, legend, markerSwatch, marker, heatOpacity, heatLegend,
} from "./common.js";
import { teamColumns } from "../analyses/lineups.js";
import { sliceKey } from "../analyses/jobs.js";

const isNum = (x) => typeof x === "number" && Number.isFinite(x);

export default function servesView() {
  let root = null;
  const state = { servers: null, box: "both", faults: true, ellipses: true };

  function render(ctx) {
    const { match } = ctx;
    clear(root);
    const R = run(match, "serves");
    if (R.error) { root.append(empty(`Serve stats unavailable: ${R.error}`)); return; }
    const pids = Object.keys(R.players);
    state.servers ??= new Set(pids);

    root.append(h("div.pv-toolbar",
      chips("Server", pids.map((p) => ({ id: p, label: playerName(match, p), colour: playerColour(match, p) })), state.servers,
        (v) => { state.servers = v; render(ctx); }, { multi: true }),
      chips("Box", [{ id: "both", label: "Both" }, ...R.boxes.map((b) => ({ id: b.id, label: b.label }))], state.box,
        (v) => { state.box = v; render(ctx); }),
      h("label.pv-check", h("input", { type: "checkbox", checked: state.faults || null, on: { change: (e) => { state.faults = e.target.checked; render(ctx); } } }), "Show faults"),
      h("label.pv-check", h("input", { type: "checkbox", checked: state.ellipses || null, on: { change: (e) => { state.ellipses = e.target.checked; render(ctx); } } }), "Spread ellipses"),
    ));

    const shown = R.serves.filter((v) => state.servers.has(v.server) && !v.let
      && (state.box === "both" || v.box === state.box) && (state.faults || !v.fault));
    const drawable = shown.filter((v) => v.norm.bounce);

    // --- main court
    const { svg, layers } = court({ title: "Serves, rotated so the server is at the near end" });
    for (const v of drawable) {
      const col = playerColour(match, v.server);
      const [bx, by] = P(...v.norm.bounce);
      const g = s("g", { class: `pv-serve${v.fault ? " fault" : ""}` });
      if (v.norm.contact) {
        const [cx, cy] = P(...v.norm.contact);
        g.append(s("line", { x1: cx, y1: cy, x2: bx, y2: by, stroke: col, class: "pv-traj" }));
      }
      g.append(marker(v.fault ? "cross" : "circle", bx, by, 0.15, { fill: col, stroke: col, class: "pv-mark" }));
      g.append(s("circle", { cx: bx, cy: by, r: 0.45, class: "pv-hit" }));
      tip(g, [`${playerName(match, v.server)}: serve ${v.attempt}${v.fault ? " (fault)" : ""}`,
              `Rally ${v.rally_index ?? "?"} at ${fmtTime(v.t)}`,
              `${v.box === "deuce" ? "Right box" : v.box === "ad" ? "Left box" : "Box ?"} · ${v.direction ?? "?"} · ${v.depth ?? "?"}`,
              "Click to play"]);
      g.addEventListener("click", () => play(ctx, [v.clip], `${playerName(match, v.server)} serve`));
      layers.data.append(g);
    }
    if (state.ellipses) {
      for (const p of pids) {
        if (!state.servers.has(p)) continue;
        for (const b of R.boxes) {
          if (state.box !== "both" && state.box !== b.id) continue;
          const e = R.players[p].boxes[b.id]?.ellipse;
          if (!e) continue;
          const [cx, cy] = P(e.cx, e.cy);
          layers.under.append(s("ellipse", { cx, cy, rx: e.rx, ry: e.ry, transform: `rotate(${(-e.angle * 180) / Math.PI} ${cx} ${cy})`,
                                             stroke: playerColour(match, p), class: "pv-ellipse" }));
        }
      }
    }
    // T / body / wide guides in the target (far) service boxes
    const th = R.thresholds ?? {};
    for (const xv of [th.tMax, th.wideMin]) {
      if (!isNum(xv)) continue;
      for (const sx of [-1, 1]) layers.under.append(s("line", { x1: sx * xv, x2: sx * xv, y1: 0, y2: -COURT.serviceLine, class: "pv-guide" }));
    }
    const noBounce = shown.length - drawable.length;
    const mainCard = h("div.pv-court-card",
      svg,
      legend([
        ...pids.filter((p) => state.servers.has(p)).map((p) => ({ colour: playerColour(match, p), label: playerName(match, p) })),
        { svg: markerSwatch("circle", "pv-o-neutral"), label: "In" }, { svg: markerSwatch("cross", "pv-o-neutral"), label: "Fault" },
      ]),
      h("p.pv-note", `${drawable.length} serves drawn${noBounce ? `, ${noBounce} without a known bounce position` : ""}. Click a serve to play it. Ellipses: 1 standard deviation of each server's landed serves per box.`));

    // --- density per server (far half)
    const dens = h("div.pv-multiples.pv-multiples-court");
    for (const p of pids) {
      if (!state.servers.has(p)) continue;
      const pts = R.serves.filter((v) => v.server === p && v.norm.bounce && !v.let && (state.box === "both" || v.box === state.box)).map((v) => v.norm.bounce);
      const { svg: c, layers: L } = court({ half: "far", labels: false, title: `Serve bounces of ${playerName(match, p)}` });
      if (pts.length) {
        const grid = density(pts, 0.25, 0.6);
        for (const cellv of grid.cells) {
          const [x, y] = P(cellv.x, cellv.y + grid.step);
          L.under.append(s("rect", { x, y, width: grid.step, height: grid.step, class: "pv-heat", "fill-opacity": heatOpacity(cellv.v / grid.max) }));
        }
        for (const [x0, y0] of pts) { const [x, y] = P(x0, y0); L.data.append(s("circle", { cx: x, cy: y, r: 0.12, class: "pv-dotmark" })); }
      }
      dens.append(h("div.pv-card", h("div.pv-card-title", playerTag(match, p), h("span.pv-muted", ` ${pts.length} bounces`)), pts.length ? c : empty("No serve bounces")));
    }

    root.append(h("div.pv-split", section("All serves", mainCard), section("Bounce density per server",
      h("p.pv-note", "Relative density of bounce positions (kernel smoothed), target half only."), heatLegend("high", "density"), dens)));

    // --- consistency table
    const ct = h("table.pv-table");
    ct.append(h("thead", h("tr", ["Server", "Box", "Serves", "In", "T", "Body", "Wide", "Deep", "Spread"].map((c, i) => h(i > 1 ? "th.pv-num" : "th", { scope: "col" }, c)))));
    const cb = h("tbody");
    for (const p of pids) {
      if (!state.servers.has(p)) continue;
      for (const b of R.boxes) {
        if (state.box !== "both" && state.box !== b.id) continue;
        const c = R.players[p].boxes[b.id];
        const pc = (st, what) => playable(h("td.pv-num", fmtStat(st, "pct"), h("span.pv-frac", fracText(st) ? ` ${fracText(st)}` : "")), ctx, st?.clips, `${playerName(match, p)} ${b.label}: ${what}`);
        cb.append(h("tr", h("th", { scope: "row" }, playerTag(match, p)), h("td", b.label), h("td.pv-num", fmtStat(c.n, "int")),
          pc(c.in, "in"), pc(c.directions.T, "T"), pc(c.directions.body, "body"), pc(c.directions.wide, "wide"), pc(c.deep, "deep"),
          h("td.pv-num", { title: "RMS distance of landed serves from their mean" }, fmtStat(c.spread, "m1"))));
      }
    }
    ct.append(cb);
    root.append(section("Placement consistency",
      h("p.pv-note", `T / body / wide by distance of the bounce from the centre line (T < ${fmtNum(th.tMax, "num1")} m, wide ≥ ${fmtNum(th.wideMin, "num1")} m; faint lines on the court; thresholds in analyses/settings.js). Deep = past ${Math.round((th.deepFrac ?? 0.5) * 100)}% of the box length. Spread = RMS distance from the average landing spot (lower = more consistent). Percentages are of landed serves.`),
      h("div.pv-table-wrap", ct)));

    // --- summary table
    const st = h("table.pv-table");
    const cols = [["serves", "Serves", "int"], ["firstIn", "1st in", "pct"], ["secondIn", "2nd in", "pct"], ["faults", "Faults", "int"],
                  ["doubleFaults", "Double faults", "int"], ["aces", "Serve winners", "int"], ["pointsWon", "Points won", "pct"],
                  ["firstPointsWon", "Won on 1st", "pct"], ["secondPointsWon", "Won on 2nd", "pct"]];
    st.append(h("thead", h("tr", h("th", { scope: "col" }, "Server"), cols.map(([, l]) => h("th.pv-num", { scope: "col" }, l)))));
    const sb = h("tbody");
    const rowFor = (label, rec, name) => h("tr", h("th", { scope: "row" }, label),
      cols.map(([k, l, f]) => playable(h("td.pv-num", fmtStat(rec?.[k], f), f === "pct" && fracText(rec?.[k]) ? h("span.pv-frac", ` ${fracText(rec[k])}`) : null), ctx, rec?.[k]?.clips, `${name}: ${l}`)));
    for (const p of pids) sb.append(rowFor(playerTag(match, p), R.players[p], playerName(match, p)));
    // Team rows: per team, or per partnership and line-up when partners rotate (lineups.js).
    for (const c of teamColumns(match)) {
      const res = c.slice === match ? R : run(c.slice, "serves");
      const name = c.lineup && teamColumns(match).length > 2 ? `${c.label} (${c.sub})` : c.label;
      sb.append(rowFor(h("span.pv-ptag", h("i.pv-dot.pv-dot-sq", { style: { background: teamColour(c.team) } }), name), res?.teams?.[c.team], name));
    }
    st.append(sb);
    root.append(section("Serve summary", h("div.pv-table-wrap", st)));
  }

  return {
    id: "serves",
    // analyses/jobs.js keys (the match and each line-up slice); the shell waits for them
    needs: (match) => [...new Set(["serves", ...teamColumns(match).map((c) => sliceKey(match, "serves", c.slice))])],
    title: "Serves",
    mount(el, ctx) { root = h("div.pv-view.pv-serves"); el.append(root); render(ctx); },
    unmount() { root?.remove(); root = null; },
  };
}

/** Gaussian kernel density on a grid over the far half: {cells: [{x, y, v}], step, max}. */
function density(pts, step, sigma) {
  const cells = [];
  let max = 0;
  const hw = COURT.halfWidth, hl = COURT.halfLength;
  for (let y = 0; y < hl; y += step) {
    for (let x = -hw; x < hw; x += step) {
      const cx = x + step / 2, cy = y + step / 2;
      let v = 0;
      for (const [px, py] of pts) v += Math.exp(-((px - cx) ** 2 + (py - cy) ** 2) / (2 * sigma * sigma));
      if (v > 1e-3) { cells.push({ x, y, v }); if (v > max) max = v; }
    }
  }
  return { cells, step, max: max || 1 };
}
