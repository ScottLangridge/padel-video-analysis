// Heatmaps view: where each player stood during play (from tracks), one court
// per player (small multiples on a shared scale). Modes: whole court, split by
// the end the team occupied, or mirrored so every sample is at the near end.
import { run } from "../analyses/index.js";
import { hAttr, s, clear } from "./kit/dom.js";
import { fmtNum, fmtStat } from "./kit/format.js";
import { playerLabel, playerColour, playerTag } from "./kit/labels.js";
import { tip } from "./kit/tooltip.js";
import { chips, section, empty } from "./kit/controls.js";
import { court, P, heatOpacity, heatLegend } from "./kit/court.js";

const MODES = [
  { id: "norm", label: "Mirrored to one end" },
  { id: "split", label: "Split by end" },
  { id: "all", label: "As filmed" },
];

export default function heatmapsView() {
  let root = null;
  const state = { players: null, mode: "norm" };

  function render(ctx) {
    const { match } = ctx;
    clear(root);
    const R = run(match, "heatmap");
    const Z = run(match, "zones");
    const M = run(match, "movement");
    if (R.error) { root.append(empty(`Heatmaps unavailable: ${R.error}`)); return; }
    const pids = Object.keys(R.players);
    state.players ??= new Set(pids);

    root.append(hAttr("div.pv-toolbar",
      chips("Players", pids.map((p) => ({ id: p, label: playerLabel(match, p), colour: playerColour(match, p) })), state.players,
        (v) => { state.players = v; render(ctx); }, { multi: true }),
      chips("Layout", MODES, state.mode, (v) => { state.mode = v; render(ctx); }),
    ));
    if (!R.available || pids.every((p) => !R.players[p])) {
      root.append(empty("No player tracks in this match, so there is nothing to map. Heatmaps need the tracks sidecar (tracks.json)."));
      return;
    }

    // maps to draw: [{pid, key, grid, label}]
    const maps = [];
    for (const p of pids) {
      if (!state.players.has(p)) continue;
      const d = R.players[p];
      if (state.mode === "split") {
        maps.push({ p, grid: d?.bySide.near, secs: d?.seconds.near, label: "team at near end" });
        maps.push({ p, grid: d?.bySide.far, secs: d?.seconds.far, label: "team at far end" });
      } else maps.push({ p, grid: d?.[state.mode], secs: d?.seconds.all, label: state.mode === "norm" ? "mirrored to near end" : "as filmed" });
    }
    let max = 0;
    for (const m of maps) for (const v of m.grid ?? []) if (v > max) max = v;
    max ||= 1;

    const grid = hAttr("div.pv-multiples.pv-multiples-court");
    for (const m of maps) {
      const { svg, layers } = court({ half: state.mode === "norm" ? "near" : "full", labels: true, title: `${playerLabel(match, m.p)} position heatmap, ${m.label}` });
      if (m.grid) {
        for (let i = 0; i < R.ny; i++) for (let j = 0; j < R.nx; j++) {
          const v = m.grid[i * R.nx + j];
          if (!v) continue;
          const x = R.x0 + j * R.cell, y = R.y0 + (i + 1) * R.cell;
          const [sx, sy] = P(x, y);
          const r = s("rect", { x: sx, y: sy, width: R.cell, height: R.cell, class: "pv-heat", "fill-opacity": heatOpacity(v / max) });
          tip(r, [`${playerLabel(match, m.p)}`, `${v.toFixed(1)} s in this ${R.cell} m cell`, `x ${x.toFixed(1)} m, ${Math.abs(y - R.cell / 2).toFixed(1)} m from net`]);
          layers.under.append(r);
        }
        const avg = M?.players?.[m.p]?.avgNear;
        if (state.mode === "norm" && avg) {
          const [ax, ay] = P(...avg);
          const g = s("g", { class: "pv-avgpos" }, s("circle", { cx: ax, cy: ay, r: 0.32, fill: playerColour(match, m.p) }));
          tip(g, [`${playerLabel(match, m.p)}: average position`, `${fmtStat(M.players[m.p].depth, "m1")} from the net`]);
          layers.over.append(g);
        }
      }
      const z = Z?.players?.[m.p]?.share;
      const zoneLine = z && state.mode !== "split"
        ? hAttr("div.pv-zone-strip", (Z.zones ?? []).map((zz) => hAttr("span", `${zz.label} ${fmtNum(z[zz.id]?.v, "pct")}`)))
        : null;
      grid.append(hAttr("div.pv-card",
        hAttr("div.pv-card-title", playerTag(match, m.p), hAttr("span.pv-muted", ` ${m.label} · ${fmtNum(m.secs, "s")} tracked`)),
        m.grid ? svg : empty("No tracked samples"), zoneLine));
    }
    root.append(section("Position heatmaps",
      hAttr("p.pv-note", `Seconds per ${R.cell} m cell during play, same scale on every court. ${state.mode === "norm" ? "Far-end samples are rotated to the near end so both ends read the same way (net at the top); the dot is the average position." : ""}`),
      heatLegend(max.toFixed(1), "s / cell"), grid));
  }

  return {
    id: "heatmaps",
    needs: ["heatmap", "zones", "movement"],   // analyses/jobs.js keys; the shell waits for them
    title: "Heatmaps",
    mount(el, ctx) { root = hAttr("div.pv-view.pv-heatmaps"); el.append(root); render(ctx); },
    unmount() { root?.remove(); root = null; },
  };
}
