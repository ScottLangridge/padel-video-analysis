// Rallies view: rally length distribution (with who won by length) and a
// sortable table of every rally. Click a row to play it.
import { run } from "../analyses/index.js";
import { END_REASON_LABELS } from "../config.js";
import { hAttr, s, clear } from "./kit/dom.js";
import { fmtTime, fmtNum, fmtStat } from "./kit/format.js";
import { teamName, teamColour, playerTag, teamTag } from "./kit/labels.js";
import { tip } from "./kit/tooltip.js";
import { play, playable } from "./kit/play.js";
import { chips, section, empty, legend } from "./kit/controls.js";
import { exportBar } from "./kit/export.js";
import { listen } from "./kit/lifecycle.js";
import { rallyTeamLabel, pairName, setsLabel } from "../analyses/lineups.js";
import { isTentative, isCorrected, isVerified, winnerConfidence, confText, scoreSure } from "../confidence.js";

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
    const noShots = "no shot data (run the Astra stages)";
    root.append(hAttr("div.pv-tiles",
      tileEl("Points", fmtNum(sm.count.v), sm.notPoints.v ? `+ ${sm.notPoints.v} not a point (left out of the stats)` : null),
      tileEl("Average shots", R.byShots ? fmtNum(sm.meanShots.v, "num1") : "n/a", R.byShots ? null : noShots),
      tileEl("Median shots", R.byShots ? fmtNum(sm.medianShots.v, "num1") : "n/a", R.byShots ? null : noShots), tileEl("Average duration", fmtNum(sm.meanDuration.v, "s")),
      tileEl("Total play", fmtNum(sm.playTime.v, "s"))));

    root.append(hAttr("div.pv-split.pv-split-even",
      section("Rally length (shots)", R.byShots ? distChart(ctx, R.byShots, "shots") : empty(`Rally length in shots: ${noShots}.`)),
      section("Rally length (seconds)", distChart(ctx, R.bySeconds, "seconds"))));

    // --- table
    const reasons = [...new Set(R.rows.map((r) => r.end_reason))];
    const filters = hAttr("div.pv-toolbar",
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

    const t = hAttr("table.pv-table.pv-rallies-table");
    t.append(hAttr("thead", hAttr("tr", COLS.map((c) => {
      const active = c.id === state.sort;
      const th = hAttr(`th${c.num ? ".pv-num" : ""}`, { scope: "col", "aria-sort": active ? (state.dir > 0 ? "ascending" : "descending") : "none" },
        hAttr("button.pv-sort", { type: "button" }, c.label, active ? (state.dir > 0 ? " ↑" : " ↓") : ""));
      th.querySelector("button").addEventListener("click", () => {
        if (state.sort === c.id) state.dir = -state.dir; else { state.sort = c.id; state.dir = c.num ? -1 : 1; }
        render(ctx);
      });
      return th;
    }))));
    const tb = hAttr("tbody");
    for (const r of rows) {
      const tr = hAttr("tr.pv-row", { dataset: { rally: r.id } },
        hAttr("td.pv-num", fmtNum(r.index)), hAttr("td.pv-num", fmtTime(r.start_t)), hAttr("td.pv-num", fmtNum(r.duration, "s")), hAttr("td.pv-num", fmtNum(r.shots)),
        hAttr("td", r.server ? playerTag(match, r.server) : "n/a"),
        hAttr("td", winnerCell(match, rec(r), r)),
        hAttr("td", END_REASON_LABELS[r.end_reason] ?? r.end_reason,
          r.point ? null : hAttr("span.pv-nap", { title: "Not a point (a let, judged not a point, or skipped by the score): shown here, left out of every stat" }, " · not a point")),
        hAttr("td", r.last_hitter ? playerTag(match, r.last_hitter) : "n/a"),
        hAttr("td.pv-muted", r.score ?? "", r.score && !scoreSure(rec(r)) ? hAttr("span.pv-q", { title: "Score reconstructed from uncertain results" }, " ?") : null));
      if (r.id === state.current) tr.classList.add("pv-current");
      if (!r.point) tr.classList.add("pv-not-point");
      playable(tr, ctx, r.clip ? [r.clip] : [], `Rally ${r.index}`);
      tb.append(tr);
    }
    t.append(tb);
    const playAll = hAttr("button.pv-btn", { type: "button", disabled: !rows.length || null }, `Play these ${rows.length} rallies`);
    playAll.addEventListener("click", () => play(ctx, rows.map((r) => r.clip).filter(Boolean), "Filtered rallies"));
    root.append(section("All rallies", filters, hAttr("div.pv-toolbar", playAll, hAttr("span.pv-note", "Click a column to sort, a row to play."), exportBar(ctx, ["rallies", "shots"])), hAttr("div.pv-table-wrap", t)));
  }

  return {
    id: "rallies",
    needs: ["rallies"],   // analyses/jobs.js keys; the shell waits for them
    title: "Rallies",
    mount(el, ctx) {
      root = hAttr("div.pv-view.pv-rallies"); el.append(root); render(ctx);
      offs.push(listen(ctx, "rally", (r) => {
        state.current = r?.id ?? null;
        for (const tr of root?.querySelectorAll("tr.pv-row") ?? []) tr.classList.toggle("pv-current", tr.dataset.rally === state.current);
      }));
    },
    unmount() { offs.forEach((f) => f()); offs = []; root?.remove(); root = null; },
  };
}

