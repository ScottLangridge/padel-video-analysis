// The Viewer: video + overlay + transport + rally ribbon + filters, with a side column
// (minimap, the rally on screen, overlay layers, roster, playback settings).
//
// The Player (and its <video>) is created by app.js and lives for the whole session, so
// other views can drive playback; this module only builds and updates the Viewer's DOM.

import { h, fmtDuration } from "../ui/dom.js";
import { END_REASON_LABELS, OUTCOME_LABELS } from "../config.js";
import { Overlay, LAYERS } from "./overlay.js";
import { Minimap } from "./minimap.js";
import { Timeline, resultColour, resultText } from "./timeline.js";
import { rallyLength } from "./playlist.js";
import { Controls } from "./controls.js";
import { renderFilters } from "../ui/filters.js";
import { renderPlayers } from "../ui/players.js";
import { toast } from "../ui/toast.js";
import { DEFAULT_FILTERS } from "../ui/store.js";

export class Viewer {
  constructor(el, { match, player, state, video }) {
    this.match = match;
    this.player = player;
    this.state = state;

    // --- DOM skeleton ---------------------------------------------------------------
    this.stage = h("div.stage", video);
    this.banner = h("div.clip-banner", { hidden: true });
    this.placeholder = h("div.novideo-note", { hidden: true });
    this.stage.append(this.banner, this.placeholder);
    const controlsEl = h("div.controls");
    this.playerCol = h("div.player-col", this.stage, controlsEl);
    const ribbonEl = h("div.ribbon");
    const filtersEl = h("div.filters");
    this.minimapEl = h("div.mm-wrap");
    this.rallyEl = h("div.rally-card");
    this.layersEl = h("div.layers");
    this.rosterEl = h("div.roster");
    this.settingsEl = h("div.settings");

    el.append(
      h("div.v-main", this.playerCol, h("section.ribbon-wrap", { "aria-label": "Rallies" }, ribbonEl, filtersEl)),
      h("aside.v-side",
        h("section.panel.mm-panel", { "aria-label": "Court" }, this.minimapEl),
        h("section.panel", h("h3", "On court"), this.rallyEl),
        h("section.panel", h("h3", "Overlay"), this.layersEl),
        h("section.panel", h("h3", "Players"), h("p.hint", "Click a name to rename."), this.rosterEl),
        h("section.panel", h("h3", "Condensed playback"), this.settingsEl)),
    );

    // --- parts ----------------------------------------------------------------------
    this.overlay = new Overlay(this.stage, match, state);
    this.minimap = new Minimap(this.minimapEl, match, state);
    this.timeline = new Timeline(ribbonEl, match, player, state);
    this.controls = new Controls(controlsEl, player, state, { fullscreenEl: this.playerCol });
    renderFilters(filtersEl, match, state);
    renderPlayers(this.rosterEl, match, state);
    this._layers();
    this._settings();

    // Clicking the picture toggles play, like every video player.
    this.stage.addEventListener("click", (e) => { if (e.target === video || e.target === this.overlay.canvas) player.toggle(); });

    player.on("frame", (t) => this.draw(t));
    player.on("rally", (r) => this._rallyCard(r));
    player.on("source", (s) => this._source(s));
    player.on("playlist", () => this._banner());
    player.on("notice", (text) => toast(text, { kind: "warn" }));
    this._banner();
    state.on("players", () => this._rallyCard(player.rallyNow()));
    this._rallyCard(player.rallyNow());
    this._source({ hasVideo: player.clock.hasVideo, error: player.clock.error });
  }

  draw(t) {
    if (this.hidden) return;
    const rally = this.player.rallyNow(t);
    this.overlay.draw(t, rally);
    this.minimap.draw(t);
    this.timeline.draw(t);
    this.controls.draw(t);
    this._shotCursor(t);
  }

  // --- side panels -------------------------------------------------------------------

