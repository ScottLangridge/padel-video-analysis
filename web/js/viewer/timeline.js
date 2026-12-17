// Rally ribbon: one block per rally under the video.
//
// Condensed layout: blocks sit edge to edge, width proportional to rally duration, so
// the ribbon reads as "the match without the dead time". Raw layout: blocks sit at their
// real position on the full video timeline, with warmup and changeovers shaded.
// Colour = winning team; filtered-out rallies are dimmed and skipped by the player.
// A rally whose winner is uncertain (confidence.js isTentative) is hatched and paler; a
// result corrected by hand gets a white cap. Game boundaries get a tick above the ribbon,
// labelled with the game score where there is room (set starts always win the space).

import { TEAM_COLOURS, END_REASON_LABELS } from "../config.js";
import { h, fmtTime, fmtDuration, clamp } from "../ui/dom.js";
import { rallyPasses } from "../ui/rallyfilter.js";
import { rallyShotCount } from "../model.js";
import { tooltip } from "../ui/tooltip.js";
import { isTentative, isCorrected, isVerified, winnerConfidence, winnerCandidates, candidatesDisagree, confText, scoreSure } from "../confidence.js";
import { rallyTeamLabel } from "../analyses/lineups.js";
import { scoreLine } from "../ui/scoreboard.js";
import { hasBallTrack } from "./balltrack.js";

export class Timeline {
  constructor(el, match, player, state) {
    this.match = match;
    this.player = player;
    this.state = state;
    this.el = el;
    this.games = h("div.rb-games");
    this.track = h("div.rb-track", { role: "slider", "aria-label": "Match timeline", tabindex: "-1" });
    this.playhead = h("div.rb-playhead");
    this.track.append(this.playhead);
    this.axis = h("div.rb-axis");
    el.append(this.games, this.track, this.axis);

    this.layout = [];
    this._bindPointer();
    for (const k of ["condensed", "filters", "players", "results"]) state.on(k, () => this.render());
    player.on("rally", (r) => this._markCurrent(r));
    player.on("playlist", () => this.render());
    // Game labels depend on the pixel width (they are thinned out to avoid overlaps). The width
    // comes from the ResizeObserver (after layout): reading it here would force a layout.
    this.width = 0;
    new ResizeObserver(() => { const nw = this.track.clientWidth; if (Math.abs(nw - this.width) > 4) { this.width = nw; this._games(); } }).observe(this.track);
    this.render();
  }

  get condensed() { return this.state.get("condensed"); }

  /** Compute each rally's [x0, x1] as fractions of the track width. */
  _computeLayout() {
    const rs = this.match.index.ralliesSorted;
    const dur = this.match.video.source.duration;
    if (this.condensed) {
      const total = rs.reduce((s, r) => s + r.duration, 0) || 1;
      let acc = 0;
      return rs.map((r) => {
        const x0 = acc / total; acc += r.duration;
        return { r, x0, x1: acc / total };
      });
    }
    return rs.map((r) => ({ r, x0: r.start_t / dur, x1: r.end_t / dur }));
  }

  render() {
    const f = this.state.get("filters");
    const custom = this.player.custom ? new Set(this.player.clips.flatMap((c) => c.rallyIds)) : null;
    this.layout = this._computeLayout();
    this.track.querySelectorAll(".rb-block, .rb-seg").forEach((n) => n.remove());
    this.games.replaceChildren();
    this.axis.replaceChildren();
    this.track.classList.toggle("raw", !this.condensed);

    if (!this.condensed) {
      const dur = this.match.video.source.duration;
      for (const s of this.match.segments) {
        if (s.kind === "play" || s.kind === "dead") continue;
        this.track.prepend(h(`div.rb-seg.${s.kind}`, {
          style: { left: pct(s.t0 / dur), width: pct((s.t1 - s.t0) / dur) }, title: s.kind,
        }));
      }
    }

    const frag = document.createDocumentFragment();
    for (const L of this.layout) {
      const r = L.r;
      const on = custom ? custom.has(r.id) : rallyPasses(r, f);
      const b = h("div.rb-block", {
        dataset: { id: r.id },
        style: { left: pct(L.x0), width: pct(L.x1 - L.x0), "--c": resultColour(r) },
      });
      if (!on) b.classList.add("off");
      if (!r.winner_team) b.classList.add(r.end_reason === "let" ? "let" : "unknown");
      else if (isTentative(r)) b.classList.add("tentative");
      if (isCorrected(r)) b.classList.add("manual");
      if (isVerified(r)) b.classList.add("verified");
      // Shot ticks (condensed layout only: in raw mode blocks are too thin). One element per
      // block, a 1 px background image per shot: a node per shot made the first layout slow.
      if (this.condensed && r.duration > 0) {
        const xs = r.shots.filter((s) => s.t != null).map((s) => pct((s.t - r.start_t) / r.duration));
        if (xs.length) {
          const ticks = h("i.rb-shots");
          ticks.style.backgroundImage = xs.map(() => "linear-gradient(var(--tick), var(--tick))").join(",");
          ticks.style.backgroundPosition = xs.map((x) => `${x} 100%`).join(",");
          b.append(ticks);
        }
      }
      frag.append(b);
    }
    this.track.append(frag);
    this._games();
    this._axis();
    this._markCurrent(this.player.rallyNow());
  }