/** Sort helper for table columns: nulls last regardless of direction. */
function cmp(a, b, dir = 1) {
  const na = a == null || (typeof a === "number" && !Number.isFinite(a)), nb = b == null || (typeof b === "number" && !Number.isFinite(b));
  if (na && nb) return 0;
  if (na) return 1;
  if (nb) return -1;
  return (typeof a === "string" ? a.localeCompare(b) : a - b) * dir;
}

/** Winner: the pair (names when partners rotate), marked when unsure or checked by hand. */
function winnerCell(match, r, row) {
  const verified = isVerified(r) ? hAttr("span.pv-verified", { title: "Verified in the Review queue" }, "✓ verified") : null;
  if (!row.winner_team) return hAttr("span.pv-muted", r.not_a_point === true ? "not a point" : row.end_reason === "let" ? "let" : "unknown", verified);
  const tag = hAttr("span.pv-ptag", hAttr("i.pv-dot.pv-dot-sq", { style: { background: teamColour(row.winner_team) } }), rallyTeamLabel(match, r, row.winner_team));
  if (verified) tag.append(verified);
  else if (isCorrected(r)) tag.append(hAttr("span.pv-checked", { title: "Checked by you" }, "✓"));
  else if (isTentative(r)) tag.append(hAttr("span.pv-unsure-tag", { title: `Unsure: ${confText(winnerConfidence(r))} confidence` }, "?"));
  return tag;
}

function tileEl(label, value, sub) {
  return hAttr("div.pv-tile", hAttr("div.pv-tile-label", label), hAttr("div.pv-tile-value", value), sub ? hAttr("div.pv-tile-sub", sub) : null);
}

/** Count bars per length bin, and below each a 100% bar of who won (team A | team B). */
function distChart(ctx, bins, unit) {
  const { match } = ctx;
  // One strip per line-up: the pair names of each (team letters only when partners never change).
  const lus = bins[0]?.lineupWin ?? [];
  const rotating = lus.length > 1;
  const strips = rotating
    ? lus.map((lu, k) => ({ sub: setsLabel(lu.sets), name: (t) => pairName(match, lu.teams[t]), win: (b) => b.lineupWin[k] }))
    : [{ sub: "", name: (t) => teamName(match, t), win: (b) => b.win ?? b.lineupWin?.[0] ?? { A: {}, B: {} } }];
  const W = 640, padL = 34, padB = 30 + strips.length * 14, padT = 18, H = 168 + padB;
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
    // Win split strips: one per line-up (the pairs of that line-up), so "team A" never mixes pairs.
    strips.forEach((st, k) => {
      const a = st.win(b).A, bb = st.win(b).B, dec = a.den ?? 0;
      const y = padT + plotH + 24 + k * 14;
      if (!dec) return;
      const wa = (a.num / dec) * w;
      const ga = s("g", { class: "pv-play" });
      if (a.num) ga.append(s("rect", { x, y, width: Math.max(0, wa - 1), height: 10, rx: 2, fill: teamColour("A") }));
      const gb = s("g", { class: "pv-play" });
      if (bb.num) gb.append(s("rect", { x: x + wa + 1, y, width: Math.max(0, w - wa - 1), height: 10, rx: 2, fill: teamColour("B") }));
      tip(ga, [`${b.label}${st.sub ? ` (${st.sub})` : ""}: ${st.name("A")} won ${a.num}/${dec}`, fmtStat(a, "pct")]);
      tip(gb, [`${b.label}${st.sub ? ` (${st.sub})` : ""}: ${st.name("B")} won ${bb.num}/${dec}`, fmtStat(bb, "pct")]);
      ga.addEventListener("click", () => play(ctx, a.clips, `${st.name("A")} won, ${b.label}`));
      gb.addEventListener("click", () => play(ctx, bb.clips, `${st.name("B")} won, ${b.label}`));
      svgEl.append(ga, gb);
    });
  });
  return hAttr("div.pv-card", svgEl,
    rotating
      ? hAttr("div.pv-legend-lines", strips.map((st, k) => hAttr("div.pv-note", `Strip ${k + 1} (${st.sub || `line-up ${k + 1}`}): `,
          hAttr("span.pv-ptag", hAttr("i.pv-dot.pv-dot-sq", { style: { background: teamColour("A") } }), st.name("A")), " vs ",
          hAttr("span.pv-ptag", hAttr("i.pv-dot.pv-dot-sq", { style: { background: teamColour("B") } }), st.name("B")))))
      : legend([{ colour: teamColour("A"), label: `${teamName(match, "A")} won` }, { colour: teamColour("B"), label: `${teamName(match, "B")} won` }]),
    hAttr("p.pv-note", `Bars: number of points (click to play). ${rotating ? "Strips below, one per line-up" : "Strip below"}: who won points of that length.`));
}

function roundTop(x, y, w, hgt, r) {
  r = Math.min(r, w / 2, hgt);
  return `M${x} ${y + hgt}V${y + r}Q${x} ${y} ${x + r} ${y}H${x + w - r}Q${x + w} ${y} ${x + w} ${y + r}V${y + hgt}Z`;
}
