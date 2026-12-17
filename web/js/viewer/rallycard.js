// The Viewer's "On court" card: the rally on screen with its shot list (the shot at the playhead
// highlighted and kept in view), the winner / end-reason editor (saved to overrides.json through
// ui/results.js) and the "Review N unsure results" shortcut. The Viewer decides when it renders.

import { h, fmtDuration } from "../ui/dom.js";
import { END_REASON_LABELS, OUTCOME_LABELS, TEAM_COLOURS } from "../config.js";
import { resultColour, resultText } from "./timeline.js";
import { rallyLength } from "../ui/rallyfilter.js";
import { isTentative, isCorrected, winnerConfidence, winnerCandidates, candidatesDisagree, confText } from "../confidence.js";
import { END_REASONS } from "../corrections.js";
import { setResult, revertToPipeline } from "../ui/results.js";
import { rallyLineup } from "../analyses/lineups.js";
import { hasBallTrack } from "./balltrack.js";

export class RallyCard {
  constructor(el, { match, player, state }) {
    this.el = el;
    this.match = match;
    this.player = player;
    this.state = state;
  }

  /** Show rally r (null: between rallies). */
  render(r) {
    const m = this.match, P = m.index.players;
    if (!r) {
      this.el.replaceChildren(h("p.empty", "Between rallies. Press N to jump to the next one."));
      this._shotEls = [];
      return;
    }
    const reason = END_REASON_LABELS[r.end_reason] ?? r.end_reason;
    const name = (id) => P.get(id)?.name ?? "?";
    this._shotEls = r.shots.map((s) => {
      const p = P.get(s.player);
      const bad = s.fault || ["out_left", "out_right", "out_back", "net"].includes(s.outcome);
      const el = h("li.shot", {
        style: { "--c": p?.colour ?? "#888" }, title: OUTCOME_LABELS[s.outcome] ?? s.outcome,
        on: { click: () => this.player.seek(Math.max(r.start_t, (s.t ?? r.start_t) - 0.6)) },
      },
      h("span.shot-n", s.index), h("span.shot-who", p?.name ?? s.player ?? "?"),
      h("span.shot-type", s.type === "unknown" ? "" : s.type),
      s.outcome && s.outcome !== "in" ? h(`span.shot-out.${bad ? "bad" : s.outcome === "winner" ? "good" : "neutral"}`,
        OUTCOME_LABELS[s.outcome] ?? s.outcome) : null);
      el.dataset.t = s.t ?? r.start_t;
      return el;
    });
    this.el.replaceChildren(
      h("div.rc-head", { style: { "--c": resultColour(r) } },
        h("b", `Rally ${r.index}`),
        h("span.rc-result", { title: resultText(m, r, " won") }, resultText(m, r, " won"))),
      h("div.rc-meta",
        h("span", fmtDuration(r.duration)), h("span", `${rallyLength(r)} shots`),
        h("span", `${name(r.server)} served`),
        h("span", r.end_reason === "let" ? reason : `${reason}${r.last_hitter ? `, ${name(r.last_hitter)}` : ""}`),
        hasBallTrack(m, r) ? null : h("span.rc-noball", { title: "The ball tracker has not covered this rally yet" }, "no ball track")),
      this._resultEditor(r),
      h("ol.shots", this._shotEls));
    this._shotIdx = -1;
  }

  /** Winner / end-reason correction for the rally on screen (saved to overrides.json). */
  _resultEditor(r) {
    const m = this.match, state = this.state;
    const lu = rallyLineup(m, r);
    const pair = (t) => lu[t].map((id) => m.index.players.get(id)?.name ?? id).join(" & ");
    const tentative = isTentative(r), corrected = isCorrected(r);
    const winner = r.winner_team ?? (r.end_reason === "let" ? "let" : "unknown");
    const btn = (id, text, opts = {}) => h(`button.rw-btn${winner === id ? ".on" : ""}`, {
      type: "button", title: opts.title ?? null, "aria-pressed": String(winner === id),
      style: opts.colour ? { "--c": opts.colour } : null,
      on: { click: () => setResult(m, state, r, { winner: id }) },
    }, opts.colour ? h("i.rw-dot") : null, h("span.rw-text", text), opts.key ? h("kbd", opts.key) : null);
    const conf = winnerConfidence(r);
    const cands = winnerCandidates(r);
    const status = corrected ? h("span.rw-status.ok", "✓ checked by you")
      : r.winner_team ? h(`span.rw-status${tentative ? ".unsure" : ""}`,
          { title: cands.length ? cands.map((c) => `${c.label}: ${pair(c.team)}`).join("\n") : null },
          `${confText(conf)} sure${candidatesDisagree(r) ? ", methods disagree" : ""}`)
      : h("span.rw-status.unsure", "no winner");
    const select = h("select.rw-reason", { "aria-label": "End reason",
      on: { change: (e) => setResult(m, state, r, { endReason: e.target.value }) } },
      END_REASONS.map((id) => h("option", { value: id, selected: id === (r.end_reason ?? "unknown") }, END_REASON_LABELS[id] ?? id)));
    return h(`div.rc-edit${tentative ? ".tentative" : ""}`,
      h("div.rw-head", h("span", "Who won?"), status),
      h("div.rw-btns",
        btn("A", pair("A"), { colour: TEAM_COLOURS.A, key: "A", title: `${pair("A")} won the point (A)` }),
        btn("B", pair("B"), { colour: TEAM_COLOURS.B, key: "B", title: `${pair("B")} won the point (B)` })),
      h("div.rw-row",
        h("label.rw-sel", h("span", "Ended by"), select),
        h("div.rw-minor",
          btn("let", "Let", { title: "No point: the rally is replayed" }),
          btn("unknown", "?", { title: "Winner unknown" }))),
      corrected ? null : this._reviewLink(),
      corrected ? h("button.link.rw-revert", { type: "button", on: { click: () => revertToPipeline(m, state, r) } }, "Back to the detected result") : null);
  }

  /** "Review N unsure results": play only the unsure rallies (filter bar Result: Unsure only). */
  _reviewLink() {
    const f = this.state.get("filters");
    const n = this.match.rallies.filter((x) => isTentative(x)).length;
    if (!n) return null;
    if (f.confidence === "unsure") return h("span.rw-hint", `${n} unsure left · A / B sets the winner`);
    return h("button.link.rw-revert", { type: "button", title: "Condensed playback of the unsure rallies only; A / B set the winner",
      on: { click: () => { this.state.set("condensed", true); this.state.patch("filters", { confidence: "unsure" }); } } },
      `Review the ${n} unsure results`);
  }

  /** Highlight the shot at time t and keep it scrolled into the list. */
  drawCursor(t) {
    const els = this._shotEls ?? [];
    let i = -1;
    for (let k = 0; k < els.length; k++) if (Number(els[k].dataset.t) <= t + 0.02) i = k;
    if (i === this._shotIdx) return;
    els[this._shotIdx]?.classList.remove("now");
    els.forEach((el, k) => el.classList.toggle("past", k < i));
    els[i]?.classList.add("now");
    // Scroll the shot list only (scrollIntoView would also scroll the page).
    const el = els[i], list = el?.parentElement;
    if (el && list) {
      if (el.offsetTop < list.scrollTop) list.scrollTop = el.offsetTop;
      else if (el.offsetTop + el.offsetHeight > list.scrollTop + list.clientHeight) list.scrollTop = el.offsetTop + el.offsetHeight - list.clientHeight;
    }
    this._shotIdx = i;
  }
}
