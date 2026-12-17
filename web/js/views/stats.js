// Stats view: the partnerships (points won per pairing), the player comparison table
// (team columns per partnership when partners rotate), the shot mix, then one small chart
// per metric (four bars, one per player). Every number backed by clips is clickable and
// plays those clips (rallies or shots) through the shell player.
import { run } from "../analyses/index.js";
import { MARK } from "../analyses/comparison.js";
import { setsLabel } from "../analyses/lineups.js";
import { hAttr, s, clear } from "./kit/dom.js";
import { fmtStat, fracText, NA } from "./kit/format.js";
import { playerName, playerColour, playerTag, teamName, teamColour } from "./kit/labels.js";
import { tip } from "./kit/tooltip.js";
import { playable, play } from "./kit/play.js";
import { chips, section, empty, legend, exportBar } from "./kit/controls.js";
import { withUncertainty } from "./kit/uncertainty.js";

const isNum = (x) => typeof x === "number" && Number.isFinite(x);

export default function statsView() {
  let root = null;
  const state = { group: "all", hideEmpty: true };

  function render(ctx) {
    const { match } = ctx;
    clear(root);
    const cmp = run(match, "comparison");
    const hits = run(match, "hits");
    const pships = run(match, "partnerships");
    if (cmp.error) { root.append(empty(`Stats unavailable: ${cmp.error}`)); return; }
    const pids = cmp.players;
    const tcols = cmp.teamCols ?? [{ id: "A", team: "A", label: teamName(match, "A") }, { id: "B", team: "B", label: teamName(match, "B") }];
    const ncols = pids.length + tcols.length + 1;

    const rowsAll = cmp.rows.filter((r) => !state.hideEmpty ||
      [...Object.values(r.players), ...Object.values(r.teams)].some((st) => isNum(st?.v)));
    const groups = [...new Set(rowsAll.map((r) => r.group))];
    if (state.group !== "all" && !groups.includes(state.group)) state.group = "all";
    const rows = rowsAll.filter((r) => state.group === "all" || r.group === state.group);

    if (!pships.error && pships.pairs.length) root.append(partnershipsSection(ctx, pships));
    root.append(hAttr("div.pv-toolbar",
      chips("Show", [{ id: "all", label: "All" }, ...groups.map((g) => ({ id: g, label: g }))], state.group,
        (v) => { state.group = v; render(ctx); }),
      hAttr("label.pv-check", hAttr("input", { type: "checkbox", checked: state.hideEmpty || null,
        on: { change: (e) => { state.hideEmpty = e.target.checked; render(ctx); } } }), "Hide rows with no data"),
      exportBar(ctx, ["stats", "rallies", "shots"], { comparison: cmp }),
    ));


    // --- comparison table
    const table = hAttr("table.pv-table.pv-compare");
    // Team columns: one per team, or one per partnership and line-up when partners rotate,
    // grouped under a line-up header so "who played with whom, when" stays visible.
    const lineupGroups = [];
    for (const c of tcols) {
      const g = lineupGroups[lineupGroups.length - 1];
      if (g && g.sub === c.sub) g.n++; else lineupGroups.push({ sub: c.sub, n: 1 });
    }
    const rotating = tcols.length > 2;
    table.append(hAttr("thead",
      rotating ? hAttr("tr.pv-col-groups", hAttr("th", { colspan: pids.length + 1 }),
        lineupGroups.map((g) => hAttr("th.pv-team-col.pv-lineup-head", { colspan: g.n, scope: "colgroup" }, g.sub))) : null,
      hAttr("tr",
        hAttr("th", { scope: "col" }, "Metric"),
        pids.map((p) => hAttr("th.pv-num", { scope: "col" }, playerTag(match, p))),
        tcols.map((c, i) => hAttr(`th.pv-num.pv-team-col${rotating && i % 2 === 0 ? ".pv-lineup-start" : ""}`, { scope: "col", title: c.sub ? `${c.label} (${c.sub})` : c.label },
          rotating
            ? hAttr("span.pv-pair", c.players.map((id, k) => hAttr("span.pv-pair-line", k ? "& " : hAttr("i.pv-dot.pv-dot-sq", { style: { background: teamColour(c.team) } }), playerName(match, id))))
            : hAttr("span.pv-ptag", hAttr("i.pv-dot.pv-dot-sq", { style: { background: teamColour(c.team) } }), c.label))),
      )));
    const tb = hAttr("tbody");
    let lastGroup = null;
    for (const r of rows) {
      if (r.group !== lastGroup) {
        tb.append(hAttr("tr.pv-group-row", hAttr("th", { colspan: ncols, scope: "colgroup" }, r.group)));
        lastGroup = r.group;
      }
      const tr = hAttr("tr", hAttr("th.pv-metric", { scope: "row" }, r.label,
        r.better ? hAttr("span.pv-better", { title: r.better === "high" ? "Higher is better" : "Lower is better" }, r.better === "high" ? " (higher is better)" : " (lower is better)") : null));
      for (const p of pids) tr.append(cell(ctx, r, r.players[p], r.best.includes(p), `${playerName(match, p)}: ${r.label}`, false, r.unc?.players?.[p]));
      tcols.forEach((c, i) => {
        const td = cell(ctx, r, r.teams[c.id], r.bestTeam.includes(c.id), `${c.label}${c.sub ? ` (${c.sub})` : ""}: ${r.label}`, true, r.unc?.teams?.[c.id]);
        if (rotating && i % 2 === 0) td.classList.add("pv-lineup-start");
        tr.append(td);
      });
      tb.append(tr);
    }
    table.append(tb);
    root.append(section("Player comparison",
      hAttr("p.pv-note", hAttr("span.pv-best-mark", "▲"), ` marks the best rate only where it differs from the other players pooled (Fisher exact test, p < ${MARK.alpha}, at least ${MARK.minN} in each sample); pairs are compared only with their opponents of the same line-up. Counts (driven by how much someone played) and time shares are never marked. Only points count: rallies that were not a point are left out. Underlined numbers play their clips. n/a = not in the data (e.g. no tracks or no shot data). Under each rate: its 90% interval (Wilson) on a 0–100% bar; hover for N and how much of the data behind it is low-confidence. Greyed = fewer than 10 events.`,
        rotating ? " Partners changed during the match, so team columns are per partnership: each counts only the rallies that pair played together." : ""),
      hAttr("div.pv-table-wrap", table)));

    // --- shot mix (players x shot types)
    if (!hits.error && hits.types.length) {
      const t = hAttr("table.pv-table.pv-shotmix");
      t.append(hAttr("thead", hAttr("tr", hAttr("th", { scope: "col" }, "Player"), hits.types.map((ty) => hAttr("th.pv-num", { scope: "col" }, ty)), hAttr("th.pv-num", { scope: "col" }, "Total"))));
      const body = hAttr("tbody");
      for (const p of pids) {
        const pr = hits.players[p];
        body.append(hAttr("tr", hAttr("th", { scope: "row" }, playerTag(match, p)),
          hits.types.map((ty) => playable(hAttr("td.pv-num", fmtStat(pr?.byType?.[ty], "int")), ctx, pr?.byType?.[ty]?.clips, `${playerName(match, p)}: ${ty}`)),
          playable(hAttr("td.pv-num.pv-strong", fmtStat(pr?.hits, "int")), ctx, pr?.hits?.clips, `${playerName(match, p)}: all hits`)));
      }
      t.append(body);
      root.append(section("Shot mix", hAttr("div.pv-table-wrap", t)));
    }

    // --- small multiples: one card per metric with player values
    const grid = hAttr("div.pv-multiples");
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
    needs: ["comparison", "hits", "partnerships"],   // analyses/jobs.js keys; the shell waits for them
    title: "Stats",
    mount(el, ctx) { root = hAttr("div.pv-view.pv-stats"); el.append(root); render(ctx); },
    unmount() { root?.remove(); root = null; },
  };
}

