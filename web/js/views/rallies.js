// Rallies view: rally length distribution (with who won by length) and a
// sortable table of every rally. Click a row to play it.
import { run } from "../analyses/index.js";
import { END_REASON_LABELS } from "../config.js";
import {
  h, s, clear, chips, section, empty, tip, play, playable, teamName, teamColour, playerTag, teamTag,
  fmtTime, fmtNum, cmp, listen, legend, fmtStat, exportBar,
} from "./common.js";
import { rallyTeamLabel } from "../analyses/lineups.js";
import { isTentative, isCorrected, winnerConfidence, confText, scoreSure } from "../confidence.js";

const COLS = [
  { id: "index", label: "#", num: true, get: (r) => r.index },
  { id: "start_t", label: "Time", num: true, get: (r) => r.start_t, fmt: (r) => fmtTime(r.start_t) },
  { id: "duration", label: "Duration", num: true, get: (r) => r.duration, fmt: (r) => fmtNum(r.duration, "s") },
  { id: "shots", label: "Shots", num: true, get: (r) => r.shots, fmt: (r) => fmtNum(r.shots, "int") },
  { id: "server", label: "Server", get: (r) => r.server },
  { id: "winner_team", label: "Winner", get: (r) => r.winner_team },
  { id: "end_reason", label: "End", get: (r) => r.end_reason },
  { id: "last_hitter", label: "Last hit by", get: (r) => r.last_hitter },
  { id: "score", label: "Score before", get: (r) => r.score },
];

