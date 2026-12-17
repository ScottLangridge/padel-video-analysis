// Stats view: the player comparison table, then one small chart per metric
// (four bars, one per player). Every number backed by clips is clickable and
// plays those clips (rallies or shots) through the shell player.
import { run } from "../analyses/index.js";
import {
  h, s, clear, fmtStat, fracText, playerName, playerColour, playerTag, teamTag, playable, chips, section, empty,
  tip, NA, legend, play,
} from "./common.js";

const isNum = (x) => typeof x === "number" && Number.isFinite(x);

export default function statsView() {
  let root = null;
  const state = { group: "all", hideEmpty: true };

  function render(ctx) {
    const { match } = ctx;
    clear(root);
    const cmp = run(match, "comparison");
    const hits = run(match, "hits");
    if (cmp.error) { root.append(empty(`Stats unavailable: ${cmp.error}`)); return; }
    const pids = cmp.players;

    const rowsAll = cmp.rows.filter((r) => !state.hideEmpty ||
      [...Object.values(r.players), ...Object.values(r.teams)].some((st) => isNum(st?.v)));
    const groups = [...new Set(rowsAll.map((r) => r.group))];
    if (state.group !== "all" && !groups.includes(state.group)) state.group = "all";
    const rows = rowsAll.filter((r) => state.group === "all" || r.group === state.group);

    root.append(h("div.pv-toolbar",
      chips("Show", [{ id: "all", label: "All" }, ...groups.map((g) => ({ id: g, label: g }))], state.group,
        (v) => { state.group = v; render(ctx); }),
      h("label.pv-check", h("input", { type: "checkbox", checked: state.hideEmpty || null,
        on: { change: (e) => { state.hideEmpty = e.target.checked; render(ctx); } } }), "Hide rows with no data"),
    ));

    // --- comparison table
    const table = h("table.pv-table.pv-compare");
    table.append(h("thead", h("tr",
      h("th", { scope: "col" }, "Metric"),
      pids.map((p) => h("th.pv-num", { scope: "col" }, playerTag(match, p))),
      ["A", "B"].map((t) => h("th.pv-num.pv-team-col", { scope: "col" }, teamTag(match, t))),
    )));
    const tb = h("tbody");
    let lastGroup = null;
    for (const r of rows) {
      if (r.group !== lastGroup) {
        tb.append(h("tr.pv-group-row", h("th", { colspan: pids.length + 3, scope: "colgroup" }, r.group)));
        lastGroup = r.group;
      }
      const tr = h("tr", h("th.pv-metric", { scope: "row" }, r.label,
        r.better ? h("span.pv-better", { title: r.better === "high" ? "Higher is better" : "Lower is better" }, r.better === "high" ? " (higher is better)" : " (lower is better)") : null));
      for (const p of pids) tr.append(cell(ctx, r, r.players[p], r.best.includes(p), `${playerName(match, p)}: ${r.label}`));
      for (const t of ["A", "B"]) tr.append(cell(ctx, r, r.teams[t], r.bestTeam.includes(t), `${match.teams?.[t]?.name ?? `Team ${t}`}: ${r.label}`, true));
      tb.append(tr);
    }
    table.append(tb);
    root.append(section("Player comparison",
      h("p.pv-note", "Best player value marked with ", h("span.pv-best-mark", "▲"), " where higher or lower is clearly better. Underlined numbers play their clips. n/a = not in the data (e.g. no tracks)."),
      h("div.pv-table-wrap", table)));

    // --- shot mix (players x shot types)
    if (!hits.error && hits.types.length) {
      const t = h("table.pv-table.pv-shotmix");
      t.append(h("thead", h("tr", h("th", { scope: "col" }, "Player"), hits.types.map((ty) => h("th.pv-num", { scope: "col" }, ty)), h("th.pv-num", { scope: "col" }, "Total"))));
      const body = h("tbody");
      for (const p of pids) {
        const pr = hits.players[p];
        body.append(h("tr", h("th", { scope: "row" }, playerTag(match, p)),
          hits.types.map((ty) => playable(h("td.pv-num", fmtStat(pr?.byType?.[ty], "int")), ctx, pr?.byType?.[ty]?.clips, `${playerName(match, p)}: ${ty}`)),
          playable(h("td.pv-num.pv-strong", fmtStat(pr?.hits, "int")), ctx, pr?.hits?.clips, `${playerName(match, p)}: all hits`)));
      }
      t.append(body);
      root.append(section("Shot mix", h("div.pv-table-wrap", t)));
    }

    // --- small multiples: one card per metric with player values
    const grid = h("div.pv-multiples");
    for (const r of rows) {
      const vals = pids.map((p) => ({ p, st: r.players[p] })).filter((x) => isNum(x.st?.v));
      if (vals.length < 2) continue;
      grid.append(miniBars(ctx, r, pids));
    }
    if (grid.childElementCount) {
      root.append(section("Per metric",
        legend(pids.map((p) => ({ colour: playerColour(match, p), label: playerName(match, p) }))),
        grid));
    }
  }

  return {
    id: "stats",
    title: "Stats",
    mount(el, ctx) { root = h("div.pv-view.pv-stats"); el.append(root); render(ctx); },
    unmount() { root?.remove(); root = null; },
  };
}

