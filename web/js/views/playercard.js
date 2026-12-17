// Player card: a one-page profile of one player. An avatar in the player colour, key stats
// against the match average, strengths and things to work on (insights engine), and three
// court thumbnails: where they stood (heatmap), their serves, and where their point-ending
// errors were hit from (error map). Printable: the print stylesheet keeps only the card.
import { run } from "../analyses/index.js";
import { report as insightReport } from "../insights/engine.js";
import { describePlayer } from "../insights/descriptive.js";
import { ZONES } from "../config.js";
import { hAttr, s, clear } from "./kit/dom.js";
import { fmtStat, fmtNum, fracText, fmtTime } from "./kit/format.js";
import { playerName, playerColour, playerIds } from "./kit/labels.js";
import { tip } from "./kit/tooltip.js";
import { play, playable } from "./kit/play.js";
import { chips, empty, legend } from "./kit/controls.js";
import { court, P, heatOpacity, marker, markerSwatch } from "./kit/court.js";
import { rerenderOn } from "./kit/lifecycle.js";
import { uncBar, uncLines } from "./kit/uncertainty.js";

// Analysis keys this view reads (analyses/jobs.js); the shell waits for them before mount.
const NEEDS = ["heatmap", "movement", "serves", "error-map", "comparison", "partnerships", "insights"];
const isNum = (x) => typeof x === "number" && Number.isFinite(x);

// Key stats: comparison row ids, in display order.
const KEY_STATS = ["inPct", "winnerRate", "errorRate", "unforcedRate", "winners", "errors", "firstIn", "servePts", "returnIn", "returnErr", "returnDeep",
  "returnPts", "zoneNet", "distRally", "topSpeed", "reactDelay", "firstStep", "recovered", "hitShare"];

// Error kinds on the error map: shape + class, like the Shots view's outcomes.
const OUT_SIDE = { shape: "cross", cls: "pv-o-out", label: "Out (side)" };
const ERR_MARKS = {
  net: { shape: "triangle", cls: "pv-o-net", label: "Into the net" },
  out_back: { shape: "cross", cls: "pv-o-out", label: "Out (back)" },
  out_left: OUT_SIDE, out_right: OUT_SIDE,
  error: { shape: "ring", cls: "pv-o-unk", label: "Error, kind unknown" },
};

export const initials = (name) => {
  const parts = String(name ?? "?").trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return "?";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  const last = parts[parts.length - 1];
  return (parts[0][0] + (/^\d+$/.test(last) ? last : last[0])).toUpperCase();
};