export default function ralliesView() {
  let root = null, offs = [];
  const state = { sort: "index", dir: 1, winner: "all", reason: "all", sure: "all", current: null };

  function render(ctx) {
    const { match } = ctx;
    clear(root);
    const R = run(match, "rallies");
    if (R.error) { root.append(empty(`Rally stats unavailable: ${R.error}`)); return; }
    if (!R.rows.length) { root.append(empty("No rallies in this match.")); return; }

    const sm = R.summary;
    root.append(h("div.pv-tiles",
      tileEl("Rallies", fmtNum(sm.count.v)), tileEl("Average shots", fmtNum(sm.meanShots.v, "num1")),
      tileEl("Median shots", fmtNum(sm.medianShots.v, "num1")), tileEl("Average duration", fmtNum(sm.meanDuration.v, "s")),
      tileEl("Total play", fmtNum(sm.playTime.v, "s"))));

    root.append(h("div.pv-split.pv-split-even",
      section("Rally length (shots)", distChart(ctx, R.byShots, "shots")),
      section("Rally length (seconds)", distChart(ctx, R.bySeconds, "seconds"))));

    // --- table
    const reasons = [...new Set(R.rows.map((r) => r.end_reason))];
    const filters = h("div.pv-toolbar",
      chips("Winner", [{ id: "all", label: "All" }, { id: "A", label: teamName(match, "A"), colour: teamColour("A") }, { id: "B", label: teamName(match, "B"), colour: teamColour("B") }, { id: "none", label: "None (let/unknown)" }],
        state.winner, (v) => { state.winner = v; render(ctx); }),
      chips("End", [{ id: "all", label: "All" }, ...reasons.map((r) => ({ id: r, label: END_REASON_LABELS[r] ?? r }))], state.reason,
        (v) => { state.reason = v; render(ctx); }),
      chips("Result", [{ id: "all", label: "All" }, { id: "unsure", label: "Unsure" }, { id: "checked", label: "Checked by you" }], state.sure,
        (v) => { state.sure = v; render(ctx); }));
    const rec = (r) => match.index.rallies.get(r.id);
    const rows = R.rows.filter((r) => (state.winner === "all" || (state.winner === "none" ? !r.winner_team : r.winner_team === state.winner))
      && (state.reason === "all" || r.end_reason === state.reason)
      && (state.sure === "all" || (state.sure === "unsure" ? isTentative(rec(r)) : isCorrected(rec(r)))));
    const col = COLS.find((c) => c.id === state.sort) ?? COLS[0];
    rows.sort((a, b) => cmp(col.get(a), col.get(b), state.dir) || cmp(a.index, b.index, 1));

    const t = h("table.pv-table.pv-rallies-table");
    t.append(h("thead", h("tr", COLS.map((c) => {
      const active = c.id === state.sort;
      const th = h(`th${c.num ? ".pv-num" : ""}`, { scope: "col", "aria-sort": active ? (state.dir > 0 ? "ascending" : "descending") : "none" },
        h("button.pv-sort", { type: "button" }, c.label, active ? (state.dir > 0 ? " ↑" : " ↓") : ""));
      th.querySelector("button").addEventListener("click", () => {
        if (state.sort === c.id) state.dir = -state.dir; else { state.sort = c.id; state.dir = c.num ? -1 : 1; }
        render(ctx);
      });
      return th;
    }))));
    const tb = h("tbody");
    for (const r of rows) {
      const tr = h("tr.pv-row", { dataset: { rally: r.id } },
        h("td.pv-num", fmtNum(r.index)), h("td.pv-num", fmtTime(r.start_t)), h("td.pv-num", fmtNum(r.duration, "s")), h("td.pv-num", fmtNum(r.shots)),
        h("td", r.server ? playerTag(match, r.server) : "n/a"),
        h("td", winnerCell(match, rec(r), r)),
        h("td", END_REASON_LABELS[r.end_reason] ?? r.end_reason),
        h("td", r.last_hitter ? playerTag(match, r.last_hitter) : "n/a"),
        h("td.pv-muted", r.score ?? "", r.score && !scoreSure(rec(r)) ? h("span.pv-q", { title: "Score reconstructed from uncertain results" }, " ?") : null));
      if (r.id === state.current) tr.classList.add("pv-current");
      playable(tr, ctx, r.clip ? [r.clip] : [], `Rally ${r.index}`);
      tb.append(tr);
    }
    t.append(tb);
    const playAll = h("button.pv-btn", { type: "button", disabled: !rows.length || null }, `Play these ${rows.length} rallies`);
    playAll.addEventListener("click", () => play(ctx, rows.map((r) => r.clip).filter(Boolean), "Filtered rallies"));
    root.append(section("All rallies", filters, h("div.pv-toolbar", playAll, h("span.pv-note", "Click a column to sort, a row to play."), exportBar(ctx, ["rallies", "shots"])), h("div.pv-table-wrap", t)));
  }

  return {
    id: "rallies",
    title: "Rallies",
    mount(el, ctx) {
      root = h("div.pv-view.pv-rallies"); el.append(root); render(ctx);
      offs.push(listen(ctx, "rally", (r) => {
        state.current = r?.id ?? null;
        for (const tr of root?.querySelectorAll("tr.pv-row") ?? []) tr.classList.toggle("pv-current", tr.dataset.rally === state.current);
      }));
    },
    unmount() { offs.forEach((f) => f()); offs = []; root?.remove(); root = null; },
  };
}

/** Winner: the pair (names when partners rotate), marked when unsure or checked by hand. */
function winnerCell(match, r, row) {
  if (!row.winner_team) return h("span.pv-muted", row.end_reason === "let" ? "let" : "unknown");
  const tag = h("span.pv-ptag", h("i.pv-dot.pv-dot-sq", { style: { background: teamColour(row.winner_team) } }), rallyTeamLabel(match, r, row.winner_team));
  if (isCorrected(r)) tag.append(h("span.pv-checked", { title: "Checked by you" }, "✓"));
  else if (isTentative(r)) tag.append(h("span.pv-unsure-tag", { title: `Unsure: ${confText(winnerConfidence(r))} confidence` }, "?"));
  return tag;
}

function tileEl(label, value) { return h("div.pv-tile", h("div.pv-tile-label", label), h("div.pv-tile-value", value)); }

