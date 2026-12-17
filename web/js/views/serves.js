// Serves view: every serve on one court (contact -> bounce), rotated so the
// server is always at the near end; 1-sigma spread ellipses per server and box;
// a bounce-density map per server; consistency and summary tables.
import { run } from "../analyses/index.js";
import { COURT } from "../config.js";
import { hAttr, s, clear } from "./kit/dom.js";
import { fmtStat, fmtNum, fracText, fmtTime } from "./kit/format.js";
import { playerName, playerColour, playerTag, teamColour } from "./kit/labels.js";
import { tip } from "./kit/tooltip.js";
import { play, playable } from "./kit/play.js";
import { chips, section, empty, legend } from "./kit/controls.js";
import { court, P, markerSwatch, marker, heatOpacity, heatLegend } from "./kit/court.js";
import { listen } from "./kit/lifecycle.js";
import { teamColumns } from "../analyses/lineups.js";
import { sliceKey } from "../analyses/jobs.js";
import { grabFrame, cropRect } from "./framegrab.js";

const GALLERY_PAGE = 48;

const isNum = (x) => typeof x === "number" && Number.isFinite(x);

export default function servesView() {
  let root = null;
  const state = { servers: null, box: "both", attempt: "all", faults: true, ellipses: true, gallery: GALLERY_PAGE };
  let observer = null, offSource = null;

  function render(ctx) {
    const { match } = ctx;
    clear(root);
    const R = run(match, "serves");
    if (R.error) { root.append(empty(`Serve stats unavailable: ${R.error}`)); return; }
    const pids = Object.keys(R.players);
    state.servers ??= new Set(pids);

    root.append(hAttr("div.pv-toolbar",
      chips("Server", pids.map((p) => ({ id: p, label: playerName(match, p), colour: playerColour(match, p) })), state.servers,
        (v) => { state.servers = v; render(ctx); }, { multi: true }),
      chips("Box", [{ id: "both", label: "Both" }, ...R.boxes.map((b) => ({ id: b.id, label: b.label }))], state.box,
        (v) => { state.box = v; render(ctx); }),
      chips("Serve", [{ id: "all", label: "All" }, { id: "1", label: "1st serves" }, { id: "2", label: "2nd serves" }], state.attempt,
        (v) => { state.attempt = v; state.gallery = GALLERY_PAGE; render(ctx); }),
      hAttr("label.pv-check", hAttr("input", { type: "checkbox", checked: state.faults || null, on: { change: (e) => { state.faults = e.target.checked; render(ctx); } } }), "Show faults"),
      hAttr("label.pv-check", hAttr("input", { type: "checkbox", checked: state.ellipses || null, on: { change: (e) => { state.ellipses = e.target.checked; render(ctx); } } }), "Spread ellipses"),
    ));

    const shown = R.serves.filter((v) => state.servers.has(v.server) && !v.let
      && (state.box === "both" || v.box === state.box) && (state.attempt === "all" || String(v.attempt) === state.attempt)
      && (state.faults || !v.fault));
    const playAll = hAttr("button.pv-btn", { type: "button", disabled: !shown.some((v) => v.clip) || null, dataset: { playAll: "" },
      title: "Play these serves one after another in the Viewer (the filters above choose them)" }, `▶ Play all ${shown.length} serve${shown.length === 1 ? "" : "s"}`);
    playAll.addEventListener("click", () => play(ctx, [...shown].sort((a, b) => a.t - b.t).map((v) => v.clip).filter(Boolean), serveLabel(match, state, shown)));
    root.lastChild.append(playAll);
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
    const mainCard = hAttr("div.pv-court-card",
      svg,
      legend([
        ...pids.filter((p) => state.servers.has(p)).map((p) => ({ colour: playerColour(match, p), label: playerName(match, p) })),
        { svg: markerSwatch("circle", "pv-o-neutral"), label: "In" }, { svg: markerSwatch("cross", "pv-o-neutral"), label: "Fault" },
      ]),
      hAttr("p.pv-note", `${drawable.length} serves drawn${noBounce ? `, ${noBounce} without a known bounce position` : ""}. Click a serve to play it. Ellipses: 1 standard deviation of each server's landed serves per box.`));

    // --- density per server (far half)
    const dens = hAttr("div.pv-multiples.pv-multiples-court");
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
      dens.append(hAttr("div.pv-card", hAttr("div.pv-card-title", playerTag(match, p), hAttr("span.pv-muted", ` ${pts.length} bounces`)), pts.length ? c : empty("No serve bounces")));
    }

    root.append(hAttr("div.pv-split", section("All serves", mainCard), section("Bounce density per server",
      hAttr("p.pv-note", "Relative density of bounce positions (kernel smoothed), target half only."), heatLegend("high", "density"), dens)));

    root.append(gallery(ctx, shown));

    // --- consistency table
    const ct = hAttr("table.pv-table");
    ct.append(hAttr("thead", hAttr("tr", ["Server", "Box", "Serves", "In", "T", "Body", "Wide", "Deep", "Spread"].map((c, i) => hAttr(i > 1 ? "th.pv-num" : "th", { scope: "col" }, c)))));
    const cb = hAttr("tbody");
    for (const p of pids) {
      if (!state.servers.has(p)) continue;
      for (const b of R.boxes) {
        if (state.box !== "both" && state.box !== b.id) continue;
        const c = R.players[p].boxes[b.id];
        const pc = (st, what) => playable(hAttr("td.pv-num", fmtStat(st, "pct"), hAttr("span.pv-frac", fracText(st) ? ` ${fracText(st)}` : "")), ctx, st?.clips, `${playerName(match, p)} ${b.label}: ${what}`);
        cb.append(hAttr("tr", hAttr("th", { scope: "row" }, playerTag(match, p)), hAttr("td", b.label), hAttr("td.pv-num", fmtStat(c.n, "int")),
          pc(c.in, "in"), pc(c.directions.T, "T"), pc(c.directions.body, "body"), pc(c.directions.wide, "wide"), pc(c.deep, "deep"),
          hAttr("td.pv-num", { title: "RMS distance of landed serves from their mean" }, fmtStat(c.spread, "m1"))));
      }
    }
    ct.append(cb);
    root.append(section("Placement consistency",
      hAttr("p.pv-note", `T / body / wide by distance of the bounce from the centre line (T < ${fmtNum(th.tMax, "num1")} m, wide ≥ ${fmtNum(th.wideMin, "num1")} m; faint lines on the court; thresholds in analyses/settings.js). Deep = past ${Math.round((th.deepFrac ?? 0.5) * 100)}% of the box length. Spread = RMS distance from the average landing spot (lower = more consistent). Percentages are of landed serves.`),
      hAttr("div.pv-table-wrap", ct)));

    // --- summary table
    const st = hAttr("table.pv-table");
    const cols = [["serves", "Serves", "int"], ["firstIn", "1st in", "pct"], ["secondIn", "2nd in", "pct"], ["faults", "Faults", "int"],
                  ["doubleFaults", "Double faults", "int"], ["aces", "Serve winners", "int"], ["pointsWon", "Points won", "pct"],
                  ["firstPointsWon", "Won on 1st", "pct"], ["secondPointsWon", "Won on 2nd", "pct"]];
    st.append(hAttr("thead", hAttr("tr", hAttr("th", { scope: "col" }, "Server"), cols.map(([, l]) => hAttr("th.pv-num", { scope: "col" }, l)))));
    const sb = hAttr("tbody");
    const rowFor = (label, rec, name) => hAttr("tr", hAttr("th", { scope: "row" }, label),
      cols.map(([k, l, f]) => playable(hAttr("td.pv-num", fmtStat(rec?.[k], f), f === "pct" && fracText(rec?.[k]) ? hAttr("span.pv-frac", ` ${fracText(rec[k])}`) : null), ctx, rec?.[k]?.clips, `${name}: ${l}`)));
    for (const p of pids) sb.append(rowFor(playerTag(match, p), R.players[p], playerName(match, p)));
    // Team rows: per team, or per partnership and line-up when partners rotate (lineups.js).
    for (const c of teamColumns(match)) {
      const res = c.slice === match ? R : run(c.slice, "serves");
      const name = c.lineup && teamColumns(match).length > 2 ? `${c.label} (${c.sub})` : c.label;
      sb.append(rowFor(hAttr("span.pv-ptag", hAttr("i.pv-dot.pv-dot-sq", { style: { background: teamColour(c.team) } }), name), res?.teams?.[c.team], name));
    }
    st.append(sb);
    root.append(section("Serve summary", hAttr("div.pv-table-wrap", st)));
  }

  /** One card per shown serve: a frame at the contact (lazy, cached), else a mini court; click plays it. */
  function gallery(ctx, shown) {
    const { match } = ctx;
    observer?.disconnect();
    const list = [...shown].sort((a, b) => a.t - b.t);
    const vs = ctx.player?.videoSource?.();
    const src = match.video?.source?.width && match.video?.source?.height ? [match.video.source.width, match.video.source.height] : [1920, 1080];
    observer = typeof IntersectionObserver !== "undefined" && vs ? new IntersectionObserver((entries) => {
      for (const e of entries) {
        if (!e.isIntersecting) continue;
        observer.unobserve(e.target);
        const { t, px, alt } = e.target.dataset.grab ? JSON.parse(e.target.dataset.grab) : {};
        grabFrame(vs.url, t - (vs.offset ?? 0), { crop: cropRect(px, src), src, w: 192 }).then((url) => {
          if (!url || !e.target.isConnected) { e.target.classList.add("failed"); return; }
          const img = hAttr("img.pv-thumb-img", { src: url, alt, width: 192, height: 108 });
          e.target.replaceChildren(img);
          e.target.classList.add("loaded");
        });
      }
    }, { rootMargin: "200px" }) : null;
    const grid = hAttr("div.pv-thumbs");
    for (const v of list.slice(0, state.gallery)) {
      const shot = match.index?.shots?.get?.(v.shot_id);
      const alt = `${playerName(match, v.server)} serve ${v.attempt}, rally ${v.rally_index ?? "?"}`;
      const frame = hAttr("div.pv-thumb-frame", miniCourt(match, v));
      if (observer && isNum(v.t)) {
        frame.dataset.grab = JSON.stringify({ t: v.t, px: shot?.contact_px ?? null, alt });
        observer.observe(frame);
      }
      const card = hAttr(`button.pv-thumb${v.fault ? ".fault" : ""}`, { type: "button", title: `${alt}: click to play`, "aria-label": `Play ${alt}` },
        frame,
        hAttr("span.pv-thumb-cap", hAttr("i.pv-dot", { style: { background: playerColour(match, v.server) } }),
          `R${v.rally_index ?? "?"} · ${v.attempt === 2 ? "2nd" : "1st"} · ${v.fault ? "fault" : v.direction ?? "in"}`));
      card.addEventListener("click", () => play(ctx, [v.clip], alt));
      grid.append(card);
    }
    const more = list.length > state.gallery ? hAttr("button.pv-btn.pv-btn-sm", { type: "button" }, `Show ${Math.min(GALLERY_PAGE, list.length - state.gallery)} more (${list.length - state.gallery} not shown)`) : null;
    more?.addEventListener("click", () => { state.gallery += GALLERY_PAGE; render(ctx); });
    return section("Serve gallery",
      hAttr("p.pv-note", vs ? "A frame at each serve's contact, cropped around the server (grabbed from the video as the cards scroll into view, kept for this session). Click a card to play the serve."
        : "No video loaded, so each card shows the serve on a mini court instead of a frame. Click a card to play the serve."),
      list.length ? grid : empty("No serves match the filters."), more);
  }

  return {
    id: "serves",
    // analyses/jobs.js keys (the match and each line-up slice); the shell waits for them
    needs: (match) => [...new Set(["serves", ...teamColumns(match).map((c) => sliceKey(match, "serves", c.slice))])],
    title: "Serves",
    mount(el, ctx) {
      root = hAttr("div.pv-view.pv-serves"); el.append(root); render(ctx);
      // The proxy loads after the views mount: once it does, draw the gallery again with frames.
      let had = !!ctx.player?.videoSource?.();
      offSource = listen(ctx, "source", () => { const has = !!ctx.player?.videoSource?.(); if (has !== had && root) { had = has; render(ctx); } });
    },
    unmount() { offSource?.(); offSource = null; observer?.disconnect(); observer = null; root?.remove(); root = null; },
  };
}