export default function playerCardView() {
  let root = null, offs = [];
  const state = { pid: null };

  function avatar(match, pid) {
    const c = playerColour(match, pid);
    return s("svg", { viewBox: "0 0 64 64", class: "pv-pc-avatar", role: "img", "aria-label": `${playerName(match, pid)} avatar` },
      s("circle", { cx: 32, cy: 32, r: 31, fill: c }),
      s("text", { x: 32, y: 33, "text-anchor": "middle", "dominant-baseline": "central", class: "pv-pc-initials" }, initials(playerName(match, pid))));
  }

  /** One key stat: value, match average, and a bar of the difference (good / bad by direction). */
  function statRow(ctx, row, pid, ids) {
    const { match } = ctx;
    const st = row.players[pid];
    const vals = ids.map((p) => row.players[p]?.v).filter(isNum);
    const avg = vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null;
    const v = st?.v;
    const max = Math.max(...vals.map(Math.abs), 1e-9);
    const diff = isNum(v) && isNum(avg) ? (v - avg) / max : null;    // -1..1 of the largest value
    // Green / red only where the comparison marks this player best / worst: a rate with a
    // minimum sample and a significant difference (comparison.js MARK). Never on raw counts.
    const good = row.best?.includes(pid) ? "good" : row.worst?.includes(pid) ? "bad" : "neutral";
    const bar = hAttr("span.pv-pc-diff",
      hAttr("i.pv-pc-mid"),
      isNum(diff) ? hAttr(`i.pv-pc-bar.${good}`, { style: { left: `${50 + Math.min(0, diff) * 50}%`, width: `${Math.abs(diff) * 50}%` } }) : null);
    const val = hAttr("span.pv-pc-val", fmtStat(st, row.fmt));
    const frac = row.fmt === "pct" ? fracText(st) : "";
    const unc = row.unc?.players?.[pid] ?? null;
    const valsEl = hAttr(`span.pv-pc-vals${unc?.small ? ".pv-small-n" : ""}`, val, frac ? hAttr("span.pv-frac", ` ${frac}`) : null, uncBar(st, unc));
    if (unc) tip(valsEl, [`${playerName(match, pid)}: ${row.label} ${fmtStat(st, row.fmt)}`, ...uncLines(unc)]);
    const el = hAttr(`div.pv-pc-stat.${good}`,
      hAttr("span.pv-pc-label", row.label),
      valsEl,
      bar,
      hAttr("span.pv-pc-avg.pv-muted", `avg ${fmtNum(avg, row.fmt === "pct" ? "pct" : row.fmt)}`));
    playable(val, ctx, st?.clips, `${playerName(match, pid)}: ${row.label}`);
    tip(bar, [row.label, `${playerName(match, pid)}: ${fmtStat(st, row.fmt)}`, `Match average (4 players): ${fmtNum(avg, row.fmt)}`,
      row.better ? (row.better === "high" ? "Higher is better" : "Lower is better") : "Neither direction is better"]);
    return el;
  }

  function findingList(ctx, title, cls, items) {
    return hAttr(`div.pv-pc-list.${cls}`, hAttr("div.pv-pc-list-title", title),
      items.length ? hAttr("ul", items.map((f) => {
        const n = f.clips.length;
        const b = hAttr("button.pv-ins-play", { type: "button", disabled: !n || null, title: n ? `Play ${n} clip${n === 1 ? "" : "s"}` : "No clips" }, "▶");
        b.addEventListener("click", () => play(ctx, f.clips, f.headline.slice(0, 80)));
        return hAttr("li", b, hAttr("span", f.headline, f.lowConfidence || f.dataNote ? hAttr("span.pv-ins-warn", { title: f.dataNote ?? "Low-confidence data" }, " ⚠") : null));
      })) : hAttr("p.pv-note", "Nothing stands out clearly enough in this match."));
  }

  /** Descriptive profile (insights/descriptive.js): rates against the match average, with N. Not tested. */
  function descriptiveList(ctx, pid, cmp) {
    const { match } = ctx;
    const items = describePlayer(cmp, pid);
    if (!items.length) return null;
    return hAttr("div.pv-pc-list.descr", hAttr("div.pv-pc-list-title", "Descriptive: furthest from the match average"),
      hAttr("ul", items.map((d) => {
        const n = d.clips.length;
        const b = hAttr("button.pv-ins-play", { type: "button", disabled: !n || null, title: n ? `Play ${n} clip${n === 1 ? "" : "s"}` : "No clips" }, "▶");
        b.addEventListener("click", () => play(ctx, d.clips, `${playerName(match, pid)}: ${d.label}`));
        const side = d.diff > 0 ? "above" : d.diff < 0 ? "below" : "at";
        return hAttr("li", b, hAttr("span", `${d.label}: ${fmtNum(d.v, "pct")} (${d.num}/${d.den}), ${side} the match average of ${fmtNum(d.avg, "pct")}`,
          hAttr("span.pv-muted", ` · ${d.better === "high" ? "higher" : "lower"} is better`)));
      })),
      hAttr("p.pv-note", "Descriptive, not tested: these differences did not pass the Insights tests and may be chance. Shown so the card still says where this player's rates sit (at least 15 in the sample)."));
  }

  function heatThumb(ctx, pid) {
    const { match } = ctx;
    const R = run(match, "heatmap"), M = run(match, "movement");
    const grid = R?.players?.[pid]?.norm;
    if (R.error || !grid) return empty("No position tracks for this player.");
    const { svg, layers } = court({ half: "near", labels: false, title: `${playerName(match, pid)} position heatmap` });
    const max = Math.max(...grid, 1e-9);
    for (let i = 0; i < R.ny; i++) for (let j = 0; j < R.nx; j++) {
      const v = grid[i * R.nx + j];
      if (!v) continue;
      const [sx, sy] = P(R.x0 + j * R.cell, R.y0 + (i + 1) * R.cell);
      layers.under.append(s("rect", { x: sx, y: sy, width: R.cell, height: R.cell, class: "pv-heat", "fill-opacity": heatOpacity(v / max) }));
    }
    const avg = M?.players?.[pid]?.avgNear;
    if (avg) { const [ax, ay] = P(...avg); layers.over.append(s("circle", { cx: ax, cy: ay, r: 0.32, fill: playerColour(match, pid), class: "pv-pc-avgdot" })); }
    return hAttr("div.pv-pc-thumb", svg, hAttr("p.pv-note", `Seconds per ${R.cell} m cell, mirrored to the near end (net at the top); dot = average position${isNum(M?.players?.[pid]?.depth?.v) ? `, ${fmtStat(M.players[pid].depth, "m1")} from the net` : ""}.`));
  }

  function serveThumb(ctx, pid) {
    const { match } = ctx;
    const S = run(match, "serves");
    const mine = (S.serves ?? []).filter((x) => x.server === pid && x.norm?.contact);
    if (S.error || !mine.length) return empty("No serves with a position.");
    const { svg, layers } = court({ half: "full", labels: false, title: `${playerName(match, pid)} serves` });
    for (const x of mine) {
      const [cx, cy] = P(...x.norm.contact);
      const g = s("g", { class: "pv-shot" });
      if (x.norm.bounce) {
        const [bx, by] = P(...x.norm.bounce);
        g.append(s("line", { x1: cx, y1: cy, x2: bx, y2: by, class: "pv-traj", stroke: playerColour(match, pid) }));
        g.append(marker(x.fault ? "cross" : "circle", bx, by, 0.2, { class: `pv-mark ${x.fault ? "pv-o-out" : "pv-o-in"}` }));
      }
      g.append(s("circle", { cx, cy, r: 0.14, class: `pv-pc-contact${x.fault ? " fault" : ""}`, fill: x.fault ? "none" : playerColour(match, pid), stroke: playerColour(match, pid), "stroke-width": 0.05 }));
      g.append(s("circle", { cx, cy, r: 0.45, class: "pv-hit" }));
      tip(g, [`Serve ${x.attempt}${x.let ? " (let)" : ""}, rally ${x.rally_index ?? "?"}`, `${x.box ?? "?"} box · ${x.fault ? `fault (${x.fault_reason})` : x.let ? "let" : "in"}`, x.norm.bounce ? "Bounce known" : "No bounce in the data", "Click to play"]);
      if (x.clip) g.addEventListener("click", () => play(ctx, [x.clip], `${playerName(match, pid)} serve`));
      layers.data.append(g);
    }
    const p = S.players?.[pid];
    const nb = mine.filter((x) => x.norm.bounce).length;
    return hAttr("div.pv-pc-thumb", svg,
      hAttr("p.pv-note", `${mine.length} serves from the near end (dot = contact, hollow = fault). 1st serve in ${fmtStat(p?.firstIn, "pct")}, points won on serve ${fmtStat(p?.pointsWon, "pct")}. ${nb ? `${nb} with a known bounce (line).` : "No bounce positions in the data yet."}`));
  }

  function errorThumb(ctx, pid) {
    const { match } = ctx;
    const E = run(match, "error-map");
    const pe = E?.players?.[pid];
    if (E.error || !pe) return empty("Error map unavailable.");
    const pts = pe.points ?? [];
    const { svg, layers } = court({ half: "near", labels: false, title: `${playerName(match, pid)} error map` });
    for (const e of pts) {
      const m = ERR_MARKS[e.kind] ?? ERR_MARKS.error;
      const [x, y] = P(...e.norm);
      const g = s("g", { class: "pv-shot" }, marker(m.shape, x, y, 0.22, { class: `pv-mark ${m.cls}` }), s("circle", { cx: x, cy: y, r: 0.45, class: "pv-hit" }));
      const r = match.index?.rallies?.get?.(e.rally_id);
      tip(g, [`${m.label}: ${e.type}`, `Rally ${r?.index ?? "?"} at ${fmtTime(e.t)}`, `Zone: ${e.zone ?? "?"}, ${e.lane ?? "?"} side`, "Click to play"]);
      if (e.clip) g.addEventListener("click", () => play(ctx, [e.clip], `${playerName(match, pid)} error`));
      layers.data.append(g);
    }
    const kinds = [...new Set(pts.map((e) => ERR_MARKS[e.kind] ?? ERR_MARKS.error))];
    const zoneLine = (E.zones ?? []).map((z) => {
      const b = pe.byZone?.[z];
      return b ? `${ZONES.find((q) => q.id === z)?.label ?? z} ${b.errors.v}${isNum(b.rate.v) ? ` (${fmtStat(b.rate, "pct")} of shots from there)` : ""}` : null;
    }).filter(Boolean).join(" · ");
    const all = hAttr("span", `${pe.errors.v} point-ending errors`);
    playable(all, ctx, pe.errors.clips, `${playerName(match, pid)}: errors`);
    return hAttr("div.pv-pc-thumb", svg,
      kinds.length ? legend(kinds.map((m) => ({ svg: markerSwatch(m.shape, m.cls), label: m.label }))) : null,
      hAttr("p.pv-note", all, `, ${pe.located.v} with a contact position, mirrored to the near end (net at the top). By zone: ${zoneLine || "n/a"}.`));
  }

  function render(ctx) {
    const { match } = ctx;
    clear(root);
    const ids = playerIds(match);
    if (!ids.length) { root.append(empty("No players in this match.")); return; }
    if (!ids.includes(state.pid)) state.pid = ids[0];
    const pid = state.pid;

    const printBtn = hAttr("button.pv-btn", { type: "button", title: "Print this card (or save it as PDF)" }, "Print");
    printBtn.addEventListener("click", () => window.print());
    root.append(hAttr("div.pv-toolbar.pv-noprint",
      chips("Player", ids.map((p) => ({ id: p, label: playerName(match, p), colour: playerColour(match, p) })), pid, (v) => { state.pid = v; render(ctx); }),
      printBtn));

    const cmp = run(match, "comparison");
    const pships = run(match, "partnerships");
    let report = null;
    try { report = insightReport(match); } catch { report = null; }
    const mine = report?.players?.[pid] ?? { strengths: [], weaknesses: [], partner: [] };
    const pairs = (pships.pairs ?? []).filter((p) => p.players.includes(pid));
    const pairLine = pairs.map((p) => {
      const partner = p.players.find((q) => q !== pid);
      return `with ${playerName(match, partner)}: ${fmtStat(p.winPct, "pct")} of points won (${fracText(p.winPct) || "n/a"})${p.sets?.length ? `, set${p.sets.length > 1 ? "s" : ""} ${p.sets.join(", ")}` : ""}`;
    });

    const card = hAttr("article.pv-pc-card",
      hAttr("header.pv-pc-head",
        avatar(match, pid),
        hAttr("div.pv-pc-id",
          hAttr("h2", playerName(match, pid)),
          hAttr("div.pv-pc-sub", [match.title, pid].filter(Boolean).join(" · ")),
          pairLine.length ? hAttr("div.pv-pc-pairs", pairLine.map((t) => hAttr("div", t))) : null)),
      hAttr("div.pv-pc-cols",
        hAttr("section.pv-pc-block",
          hAttr("h3.pv-h3", "Key stats against the match average"),
          cmp.error ? empty(`Stats unavailable: ${cmp.error}`)
            : hAttr("div.pv-pc-stats", KEY_STATS.map((id) => cmp.rows.find((r) => r.id === id)).filter((r) => r && isNum(r.players[pid]?.v)).map((r) => statRow(ctx, r, pid, ids))),
          hAttr("p.pv-note", "Bar: difference from the average of the four players. Green / red only where the Stats table marks this player best / worst: a rate with enough data and a significant difference. Underlined numbers play their clips.")),
        hAttr("section.pv-pc-block",
          hAttr("h3.pv-h3", "Strengths and things to work on"),
          report ? [findingList(ctx, "Strengths", "good", mine.strengths), findingList(ctx, "Work on", "bad", mine.weaknesses),
            mine.partner?.length ? findingList(ctx, "With your partner", "pair", mine.partner) : null,
            // Nothing personal passed the tests: show where their rates sit, labelled descriptive.
            !mine.strengths.length && !mine.weaknesses.length && !cmp.error ? descriptiveList(ctx, pid, cmp) : null]
            : empty("Insights unavailable."),
          hAttr("p.pv-note", "From the Insights tab: only findings that pass its tests and false-discovery control. ⚠ = rests on low-confidence data."))),
      hAttr("div.pv-pc-thumbs",
        hAttr("section.pv-pc-block", hAttr("h3.pv-h3", "Where they stand"), heatThumb(ctx, pid)),
        hAttr("section.pv-pc-block", hAttr("h3.pv-h3", "Serves"), serveThumb(ctx, pid)),
        hAttr("section.pv-pc-block", hAttr("h3.pv-h3", "Error map"), errorThumb(ctx, pid))));
    card.style.setProperty("--pc", playerColour(match, pid));   // Object.assign ignores custom properties
    root.append(card);
  }

  return {
    id: "playercard", title: "Player card", needs: NEEDS,
    mount(el, ctx) {
      root = hAttr("div.pv-view.pv-playercard"); el.append(root); render(ctx);
      offs.push(...rerenderOn(ctx, NEEDS, () => !!root, render));
    },
    unmount() { offs.forEach((f) => f()); offs = []; root?.remove(); root = null; },
  };
}
