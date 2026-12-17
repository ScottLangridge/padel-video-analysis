// The Viewer: video + overlay + transport + rally ribbon + filters, with a side column
// (minimap, the rally on screen, overlay layers, roster, playback settings).
//
// The Player (and its <video>) is created by app.js and lives for the whole session, so
// other views can drive playback; this module only builds and updates the Viewer's DOM.

import { h } from "../ui/dom.js";
import { Overlay, LAYERS } from "./overlay.js";
import { Minimap } from "./minimap.js";
import { Timeline } from "./timeline.js";
import { Controls } from "./controls.js";
import { RallyCard } from "./rallycard.js";
import { renderBanner } from "./banner.js";
import { renderFilters } from "../ui/filters.js";
import { renderPlayers } from "../ui/players.js";
import { toast } from "../ui/toast.js";
import { hasBallTrack } from "./balltrack.js";
import { momentUrl } from "../ui/urlstate.js";
import { copyLink } from "../ui/share.js";

export class Viewer {
  constructor(el, { match, player, state, video }) {
    this.match = match;
    this.player = player;
    this.state = state;

    // --- DOM skeleton ---------------------------------------------------------------
    this.stage = h("div.stage", video);
    this.banner = h("div.clip-banner", { hidden: true });
    this.placeholder = h("div.novideo-note", { hidden: true });
    this.ballChip = h("div.stage-chip", { hidden: true, title: "The ball tracker has not covered this rally yet: no ball trail or bounces" }, "No ball track");
    this.stage.append(this.banner, this.placeholder, this.ballChip);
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
        h("section.panel.rc-panel", h("h3", "On court",
          h("button.link.copy-moment", { type: "button", title: "Copy a link that opens this match at this moment (and the playlist playing)",
            on: { click: () => this.copyMoment() } }, "Copy link to this moment")), this.rallyEl),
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
    this.rosterEl.after(renderPlayers(this.rosterEl, match, state));   // + its "Reset local edits" button
    this.rallyCard = new RallyCard(this.rallyEl, { match, player, state });
    this._layers();
    this._settings();

    // Clicking the picture toggles play, like every video player.
    this.stage.addEventListener("click", (e) => { if (e.target === video || e.target === this.overlay.canvas) player.toggle(); });

    player.on("frame", (t) => this.draw(t));
    player.on("rally", (r) => { this.rallyCard.render(r); this._ballChip(r); });
    state.on("results", () => this.rallyCard.render(player.rallyNow()));
    state.on("filters", () => this.rallyCard.render(player.rallyNow()));
    state.on("layers", () => this._ballChip(player.rallyNow()));
    player.on("source", (s) => this._source(s));
    player.on("playlist", () => this._banner());
    player.on("notice", (text) => toast(text, { kind: "warn" }));
    this._banner();
    state.on("players", () => this.rallyCard.render(player.rallyNow()));
    this.rallyCard.render(player.rallyNow());
    this._source({ hasVideo: player.clock.hasVideo, error: player.clock.error });
    this._ballChip(player.rallyNow());
  }

  /** "No ball track" chip on the picture when the ball layers are on but this rally has no ball data. */
  _ballChip(r) {
    const wants = ["trail", "bounces"].some((id) => this.overlay.isOn(LAYERS.find((l) => l.id === id) ?? {}));
    this.ballChip.hidden = !r || !wants || hasBallTrack(this.match, r);
  }

  draw(t) {
    if (this.hidden) return;
    const picture = this.player.clock.frameTime(t);
    this.overlay.draw(picture, this.player.rallyNow(picture));
    this.minimap.draw(picture);
    this.timeline.draw(t);
    this.controls.draw(t);
    this.rallyCard.drawCursor(t);
  }

  // --- side panels -------------------------------------------------------------------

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
        ...(error ? [h("small", error)] : []));
    }
  }

  _banner() { renderBanner(this.banner, this.player, this.match, this.state); }

  /** Copy a deep link to the moment on screen (ui/urlstate.js). */
  copyMoment() {
    const p = this.player;
    copyLink(momentUrl(location.href, { match: this.state.get("matchId"), view: "viewer", t: p.t,
      rally: p.rallyNow()?.id, playlist: p.custom?.id }), "Link to this moment");
  }

  setHidden(hidden) { this.hidden = hidden; }
}

