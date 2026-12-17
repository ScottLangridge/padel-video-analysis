// Player: the clock plus playlist enforcement plus one requestAnimationFrame loop.
//
// Every frame it reads the clock once, skips over time that is not in the active
// playlist (condensed mode, filters, or a view's custom clip list), and emits "frame"
// with the time. Overlay, minimap, timeline and views all hang off that one event, so
// they stay in sync and nothing polls on its own timer.
//
// Events: frame(t), rally(rally|null), playlist({clips, custom, empty}), playlistEnd,
//         notice(text), play, pause, seek(t), rate(r), source({hasVideo, error})
//
// An empty clip list is never installed: condensed mode with no matching rally plays
// everything (this.empty says why), and a custom playlist that resolves to no clip is
// refused. Otherwise "play" with no clip would pause on the next frame forever.

import { Emitter } from "../ui/emitter.js";
import { rallyAt, nextRally, prevRally } from "../model.js";
import { MediaClock } from "./clock.js";
import {
  rallyPasses, clipsForRallies, clipsForSegments, clipIndexAt, nextClip, prevClip, filtersActive,
} from "./playlist.js";

/** Seconds around a skip target that count as "arrived" (several frames at 25 fps). */
const SKIP_TOLERANCE = 0.25;

export class Player extends Emitter {
  constructor(video, match, state, { videoOffset = 0 } = {}) {
    super();
    this.match = match;
    this.state = state;
    const proxy = match.video.proxy ?? match.video.source;
    this.clock = new MediaClock(video, { duration: match.video.source.duration, fps: proxy?.fps ?? 25, offset: videoOffset });
    for (const evt of ["play", "pause", "seek", "rate", "source"]) this.clock.on(evt, (x) => this.emit(evt, x));
    this.clock.rate = state.get("rate");

    this.clips = null;        // null = play everything; never an empty array
    this.custom = null;       // {label} when a view's playlist is active
    this.empty = null;        // why condensed mode fell back to everything, or null
    this.ended = false;       // the playlist played to its end (cleared by play/seek)
    this._skipTarget = null;  // last clip start the loop seeked to (skip hysteresis)
    this._rally = undefined;
    this._lastT = -1;

    const rebuild = () => { if (!this.custom) this.rebuild(); };
    for (const k of ["condensed", "filters", "padBefore", "padAfter"]) state.on(k, rebuild);
    // A corrected result can move a rally in or out of the filtered set (e.g. "Unsure only").
    state.on("results", () => { if (filtersActive(state.get("filters"))) rebuild(); });
    state.on("rate", (r) => { this.clock.rate = r; });
    this.rebuild();

    // Start at the first play, not in the warmup.
    this.clock.seek(this.clips?.[0]?.t0 ?? match.video.warmup_end ?? 0);
    this._loop = this._loop.bind(this);
    this._raf = requestAnimationFrame(this._loop);
  }

  // -- playlist -------------------------------------------------------------------

  /** Rallies passing the filter bar. */
  filteredRallies() {
    const f = this.state.get("filters");
    return this.match.rallies.filter((r) => rallyPasses(r, f));
  }

  rebuild() {
    this.clips = null;
    this.empty = null;
    this.ended = false;
    this._skipTarget = null;
    if (this.state.get("condensed")) {
      const clips = clipsForRallies(this.filteredRallies(), this._clipOpts());
      if (clips.length) this.clips = clips;
      else this.empty = this.match.rallies.length ? "No rallies match the filters" : "No rallies detected yet";
    }
    this.emit("playlist", { clips: this.clips, custom: null, empty: this.empty });
  }

  _clipOpts() {
    return { padBefore: this.state.get("padBefore"), padAfter: this.state.get("padAfter"),
             duration: this.clock.duration };
  }

  /**
   * Play a custom list of clips (from a view). `items` is either rally ids
   * (["R003", "R017"]) or segments ([{t0, t1, rally_id?}]).
   */
  playlist(items, { label = "Custom playlist", autoplay = true, id = null } = {}) {
    if (!items?.length) { this.clearPlaylist(); return false; }
    const byId = this.match.index.rallies;
    const clips = typeof items[0] === "string"
      ? clipsForRallies(items.map((id) => byId.get(id)).filter(Boolean), this._clipOpts())
      : clipsForSegments(items, { duration: this.clock.duration });
    if (!clips.length) {
      // E.g. rally ids from before a pipeline re-run. Keep whatever was playing.
      this.emit("notice", `${label}: none of these clips exist in this match`);
      return false;
    }
    this.clips = clips;
    this.custom = { label, id };   // id: a named playlist (deep links: ?playlist=<id>)
    this.empty = null;
    this.ended = false;
    this._skipTarget = null;
    this.emit("playlist", { clips: this.clips, custom: this.custom, empty: null });
    this.clock.seek(this.clips[0].t0);
    if (autoplay) this.clock.play();
    return true;
  }

