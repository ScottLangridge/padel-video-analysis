// Transport bar under the video: buttons, time readout, condensed switch, speed.
import { h, fmtTime } from "../ui/dom.js";
import { clipIndexAt, clipsDuration } from "./playlist.js";
import { toggleHelp } from "../ui/help.js";

export const SPEEDS = [0.25, 0.5, 0.75, 1, 1.25, 1.5, 2];
export const SLOW_MO = 0.25;

/** One step faster (dir 1) or slower (dir -1) through SPEEDS; an unlisted rate counts as 1×. */
export function stepSpeed(state, dir) {
  const i = SPEEDS.indexOf(state.get("rate"));
  state.set("rate", SPEEDS[Math.max(0, Math.min(SPEEDS.length - 1, (i < 0 ? SPEEDS.indexOf(1) : i) + dir))]);
}

let rateBeforeSlow = 1;
/** Slow motion on/off (the S key): SLOW_MO, then back to the rate it replaced. */
export function toggleSlowMo(state) {
  const r = state.get("rate");
  if (r === SLOW_MO) state.set("rate", rateBeforeSlow === SLOW_MO ? 1 : rateBeforeSlow);
  else { rateBeforeSlow = r; state.set("rate", SLOW_MO); }
}

const ICONS = {
  play: "M7 4.5v15l12-7.5z",
  pause: "M6.5 4.5h4v15h-4zM13.5 4.5h4v15h-4z",
  back5: "M11 6V3L6 7.5 11 12V9a5 5 0 1 1-5 5H4a7 7 0 1 0 7-8z",
  fwd5: "M13 6V3l5 4.5-5 4.5V9a5 5 0 1 0 5 5h2a7 7 0 1 1-7-8z",
  prevFrame: "M6 5h2v14H6zM19 5v14l-9-7z",
  nextFrame: "M16 5h2v14h-2zM5 5v14l9-7z",
  prevRally: "M5 5h2v14H5zM12 12l7-7v14zM6 12l7-7v14z",
  nextRally: "M17 5h2v14h-2zM12 12 5 5v14zM18 12l-7-7v14z",
  full: "M4 4h6v2H6v4H4zM14 4h6v6h-2V6h-4zM4 14h2v4h4v2H4zM18 14h2v6h-6v-2h4z",
  // [filled shape, stroked detail]
  sound: ["M4 9h4l5-4v14l-5-4H4z", "M16 8.5a5 5 0 0 1 0 7M18.5 6a8.5 8.5 0 0 1 0 12"],
  muted: ["M4 9h4l5-4v14l-5-4H4z", "M16 9l5 6M21 9l-5 6"],
};
export const icon = (name) => {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("aria-hidden", "true");
  const [fill, stroke] = [].concat(ICONS[name]);
  for (const [d, stroked] of [[fill, false], [stroke, true]]) {
    if (!d) continue;
    const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
    p.setAttribute("d", d);
    if (stroked) { p.setAttribute("fill", "none"); p.setAttribute("stroke", "currentColor"); p.setAttribute("stroke-width", "1.8"); p.setAttribute("stroke-linecap", "round"); }
    s.append(p);
  }
  return s;
};

export class Controls {
  constructor(el, player, state, { fullscreenEl }) {
    this.player = player;
    this.state = state;
    const btn = (name, label, fn, cls = "") => h(`button.ctl${cls}`, { title: label, "aria-label": label, on: { click: fn } }, icon(name));

    this.playBtn = btn("play", "Play (space)", () => player.toggle(), ".primary");
    this.muteBtn = btn("sound", "Mute (M)", () => state.set("muted", !state.get("muted")));
    this.time = h("span.t-now");
    this.timeSub = h("span.t-sub");
    this.condensed = h("input", { type: "checkbox", role: "switch", on: { change: (e) => state.set("condensed", e.target.checked) } });
    this.speed = h("select.speed", { "aria-label": "Playback speed", on: { change: (e) => state.set("rate", Number(e.target.value)) } },
      SPEEDS.map((s) => h("option", { value: s }, `${s}×`)));

    el.append(
      h("div.ctl-group",
        btn("prevRally", "Previous rally (P)", () => player.prevRally()),
        btn("back5", "Back 5 s (←)", () => player.seek(player.t - 5)),
        this.playBtn,
        btn("fwd5", "Forward 5 s (→)", () => player.seek(player.t + 5)),
        btn("nextRally", "Next rally (N)", () => player.nextRally())),
      h("div.ctl-group.frames",
        btn("prevFrame", "Previous frame (,)", () => player.clock.step(-1)),
        btn("nextFrame", "Next frame (.)", () => player.clock.step(1))),
      h("div.t-read", this.time, this.timeSub),
      h("div.ctl-spacer"),
      h("label.switch", { title: "Skip warmup and the time between rallies (C)" }, this.condensed, h("i"), h("span", "Condensed")),
      this.speed,
      this.muteBtn,
      h("button.ctl.text", { title: "Keyboard shortcuts (?)", "aria-label": "Keyboard shortcuts", on: { click: () => toggleHelp() } }, "?"),
      btn("full", "Fullscreen (F)", () => toggleFullscreen(fullscreenEl)),
    );

    const sync = () => {
      this.playBtn.replaceChildren(icon(player.paused ? "play" : "pause"));
      this.playBtn.title = player.paused ? "Play (space)" : "Pause (space)";
      this.condensed.checked = state.get("condensed");
      this.condensed.disabled = Boolean(player.custom);
      this.speed.value = String(state.get("rate"));
      this.muteBtn.replaceChildren(icon(state.get("muted") ? "muted" : "sound"));
    };
    for (const e of ["play", "pause", "playlist", "source"]) player.on(e, sync);
    for (const k of ["condensed", "rate", "muted"]) state.on(k, sync);
    sync();
  }

  draw(t) {
    const txt = fmtTime(t, true);
    if (this.time.textContent !== txt) this.time.textContent = txt;
    const clips = this.player.clips;
    let sub = `of ${fmtTime(this.player.clock.duration)}`;
    if (clips?.length) {
      const i = clipIndexAt(clips, t);
      let done = 0;
      for (const c of clips) { if (c.t1 <= t) done += c.t1 - c.t0; else if (c.t0 <= t) done += t - c.t0; else break; }
      sub = `${fmtTime(done)} of ${fmtTime(clipsDuration(clips))} ${this.player.custom ? "in clips" : "condensed"}`;
      if (i < 0 && !this.player.paused) sub += ", skipping";
    }
    if (this.timeSub.textContent !== sub) this.timeSub.textContent = sub;
  }
}

export function toggleFullscreen(el) {
  if (document.fullscreenElement) document.exitFullscreen();
  else el?.requestFullscreen?.().catch(() => {});
}
