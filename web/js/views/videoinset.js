// Video inset: a small, draggable picture-in-picture of the real footage, kept in sync with the
// shared Player (used by the Rally replay). A second, muted <video> on the same proxy URL; the
// Player stays the only clock: the inset follows it (frame events), never the other way round.
//
//   const inset = createVideoInset(stage, ctx, { pos, onMove });   // pos: {x, y} fractions of the stage
//   inset.sync(t)  on every Player frame;  inset.setVisible(bool);  inset.destroy()
//
// syncStep (pure) decides what the inset video must do; tests/views/videoinset.mjs checks it.
import { hAttr } from "./kit/dom.js";

/** Drift limits (s): above HARD the inset seeks; between SOFT and HARD its rate is nudged. */
export const SYNC = { hard: 0.35, soft: 0.06, paused: 0.04, gain: 1.0, maxNudge: 0.12 };

/**
 * What the inset must do to follow the Player. state = { mainT, mainPaused, rate, pipT, pipPaused,
 * pipSeeking }; times are match seconds. Returns { seek?: t, play?: true, pause?: true, rate?: r }.
 * Paused: pause and show the same frame. Playing: play at the Player's rate, seek on a big drift,
 * nudge the rate on a small one (seeking a playing video stalls it, a rate nudge does not).
 */
export function syncStep(st, cfg = SYNC) {
  const out = {};
  if (!Number.isFinite(st.mainT)) return out;
  const drift = Number.isFinite(st.pipT) ? st.pipT - st.mainT : Infinity;
  if (st.mainPaused) {
    if (!st.pipPaused) out.pause = true;
    if (!st.pipSeeking && Math.abs(drift) > cfg.paused) out.seek = st.mainT;
    return out;
  }
  const rate = Number.isFinite(st.rate) && st.rate > 0 ? st.rate : 1;
  if (st.pipPaused) out.play = true;
  if (Math.abs(drift) > cfg.hard) {
    if (!st.pipSeeking) out.seek = st.mainT;
    out.rate = rate;
  } else if (Math.abs(drift) > cfg.soft) {
    const k = Math.max(-cfg.maxNudge, Math.min(cfg.maxNudge, -drift * cfg.gain));
    out.rate = rate * (1 + k);
  } else out.rate = rate;
  return out;
}

/** Clamp an inset position (fractions of the free space of the stage) to [0, 1]. */
export const clampPos = (p) => ({ x: Math.max(0, Math.min(1, Number.isFinite(p?.x) ? p.x : 1)), y: Math.max(0, Math.min(1, Number.isFinite(p?.y) ? p.y : 1)) });

/**
 * The inset over `stage` (position: relative). Shows nothing until the Player has a video
 * (ctx.player.videoSource()). opts.pos: initial position, opts.onMove(pos) after a drag,
 * opts.onClose() for the × button.
 */
export function createVideoInset(stage, ctx, { pos = { x: 1, y: 1 }, onMove = () => {}, onClose = () => {} } = {}) {
  let p = clampPos(pos), visible = true, src = null, offset = 0;
  const video = hAttr("video.pv-inset-video", { muted: true, playsinline: true, preload: "auto", disablePictureInPicture: true, "aria-hidden": "true" });
  video.muted = true;
  const close = hAttr("button.pv-inset-close", { type: "button", title: "Hide the video inset", "aria-label": "Hide the video inset" }, "×");
  const label = hAttr("span.pv-inset-label", "Video");
  const box = hAttr("div.pv-inset", { title: "The real footage, in sync. Drag to move." }, video, label, close);
  box.hidden = true;
  stage.append(box);

  const place = () => {
    const W = stage.clientWidth, H = stage.clientHeight, w = box.offsetWidth, hh = box.offsetHeight, m = 10;
    box.style.left = `${m + p.x * Math.max(0, W - w - 2 * m)}px`;
    box.style.top = `${m + p.y * Math.max(0, H - hh - 2 * m)}px`;
  };
  const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(place) : null;
  ro?.observe(stage);

  let drag = null;
  box.addEventListener("pointerdown", (e) => {
    if (e.target === close) return;
    e.preventDefault(); e.stopPropagation();
    drag = { x: e.clientX, y: e.clientY, left: box.offsetLeft, top: box.offsetTop };
    box.setPointerCapture(e.pointerId);
    box.classList.add("dragging");
  });
  box.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const W = stage.clientWidth, H = stage.clientHeight, m = 10;
    const fw = Math.max(1, W - box.offsetWidth - 2 * m), fh = Math.max(1, H - box.offsetHeight - 2 * m);
    p = clampPos({ x: (drag.left + e.clientX - drag.x - m) / fw, y: (drag.top + e.clientY - drag.y - m) / fh });
    place();
  });
  const end = () => { if (!drag) return; drag = null; box.classList.remove("dragging"); onMove({ ...p }); };
  box.addEventListener("pointerup", end);
  box.addEventListener("pointercancel", end);
  close.addEventListener("click", (e) => { e.stopPropagation(); onClose(); });

  function attach() {
    const vs = ctx.player?.videoSource?.();
    if (!vs?.url) { box.hidden = true; return false; }
    if (vs.url !== src) { src = vs.url; offset = vs.offset ?? 0; video.src = src; }
    box.hidden = !visible;
    if (visible) requestAnimationFrame(place);
    return true;
  }

  function sync(t) {
    if (!visible || !src || video.readyState < 1) return;
    const step = syncStep({ mainT: t, mainPaused: !!ctx.player?.paused, rate: ctx.state?.get?.("rate") ?? 1,
      pipT: video.currentTime + offset, pipPaused: video.paused, pipSeeking: video.seeking });
    if (step.rate != null && Math.abs(video.playbackRate - step.rate) > 1e-3) video.playbackRate = step.rate;
    if (step.seek != null) video.currentTime = Math.max(0, step.seek - offset);
    if (step.pause) video.pause();
    if (step.play) video.play().catch(() => {});
  }

  video.addEventListener("loadedmetadata", () => sync(ctx.player?.currentTime?.() ?? 0));
  const offSource = ctx.player?.on?.("source", () => attach());
  attach();
  return {
    el: box,
    get available() { return !!src; },
    sync,
    setVisible(v) {
      visible = !!v;
      if (!visible) { video.pause(); box.hidden = true; } else { attach(); sync(ctx.player?.currentTime?.() ?? 0); }
    },
    destroy() {
      if (typeof offSource === "function") offSource();
      ro?.disconnect();
      video.pause(); video.removeAttribute("src"); video.load?.();
      box.remove();
    },
  };
}