/** Count bars per length bin, and below each a 100% bar of who won (team A | team B). */
function distChart(ctx, bins, unit) {
  const { match } = ctx;
  const W = 640, H = 220, padL = 34, padB = 52, padT = 18;
  const plotH = H - padB - padT, bw = (W - padL - 8) / Math.max(1, bins.length);
  const max = Math.max(1, ...bins.map((b) => b.count.v ?? 0));
  const svgEl = s("svg", { viewBox: `0 0 ${W} ${H}`, class: "pv-chart", role: "img", "aria-label": `Rally length distribution in ${unit}` });
  // grid: 0 and max
  for (const v of [0, Math.ceil(max / 2), max]) {
    const y = padT + plotH - (v / max) * plotH;
    svgEl.append(s("line", { x1: padL, x2: W - 8, y1: y, y2: y, class: v ? "pv-grid" : "pv-axis" }));
    svgEl.append(s("text", { x: padL - 6, y: y + 4, class: "pv-axis-text", "text-anchor": "end" }, String(v)));
  }
  bins.forEach((b, i) => {
    const x = padL + i * bw + 4, w = bw - 8;
    const n = b.count.v ?? 0, hgt = (n / max) * plotH;
    const g = s("g", { class: "pv-bar-g" });
    g.append(s("rect", { x: x - 2, y: padT, width: w + 4, height: plotH, class: "pv-hit" }));
    if (n) g.append(s("path", { d: roundTop(x, padT + plotH - hgt, w, hgt, 4), class: "pv-bar pv-bar-neutral" }));
    if (n) g.append(s("text", { x: x + w / 2, y: padT + plotH - hgt - 4, class: "pv-axis-text", "text-anchor": "middle" }, String(n)));
    svgEl.append(s("text", { x: x + w / 2, y: padT + plotH + 14, class: "pv-axis-text", "text-anchor": "middle" }, b.label));
    tip(g, [`${b.label} ${unit === "shots" ? "shots" : ""}`.trim(), `${n} rallies`, n ? "Click to play them" : ""].filter(Boolean));
    if (n) { g.classList.add("pv-play"); g.addEventListener("click", () => play(ctx, b.count.clips, `Rallies of ${b.label} ${unit === "shots" ? "shots" : ""}`)); }
    svgEl.append(g);
    // win split bar
    const a = b.win.A, bb = b.win.B, dec = a.den ?? 0;
    const y = padT + plotH + 24;
    if (dec) {
      const wa = (a.num / dec) * w;
      const ga = s("g", { class: "pv-play" });
      if (a.num) ga.append(s("rect", { x, y, width: Math.max(0, wa - 1), height: 10, rx: 2, fill: teamColour("A") }));
      const gb = s("g", { class: "pv-play" });
      if (bb.num) gb.append(s("rect", { x: x + wa + 1, y, width: Math.max(0, w - wa - 1), height: 10, rx: 2, fill: teamColour("B") }));
      tip(ga, [`${b.label}: ${teamName(match, "A")} won ${a.num}/${dec}`, fmtStat(a, "pct")]);
      tip(gb, [`${b.label}: ${teamName(match, "B")} won ${bb.num}/${dec}`, fmtStat(bb, "pct")]);
      ga.addEventListener("click", () => play(ctx, a.clips, `${teamName(match, "A")} won, ${b.label}`));
      gb.addEventListener("click", () => play(ctx, bb.clips, `${teamName(match, "B")} won, ${b.label}`));
      svgEl.append(ga, gb, s("text", { x: x + w / 2, y: y + 22, class: "pv-axis-text", "text-anchor": "middle" }, `A ${fmtStat(a, "pct")}`));
    }
  });
  return h("div.pv-card", svgEl,
    legend([{ colour: teamColour("A"), label: `${teamName(match, "A")} won` }, { colour: teamColour("B"), label: `${teamName(match, "B")} won` }]),
    h("p.pv-note", "Bars: number of rallies (click to play). Strip below: who won rallies of that length."));
}

function roundTop(x, y, w, hgt, r) {
  r = Math.min(r, w / 2, hgt);
  return `M${x} ${y + hgt}V${y + r}Q${x} ${y} ${x + r} ${y}H${x + w - r}Q${x + w} ${y} ${x + w} ${y + r}V${y + hgt}Z`;
}