  _rallyCard(r) {
    const m = this.match, P = m.index.players;
    if (!r) {
      this.rallyEl.replaceChildren(h("p.empty", "Between rallies. Press N to jump to the next one."));
      this._shotEls = [];
      return;
    }
    const reason = END_REASON_LABELS[r.end_reason] ?? r.end_reason;
    const name = (id) => P.get(id)?.name ?? "?";
    this._shotEls = r.shots.map((s) => {
      const p = P.get(s.player);
      const el = h("li.shot", {
        style: { "--c": p?.colour ?? "#888" }, title: OUTCOME_LABELS[s.outcome] ?? s.outcome,
        on: { click: () => this.player.seek(Math.max(r.start_t, (s.t ?? r.start_t) - 0.6)) },
      },
      h("span.shot-n", s.index), h("span.shot-who", p?.name ?? s.player ?? "?"),
      h("span.shot-type", s.type === "unknown" ? "" : s.type),
      s.outcome && s.outcome !== "in" ? h(`span.shot-out.${s.outcome.startsWith("out") || s.outcome === "net" ? "bad" : "good"}`,
        OUTCOME_LABELS[s.outcome] ?? s.outcome) : null);
      el.dataset.t = s.t ?? r.start_t;
      return el;
    });
    this.rallyEl.replaceChildren(
      h("div.rc-head", { style: { "--c": resultColour(r) } },
        h("b", `Rally ${r.index}`),
        h("span.rc-result", resultText(m, r, " won"))),
      h("div.rc-meta",
        h("span", fmtDuration(r.duration)), h("span", `${rallyLength(r)} shots`),
        h("span", `${name(r.server)} served`),
        h("span", r.end_reason === "let" ? reason : `${reason}${r.last_hitter ? `, ${name(r.last_hitter)}` : ""}`)),
      h("ol.shots", this._shotEls));
    this._shotIdx = -1;
  }

  _shotCursor(t) {
    const els = this._shotEls ?? [];
    let i = -1;
    for (let k = 0; k < els.length; k++) if (Number(els[k].dataset.t) <= t + 0.02) i = k;
    if (i === this._shotIdx) return;
    els[this._shotIdx]?.classList.remove("now");
    els.forEach((el, k) => el.classList.toggle("past", k < i));
    els[i]?.classList.add("now");
    els[i]?.scrollIntoView({ block: "nearest" });
    this._shotIdx = i;
  }

  _layers() {
    const draw = () => {
      this.layersEl.replaceChildren(...LAYERS.map((l) => h("label.toggle",
        h("input", { type: "checkbox", checked: this.overlay.isOn(l), on: { change: (e) => this.overlay.toggle(l.id, e.target.checked) } }),
        h("span", l.label), l.key ? h("kbd", l.key) : null)));
    };
    this.state.on("layers", draw);
    draw();
  }

  _settings() {
    const num = (key, label) => h("label.num", h("span", label),
      h("input", { type: "number", min: 0, max: 10, step: 0.5, value: this.state.get(key),
                   on: { change: (e) => this.state.set(key, Math.max(0, Math.min(10, Number(e.target.value) || 0))) } }),
      h("span.unit", "s"));
    this.settingsEl.append(
      h("p.hint", "Extra video kept around each rally."),
      h("div.nums", num("padBefore", "Before"), num("padAfter", "After")));
  }

  // --- video source + custom playlist ------------------------------------------------

  _source({ hasVideo, error }) {
    this.stage.classList.toggle("novideo", !hasVideo);
    this.placeholder.hidden = hasVideo;
    this.overlay.setForce(hasVideo ? [] : ["court"]);
    if (!hasVideo) {
      const path = this.match.video.proxy?.path ?? this.match.video.source?.path;
      this.placeholder.replaceChildren(
        h("b", "No video yet"),
        h("span", `The proxy file isn't available (${path ? `/${path}` : "no path in match.json"}). `,
          "Playback runs on a simulated clock, so the overlay, court and timeline still move."),
        error ? h("small", error) : null);
    }
  }

  _banner() {
    const p = this.player, c = p.custom;
    const btn = (text, fn) => h("button", { on: { click: (e) => { e.stopPropagation(); fn(); } } }, text);
    const parts = [];
    if (c) {
      const n = p.clips.length;
      parts.push(h("span", h("b", c.label), p.ended ? " finished" : ` ${n} clip${n === 1 ? "" : "s"}`));
      if (p.ended) parts.push(btn("Play again", () => p.play()));
      parts.push(btn("Back to all rallies", () => p.clearPlaylist()));
    } else if (p.empty) {
      // Condensed mode with nothing to play: the whole video plays instead.
      parts.push(h("span", h("b", p.empty), ", playing the full video"));
      if (this.match.rallies.length) parts.push(btn("Clear filters", () => this.state.set("filters", { ...DEFAULT_FILTERS })));
    } else if (p.ended) {
      parts.push(h("span", h("b", "End of the condensed match")));
      parts.push(btn("Play again", () => p.play()));
    }
    this.banner.hidden = !parts.length;
    this.banner.replaceChildren(...parts);
  }

  setHidden(hidden) { this.hidden = hidden; }
}

