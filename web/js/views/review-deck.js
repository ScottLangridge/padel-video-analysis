// ClipDeck: the review queue's own video, double-buffered so the next clip starts at once.
//
// Two <video> elements on the same proxy file, each behind a MediaClock (so nothing here
// reads currentTime directly, and a missing proxy falls back to a simulated clock). The
// visible one loops the current clip; the hidden one is paused at the start of the next
// clip, already seeked and buffered. Advancing swaps them and preloads the one after.
// The match Player (the Viewer's clock) is not touched: the review tab plays on its own.
import { MediaClock } from "../viewer/clock.js";

const same = (a, b) => a && b && a.rally_id === b.rally_id && Math.abs(a.t0 - b.t0) < 1e-3 && Math.abs(a.t1 - b.t1) < 1e-3;

export class ClipDeck {
  /**
   * host: element to put the videos in. opts: { url, offset, duration, fps, muted, rate,
   * onFrame(t, clip), onSource({hasVideo, error}) }.
   */
  constructor(host, { url, offset = 0, duration, fps = 25, muted = false, rate = 1, onFrame = null, onSource = null }) {
    this.onFrame = onFrame;
    this.paused = false;          // the user's play / pause choice (kept across clips)
    this.rate = rate;
    this.slots = [0, 1].map((i) => {
      const v = document.createElement("video");
      v.className = `rv-video${i ? "" : " on"}`;
      v.playsInline = true; v.preload = "auto"; v.muted = muted;
      v.setAttribute("aria-label", "Rally clip");
      host.append(v);
      const clock = new MediaClock(v, { duration, fps, offset });
      clock.rate = rate;
      return { v, clock, clip: null };
    });
    this.cur = 0;
    this.slots[0].clock.on("source", (s) => onSource?.(s));
    for (const s of this.slots) s.clock.load(url);
    this._raf = requestAnimationFrame(this._loop = this._loop.bind(this));
  }

  get slot() { return this.slots[this.cur]; }
  get hidden() { return this.slots[1 - this.cur]; }
  get hasVideo() { return this.slot.clock.hasVideo; }

  _loop() {
    const s = this.slot;
    if (s.clip && !s.clock.seeking) {
      const t = s.clock.t;
      // Loop: past the end (or seeked out of the clip) -> back to its start.
      if (t >= s.clip.t1 - 0.02 || t < s.clip.t0 - 1) {
        s.clock.seek(s.clip.t0);
        if (!this.paused) s.clock.play();
      }
      this.onFrame?.(s.clock.t, s.clip);
    }
    this._raf = requestAnimationFrame(this._loop);
  }

  /** Show `clip` (from its start) and preload `next` (or nothing) in the hidden slot. */
  show(clip, next = null) {
    let s = this.slot;
    if (!same(s.clip, clip)) {
      if (same(this.hidden.clip, clip)) {
        s.clock.pause();
        this.cur = 1 - this.cur;
        s = this.slot;
      } else {
        s.clip = clip;
        s.clock.seek(clip.t0);
      }
    } else s.clock.seek(clip.t0);      // the same clip again: replay from its start
    for (const x of this.slots) x.v.classList.toggle("on", x === s);
    s.clock.rate = this.rate;
    if (!this.paused) s.clock.play(); else s.clock.pause();
    this.preload(next);
  }

  /** Park the hidden video at the start of `clip`, paused (buffers while the current one plays). */
  preload(clip) {
    const hdn = this.hidden;
    hdn.clock.pause();
    if (!clip) { hdn.clip = null; return; }
    if (!same(hdn.clip, clip)) { hdn.clip = clip; hdn.clock.seek(clip.t0); }
  }

  /** Replace the current clip's window (e.g. "whole rally" toggled) without changing rally. */
  reclip(clip, next = null) {
    this.slot.clip = null;
    this.show(clip, next);
  }

  /** Nothing to show (an empty queue): pause and hide both videos. */
  clear() {
    for (const s of this.slots) { s.clock.pause(); s.clip = null; s.v.classList.remove("on"); }
  }

  toggle() {
    this.paused = !this.paused;
    if (this.paused) this.slot.clock.pause(); else this.slot.clock.play();
  }

  setRate(r) { this.rate = r; this.slot.clock.rate = r; }
  setMuted(m) { for (const s of this.slots) s.v.muted = m; }
  seekBy(dt) {
    const s = this.slot;
    if (!s.clip) return;
    s.clock.seek(Math.min(s.clip.t1 - 0.05, Math.max(s.clip.t0, s.clock.t + dt)));
  }
  /** Seek to a fraction (0..1) of the current clip. */
  seekFraction(f) { const c = this.slot.clip; if (c) this.slot.clock.seek(c.t0 + f * (c.t1 - c.t0)); }

  destroy() {
    cancelAnimationFrame(this._raf);
    for (const s of this.slots) {
      s.clock.pause();
      s.v.removeAttribute("src");
      s.v.load();               // release the network connection and decoder
      s.v.remove();
    }
  }
}
