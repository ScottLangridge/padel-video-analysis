// web/calibrate.html?match=<id>: place, check or refine the visible court landmarks on the player-free
// background still (work/<id>/calib/background.jpg, made by `run.py new`), then Confirm. Saves
// data/<id>/calibration_points.json (PUT; who may save: src/lib/policy.js, docs/WEB.md "Who may write") with
// "status": "confirmed"; `run.py calibrate --match <id>` turns the points into guide lines
// (pipeline/calib_setup.py) and runs pipeline/calibrate.py.
//
// For a new camera position the AI first pass (pipeline/calib_ai.py) has usually saved a PROPOSAL
// ("status": "proposed", its score under "ai"): the points arrive pre-placed, the court is drawn through
// them, and the person drags any point that is off, adds or removes landmarks, and confirms.
// The two NEAR corners are never landmarks: the camera hangs at the near back glass, so they lie below
// and beside the frame. The page draws the frame inside a margin and shows where the fitted court puts
// them there (projected, not clickable), as a check of the court's shape.
// Landmark names: pipeline/calib_setup.py LANDMARKS (tests/server/run.mjs checks the lists match).
import { h, svg } from "./ui/dom.js";
import { applyH, homographyFromPoints } from "./geometry.js";
import { COURT, BALL_COLOURS } from "./config.js";

// Court coordinates from config.js COURT: x = ±halfWidth (5), y = ±halfLength (10), ±serviceLine (6.95), 0.
const W = COURT.halfWidth, L = COURT.halfLength, S = COURT.serviceLine;
const LANDMARKS = [
  ["far_left_corner", -W, L, "Far left corner: the far back wall meets the left side wall, at the floor"],
  ["far_right_corner", W, L, "Far right corner"],
  ["far_service_left", -W, S, "Far service line, left end (at the side wall's floor edge)"],
  ["far_T", 0, S, "Far T (centre line meets the far service line)"],
  ["far_service_right", W, S, "Far service line, right end"],
  ["net_post_left_base", -W, 0, "Net, left end at the floor (net line meets the left wall's floor edge)"],
  ["net_post_right_base", W, 0, "Net, right end at the floor"],
  ["near_service_left", -W, -S, "Near service line, left end (at the side wall's floor edge)"],
  ["near_T", 0, -S, "Near T"],
  ["near_service_right", W, -S, "Near service line, right end"],
  ["near_left_corner", -W, -L, "Near left corner: below / left of the frame, never a landmark"],
  ["near_right_corner", W, -L, "Near right corner: below / right of the frame, never a landmark"],
];
const OUT_OF_FRAME = new Set(["near_left_corner", "near_right_corner"]);
const CLICKABLE = LANDMARKS.filter(([k]) => !OUT_OF_FRAME.has(k));
const COURT_LINES = [            // court segments drawn through the fitted homography
  [[-W, -L], [-W, L]], [[W, -L], [W, L]], [[-W, L], [W, L]], [[-W, -L], [W, -L]],
  [[-W, S], [W, S]], [[-W, -S], [W, -S]], [[0, -S], [0, S]], [[-W, 0], [W, 0]],
];
const MARGIN_X = 0.25, MARGIN_Y = 0.45;   // the margin around the frame, as fractions of its width / height
const GRAB_PX = 22;                         // a press this close (screen px) to a point drags it

const params = new URLSearchParams(location.search);
const app = document.getElementById("cal-app");
const id = params.get("match");

async function getJson(url) {
  const r = await fetch(url, { cache: "no-store" });
  if (!r.ok) throw new Error(`${url}: ${r.status} ${await r.text()}`);
  return r.json();
}

async function chooseMatch() {
  let list = [];
  try { list = (await getJson("/api/status")).matches; } catch (e) { app.replaceChildren(h("p.cal-msg.cal-err", String(e.message))); return; }
  app.replaceChildren(h("div.cal-card.cal-matches", h("h2", "Which match?"),
    list.length ? h("ul", list.map((m) => h("li", h("a", { href: `?match=${encodeURIComponent(m.match)}` }, m.title || m.match), ` (${m.match})`)))
      : h("p", "No match_config.json yet: run `python3 pipeline/run.py new --video ...` first.")));
}