/** Points won by each pairing: a row per pair with a won/lost bar, serve and return points. */
function partnershipsSection(ctx, R) {
  const { match } = ctx;
  const pairLabel = (ids) => ids.map((id) => playerName(match, id)).join(" & ");
  const t = hAttr("table.pv-table.pv-pships");
  t.append(hAttr("thead", hAttr("tr",
    hAttr("th", { scope: "col" }, "Pairing"), hAttr("th", { scope: "col" }, "Played"),
    hAttr("th.pv-num", { scope: "col" }, "Rallies"), hAttr("th.pv-num", { scope: "col" }, "Won"),
    hAttr("th", { scope: "col" }, "Points won"),
    hAttr("th.pv-num", { scope: "col" }, "On serve"), hAttr("th.pv-num", { scope: "col" }, "On return"),
    hAttr("th.pv-num", { scope: "col", title: "Decided rallies whose winner has low confidence: these numbers can still move" }, "Unsure"))));
  const body = hAttr("tbody");
  for (const p of R.pairs) {
    const decided = (p.won.v ?? 0) + (p.lost.v ?? 0);
    const w = decided ? p.won.v / decided : 0;
    const bar = hAttr("div.pv-wl", { title: `${p.won.v} won, ${p.lost.v} lost${p.unknown.v ? `, ${p.unknown.v} unknown` : ""}` },
      hAttr("i.pv-wl-won", { style: { width: `${(w * 100).toFixed(1)}%` } }),
      hAttr("i.pv-wl-mid"));
    const against = p.opponents.map((o) => pairLabel(o.split("+"))).join(", ");
    body.append(hAttr("tr",
      hAttr("th", { scope: "row" }, hAttr("span.pv-pair-tags", p.players.map((id) => playerTag(match, id))), against ? hAttr("div.pv-sub", `vs ${against}`) : null),
      hAttr("td.pv-muted", setsLabel(p.sets) || "n/a"),
      playable(hAttr("td.pv-num", fmtStat(p.played, "int")), ctx, p.played.clips, `${pairLabel(p.players)}: all rallies`),
      playable(hAttr("td.pv-num.pv-strong", fmtStat(p.won, "int")), ctx, p.won.clips, `${pairLabel(p.players)}: points won`),
      hAttr("td", hAttr("div.pv-wl-cell", bar, hAttr("span.pv-wl-pct", fmtStat(p.winPct, "pct")))),
      cellPct(ctx, p.servePts, `${pairLabel(p.players)}: points won on serve`),
      cellPct(ctx, p.returnPts, `${pairLabel(p.players)}: points won on return`),
      playable(hAttr(`td.pv-num${p.tentative.v ? ".pv-unsure" : ".pv-muted"}`, fmtStat(p.tentative, "int")), ctx, p.tentative.clips, `${pairLabel(p.players)}: unsure results`)));
  }
  t.append(body);
  return section(R.rotates ? "Partnerships" : "Teams",
    hAttr("p.pv-note", "Points won by each pairing over the rallies they played together. ",
      "Winners come from the detected rally ends and are the weakest part of the data: check the unsure ones in the Viewer (Result: Unsure only, then A / B)."),
    hAttr("div.pv-table-wrap", t));
}