  clearPlaylist() {
    this.custom = null;
    this.rebuild();
  }

  // -- transport ------------------------------------------------------------------

  get t() { return this.clock.t; }
  get paused() { return this.clock.paused; }
  seek(t) { this._skipTarget = null; this._setEnded(false); this.clock.seek(t); }
  play() {
    // Pressing play in a gap jumps to the next clip straight away (after the end of the
    // playlist: back to the first clip).
    if (this.clips && clipIndexAt(this.clips, this.t) < 0) {
      const c = nextClip(this.clips, this.t) ?? this.clips[0];
      this._skipTarget = c.t0;
      this.clock.seek(c.t0);
    }
    this._setEnded(false);
    this.clock.play();
  }
  _setEnded(v) {
    if (this.ended === v) return;
    this.ended = v;
    this.emit("playlist", { clips: this.clips, custom: this.custom, empty: this.empty });
  }
  pause() { this.clock.pause(); }
  toggle() { this.paused ? this.play() : this.pause(); }

  nextRally() {
    const t = this.t;
    if (this.clips) { const c = nextClip(this.clips, t); if (c) this.seek(c.t0); return; }
    const r = nextRally(this.match, t);
    if (r) this.seek(Math.max(0, r.start_t - this.state.get("padBefore")));
  }

  prevRally() {
    const t = this.t;
    if (this.clips) { const c = prevClip(this.clips, t); if (c) this.seek(c.t0); return; }
    const r = prevRally(this.match, t + this.state.get("padBefore"));
    if (r) this.seek(Math.max(0, r.start_t - this.state.get("padBefore")));
  }

  /** Seek to the start of one rally (with pre-roll). */
  seekRally(id) {
    const r = this.match.index.rallies.get(id);
    if (r) this.seek(Math.max(0, r.start_t - this.state.get("padBefore")));
  }

  /** The rally on screen: the one in progress, else the one whose padded clip we're in. */
  rallyNow(t = this.t) {
    const r = rallyAt(this.match, t);
    if (r) return r;
    const pb = this.state.get("padBefore"), pa = this.state.get("padAfter");
    const rs = this.match.index.ralliesSorted;
    return rs.find((x) => t >= x.start_t - pb && t <= x.end_t + pa) ?? null;
  }

  // -- loop -----------------------------------------------------------------------

  _loop() {
    this._raf = requestAnimationFrame(this._loop);
    let t = this.clock.t;
    if (this.clips && !this.clock.paused && !this.clock.seeking) {
      if (clipIndexAt(this.clips, t) >= 0) this._skipTarget = null;
      else if (this._skipTarget != null && Math.abs(t - this._skipTarget) < SKIP_TOLERANCE) {
        // We just seeked to this clip and the browser reports a time a frame or so before
        // its start (seeks snap to frames). Treat it as inside; re-seeking would loop.
      } else {
        const c = nextClip(this.clips, t - 1e-3);
        if (c) { this._skipTarget = c.t0; this.clock.seek(c.t0); t = c.t0; }
        else { this.clock.pause(); this._setEnded(true); this.emit("playlistEnd"); }
      }
    }
    this.emit("frame", t);
    const r = this.rallyNow(t);
    if (r !== this._rally) { this._rally = r; this.emit("rally", r); }
    this._lastT = t;
  }

  destroy() { cancelAnimationFrame(this._raf); this.clock.destroy?.(); }

  /** The small, stable API views receive as ctx.player. */
  facade(app) {
    const p = this;
    return {
      seek: (t) => p.seek(t),
      play: () => p.play(),
      pause: () => p.pause(),
      toggle: () => p.toggle(),
      currentTime: () => p.t,
      get paused() { return p.paused; },
      on: (evt, cb) => p.on(evt, cb),
      seekRally: (id) => p.seekRally(id),
      nextRally: () => p.nextRally(),
      prevRally: () => p.prevRally(),
      /** Play clips and switch to the Viewer. items: rally ids or [{t0, t1, rally_id?}]. */
      playlist: (items, opts = {}) => {
        const ok = p.playlist(items, opts);
        if (ok && opts.showViewer !== false) app?.showView("viewer");
        return ok;
      },
      clearPlaylist: () => p.clearPlaylist(),
      rallyNow: () => p.rallyNow(),
      /** The video the clock plays: { url, offset (match time of its first frame) }, or null (simulated clock). */
      videoSource: () => (p.clock.hasVideo ? { url: p.clock.video.currentSrc || p.clock.video.src, offset: p.clock.offset ?? 0 } : null),
    };
  }
}
