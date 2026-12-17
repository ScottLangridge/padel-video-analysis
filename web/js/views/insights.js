// Insights view: the auto-generated match report. A summary of the match (score by set with
// the pairs of each set, points per pair, duration, rallies, longest rally), the key
// takeaways, a card per player (top strengths, top things to work on) and the full ranked
// list of findings with filters. Every finding plays its clips. Findings come from
// insights/engine.js (rules in insights/rules/).
import { run } from "../analyses/index.js";
import { report as insightReport, CATEGORIES } from "../insights/engine.js";
import { matchSummary } from "../insights/summary.js";
import { pairName } from "../analyses/lineups.js";
import { hAttr, clear } from "./kit/dom.js";
import { fmtTime, fracText, fmtStat } from "./kit/format.js";
import { playerName, playerColour, teamColour } from "./kit/labels.js";
import { play } from "./kit/play.js";
import { chips, empty } from "./kit/controls.js";
import { rerenderOn } from "./kit/lifecycle.js";

// Analysis keys this view reads (analyses/jobs.js); the shell waits for them before mount.
const NEEDS = ["insights", "partnerships"];
const isNum = (x) => typeof x === "number" && Number.isFinite(x);

// The view's own stylesheet, loaded once in the browser.
if (typeof document !== "undefined" && !document.querySelector("link[data-pv-insights]")) {
  const link = document.createElement("link");
  link.rel = "stylesheet";
  link.href = new URL("../../css/insights.css", import.meta.url).href;
  link.dataset.pvInsights = "";
  document.head.append(link);
}

/** "tested: p = 0.003" / "descriptive, not tested" */
function testText(f) {
  if (f.descriptive) return "descriptive, not tested";
  if (!isNum(f.p)) return "";
  const p = f.p < 0.001 ? "p < 0.001" : `p = ${f.p.toFixed(3)}`;
  return f.mergedFrom ? `every player: each tested, largest ${p}` : `tested: ${p}`;
}

const POLARITY = {
  strength: { mark: "+", label: "Strength" },
  weakness: { mark: "−", label: "Work on" },
  info: { mark: "i", label: "Note" },
};