function cellPct(ctx, st, label) {
  const td = hAttr("td.pv-num", hAttr("span.pv-val", fmtStat(st, "pct")));
  const frac = fracText(st);
  if (frac) td.append(hAttr("span.pv-frac", ` ${frac}`));
  playable(td.firstChild, ctx, st?.clips, label);
  return td;
}

function cell(ctx, row, st, best, label, team = false, unc = null) {
  const td = hAttr(`td.pv-num${team ? ".pv-team-col" : ""}${best ? ".pv-best" : ""}`);
  // null = the metric does not apply to this column (a pair metric for a player, or the
  // reverse); { v: null } = it applies but the data does not have it ("n/a").
  if (st == null) { td.append(hAttr("span.pv-na-dash", { title: "Not applicable" }, "–")); return td; }
  const v = hAttr("span.pv-val", fmtStat(st, row.fmt));
  if (best) td.append(hAttr("span.pv-best-mark", { "aria-label": "best" }, "▲ "));
  td.append(v);
  const frac = row.fmt === "pct" ? fracText(st) : "";
  if (frac) td.append(hAttr("span.pv-frac", ` ${frac}`));
  playable(v, ctx, st?.clips, label);
  return withUncertainty(td, st, unc, label);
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
  return hAttr("div.pv-card", hAttr("div.pv-card-title", row.label), svgEl);
}