  /** Game ticks above the ribbon: every game start gets a tick; labels only where they fit. */
  _games() {
    this.games.replaceChildren();
    const width = this.width;
    if (!width) return;                       // not laid out yet: the ResizeObserver calls again
    const MIN_GAP = 34;                       // px between label starts
    let prevKey = null, lastLabelX = -Infinity;
    const ticks = [];
    for (const L of this.layout) {
      const sb = L.r.score_before, g = sb?.games;
      if (!g) continue;
      const set = (sb.sets?.length ?? 0) + 1;
      const key = `${set}:${g.join("-")}`;
      if (key === prevKey) continue;
      ticks.push({ x: L.x0, set, newSet: !prevKey || Number(prevKey.split(":")[0]) !== set, text: g.join("–") });
      prevKey = key;
    }
    for (const tk of ticks) {
      const px = tk.x * width;
      // A set start always gets its label; a game label must not crowd the previous label
      // or run into the next set's label.
      const nextSet = ticks.find((o) => o.newSet && o.x > tk.x);
      const room = (nextSet ? nextSet.x * width : Infinity) - px;
      const show = tk.newSet || (px - lastLabelX >= MIN_GAP && room >= MIN_GAP);
      if (show) lastLabelX = px;
      this.games.append(h(`span.rb-game${tk.newSet ? ".set" : ""}${show ? "" : ".bare"}`, { style: { left: pct(tk.x) } },
        show ? (tk.newSet ? `Set ${tk.set}` : tk.text) : null));
    }
  }

  _axis() {
    if (this.condensed) {
      // Rally numbers every ~10 rallies.
      const n = this.layout.length;
      const step = n > 120 ? 20 : n > 50 ? 10 : 5;
      for (const L of this.layout) {
        if (L.r.index % step === 0 || L.r.index === 1) {
          this.axis.append(h("span", { style: { left: pct(L.x0) } }, `#${L.r.index}`));
        }
      }
    } else {
      const dur = this.match.video.source.duration;
      for (let t = 0; t < dur; t += 600) this.axis.append(h("span", { style: { left: pct(t / dur) } }, fmtTime(t)));
    }
  }

  _markCurrent(r) {
    this.track.querySelector(".rb-block.cur")?.classList.remove("cur");
    if (r) this.track.querySelector(`.rb-block[data-id="${r.id}"]`)?.classList.add("cur");
  }

  /** Time -> fraction of track width. */
  xOf(t) {
    if (!this.condensed) return t / this.match.video.source.duration;
    const L = this.layout;
    if (!L.length || t <= L[0].r.start_t) return 0;
    for (const b of L) {
      if (t < b.r.start_t) return b.x0;                       // in the gap before b
      if (t <= b.r.end_t) return b.x0 + (b.x1 - b.x0) * ((t - b.r.start_t) / (b.r.duration || 1));
    }
    return 1;
  }

  /** Fraction of track width -> {t, rally}. */
  tOf(x) {
    x = clamp(x, 0, 1);
    if (!this.condensed) {
      const t = x * this.match.video.source.duration;
      return { t, rally: this.layout.find((b) => t >= b.r.start_t && t <= b.r.end_t)?.r ?? null };
    }
    const b = this.layout.find((b) => x >= b.x0 && x < b.x1) ?? this.layout[this.layout.length - 1];
    if (!b) return { t: 0, rally: null };
    return { t: b.r.start_t + ((x - b.x0) / (b.x1 - b.x0 || 1)) * b.r.duration, rally: b.r };
  }

