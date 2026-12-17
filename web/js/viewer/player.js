// Player: the clock plus playlist enforcement plus one requestAnimationFrame loop.
//
// Every frame it reads the clock once, skips over time that is not in the active
// playlist (condensed mode, filters, or a view's custom clip list), and emits "frame"
// with the time. Overlay, minimap, timeline and views all hang off that one event, so
// they stay in sync and nothing polls on its own timer.
//
// Events: frame(t), rally(rally|null), playlist({clips, custom, label}), play, pause,
//         seek(t), rate(r), source({hasVideo, error})

import { Emitter } from "../ui/emitter.js";
import { rallyAt, nextRally, prevRally } from "../model.js";
import { MediaClock } from "./clock.js";
import {
  rallyPasses, clipsForRallies, clipsForSegments, clipIndexAt, nextClip, prevClip,
} from "./playlist.js";

export class Player extends Emitter {
  constructor(video, match, state) {
    super();
    this.match = match;
    this.state = state;
    const proxy = match.video.proxy ?? match.video.source;
    this.clock = new MediaClock(video, { duration: match.video.source.duration, fps: proxy?.fps ?? 25 });
    for (const evt of ["play", "pause", "seek", "rate", "source"]) this.clock.on(evt, (x) => this.emit(evt, x));
    this.clock.rate = state.get("rate");

    this.clips = null;        // null = play everything
    this.custom = null;       // {label} when a view's playlist is active
    this._rally = undefined;
    this._lastT = -1;

    const rebuild = () => { if (!this.custom) this.rebuild(); };
    for (const k of ["condensed", "filters", "padBefore", "padAfter"]) state.on(k, rebuild);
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
    this.clips = this.state.get("condensed")
      ? clipsForRallies(this.filteredRallies(), this._clipOpts())
      : null;
    this.emit("playlist", { clips: this.clips, custom: null });
  }

  _clipOpts() {
    return { padBefore: this.state.get("padBefore"), padAfter: this.state.get("padAfter"),
             duration: this.clock.duration };
  }

  /**
   * Play a custom list of clips (from a view). `items` is either rally ids
   * (["R003", "R017"]) or segments ([{t0, t1, rally_id?}]).
   */
  playlist(items, { label = "Custom playlist", autoplay = true } = {}) {
    if (!items?.length) return this.clearPlaylist();
    const byId = this.match.index.rallies;
    this.clips = typeof items[0] === "string"
      ? clipsForRallies(items.map((id) => byId.get(id)).filter(Boolean), this._clipOpts())
      : clipsForSegments(items, { duration: this.clock.duration });
    this.custom = { label };
    this.emit("playlist", { clips: this.clips, custom: this.custom });
    if (this.clips.length) {
      this.clock.seek(this.clips[0].t0);
      if (autoplay) this.clock.play();
    }
  }

  clearPlaylist() {
    this.custom = null;
    this.rebuild();
  }

  // -- transport ------------------------------------------------------------------

  get t() { return this.clock.t; }
  get paused() { return this.clock.paused; }
  seek(t) { this.clock.seek(t); }
  play() {
    // Pressing play in a gap jumps to the next clip straight away.
    if (this.clips && clipIndexAt(this.clips, this.t) < 0) {
      const c = nextClip(this.clips, this.t) ?? this.clips[0];
      if (c) this.clock.seek(c.t0);
    }
    this.clock.play();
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
      if (clipIndexAt(this.clips, t) < 0) {
        const c = nextClip(this.clips, t - 1e-3);
        if (c) { this.clock.seek(c.t0); t = c.t0; }
        else { this.clock.pause(); this.emit("playlistEnd"); }
      }
    }
    this.emit("frame", t);
    const r = this.rallyNow(t);
    if (r !== this._rally) { this._rally = r; this.emit("rally", r); }
    this._lastT = t;
  }

  destroy() { cancelAnimationFrame(this._raf); }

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
        if (opts.showViewer !== false) app?.showView("viewer");
        p.playlist(items, opts);
      },
      clearPlaylist: () => p.clearPlaylist(),
      rallyNow: () => p.rallyNow(),
    };
  }
}
