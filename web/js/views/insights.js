// Insights view: the auto-generated match report. A summary of the match (score by set with
// the pairs of each set, points per pair, duration, rallies, longest rally), the key
// takeaways, a card per player (top strengths, top things to work on) and the full ranked
// list of findings with filters. Every finding plays its clips. Findings come from
// insights/engine.js (rules in insights/rules/).
import { run } from "../analyses/index.js";
import { generate, CATEGORIES } from "../insights/engine.js";
import { matchSummary } from "../insights/summary.js";
import { pairName } from "../analyses/lineups.js";
import { h, clear, playerName, playerColour, teamColour, play, chips, empty, fmtTime, fracText, fmtStat } from "./common.js";

const isNum = (x) => typeof x === "number" && Number.isFinite(x);

// The view's own stylesheet, loaded once in the browser.
if (typeof document !== "undefined" && !document.querySelector("link[data-pv-insights]")) {
  const link = document.createElement("link");
  link.rel = "stylesheet";
  link.href = new URL("../../css/insights.css", import.meta.url).href;
  link.dataset.pvInsights = "";
  document.head.append(link);
}

const POLARITY = {
  strength: { mark: "+", label: "Strength" },
  weakness: { mark: "−", label: "Work on" },
  info: { mark: "i", label: "Note" },
};