/** True when some 4 of the court points have no 3 on one line (else the homography is undetermined). */
function generalPosition(P) {
  const col = (a, b, c) => Math.abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) < 1e-6;
  const n = P.length;
  for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) for (let k = j + 1; k < n; k++) for (let l = k + 1; l < n; l++) {
    const q = [P[i], P[j], P[k], P[l]];
    if (!col(q[0], q[1], q[2]) && !col(q[0], q[1], q[3]) && !col(q[0], q[2], q[3]) && !col(q[1], q[2], q[3])) return true;
  }
  return false;
}

/** Homography of the placed points: {H, rms, worst, worstName} or null (fewer than 4, or degenerate). */
function fitPoints(pts) {
  const known = LANDMARKS.filter(([k]) => pts.has(k));
  if (known.length < 4) return null;
  const src = known.map(([, x, y]) => [x, y]), dst = known.map(([k]) => pts.get(k));
  if (!generalPosition(src)) return null;
  const Hm = homographyFromPoints(src, dst);
  if (!Hm || !Hm.flat().every(Number.isFinite)) return null;
  const err = known.map(([k, x, y]) => { const [u, v] = applyH(Hm, x, y); const [a, b] = pts.get(k); return Math.hypot(u - a, v - b); });
  const wi = err.indexOf(Math.max(...err));
  return { H: Hm, rms: Math.sqrt(err.reduce((a, e) => a + e * e, 0) / err.length), worst: err[wi], worstName: known[wi][0] };
}

/** The AI proposal's record (calibration_points.json "ai") as a few lines for the side panel. */
function proposalCard(doc) {
  const ai = doc.ai, sc = ai.score ?? {};
  const fmt = (v, d = 1) => (Number.isFinite(v) ? v.toFixed(d) : "–");
  const dropped = Object.entries(ai.dropped ?? {});
  return h("div.cal-card.cal-proposal",
    h("h2", doc.status === "confirmed" ? "Confirmed (started from an AI proposal)" : "Proposed by the AI: needs your confirmation"),
    h(`p.${sc.ok ? "cal-good" : "cal-bad"}`, sc.ok ? "Checks passed: " : "Checks NOT passed: ", sc.why ?? "no score"),
    h("p", `Line fit ${fmt(sc.rms_px, 2)} px RMS (max ${fmt(sc.max_px)}), drift ${fmt(sc.drift_median_px, 2)} px, `,
      `${Object.keys(ai.raw_points ?? {}).length} points from the model, snapped to the refined court lines. `,
      `Model ${ai.model ?? "?"}, ${ai.made ?? ""}.`),
    ai.notes ? h("p.cal-notes", `Model notes: ${ai.notes}`) : null,
    dropped.length ? h("p", "Left out: ", dropped.map(([k, why]) => `${k} (${why})`).join("; ")) : null);
}