function cell(ctx, row, st, best, label, team = false) {
  const td = h(`td.pv-num${team ? ".pv-team-col" : ""}${best ? ".pv-best" : ""}`);
  const v = h("span.pv-val", fmtStat(st, row.fmt));
  if (best) td.append(h("span.pv-best-mark", { "aria-label": "best" }, "▲ "));
  td.append(v);
  const frac = row.fmt === "pct" ? fracText(st) : "";
  if (frac) td.append(h("span.pv-frac", ` ${frac}`));
  playable(v, ctx, st?.clips, label);
  return td;
}

/** One metric: four horizontal bars on a shared zero baseline. */
function miniBars(ctx, row, pids) {
  const { match } = ctx;
  const vals = pids.map((p) => row.players[p]?.v).filter(isNum);
  const lo = Math.min(0, ...vals), hiRaw = Math.max(0, ...vals);
  const hi = row.fmt === "pct" ? Math.max(hiRaw, 1e-9) : hiRaw || 1;
  const W = 220, rowH = 22, labelW = 64, valW = 52, plotW = W - labelW - valW;
  const H = pids.length * rowH + 4;
  const x = (v) => labelW + ((v - lo) / (hi - lo || 1)) * plotW;
  const svgEl = s("svg", { viewBox: `0 0 ${W} ${H}`, class: "pv-minibars", role: "img", "aria-label": row.label });
  svgEl.append(s("line", { x1: x(0), x2: x(0), y1: 0, y2: H, class: "pv-axis" }));
  pids.forEach((p, i) => {
    const st = row.players[p];
    const y = i * rowH + 4;
    svgEl.append(s("text", { x: labelW - 6, y: y + 12, class: "pv-axis-text", "text-anchor": "end" }, playerName(match, p).slice(0, 10)));
    const g = s("g", { class: "pv-bar-g" });
    // hit target spans the full row
    g.append(s("rect", { x: 0, y: y - 2, width: W, height: rowH, class: "pv-hit" }));
    if (isNum(st?.v)) {
      const x0 = x(Math.min(0, st.v)), x1 = x(Math.max(0, st.v));
      g.append(s("rect", { x: x0, y: y + 3, width: Math.max(1.5, x1 - x0), height: 12, rx: 3, fill: playerColour(match, p), class: `pv-bar${row.best.includes(p) ? " best" : ""}` }));
    }
    g.append(s("text", { x: W - 2, y: y + 12, class: `pv-bar-val${row.best.includes(p) ? " best" : ""}`, "text-anchor": "end" },
      isNum(st?.v) ? fmtStat(st, row.fmt) : NA));
    tip(g, [`${playerName(match, p)}`, `${row.label}: ${fmtStat(st, row.fmt)}${fracText(st) ? ` (${fracText(st)})` : ""}`,
            st?.clips?.length ? `Click to play ${st.clips.length} clip${st.clips.length === 1 ? "" : "s"}` : ""].filter(Boolean));
    if (st?.clips?.length) {
      g.classList.add("pv-play");
      g.addEventListener("click", () => play(ctx, st.clips, `${playerName(match, p)}: ${row.label}`));
    }
    svgEl.append(g);
  });
  return h("div.pv-card", h("div.pv-card-title", row.label), svgEl);
}
