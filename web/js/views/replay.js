// Rally Replay: an animated 3D replay of the rally at the video's playhead.
//
// Hand-rolled canvas 3D (camera3d.js for the maths, replayscene.js for the scene). The replay
// has no clock of its own: it draws whatever time the shared Player emits ("frame"), so play,
// pause and speed are the video's, and scrubbing here seeks the video. The rally shown is the one
// on screen (ctx.player.rallyNow); between rallies the last one stays.
//
// Camera: drag to orbit, shift-drag (or right-drag) to pan, wheel to zoom, double-click to reset
// to the preset. Keys while this tab is open: Space/K play-pause, N/P next/previous rally,
// ←/→ ±2 s, , / . ±1 frame, 1-4 camera presets, ↑/↓ speed, S slow motion (0.25×), V video inset.

import { hAttr, clear } from "./kit/dom.js";
import { fmtTime } from "./kit/format.js";
import { playerName } from "./kit/labels.js";
import { empty, chips } from "./kit/controls.js";
import { listen } from "./kit/lifecycle.js";
import { makeCamera, viewFromCalibration, clampPitch } from "./camera3d.js";
import { rallyScene, drawScene, sceneBall, shotAt, COLOURS } from "./replayscene.js";
import { CONFIDENT, isConfident } from "../ballpath.js";
import { rodrigues } from "../geometry.js";
import { isTyping } from "../ui/dom.js";
import { helpOpen } from "../ui/help.js";
import { SPEEDS, stepSpeed, toggleSlowMo } from "../viewer/controls.js";
import { createVideoInset } from "./videoinset.js";

const DEG = Math.PI / 180;
/** Camera presets. "camera" (the video's own viewpoint) needs a calibrated 3D camera. */
export const PRESETS = [
  { id: "camera", label: "Video camera", key: "1" },
  { id: "broadcast", label: "Broadcast", key: "2", view: { target: [0, -1, 0.5], yaw: 0, pitch: 29 * DEG, dist: 25.5, fov: 42 * DEG } },
  { id: "side", label: "Side", key: "3", view: { target: [0, 0, 0.9], yaw: 90 * DEG, pitch: 16 * DEG, dist: 21, fov: 50 * DEG } },
  { id: "top", label: "Top-down", key: "4", view: { target: [0, 0, 0], yaw: 0, pitch: 90 * DEG, dist: 46, fov: 28 * DEG } },
];

export function presetView(id, match) {
  if (id === "camera") return viewFromCalibration(match?.calibration, rodrigues);
  return structuredClone(PRESETS.find((p) => p.id === id)?.view ?? PRESETS[1].view);
}

