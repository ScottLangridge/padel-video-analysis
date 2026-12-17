// MediaClock: one time source for the whole app.
//
// It drives a <video> element when the proxy file loads, and falls back to a simulated
// clock (performance.now() * rate) when it does not (404, unsupported codec...). Every
// other module reads `clock.t` and never touches the <video> directly, so the timeline,
// overlay, minimap and views all keep working before the proxy exists.
//
// Events: "play", "pause", "seek" (t), "rate" (r), "source" ({hasVideo, error}), "ended"

import { Emitter } from "../ui/emitter.js";
import { clamp } from "../ui/dom.js";

export class MediaClock extends Emitter {
  constructor(video, { duration, fps = 25, offset = 0 }) {
    super();
    this.video = video;
    // Match time of the file's first frame (dev aid: an excerpt played with ?video=...&video_offset=).
    this.offset = offset;
    this.duration = duration;
    this.fps = fps;
    this.hasVideo = false;
    this.error = null;
    this._rate = 1;
    // Simulated clock state (used while !hasVideo).
    this._simT = 0;
    this._simPlaying = false;
    this._simSince = 0;

    // currentTime advances between pictures. Keep canvas markers on the actual
    // displayed picture, including during slow motion and when frames are dropped.
    this.pictureTime = null;
    if (video.requestVideoFrameCallback) {
      const presented = (_, frame) => {
        this.pictureTime = frame.mediaTime + this.offset;
        this.callbackId = video.requestVideoFrameCallback(presented);
      };
      this.callbackId = video.requestVideoFrameCallback(presented);
    }

    video.addEventListener("loadedmetadata", () => {
      const keepT = this._simT, wasPlaying = this._simPlaying;
      this.hasVideo = true;
      this.error = null;
      video.playbackRate = this._rate;
      video.currentTime = Math.max(0, keepT - this.offset);
      if (wasPlaying) video.play().catch(() => {});
      this._simPlaying = false;
      this.emit("source", { hasVideo: true });
    });
    video.addEventListener("error", () => {
      const keepT = this.hasVideo ? video.currentTime + this.offset : this._simT;
      this.hasVideo = false;
      this.error = video.error?.message || `could not load ${video.currentSrc || video.src}`;
      this._simT = keepT;
      this.emit("source", { hasVideo: false, error: this.error });
    });
    video.addEventListener("play", () => this.emit("play"));
    video.addEventListener("pause", () => this.emit("pause"));
    video.addEventListener("ended", () => this.emit("ended"));
  }

  /** Point the clock at a video URL (null = simulated clock only). */
  async load(url) {
    if (!url) {
      this.error = "no video path in match.json";
      this.emit("source", { hasVideo: false, error: this.error });
      return;
    }
    // Check first: a 404 on <video> gives a useless MEDIA_ERR_SRC_NOT_SUPPORTED.
    try {
      const res = await fetch(url, { method: "HEAD" });
      if (!res.ok) {
        this.error = `${url} returned HTTP ${res.status}`;
        this.emit("source", { hasVideo: false, error: this.error, missing: res.status === 404 });
        return;
      }
    } catch (err) {
      this.error = String(err);
      this.emit("source", { hasVideo: false, error: this.error });
      return;
    }
    this.video.src = url;
  }

  get t() {
    if (this.hasVideo) return this.video.currentTime + this.offset;
    if (!this._simPlaying) return this._simT;
    const t = this._simT + ((performance.now() - this._simSince) / 1000) * this._rate;
    if (t >= this.duration) { this._simT = this.duration; this._simPlaying = false; this.emit("pause"); this.emit("ended"); }
    return Math.min(t, this.duration);
  }

  frameTime(t) {
    // Don't retain a pre-seek picture if callbacks are suspended (e.g. background tab).
    return this.hasVideo && this.pictureTime != null && Math.abs(t - this.pictureTime) <= 3 / this.fps
      ? this.pictureTime : t;
  }

  destroy() {
    if (this.callbackId != null) this.video.cancelVideoFrameCallback?.(this.callbackId);
  }

  get paused() { return this.hasVideo ? this.video.paused : !this._simPlaying; }

  /** True while a video seek is still in flight (currentTime may lag behind the target). */
  get seeking() { return this.hasVideo && this.video.seeking; }

  seek(t) {
    t = clamp(t, 0, this.duration);
    if (this.hasVideo) {
      // fastSeek snaps to keyframes; precise seeks matter more here.
      this.video.currentTime = Math.max(0, t - this.offset);
    } else {
      this._simT = t;
      this._simSince = performance.now();
    }
    this.emit("seek", t);
  }

  play() {
    if (this.hasVideo) return this.video.play().catch(() => {});
    if (this._simPlaying) return;
    if (this._simT >= this.duration) this._simT = 0;
    this._simSince = performance.now();
    this._simPlaying = true;
    this.emit("play");
  }

  pause() {
    if (this.hasVideo) return this.video.pause();
    if (!this._simPlaying) return;
    this._simT = this.t;
    this._simPlaying = false;
    this.emit("pause");
  }

  toggle() { this.paused ? this.play() : this.pause(); }

  get rate() { return this._rate; }
  set rate(r) {
    if (!this.hasVideo && this._simPlaying) { this._simT = this.t; this._simSince = performance.now(); }
    this._rate = r;
    if (this.hasVideo) this.video.playbackRate = r;
    this.emit("rate", r);
  }

  /** Step whole frames (pauses first). */
  step(frames) {
    this.pause();
    this.seek(this.t + frames / this.fps);
  }
}