export default function insightsView() {
  let root = null, offs = [];
  const state = { player: "all", category: "all", polarity: "all", open: false };

  function playBtn(ctx, f, label) {
    const n = f.clips.length;
    const b = hAttr("button.pv-ins-play", { type: "button", title: n ? `Play ${n} clip${n === 1 ? "" : "s"}` : "No clips",
      "aria-label": n ? `Play ${n} clip${n === 1 ? "" : "s"}: ${label}` : "No clips", disabled: !n || null }, "▶");
    b.addEventListener("click", (e) => { e.stopPropagation(); play(ctx, f.clips, label); });
    return b;
  }

  function finding(ctx, f, { compact = false } = {}) {
    const p = POLARITY[f.polarity] ?? POLARITY.info;
    const short = f.headline.length > 80 ? `${f.headline.slice(0, 77)}…` : f.headline;
    const note = f.dataNote ?? (f.lowConfidence ? "Rests on low-confidence data: check the clips." : null);
    return hAttr(`article.pv-ins-item.pv-ins-${f.polarity}${compact ? ".pv-ins-compact" : ""}`, { dataset: { rule: f.rule } },
      playBtn(ctx, f, short),
      hAttr("div.pv-ins-body",
        hAttr("div.pv-ins-head", compact ? null : hAttr("span.pv-ins-mark", { title: p.label, "aria-label": p.label }, p.mark), hAttr("span", f.headline),
          compact && note ? hAttr("span.pv-ins-warn", { title: note, "aria-label": note }, " ⚠") : null),
        compact ? null : hAttr("div.pv-ins-detail", f.detail ?? ""),
        compact ? null : hAttr("div.pv-ins-meta",
          hAttr("span.pv-ins-cat", f.category),
          f.players.map((id) => hAttr("span.pv-ptag", hAttr("i.pv-dot", { style: { background: playerColour(ctx.match, id) } }), playerName(ctx.match, id))),
          hAttr("span.pv-ins-n", `${f.clips.length} clip${f.clips.length === 1 ? "" : "s"}`),
          hAttr("span.pv-ins-test", testText(f))),
        !compact && note ? hAttr("div.pv-ins-note", `⚠ ${note}`) : null));
  }

  function stat(label, value, sub, onClick) {
    const el = hAttr("div.pv-ins-stat", hAttr("div.pv-ins-stat-label", label), hAttr("div.pv-ins-stat-value", value), sub ? hAttr("div.pv-ins-stat-sub", sub) : null);
    if (onClick) {
      el.classList.add("pv-play"); el.tabIndex = 0; el.setAttribute("role", "button");
      el.addEventListener("click", onClick);
      el.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onClick(); } });
    }
    return el;
  }

  function summarySection(ctx, S, report) {
    const { match } = ctx;
    const score = S.score;
    const pairTag = (ids, team) => hAttr("span.pv-ins-pair", hAttr("i.pv-dot.pv-dot-sq", { style: { background: teamColour(team) } }), pairName(match, ids));
    const scoreBox = score ? hAttr("div.pv-ins-score",
      hAttr("table.pv-ins-sets", hAttr("tbody", score.sets.map((st) => {
        const [a, b] = st.games, wA = st.done && !st.invalid && a > b, wB = st.done && !st.invalid && b > a;
        return hAttr("tr",
          hAttr("th", { scope: "row" }, `Set ${st.set}`, st.invalid ? hAttr("span.pv-ins-unf", { title: `${a}-${b} is not a possible set result: rallies were probably deleted or missed.` }, " incomplete (rallies deleted?)") : st.done ? null : hAttr("span.pv-ins-unf", " unfinished")),
          hAttr("td.pv-ins-side.pv-ins-left", pairTag(st.pairs.A, "A")),
          hAttr(`td.pv-ins-games${wA ? ".won" : ""}`, String(a)),
          hAttr("td.pv-ins-dash", "–"),
          hAttr(`td.pv-ins-games${wB ? ".won" : ""}`, String(b)),
          hAttr("td.pv-ins-side", pairTag(st.pairs.B, "B")));
      }))),
      score.invalid ? hAttr("div.pv-ins-q.pv-ins-bad-score", "⚠ A set ends on a score that is not a possible set result: rallies were probably deleted or missed, so the score is incomplete.") : null,
      !score.sure ? hAttr("div.pv-ins-q", `? Score reconstructed from the video (average confidence ${isNum(score.confidence) ? `${Math.round(score.confidence * 100)}%` : "unknown"}); it may be off by a game.`) : null)
      : hAttr("div.pv-ins-q", "No score in the data.");

    const L = S.longest;
    const stats = hAttr("div.pv-ins-stats",
      stat("Duration", isNum(S.duration) ? fmtTime(S.duration) : "n/a", isNum(S.playTime) ? `${fmtTime(S.playTime)} of it in play` : null),
      stat("Points", String(S.rallies), `${S.decided} decided${S.unsure ? `, ${S.unsure} unsure` : ""}${S.notPoints ? `; ${S.notPoints} rall${S.notPoints === 1 ? "y" : "ies"} not a point (left out)` : ""}`),
      L ? stat("Longest rally", `${L.shots} shots`, `rally ${L.rally.index ?? L.rally.id}, ${L.duration.toFixed(0)} s · ▶ play`, () => play(ctx, [L.clip], L.clip.label))
        : !S.hasShots ? stat("Longest rally", "n/a", "no shot data (run the Astra stages)") : null);

    const pairs = S.pairs.length ? hAttr("div.pv-ins-pairs", S.pairs.map((p) => {
      const won = p.won, w = isNum(won.v) ? won.v : 0;
      const el = hAttr("div.pv-ins-pairrow",
        hAttr("div.pv-ins-pairname", pairName(match, p.players), hAttr("span.pv-ins-setlabel", p.sets.length ? ` set${p.sets.length > 1 ? "s" : ""} ${p.sets.join(", ")}` : "")),
        hAttr("div.pv-wl", hAttr("span.pv-wl-won", { style: { width: `${(w * 100).toFixed(1)}%` } }), hAttr("span.pv-wl-mid")),
        hAttr("div.pv-ins-pairval", fmtStat(won, "pct"), hAttr("span.pv-frac", ` ${fracText(won)}`)));
      if (p.clips?.length) {
        el.classList.add("pv-play"); el.title = `Play the ${p.clips.length} points won`;
        el.addEventListener("click", () => play(ctx, p.clips, `${pairName(match, p.players)}: points won`));
      }
      return el;
    })) : null;

    let date = S.recorded ? new Date(S.recorded) : null;
    if (date && (Number.isNaN(+date) || String(S.title).includes(String(date.getFullYear())))) date = null;   // the title usually has it
    return hAttr("section.pv-ins-summary",
      hAttr("div.pv-ins-title", hAttr("h2", "Match report"),
        hAttr("div.pv-ins-sub", [S.title, date ? date.toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" }) : null].filter(Boolean).join(" · "))),
      hAttr("div.pv-ins-summary-grid",
        hAttr("div.pv-ins-block", hAttr("div.pv-ins-block-title", "Score"), scoreBox),
        hAttr("div.pv-ins-block", hAttr("div.pv-ins-block-title", "Points won per pair"), pairs ?? hAttr("div.pv-ins-none", "No decided points.")),
        stats),
      dataNotes(S, report));
  }

  function dataNotes(S, report) {
    const c = S.confidence, items = [];
    if (S.unsure) items.push(`${S.unsure} of ${S.rallies} rally results are unsure (winner confidence below 50%${isNum(c.winner) ? `; average ${Math.round(c.winner * 100)}%` : ""}). Correcting them in the Viewer (keys A / B) sharpens every finding.`);
    if (isNum(c.types) && c.types < 0.7) items.push(`Shot types come from a low-resolution video model (average confidence ${Math.round(c.types * 100)}%), so findings about a named shot are a hint, not a verdict.`);
    for (const n of report.notes) items.push(n.note);
    for (const e of report.errors) items.push(`Rule ${e.rule} failed: ${e.error}`);
    if (!items.length) return null;
    return hAttr("details.pv-ins-datanote", hAttr("summary", `⚠ Data confidence: ${items.length} note${items.length > 1 ? "s" : ""}. Findings that rest on weak data are marked ⚠.`),
      hAttr("ul", items.map((t) => hAttr("li", t))));
  }

  function playerCard(ctx, pid, rep) {
    const { match } = ctx;
    const list = (title, cls, items) => hAttr(`div.pv-ins-list.${cls}`, hAttr("div.pv-ins-list-title", title),
      items.length ? items.map((f) => finding(ctx, f, { compact: true })) : hAttr("div.pv-ins-none", "Nothing stands out clearly enough in this match."));
    const card = hAttr("section.pv-ins-card",
      hAttr("div.pv-ins-card-head", hAttr("i.pv-dot", { style: { background: playerColour(match, pid) } }), hAttr("h3", playerName(match, pid))),
      list("Strengths", "pv-ins-good", rep.strengths),
      list("Work on", "pv-ins-bad", rep.weaknesses),
      rep.partner?.length ? list("With your partner", "pv-ins-pairs-list", rep.partner) : null);
    card.style.setProperty("--pc", playerColour(match, pid));
    return card;
  }

  function method(report) {
    const kept = report.findings.length + report.observations.filter((f) => !f.descriptive).length;
    return hAttr("p.pv-note.pv-ins-method",
      `How findings are chosen: each one compares a player or pair with the other players (or the other pairs, or the opponents of the same line-up), `,
      `with Fisher's exact test for counts and a permutation test over rallies for shares and rates measured over time. `,
      `${report.tested} comparison${report.tested === 1 ? " was" : "s were"} tested on this match; ${kept} pass${kept === 1 ? "es" : ""} a Benjamini–Hochberg false-discovery control at q = ${report.q}, `,
      `which means that on average about ${Math.round(report.q * 100)}% of the findings shown may still be chance. `,
      `${report.rejected} did not pass and are not shown${report.small ? `; ${report.small} more had too small a sample to test` : ""}. `,
      `A pattern that holds for every player is shown once, as a match observation. Observations marked "descriptive" are not tested. `,
      `Ranked by size of the effect × data confidence × sample size.`);
  }

  function render(ctx) {
    const { match } = ctx;
    clear(root);
    let report;
    try { report = insightReport(match); } catch (e) { root.append(empty(`Insights unavailable: ${e.message}`)); return; }
    const S = matchSummary(match, { partnerships: run(match, "partnerships") });
    root.append(summarySection(ctx, S, report));
    if (!match.rallies?.length) { root.append(empty("No rallies in this match yet, so there is nothing to report.")); return; }

    root.append(hAttr("section.pv-ins-section", hAttr("h3.pv-h3", "Key takeaways"),
      report.top.length ? hAttr("div.pv-ins-top", report.top.map((f) => finding(ctx, f)))
        : hAttr("div.pv-ins-none", "No difference between the players holds up statistically in this match."),
      method(report)));
    const pids = (match.players ?? []).map((p) => p.id);
    root.append(hAttr("section.pv-ins-section", hAttr("h3.pv-h3", "Players"),
      hAttr("div.pv-ins-cards", pids.map((pid) => playerCard(ctx, pid, report.players[pid] ?? { strengths: [], weaknesses: [], partner: [] })))));
    if (report.observations.length) {
      root.append(hAttr("section.pv-ins-section", hAttr("h3.pv-h3", "Match observations"),
        hAttr("p.pv-note", "Patterns of the whole match, not of one player: either the same for everyone, or a plain description that is not tested."),
        hAttr("div.pv-ins-all", report.observations.map((f) => finding(ctx, f)))));
    }

    // --- all findings, with filters (collapsed: the cards above already show the best ones)
    const listEl = hAttr("div.pv-ins-all"), countEl = hAttr("span.pv-ins-count");
    const cats = CATEGORIES.filter((c) => report.findings.some((f) => f.category === c));
    if (state.category !== "all" && !cats.includes(state.category)) state.category = "all";
    const draw = () => {
      clear(listEl);
      const shown = report.findings.filter((f) => (state.player === "all" || f.players.includes(state.player))
        && (state.category === "all" || f.category === state.category) && (state.polarity === "all" || f.polarity === state.polarity));
      if (!shown.length) listEl.append(empty("No finding matches these filters."));
      for (const f of shown) listEl.append(finding(ctx, f));
      countEl.textContent = `${shown.length} of ${report.findings.length}`;
    };
    const types = [{ id: "all", label: "All" }, { id: "strength", label: "Strengths" }, { id: "weakness", label: "Work on" }, { id: "info", label: "Notes" }]
      .filter((o) => o.id === "all" || report.findings.some((f) => f.polarity === o.id));
    const details = hAttr("details.pv-ins-section.pv-ins-allwrap", { open: state.open || null },
      hAttr("summary", hAttr("span.pv-h3", "All findings, ranked"), countEl),
      hAttr("div.pv-toolbar",
        chips("Player", [{ id: "all", label: "All" }, ...pids.map((p) => ({ id: p, label: playerName(match, p), colour: playerColour(match, p) }))], state.player, (v) => { state.player = v; draw(); }),
        chips("Type", types, state.polarity, (v) => { state.polarity = v; draw(); }),
        chips("Category", [{ id: "all", label: "All" }, ...cats.map((c) => ({ id: c, label: c }))], state.category, (v) => { state.category = v; draw(); })),
      listEl);
    details.addEventListener("toggle", () => { state.open = details.open; });
    root.append(details);
    draw();
  }

  return {
    id: "insights", title: "Insights", needs: NEEDS,
    mount(el, ctx) {
      root = hAttr("div.pv-view.pv-insights");
      el.append(root);
      render(ctx);
      offs.push(...rerenderOn(ctx, NEEDS, () => !!root, render));
    },
    unmount() { offs.forEach((f) => f()); offs = []; root?.remove(); root = null; },
  };
}