/** Banner label of "Play all": who, which serves, which box. */
function serveLabel(match, state, shown) {
  const who = [...new Set(shown.map((v) => v.server))].map((p) => playerName(match, p)).join(", ");
  const which = state.attempt === "1" ? "1st serves" : state.attempt === "2" ? "2nd serves" : "serves";
  return `${who}: ${which}${state.box !== "both" ? ` (${state.box} box)` : ""}`;
}

/** A small top-down court with the serve, rotated so the server is at the bottom. */
function miniCourt(match, v) {
  const { svg, layers } = court({ zones: false, labels: false, title: "Serve on a court", className: "pv-thumb-court" });
  const col = playerColour(match, v.server);
  if (v.norm?.contact && v.norm?.bounce) {
    const [cx, cy] = P(...v.norm.contact), [bx, by] = P(...v.norm.bounce);
    layers.data.append(s("line", { x1: cx, y1: cy, x2: bx, y2: by, stroke: col, class: "pv-traj" }));
  }
  if (v.norm?.bounce) { const [bx, by] = P(...v.norm.bounce); layers.data.append(marker(v.fault ? "cross" : "circle", bx, by, 0.35, { fill: col, stroke: col, class: "pv-mark" })); }
  if (v.norm?.contact) { const [cx, cy] = P(...v.norm.contact); layers.data.append(s("circle", { cx, cy, r: 0.3, fill: col })); }
  return svg;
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