export default function replayView() {
  // Kept between mounts.
  const opts = { preset: null, fullPath: true, labels: true, inset: true, insetPos: { x: 1, y: 1 } };
  let teardown = null;

  function mount(el, ctx) {
    const { match } = ctx;
    const root = hAttr("div.pv-view.pv-replay");
    el.append(root);
    const rallies = match.index?.ralliesSorted ?? [];
    if (!rallies.length) { root.append(empty("No rallies in this match yet, so there is nothing to replay.")); teardown = () => root.remove(); return; }

    const camView = presetView("camera", match);
    opts.preset ??= "broadcast";
    if (opts.preset === "camera" && !camView) opts.preset = "broadcast";
    let view = presetView(opts.preset, match);
    let tween = null;
    const font = getComputedStyle(document.body).getPropertyValue("--font-ui").trim() || "sans-serif";

    // --- DOM ---------------------------------------------------------------------
    const rallySel = hAttr("select.pv-select", { "aria-label": "Rally" },
      rallies.map((r) => hAttr("option", { value: r.id }, `Rally ${r.index ?? r.id} · ${fmtTime(r.start_t)} · ${r.rally_length ?? r.n_shots ?? 0} shots${r.winner_team ? ` · ${r.winner_team} won` : ""}`)));
    const prevBtn = hAttr("button.pv-btn.pv-btn-icon", { type: "button", title: "Previous rally (P)", "aria-label": "Previous rally" }, "◀");
    const nextBtn = hAttr("button.pv-btn.pv-btn-icon", { type: "button", title: "Next rally (N)", "aria-label": "Next rally" }, "▶");
    const presetChips = () => chips("View", PRESETS.filter((p) => p.id !== "camera" || camView).map((p) => ({ id: p.id, label: p.label })), opts.preset,
      (id) => setPreset(id));
    let presetEl = presetChips();
    const toggle = (label, key, title) => hAttr("label.pv-check", { title }, hAttr("input", { type: "checkbox", checked: opts[key] || null,
      on: { change: (e) => { opts[key] = e.target.checked; dirty = true; } } }), label);
    const insetBox = hAttr("input", { type: "checkbox", checked: opts.inset || null });
    const insetToggle = hAttr("label.pv-check", { title: "A small picture of the real footage, in sync with the replay (V)" }, insetBox, "Video inset");
    const speedEl = chips("Speed", SPEEDS.map((s) => ({ id: String(s), label: `${s}×` })), String(ctx.state?.get?.("rate") ?? 1),
      (v) => ctx.state?.set?.("rate", Number(v)));

    const canvas = hAttr("canvas.pv-replay-canvas", { tabIndex: 0, "aria-label": "3D replay of the rally. Drag to orbit, shift-drag to pan, wheel to zoom." });
    const stage = hAttr("div.pv-replay-stage", canvas);
    const hud = hAttr("div.pv-replay-hud");
    const ballChip = hAttr("div.pv-replay-ball");
    stage.append(hud, ballChip);

    const playBtn = hAttr("button.pv-btn.pv-replay-play", { type: "button", title: "Play / pause the video (Space)", "aria-label": "Play" }, "▶");
    const timeEl = hAttr("span.pv-replay-time", "");
    const scrub = hAttr("canvas.pv-replay-scrub", { "aria-label": "Rally timeline: click or drag to seek the video", role: "slider", tabIndex: 0 });
    const transport = hAttr("div.pv-replay-transport", playBtn, timeEl, hAttr("div.pv-replay-scrubwrap", scrub));

    const legendEl = hAttr("div.pv-legend.pv-replay-legend",
      legendItem(hAttr("i.pv-lg-line"), "Ball, tracked (conf ≥ 0.5)"),
      legendItem(hAttr("i.pv-lg-line.pv-lg-dash"), "Ball, physics fill (not seen)"),
      legendItem(hAttr("i.pv-dot", { style: { background: COLOURS.in } }), "Bounce in"),
      legendItem(hAttr("i.pv-dot", { style: { background: COLOURS.out } }), "Bounce out"),
      legendItem(hAttr("i.pv-dot", { style: { background: COLOURS.unknown } }), "Bounce, in/out not known"),
      legendItem(hAttr("i.pv-dot", { style: { background: COLOURS.wall } }), "Glass / fence"),
      legendItem(hAttr("i.pv-dot", { style: { background: COLOURS.netHit } }), "Net"));
    const note = hAttr("p.pv-note", "");

    root.append(
      hAttr("div.pv-toolbar", hAttr("div.pv-replay-rally", prevBtn, rallySel, nextBtn), presetEl,
        toggle("Whole path", "fullPath", "Show the rest of the rally's ball path, faint"),
        toggle("Names", "labels", "Player name labels"), insetToggle, speedEl),
      stage, transport, legendEl, note);

    // --- video inset (videoinset.js): a muted second <video> on the proxy, following the Player
    const inset = createVideoInset(stage, ctx, {
      pos: opts.insetPos,
      onMove: (p) => { opts.insetPos = p; },
      onClose: () => setInset(false),
    });
    function setInset(on) {
      opts.inset = on; insetBox.checked = on;
      inset.setVisible(on);
    }
    insetBox.addEventListener("change", () => setInset(insetBox.checked));
    const syncInsetAvailability = () => {
      const ok = !!ctx.player?.videoSource?.();
      insetBox.disabled = !ok;
      insetToggle.title = ok ? "A small picture of the real footage, in sync with the replay (V)" : "No video loaded (simulated clock), so there is no footage to show";
    };
    syncInsetAvailability();
    inset.setVisible(opts.inset);

    // --- state --------------------------------------------------------------------
    let scene = null, lastT = NaN, dirty = true, raf = 0, size = { w: 1, h: 1, dpr: 1 };
    const g = canvas.getContext("2d");
    const sg = scrub.getContext("2d");

    function setRally(r) {
      if (!r || scene?.rally === r) return;
      scene = rallyScene(match, r);
      rallySel.value = r.id;
      const share = scene.confidentShare;
      note.textContent = !scene.hasBall
        ? "No ball track for this rally: players and contacts only."
        : `Ball: ${Math.round(share * 100)}% of this rally's positions were seen by the tracker (conf ≥ ${CONFIDENT}); the rest is the fitted physics between detections (dashed). Contacts come from the fused events; the in/out of a bounce near a line is only as good as its position (about ±0.3 m in the far half).`;
      dirty = true;
    }

    // The rally in play at t; between rallies keep the one shown while t is in its padded
    // window (a seek to the next rally's pre-roll can lie in the previous one's post-roll, so
    // rallyNow's first match would flip back); else the nearest.
    function resolveRally(t) {
      const inPlay = rallies.find((r) => t >= r.start_t && t <= r.end_t);
      if (inPlay) return inPlay;
      const cur = scene?.rally;
      if (cur && t >= cur.start_t - 2.5 && t <= cur.end_t + 2.5) return cur;
      return ctx.player?.rallyNow?.() ?? null;
    }
    // Previous / next rally: step through the match's rallies (the Viewer's N / P step through
    // playlist clips, which merge rallies with short gaps) and seek the video to its pre-roll.
    function step(dir) {
      const i = rallies.indexOf(scene?.rally);
      const r = rallies[Math.max(0, Math.min(rallies.length - 1, (i < 0 ? 0 : i + dir)))];
      if (!r) return;
      ctx.player?.seekRally?.(r.id);
      setRally(r);
    }

    function setPreset(id) {
      opts.preset = id;
      const to = presetView(id, match);
      if (!to) return;
      tween = { from: structuredClone(view), to, t0: performance.now(), dur: 450 };
      kick();
    }

    // --- drawing ------------------------------------------------------------------
    function resize() {
      const dpr = window.devicePixelRatio || 1;
      const w = Math.max(1, stage.clientWidth), hgt = Math.max(1, stage.clientHeight);
      size = { w, h: hgt, dpr };
      canvas.width = Math.round(w * dpr); canvas.height = Math.round(hgt * dpr);
      canvas.style.width = `${w}px`; canvas.style.height = `${hgt}px`;
      const sw = Math.max(1, scrub.parentElement.clientWidth);
      scrub.width = Math.round(sw * dpr); scrub.height = Math.round(46 * dpr);
      scrub.style.width = `${sw}px`; scrub.style.height = "46px";
      dirty = true; kick();
    }

    function stepTween(now) {
      if (!tween) return false;
      const k = Math.min(1, (now - tween.t0) / tween.dur), e = k < 0.5 ? 2 * k * k : 1 - (-2 * k + 2) ** 2 / 2;
      const { from: a, to: b } = tween;
      let dy = b.yaw - a.yaw;
      dy = Math.atan2(Math.sin(dy), Math.cos(dy));                  // the short way round
      view = { target: a.target.map((v, i) => v + (b.target[i] - v) * e), yaw: a.yaw + dy * e,
               pitch: a.pitch + (b.pitch - a.pitch) * e, dist: a.dist + (b.dist - a.dist) * e, fov: a.fov + (b.fov - a.fov) * e };
      if (k >= 1) { view = structuredClone(b); tween = null; }
      return true;
    }

    function draw(t) {
      const now = performance.now();
      const moving = stepTween(now);
      if (!dirty && !moving && t === lastT) return;
      dirty = false; lastT = t;
      const cam = makeCamera(view, size.w, size.h);
      g.setTransform(size.dpr, 0, 0, size.dpr, 0, 0);
      let ball = null;
      if (scene) ({ ball } = drawScene(g, cam, scene, t, { match, fullPath: opts.fullPath, labels: opts.labels, font }));
      drawHud(t, ball);
      drawScrub(t);
      if (moving) kick();
    }

    function kick() {
      if (raf) return;
      raf = requestAnimationFrame(() => { raf = 0; draw(ctx.player?.currentTime?.() ?? lastT); });
    }

    function drawHud(t, ball) {
      if (!scene) return;
      const r = scene.rally;
      const inside = t >= scene.t0 && t <= scene.t1;
      const cur = inside ? shotAt(scene, t) : null;
      clear(hud).append(...[
        hAttr("div.pv-replay-hud-title", `Rally ${r.index ?? r.id}`),
        hAttr("div", inside ? `${fmtTime(Math.max(0, t - r.start_t), true)} of ${fmtTime(r.end_t - r.start_t, true)}`
          : `Video at ${fmtTime(t)}, ${t < scene.t0 ? "before" : "after"} this rally`),
        cur ? hAttr("div.pv-replay-hud-shot", hAttr("i.pv-dot", { style: { background: match.index.players.get(cur.player)?.colour ?? "#999" } }),
          `Shot ${cur.shot.index}: ${playerName(match, cur.player)}${cur.type && cur.type !== "unknown" ? `, ${cur.type}` : ""}`) : null,
      ].filter(Boolean));
      const b = ball ?? (inside ? sceneBall(match, scene, t) : null);
      ballChip.className = "pv-replay-ball";
      if (!scene.hasBall) { ballChip.textContent = "No ball track"; ballChip.classList.add("none"); }
      else if (!b) { ballChip.textContent = "Ball: no position"; ballChip.classList.add("none"); }
      else {
        const conf = isConfident(b);
        ballChip.classList.add(conf ? "seen" : "fill");
        ballChip.textContent = `${b.conf == null ? "Ball (confidence unknown)" : conf ? "Ball tracked" : "Ball inferred (physics)"}${b.z != null ? ` · ${b.z.toFixed(1)} m high` : ""}`;
      }
      const playing = !ctx.player?.paused;
      playBtn.textContent = playing ? "❚❚" : "▶";
      playBtn.setAttribute("aria-label", playing ? "Pause" : "Play");
      timeEl.textContent = fmtTime(t, true);
    }

    // Scrubber: the rally window with hits (top), contacts (bottom), the ball coverage strip and
    // the playhead.
    const scrubT = (x) => scene.t0 + (x / (scrub.width / size.dpr)) * (scene.t1 - scene.t0);
    function drawScrub(t) {
      if (!scene) return;
      const w = scrub.width / size.dpr, H = 46;
      sg.setTransform(size.dpr, 0, 0, size.dpr, 0, 0);
      sg.clearRect(0, 0, w, H);
      const X = (tt) => ((tt - scene.t0) / (scene.t1 - scene.t0)) * w;
      sg.fillStyle = "rgba(255,255,255,0.04)"; sg.fillRect(0, 0, w, H);
      sg.fillStyle = "rgba(30,76,99,0.55)"; sg.fillRect(X(scene.rally.start_t), 0, X(scene.rally.end_t) - X(scene.rally.start_t), H);
      // Ball coverage: solid = seen, pale = physics fill, nothing = no position.
      for (const { run } of scene.runs) {
        for (let i = 1; i < run.length; i++) {
          sg.fillStyle = isConfident(run[i]) ? "rgba(228,242,92,0.85)" : "rgba(228,242,92,0.28)";
          sg.fillRect(X(run[i - 1].t), 21, Math.max(1, X(run[i].t) - X(run[i - 1].t)), 4);
        }
      }
      for (const hit of scene.hits) {
        sg.fillStyle = match.index.players.get(hit.player)?.colour ?? "#ccc";
        sg.fillRect(X(hit.t) - 1.5, 3, 3, 14);
      }
      for (const e of scene.events) {
        sg.fillStyle = e.type === "bounce" ? (e.in === true ? COLOURS.in : e.in === false ? COLOURS.out : COLOURS.unknown)
          : e.type === "net" ? COLOURS.netHit : e.type === "out" ? COLOURS.out : COLOURS.wall;
        sg.beginPath(); sg.arc(X(e.t), 35, e.type === "bounce" ? 3.5 : 2.6, 0, Math.PI * 2); sg.fill();
      }
      if (t >= scene.t0 && t <= scene.t1) {
        sg.fillStyle = COLOURS.ball; sg.fillRect(X(t) - 1, 0, 2, H);
      }
      scrub.setAttribute("aria-valuemin", scene.t0.toFixed(1));
      scrub.setAttribute("aria-valuemax", scene.t1.toFixed(1));
      scrub.setAttribute("aria-valuenow", t.toFixed(1));
    }

    // --- interaction --------------------------------------------------------------
    const seek = (t) => ctx.player?.seek?.(t);
    let scrubbing = false;
    const scrubAt = (e) => { const r = scrub.getBoundingClientRect(); seek(scrubT(Math.min(r.width, Math.max(0, e.clientX - r.left)))); };
    scrub.addEventListener("pointerdown", (e) => { if (!scene) return; scrubbing = true; scrub.setPointerCapture(e.pointerId); scrubAt(e); });
    scrub.addEventListener("pointermove", (e) => { if (scrubbing) scrubAt(e); });
    scrub.addEventListener("pointerup", () => { scrubbing = false; });
    scrub.addEventListener("keydown", (e) => {
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); e.stopPropagation(); seek((ctx.player.currentTime() ?? 0) + (e.key === "ArrowLeft" ? -0.5 : 0.5)); }
    });

    let drag = null;
    canvas.addEventListener("contextmenu", (e) => e.preventDefault());
    canvas.addEventListener("pointerdown", (e) => {
      drag = { x: e.clientX, y: e.clientY, pan: e.shiftKey || e.button === 2, view: structuredClone(view) };
      tween = null;
      canvas.setPointerCapture(e.pointerId);
      canvas.classList.add("dragging");
    });
    canvas.addEventListener("pointermove", (e) => {
      if (!drag) return;
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (drag.pan) {
        // Pan in the floor plane, scaled so the point under the cursor roughly follows it.
        const k = (drag.view.dist * Math.tan(drag.view.fov / 2) * 2) / size.h;
        const c = Math.cos(drag.view.yaw), s = Math.sin(drag.view.yaw);
        const fx = -dx * k, fy = dy * k / Math.max(0.35, Math.sin(Math.max(0.2, drag.view.pitch)));
        view.target = [drag.view.target[0] + fx * c - fy * s, drag.view.target[1] + fx * s + fy * c, drag.view.target[2]];
      } else {
        view.yaw = drag.view.yaw - dx * 0.006;
        view.pitch = clampPitch(drag.view.pitch + dy * 0.005);
      }
      dirty = true; kick();
    });
    const endDrag = () => { drag = null; canvas.classList.remove("dragging"); };
    canvas.addEventListener("pointerup", endDrag);
    canvas.addEventListener("pointercancel", endDrag);
    canvas.addEventListener("wheel", (e) => {
      e.preventDefault();
      view.dist = Math.min(90, Math.max(4, view.dist * Math.exp(e.deltaY * 0.001)));
      tween = null; dirty = true; kick();
    }, { passive: false });
    canvas.addEventListener("dblclick", () => setPreset(opts.preset));

    rallySel.addEventListener("change", () => { ctx.player?.seekRally?.(rallySel.value); setRally(match.index.rallies.get(rallySel.value)); });
    prevBtn.addEventListener("click", () => step(-1));
    nextBtn.addEventListener("click", () => step(1));
    playBtn.addEventListener("click", () => ctx.player?.toggle?.());

    const onKey = (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey || isTyping(e.target) || helpOpen()) return;
      const k = e.key.length === 1 ? e.key.toLowerCase() : e.key;
      const p = ctx.player;
      const t = p?.currentTime?.() ?? 0;
      const preset = PRESETS.find((x) => x.key === e.key && (x.id !== "camera" || camView));
      const actions = {
        " ": () => p?.toggle?.(), k: () => p?.toggle?.(),
        n: () => step(1), p: () => step(-1),
        ArrowLeft: () => seek(t - 2), ArrowRight: () => seek(t + 2),
        v: () => setInset(!opts.inset),
        ",": () => { p?.pause?.(); seek(t - 0.04); }, ".": () => { p?.pause?.(); seek(t + 0.04); },
        ...(ctx.state ? { ArrowUp: () => stepSpeed(ctx.state, 1), ArrowDown: () => stepSpeed(ctx.state, -1), s: () => toggleSlowMo(ctx.state) } : {}),
      };
      const fn = actions[k] ?? (preset ? () => { setPreset(preset.id); rebuildPresetChips(); } : null);
      if (!fn) return;
      e.preventDefault();
      if (document.activeElement?.tagName === "BUTTON") document.activeElement.blur();
      fn();
    };
    window.addEventListener("keydown", onKey);
    function rebuildPresetChips() { const next = presetChips(); presetEl.replaceWith(next); presetEl = next; }

    const offs = [
      listen(ctx, "frame", (t) => { const r = resolveRally(t); if (r) setRally(r); draw(t); inset.sync(t); }),
      listen(ctx, "source", syncInsetAvailability),
      listen(ctx, "play", () => { dirty = true; kick(); }),
      listen(ctx, "pause", () => { dirty = true; kick(); }),
    ];
    const syncSpeed = () => {
      const v = String(ctx.state.get("rate"));
      for (const b of speedEl.querySelectorAll("button")) { b.classList.toggle("on", b.dataset.id === v); b.setAttribute("aria-pressed", b.dataset.id === v); }
    };
    const stateOn = (k, fn) => { const off = ctx.state?.on?.(k, fn); if (typeof off === "function") offs.push(off); };
    stateOn("rate", syncSpeed);
    stateOn("players", () => { dirty = true; kick(); });
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(resize) : null;
    ro?.observe(stage);

    // First rally: the one on screen; else the next one, and move the video there so the
    // replay has something to show.
    const t0 = ctx.player?.currentTime?.() ?? rallies[0].start_t;
    let first = resolveRally(t0);
    if (!first) {
      first = rallies.find((r) => r.start_t >= t0) ?? rallies[rallies.length - 1];
      seek(first.start_t);
    }
    setRally(first);
    resize();
    draw(ctx.player?.currentTime?.() ?? first.start_t);

    teardown = () => {
      for (const off of offs) off();
      inset.destroy();
      window.removeEventListener("keydown", onKey);
      ro?.disconnect();
      if (raf) cancelAnimationFrame(raf);
      root.remove();
    };
  }

  return {
    id: "replay",
    title: "Rally replay",
    mount,
    unmount() { teardown?.(); teardown = null; },
  };
}

function legendItem(sw, label) { return hAttr("span.pv-legend-item", sw, label); }