export default function insightsView() {
  let root = null, offs = [];
  const state = { player: "all", category: "all", polarity: "all" };

  function playBtn(ctx, f, label) {
    const n = f.clips.length;
    const b = h("button.pv-ins-play", { type: "button", title: n ? `Play ${n} clip${n === 1 ? "" : "s"}` : "No clips",
      "aria-label": n ? `Play ${n} clip${n === 1 ? "" : "s"}: ${label}` : "No clips", disabled: !n || null }, "▶");
    b.addEventListener("click", (e) => { e.stopPropagation(); play(ctx, f.clips, label); });
    return b;
  }

  function finding(ctx, f, { compact = false } = {}) {
    const p = POLARITY[f.polarity] ?? POLARITY.info;
    const short = f.headline.length > 80 ? `${f.headline.slice(0, 77)}…` : f.headline;
    const note = f.dataNote ?? (f.lowConfidence ? "Rests on low-confidence data: check the clips." : null);
    return h(`article.pv-ins-item.pv-ins-${f.polarity}${compact ? ".pv-ins-compact" : ""}`, { dataset: { rule: f.rule } },
      playBtn(ctx, f, short),
      h("div.pv-ins-body",
        h("div.pv-ins-head", compact ? null : h("span.pv-ins-mark", { title: p.label, "aria-label": p.label }, p.mark), h("span", f.headline),
          compact && note ? h("span.pv-ins-warn", { title: note, "aria-label": note }, " ⚠") : null),
        compact ? null : h("div.pv-ins-detail", f.detail ?? ""),
        compact ? null : h("div.pv-ins-meta",
          h("span.pv-ins-cat", f.category),
          f.players.map((id) => h("span.pv-ptag", h("i.pv-dot", { style: { background: playerColour(ctx.match, id) } }), playerName(ctx.match, id))),
          h("span.pv-ins-n", `${f.clips.length} clip${f.clips.length === 1 ? "" : "s"}`)),
        !compact && note ? h("div.pv-ins-note", `⚠ ${note}`) : null));
  }

  function stat(label, value, sub, onClick) {
    const el = h("div.pv-ins-stat", h("div.pv-ins-stat-label", label), h("div.pv-ins-stat-value", value), sub ? h("div.pv-ins-stat-sub", sub) : null);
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
    const pairTag = (ids, team) => h("span.pv-ins-pair", h("i.pv-dot.pv-dot-sq", { style: { background: teamColour(team) } }), pairName(match, ids));
    const scoreBox = score ? h("div.pv-ins-score",
      h("table.pv-ins-sets", h("tbody", score.sets.map((st) => {
        const [a, b] = st.games, wA = st.done && a > b, wB = st.done && b > a;
        return h("tr",
          h("th", { scope: "row" }, `Set ${st.set}`, st.done ? null : h("span.pv-ins-unf", " unfinished")),
          h("td.pv-ins-side.pv-ins-left", pairTag(st.pairs.A, "A")),
          h(`td.pv-ins-games${wA ? ".won" : ""}`, String(a)),
          h("td.pv-ins-dash", "–"),
          h(`td.pv-ins-games${wB ? ".won" : ""}`, String(b)),
          h("td.pv-ins-side", pairTag(st.pairs.B, "B")));
      }))),
      !score.sure ? h("div.pv-ins-q", `? Score reconstructed from the video (confidence ${isNum(score.confidence) ? `${Math.round(score.confidence * 100)}%` : "unknown"}); it may be off by a game.`) : null)
      : h("div.pv-ins-q", "No score in the data.");

    const L = S.longest;
    const stats = h("div.pv-ins-stats",
      stat("Duration", isNum(S.duration) ? fmtTime(S.duration) : "n/a", isNum(S.playTime) ? `${fmtTime(S.playTime)} of it in play` : null),
      stat("Rallies", String(S.rallies), `${S.decided} decided${S.unsure ? `, ${S.unsure} unsure` : ""}`),
      L ? stat("Longest rally", `${L.shots} shots`, `rally ${L.rally.index ?? L.rally.id}, ${L.duration.toFixed(0)} s · ▶ play`, () => play(ctx, [L.clip], L.clip.label)) : null);

    const pairs = S.pairs.length ? h("div.pv-ins-pairs", S.pairs.map((p) => {
      const won = p.won, w = isNum(won.v) ? won.v : 0;
      const el = h("div.pv-ins-pairrow",
        h("div.pv-ins-pairname", pairName(match, p.players), h("span.pv-ins-setlabel", p.sets.length ? ` set${p.sets.length > 1 ? "s" : ""} ${p.sets.join(", ")}` : "")),
        h("div.pv-wl", h("span.pv-wl-won", { style: { width: `${(w * 100).toFixed(1)}%` } }), h("span.pv-wl-mid")),
        h("div.pv-ins-pairval", fmtStat(won, "pct"), h("span.pv-frac", ` ${fracText(won)}`)));
      if (p.clips?.length) {
        el.classList.add("pv-play"); el.title = `Play the ${p.clips.length} points won`;
        el.addEventListener("click", () => play(ctx, p.clips, `${pairName(match, p.players)}: points won`));
      }
      return el;
    })) : null;

    let date = S.recorded ? new Date(S.recorded) : null;
    if (date && (Number.isNaN(+date) || String(S.title).includes(String(date.getFullYear())))) date = null;   // the title usually has it
    return h("section.pv-ins-summary",
      h("div.pv-ins-title", h("h2", "Match report"),
        h("div.pv-ins-sub", [S.title, date ? date.toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" }) : null].filter(Boolean).join(" · "))),
      h("div.pv-ins-summary-grid",
        h("div.pv-ins-block", h("div.pv-ins-block-title", "Score"), scoreBox),
        h("div.pv-ins-block", h("div.pv-ins-block-title", "Points won per pair"), pairs ?? h("div.pv-ins-none", "No decided points.")),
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
    return h("details.pv-ins-datanote", h("summary", `⚠ Data confidence: ${items.length} note${items.length > 1 ? "s" : ""}. Findings that rest on weak data are marked ⚠.`),
      h("ul", items.map((t) => h("li", t))));
  }

  function playerCard(ctx, pid, rep) {
    const { match } = ctx;
    const list = (title, cls, items) => h(`div.pv-ins-list.${cls}`, h("div.pv-ins-list-title", title),
      items.length ? items.map((f) => finding(ctx, f, { compact: true })) : h("div.pv-ins-none", "Nothing stands out clearly enough in this match."));
    const card = h("section.pv-ins-card",
      h("div.pv-ins-card-head", h("i.pv-dot", { style: { background: playerColour(match, pid) } }), h("h3", playerName(match, pid))),
      list("Strengths", "pv-ins-good", rep.strengths),
      list("Work on", "pv-ins-bad", rep.weaknesses));
    card.style.setProperty("--pc", playerColour(match, pid));
    return card;
  }

  function render(ctx) {
    const { match } = ctx;
    clear(root);
    let report;
    try { report = generate(match, { run }); } catch (e) { root.append(empty(`Insights unavailable: ${e.message}`)); return; }
    const S = matchSummary(match, { partnerships: run(match, "partnerships") });
    root.append(summarySection(ctx, S, report));
    if (!match.rallies?.length) { root.append(empty("No rallies in this match yet, so there is nothing to report.")); return; }

    if (report.top.length) {
      root.append(h("section.pv-ins-section", h("h3.pv-h3", "Key takeaways"), h("div.pv-ins-top", report.top.map((f) => finding(ctx, f)))));
    }
    const pids = (match.players ?? []).map((p) => p.id);
    root.append(h("section.pv-ins-section", h("h3.pv-h3", "Players"),
      h("div.pv-ins-cards", pids.map((pid) => playerCard(ctx, pid, report.players[pid] ?? { strengths: [], weaknesses: [] })))));

    // --- all findings, with filters
    const listEl = h("div.pv-ins-all"), countEl = h("span.pv-ins-count");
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
    root.append(h("section.pv-ins-section",
      h("div.pv-ins-allhead", h("h3.pv-h3", "All findings, ranked"), countEl),
      h("div.pv-toolbar",
        chips("Player", [{ id: "all", label: "All" }, ...pids.map((p) => ({ id: p, label: playerName(match, p), colour: playerColour(match, p) }))], state.player, (v) => { state.player = v; draw(); }),
        chips("Type", types, state.polarity, (v) => { state.polarity = v; draw(); }),
        chips("Category", [{ id: "all", label: "All" }, ...cats.map((c) => ({ id: c, label: c }))], state.category, (v) => { state.category = v; draw(); })),
      listEl,
      h("p.pv-note", `Ranked by size of the effect × data confidence × sample size. A finding needs at least 8–20 points or shots behind it (depending on the rule), and a difference must hold up statistically (80% Wilson intervals that do not overlap).${report.rejected ? ` ${report.rejected} weaker candidate${report.rejected === 1 ? " was" : "s were"} left out.` : ""}`)));
    draw();
  }

  return {
    id: "insights", title: "Insights",
    mount(el, ctx) {
      root = h("div.pv-view.pv-insights");
      el.append(root);
      render(ctx);
      for (const evt of ["players", "results"]) {
        const off = ctx.state?.on?.(evt, () => { if (root) render(ctx); });
        if (typeof off === "function") offs.push(off);
      }
    },
    unmount() { offs.forEach((f) => f()); offs = []; root?.remove(); root = null; },
  };
}