async function main() {
  if (!id) return chooseMatch();
  document.getElementById("cal-match").textContent = id;
  let stills;
  try { stills = await getJson(`/work/${encodeURIComponent(id)}/calib/stills.json`); }
  catch { app.replaceChildren(h("p.cal-msg.cal-err", `No calibration stills for ${id}: run \`.venv/bin/python pipeline/calib_setup.py stills --match ${id}\`.`)); return; }
  const [IW, IH] = stills.image_size;
  const MX = Math.round(IW * MARGIN_X), MY = Math.round(IH * MARGIN_Y);
  const VB = { x: -MX, y: 0, w: IW + 2 * MX, h: IH + MY };
  const pts = new Map();
  let doc = null;
  try {
    doc = await getJson(`/data/${encodeURIComponent(id)}/calibration_points.json`);
    for (const [k, v] of Object.entries(doc.points ?? {})) pts.set(k, v);
  } catch { /* nothing saved yet */ }
  const proposed = doc?.status === "proposed";
  const touched = new Set(proposed ? [] : pts.keys());   // points a person placed or moved (solid rings)
  let active = CLICKABLE.find(([k]) => !pts.has(k))?.[0] ?? CLICKABLE[0][0];
  let dirty = false, drag = null;

  const bgImage = new Image();
  bgImage.src = `/${stills.background}`;
  const image = svg("image", { href: bgImage.src, x: 0, y: 0, width: IW, height: IH, preserveAspectRatio: "none" });
  const layer = svg("g");
  const outside = svg("path", { class: "cal-outside", "fill-rule": "evenodd",
    d: `M${VB.x},${VB.y}h${VB.w}v${VB.h}h${-VB.w}z M0,0v${IH}h${IW}v${-IH}z` });
  const overlay = svg("svg", { viewBox: `${VB.x} ${VB.y} ${VB.w} ${VB.h}`, class: "cal-canvas" },
    image, outside, svg("rect", { class: "cal-frame", x: 0, y: 0, width: IW, height: IH }),
    svg("text", { class: "cal-margin-label", x: IW / 2, y: IH + MY * 0.55, "text-anchor": "middle" },
      "Outside the camera's view: the near corners are down here (projected, not clickable)"), layer);
  const loupe = h("canvas.cal-loupe", { width: 190, height: 190 });
  const stage = h("div.cal-stage", overlay, loupe);
  const list = h("ul.cal-list");
  const court = svg("svg", { class: "cal-court", viewBox: "-6.5 -11 13 22" });
  const msg = h("div.cal-msg");
  const saveBtn = h("button.cal-btn.cal-primary", { type: "button" }, proposed ? "Confirm points" : "Confirm / save points");
  const clearBtn = h("button.cal-btn", { type: "button" }, "Clear all");
  const stillSel = h("select", { "aria-label": "Image" },
    h("option", { value: stills.background }, "Background (no players)"),
    stills.stills.map((s) => h("option", { value: s.path }, `Frame at ${Math.round(s.t)} s`)));
  stillSel.addEventListener("change", () => { bgImage.src = `/${stillSel.value}`; image.setAttribute("href", bgImage.src); });
  const marginBox = h("input", { type: "checkbox", checked: true });
  marginBox.addEventListener("change", () => overlay.setAttribute("viewBox",
    marginBox.checked ? `${VB.x} ${VB.y} ${VB.w} ${VB.h}` : `0 0 ${IW} ${IH}`));

  app.replaceChildren(
    h("div", stage, h("p.cal-muted",
      proposed ? "The AI placed these points (dashed rings). Check each one with the magnifier; drag any that is off, click to place a missing one. "
        : "Click where the selected landmark is: the middle of the painted line where two lines cross, or where the floor meets the wall. ",
      "Skip landmarks you cannot see. Keys: ", h("kbd", "N"), " next, ", h("kbd", "Del"), " remove.")),
    h("div.cal-side",
      h("div.cal-card", h("div.cal-actions", saveBtn, clearBtn, stillSel,
        h("label.cal-toggle", { title: "The grey margin shows where the near corners fall, outside the picture" },
          marginBox, " out-of-frame margin")), msg),
      doc?.ai ? proposalCard(doc) : null,
      h("div.cal-card", h("h2", "Landmarks"),
        h("p", "4 or more, not all on one line; 6+ spread over the court give a checked fit."), court, list,
        h("p.cal-near", h("strong", "Near corners are out of frame. "),
          "The camera hangs at the near back glass, so the two near corners are below and beside the picture: they cannot be clicked. ",
          "On the near side use the near service line ends (where it meets each side wall's floor edge) and the near T. ",
          "The dashed diamonds in the grey margin show where the fitted court puts the near corners: they should sit ",
          "symmetrically below-left and below-right of the picture, on the continuation of the side walls."))));

  function drawNearCorners(f) {
    for (const [k, x, y] of LANDMARKS) {
      if (!OUT_OF_FRAME.has(k) || pts.has(k)) continue;
      const [u, v] = applyH(f.H, x, y);
      if (!Number.isFinite(u) || !Number.isFinite(v)) continue;
      const cu = Math.min(Math.max(u, VB.x + 30), VB.x + VB.w - 30), cv = Math.min(Math.max(v, 30), VB.h - 30);
      layer.append(svg("path", { class: "cal-near-mark", d: `M${cu - 14},${cv}L${cu},${cv - 14}L${cu + 14},${cv}L${cu},${cv + 14}z` }),
        svg("text", { class: "cal-near-label", x: cu, y: cv - 22, "text-anchor": u < IW / 2 ? "start" : "end" },
          `${k.replace(/_/g, " ")} (projected${cu !== u || cv !== v ? ", beyond this margin" : ""})`));
    }
  }

  function draw() {
    layer.replaceChildren();
    const f = fitPoints(pts);
    if (f) {
      for (const [[x0, y0], [x1, y1]] of COURT_LINES) {
        const seg = [];
        for (let i = 0; i <= 40; i++) seg.push(applyH(f.H, x0 + (x1 - x0) * i / 40, y0 + (y1 - y0) * i / 40));
        layer.append(svg("polyline", { points: seg.map((p) => p.join(",")).join(" "), fill: "none", stroke: BALL_COLOURS.in, "stroke-width": 2, opacity: 0.85 }));
      }
      drawNearCorners(f);
    }
    for (const [k] of LANDMARKS) {
      if (!pts.has(k)) continue;
      const [u, v] = pts.get(k);
      const on = k === active;
      layer.append(svg("circle", { cx: u, cy: v, r: on ? 9 : 6, fill: "none", stroke: on ? "#ffffff" : BALL_COLOURS.ball, "stroke-width": 3,
        "stroke-dasharray": touched.has(k) ? null : "4 3" }),
      svg("circle", { cx: u, cy: v, r: 1.5, fill: BALL_COLOURS.ball }));
    }
    list.replaceChildren(...LANDMARKS.filter(([k]) => !OUT_OF_FRAME.has(k) || pts.has(k)).map(([k, , , label]) => {
      const p = pts.get(k);
      const del = h("button", { type: "button", title: "Remove this point", "aria-label": `Remove ${k}` }, "✕");
      del.addEventListener("click", (e) => { e.stopPropagation(); pts.delete(k); dirty = true; draw(); });
      const li = h(`li${k === active ? ".cal-active" : ""}${p ? ".cal-set" : ""}`, { title: label },
        h("span.cal-dot"), h("span", k, proposed && p && !touched.has(k) ? h("span.cal-ai", " AI") : null),
        h("span.cal-xy", p ? `${Math.round(p[0])}, ${Math.round(p[1])}` : "–"), p ? del : h("span"));
      if (!OUT_OF_FRAME.has(k)) li.addEventListener("click", () => { active = k; draw(); });
      return li;
    }));
    court.replaceChildren(
      ...COURT_LINES.map(([[x0, y0], [x1, y1]]) => svg("line", { class: "cal-c-line", x1: x0, y1: -y0, x2: x1, y2: -y1 })),
      ...LANDMARKS.map(([k, x, y]) => {
        const c = svg("circle", { cx: x, cy: -y, r: 0.32,
          class: OUT_OF_FRAME.has(k) ? "cal-off" : `${pts.has(k) ? "cal-set" : ""} ${k === active ? "cal-active" : ""}` });
        if (!OUT_OF_FRAME.has(k)) c.addEventListener("click", () => { active = k; draw(); });
        return c;
      }));
    const n = pts.size;
    if (!msg.classList.contains("cal-ok")) {
      msg.className = "cal-msg";
      msg.textContent = f ? `${n} points; fit ${f.rms.toFixed(1)} px RMS (worst ${f.worst.toFixed(1)} px${f.worst > 8 ? `, ${f.worstName}: check it` : ""})${n === 4 ? ". With exactly 4 a mis-click cannot show: add more" : ""}.`
        : `${n} point${n === 1 ? "" : "s"}: need 4 or more, not all on one line.`;
    }
    saveBtn.disabled = !f;
  }

  /** Pointer -> image px through the SVG's own transform (exact with the margin and any scaling). */
  function toImage(e) {
    const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(overlay.getScreenCTM().inverse());
    return [p.x, p.y];
  }
  const inFrame = ([u, v]) => u >= 0 && v >= 0 && u <= IW && v <= IH;
  const round1 = ([u, v]) => [Math.round(u * 10) / 10, Math.round(v * 10) / 10];

  /** The placed point under the pointer (within GRAB_PX screen px), or null. */
  function nearest([u, v]) {
    let best = null, bd = Infinity;
    for (const [k, p] of pts) {
      const d = Math.hypot(p[0] - u, p[1] - v);
      if (!OUT_OF_FRAME.has(k) && d < bd) { best = k; bd = d; }
    }
    return bd * (overlay.getScreenCTM().a || 1) <= GRAB_PX ? best : null;
  }

  function nextActive() {
    const i = CLICKABLE.findIndex(([k]) => k === active);
    for (let j = 1; j <= CLICKABLE.length; j++) {
      const k = CLICKABLE[(i + j) % CLICKABLE.length][0];
      if (!pts.has(k)) { active = k; return; }
    }
    active = CLICKABLE[(i + 1) % CLICKABLE.length][0];
  }

  function showLoupe(e, [u, v]) {
    const r = stage.getBoundingClientRect();
    const x = e.clientX - r.left, y = e.clientY - r.top;
    loupe.style.display = "block";
    loupe.style.left = `${Math.min(r.width - 195, x + 24)}px`;
    loupe.style.top = `${Math.max(0, y - 214)}px`;
    const g = loupe.getContext("2d"), z = 4, s = 190 / z;
    g.imageSmoothingEnabled = false;
    g.clearRect(0, 0, 190, 190);
    const sx = (bgImage.naturalWidth || IW) / IW;
    g.drawImage(bgImage, (u - s / 2) * sx, (v - s / 2) * sx, s * sx, s * sx, 0, 0, 190, 190);
    g.strokeStyle = BALL_COLOURS.ball; g.lineWidth = 1;
    g.beginPath(); g.moveTo(95, 0); g.lineTo(95, 190); g.moveTo(0, 95); g.lineTo(190, 95); g.stroke();
  }

  const edited = (k) => { touched.add(k); dirty = true; msg.classList.remove("cal-ok"); };
  overlay.addEventListener("pointerdown", (e) => {
    const p = toImage(e);
    const k = nearest(p);
    if (k) {                                   // press on a point: drag it
      drag = k; active = k; overlay.setPointerCapture(e.pointerId); e.preventDefault(); draw();
      return;
    }
    if (!inFrame(p)) return;                   // the margin is outside the picture: nothing to place there
    pts.set(active, round1(p)); edited(active);
    nextActive(); draw();
  });
  overlay.addEventListener("pointermove", (e) => {
    const p = toImage(e);
    if (drag) {
      pts.set(drag, round1([Math.min(Math.max(p[0], 0), IW), Math.min(Math.max(p[1], 0), IH)])); edited(drag); draw();
    }
    if (inFrame(p)) showLoupe(e, p); else loupe.style.display = "none";
  });
  const endDrag = () => { drag = null; };
  overlay.addEventListener("pointerup", endDrag);
  overlay.addEventListener("pointercancel", endDrag);
  overlay.addEventListener("mouseleave", () => { loupe.style.display = "none"; });
  document.addEventListener("keydown", (e) => {
    if (e.target instanceof HTMLSelectElement) return;
    if (e.key === "n" || e.key === "N") { nextActive(); draw(); }
    if (e.key === "Delete" || e.key === "Backspace") { pts.delete(active); dirty = true; draw(); }
  });
  clearBtn.addEventListener("click", () => { pts.clear(); dirty = true; active = CLICKABLE[0][0]; msg.classList.remove("cal-ok"); draw(); });
  saveBtn.addEventListener("click", async () => {
    saveBtn.disabled = true;
    try {
      const r = await fetch(`/data/${encodeURIComponent(id)}/calibration_points.json`, {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ image_size: [IW, IH], points: Object.fromEntries(pts), status: "confirmed" }),
      });
      if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
      dirty = false;
      for (const k of pts.keys()) touched.add(k);
      msg.className = "cal-msg cal-ok";
      msg.replaceChildren(`Confirmed ${pts.size} points. The worker continues by itself (`,
        h("a", { href: `/wizard.html?match=${encodeURIComponent(id)}` }, "back to the wizard"),
        "); without the worker, the calibration is recomputed from them by:",
        h("code.cal-cmd", `python3 pipeline/run.py calibrate --match ${id}`));
      draw();
    } catch (err) {
      msg.className = "cal-msg cal-err";
      msg.textContent = `Not saved: ${err.message}`;
    } finally { saveBtn.disabled = false; }
  });
  window.addEventListener("beforeunload", (e) => { if (dirty) e.preventDefault(); });
  draw();
}

main();