  draw(t) {
    this.playhead.style.left = pct(this.xOf(t));
  }

  _bindPointer() {
    const frac = (e) => {
      const rect = this.track.getBoundingClientRect();
      return (e.clientX - rect.left) / rect.width;
    };
    let dragging = false;
    const seekTo = (e) => {
      const { t, rally } = this.tOf(frac(e));
      // A click on the first fifth of a block starts the rally with its pre-roll.
      const L = rally && this.layout.find((b) => b.r === rally);
      if (L && this.condensed && !dragging && frac(e) - L.x0 < (L.x1 - L.x0) * 0.2) this.player.seekRally(rally.id);
      else this.player.seek(t);
    };
    this.track.addEventListener("pointerdown", (e) => {
      this.track.setPointerCapture(e.pointerId);
      seekTo(e);
      dragging = true;
    });
    this.track.addEventListener("pointermove", (e) => {
      if (dragging) { seekTo(e); return; }
      const { t, rally } = this.tOf(frac(e));
      if (!rally) { tooltip.hide(); return; }
      tooltip.show(e.clientX, this.track.getBoundingClientRect().top, this._tip(rally, t));
    });
    const end = () => { dragging = false; };
    this.track.addEventListener("pointerup", end);
    this.track.addEventListener("pointercancel", end);
    this.track.addEventListener("pointerleave", () => tooltip.hide());
  }

  _tip(r, t) {
    const m = this.match, players = m.index.players;
    const name = (id) => players.get(id)?.name ?? "?";
    const last = players.get(r.last_hitter)?.name;
    const reason = END_REASON_LABELS[r.end_reason] ?? r.end_reason ?? "?";
    const sure = !isTentative(r);
    const conf = winnerConfidence(r);
    const cands = winnerCandidates(r);
    const disagree = candidatesDisagree(r);
    const winnerLine = isVerified(r) ? "Verified by you" : isCorrected(r) ? "Corrected by hand"
      : r.winner_team ? `${confText(conf)} sure${disagree ? ", methods disagree" : ""}` : null;
    const score = r.score_before ? scoreLine(r.score_before) : null;
    return h("div.tip-rally",
      h("div.tip-head", { style: { "--c": resultColour(r) } },
        h("b", `Rally ${r.index}`), h("span", resultText(m, r, " won"))),
      winnerLine ? h(`div.tip-conf${sure ? "" : ".unsure"}`, winnerLine) : null,
      !isCorrected(r) && !isVerified(r) && cands.length && (disagree || !sure) ? h("ul.tip-cands", cands.map((c) =>
        h("li", { style: { "--c": TEAM_COLOURS[c.team] } }, h("span", c.label), h("b", rallyTeamLabel(m, r, c.team))))) : null,
      h("dl",
        h("dt", "Duration"), h("dd", fmtDuration(r.duration)),
        h("dt", "Shots"), h("dd", rallyShotCount(r)),
        h("dt", "Served by"), h("dd", name(r.server)),
        h("dt", "Ended"), h("dd", last && r.end_reason !== "let" ? `${reason}, ${last}` : reason),
        score && [h("dt", "Score before"), h("dd", score, scoreSure(r) ? null : h("span.tip-q", { title: "Reconstructed from uncertain results" }, " ?"))],
        hasBallTrack(m, r) ? null : [h("dt", "Ball"), h("dd.tip-faint", "no ball track")],
        h("dt", "At"), h("dd", fmtTime(t))),
      h("div.tip-hint", "Click to play · edit the result in the side panel"));
  }
}

const pct = (f) => `${(f * 100).toFixed(4)}%`;

/** Colour for a rally's result: the winning team, a let, or unknown (winner_team null
 *  means "let OR unknown"; only end_reason "let" makes it a let). */
export function resultColour(r) {
  if (r.winner_team) return TEAM_COLOURS[r.winner_team];
  return r.end_reason === "let" ? "var(--let)" : "var(--unknown)";
}

/** "Team A won" style text for a rally's result (the pair's names when partners rotate). */
export function resultText(match, r, suffix = "") {
  if (r.winner_team) return `${rallyTeamLabel(match, r, r.winner_team)}${suffix}`;
  if (r.not_a_point === true) return "Not a point";
  return r.end_reason === "let" ? "No point (let)" : "Result unknown";
}
