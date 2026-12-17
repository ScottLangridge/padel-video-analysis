// web/calibrate.html?match=<id>: click the visible court landmarks on the player-free background
// still (work/<id>/calib/background.jpg, made by `run.py new`). Saves
// data/<id>/calibration_points.json (PUT, localhost only); `run.py calibrate --match <id>` turns the
// points into guide lines (pipeline/calib_setup.py) and runs pipeline/calibrate.py.
//
// With 4+ points the page fits a homography and draws the whole court through it, so a mis-click
// shows at once (lines off the paint). Landmark names: pipeline/calib_setup.py LANDMARKS.
import { h, svg } from "./ui/dom.js";
import { applyH, homographyFromPoints } from "./geometry.js";
import { COURT, BALL_COLOURS } from "./config.js";

// Court coordinates from config.js COURT: x = ±halfWidth (5), y = ±halfLength (10), ±serviceLine (6.95), 0.
const W = COURT.halfWidth, L = COURT.halfLength, S = COURT.serviceLine;
const LANDMARKS = [
  ["far_left_corner", -W, L, "Far left corner (back wall meets the left side)"],
  ["far_right_corner", W, L, "Far right corner"],
  ["far_service_left", -W, S, "Far service line, left end"],
  ["far_T", 0, S, "Far T (centre line meets the far service line)"],
  ["far_service_right", W, S, "Far service line, right end"],
  ["net_post_left_base", -W, 0, "Net post, left, at the floor"],
  ["net_post_right_base", W, 0, "Net post, right, at the floor"],
  ["near_service_left", -W, -S, "Near service line, left end"],
  ["near_T", 0, -S, "Near T"],
  ["near_service_right", W, -S, "Near service line, right end"],
  ["near_left_corner", -W, -L, "Near left corner (often below the frame)"],
  ["near_right_corner", W, -L, "Near right corner (often below the frame)"],
];
const COURT_LINES = [            // court segments drawn through the fitted homography
  [[-W, -L], [-W, L]], [[W, -L], [W, L]], [[-W, L], [W, L]], [[-W, -L], [W, -L]],
  [[-W, S], [W, S]], [[-W, -S], [W, -S]], [[0, -S], [0, S]], [[-W, 0], [W, 0]],
];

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

async function main() {
  if (!id) return chooseMatch();
  document.getElementById("cal-match").textContent = id;
  let stills;
  try { stills = await getJson(`/work/${encodeURIComponent(id)}/calib/stills.json`); }
  catch { app.replaceChildren(h("p.cal-msg.cal-err", `No calibration stills for ${id}: run \`.venv/bin/python pipeline/calib_setup.py stills --match ${id}\`.`)); return; }
  const [W, H] = stills.image_size;
  const pts = new Map();
  try {
    const saved = await getJson(`/data/${encodeURIComponent(id)}/calibration_points.json`);
    for (const [k, v] of Object.entries(saved.points ?? {})) pts.set(k, v);
  } catch { /* nothing saved yet */ }
  let active = LANDMARKS.find(([k]) => !pts.has(k))?.[0] ?? LANDMARKS[0][0];
  let dirty = false;

  const img = h("img", { src: `/${stills.background}`, alt: "Court background (median of frames, no players)", draggable: false });
  const overlay = svg("svg", { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none" });
  const loupe = h("canvas.cal-loupe", { width: 190, height: 190 });
  const stage = h("div.cal-stage", img, overlay, loupe);
  const list = h("ul.cal-list");
  const court = svg("svg", { class: "cal-court", viewBox: "-6.5 -11 13 22" });
  const msg = h("div.cal-msg");
  const saveBtn = h("button.cal-btn.cal-primary", { type: "button" }, "Save points");
  const clearBtn = h("button.cal-btn", { type: "button" }, "Clear all");
  const stillSel = h("select", { "aria-label": "Image" },
    h("option", { value: stills.background }, "Background (no players)"),
    stills.stills.map((s) => h("option", { value: s.path }, `Frame at ${Math.round(s.t)} s`)));
  stillSel.addEventListener("change", () => { img.src = `/${stillSel.value}`; });

  app.replaceChildren(
    h("div", stage, h("p.cal-muted", "Click where the selected landmark is: the middle of the painted line where two lines cross, ",
      "or where the floor meets the wall for corners and side lines. Skip landmarks you cannot see. ",
      "Hold the pointer still to aim with the magnifier. Keys: ", h("kbd", "N"), " next, ", h("kbd", "Del"), " remove.")),
    h("div.cal-side",
      h("div.cal-card", h("div.cal-actions", saveBtn, clearBtn, stillSel), msg),
      h("div.cal-card", h("h2", "Landmarks"), h("p", "4 or more, no 3 of the first 4 on one line; 6+ spread over the court give a checked fit."), court, list)));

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

  function fit() {
    const known = LANDMARKS.filter(([k]) => pts.has(k));
    if (known.length < 4) return null;
    const src = known.map(([, x, y]) => [x, y]), dst = known.map(([k]) => pts.get(k));
    if (!generalPosition(src)) return null;
    const Hm = homographyFromPoints(src, dst);
    if (!Hm || !Hm.flat().every(Number.isFinite)) return null;
    const err = known.map(([k, x, y]) => { const [u, v] = applyH(Hm, x, y); const [a, b] = pts.get(k); return Math.hypot(u - a, v - b); });
    return { H: Hm, rms: Math.sqrt(err.reduce((a, e) => a + e * e, 0) / err.length), worst: Math.max(...err) };
  }

  function draw() {
    overlay.replaceChildren();
    const f = fit();
    if (f) {
      for (const [[x0, y0], [x1, y1]] of COURT_LINES) {
        const seg = [];
        for (let i = 0; i <= 40; i++) seg.push(applyH(f.H, x0 + (x1 - x0) * i / 40, y0 + (y1 - y0) * i / 40));
        overlay.append(svg("polyline", { points: seg.map((p) => p.join(",")).join(" "), fill: "none", stroke: BALL_COLOURS.in, "stroke-width": 2, opacity: 0.85 }));
      }
    }
    for (const [k] of LANDMARKS) {
      if (!pts.has(k)) continue;
      const [u, v] = pts.get(k);
      const on = k === active;
      overlay.append(svg("circle", { cx: u, cy: v, r: on ? 9 : 6, fill: "none", stroke: on ? "#ffffff" : BALL_COLOURS.ball, "stroke-width": 3 }),
        svg("circle", { cx: u, cy: v, r: 1.5, fill: BALL_COLOURS.ball }));
    }
    list.replaceChildren(...LANDMARKS.map(([k, , , label]) => {
      const p = pts.get(k);
      const del = h("button", { type: "button", title: "Remove this point", "aria-label": `Remove ${k}` }, "✕");
      del.addEventListener("click", (e) => { e.stopPropagation(); pts.delete(k); dirty = true; draw(); });
      const li = h(`li${k === active ? ".cal-active" : ""}${p ? ".cal-set" : ""}`, { title: label },
        h("span.cal-dot"), h("span", k), h("span.cal-xy", p ? `${Math.round(p[0])}, ${Math.round(p[1])}` : "–"), p ? del : h("span"));
      li.addEventListener("click", () => { active = k; draw(); });
      return li;
    }));
    court.replaceChildren(
      ...COURT_LINES.map(([[x0, y0], [x1, y1]]) => svg("line", { class: "cal-c-line", x1: x0, y1: -y0, x2: x1, y2: -y1 })),
      ...LANDMARKS.map(([k, x, y]) => {
        const c = svg("circle", { cx: x, cy: -y, r: 0.32, class: `${pts.has(k) ? "cal-set" : ""} ${k === active ? "cal-active" : ""}` });
        c.addEventListener("click", () => { active = k; draw(); });
        return c;
      }));
    const n = pts.size;
    if (!msg.classList.contains("cal-ok")) {
      msg.className = "cal-msg";
      msg.textContent = f ? `${n} points; fit ${f.rms.toFixed(1)} px RMS (worst ${f.worst.toFixed(1)} px)${f.worst > 8 ? ": check the worst point" : ""}${n === 4 ? ". With exactly 4 a mis-click cannot show: add more" : ""}.`
        : `${n} point${n === 1 ? "" : "s"}: need 4 or more, not all on one line.`;
    }
    saveBtn.disabled = !f;
  }

  function toImage(e) {
    const r = overlay.getBoundingClientRect();
    return [(e.clientX - r.left) / r.width * W, (e.clientY - r.top) / r.height * H];
  }

  function nextActive() {
    const i = LANDMARKS.findIndex(([k]) => k === active);
    for (let j = 1; j <= LANDMARKS.length; j++) {
      const k = LANDMARKS[(i + j) % LANDMARKS.length][0];
      if (!pts.has(k)) { active = k; return; }
    }
    active = LANDMARKS[(i + 1) % LANDMARKS.length][0];
  }

  overlay.addEventListener("click", (e) => {
    const [u, v] = toImage(e);
    pts.set(active, [Math.round(u * 10) / 10, Math.round(v * 10) / 10]);
    dirty = true; msg.classList.remove("cal-ok");
    nextActive(); draw();
  });
  overlay.addEventListener("mousemove", (e) => {
    const [u, v] = toImage(e);
    const r = stage.getBoundingClientRect();
    const x = e.clientX - r.left, y = e.clientY - r.top;
    loupe.style.display = "block";
    loupe.style.left = `${Math.min(r.width - 195, x + 24)}px`;
    loupe.style.top = `${Math.max(0, y - 214)}px`;
    const g = loupe.getContext("2d"), z = 4, s = 190 / z;
    g.imageSmoothingEnabled = false;
    g.clearRect(0, 0, 190, 190);
    const sx = img.naturalWidth / W;
    g.drawImage(img, (u - s / 2) * sx, (v - s / 2) * sx, s * sx, s * sx, 0, 0, 190, 190);
    g.strokeStyle = BALL_COLOURS.ball; g.lineWidth = 1;
    g.beginPath(); g.moveTo(95, 0); g.lineTo(95, 190); g.moveTo(0, 95); g.lineTo(190, 95); g.stroke();
  });
  overlay.addEventListener("mouseleave", () => { loupe.style.display = "none"; });
  document.addEventListener("keydown", (e) => {
    if (e.target instanceof HTMLSelectElement) return;
    if (e.key === "n" || e.key === "N") { nextActive(); draw(); }
    if (e.key === "Delete" || e.key === "Backspace") { pts.delete(active); dirty = true; draw(); }
  });
  clearBtn.addEventListener("click", () => { pts.clear(); dirty = true; active = LANDMARKS[0][0]; msg.classList.remove("cal-ok"); draw(); });
  saveBtn.addEventListener("click", async () => {
    saveBtn.disabled = true;
    try {
      const r = await fetch(`/data/${encodeURIComponent(id)}/calibration_points.json`, {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ image_size: [W, H], points: Object.fromEntries(pts) }),
      });
      if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
      dirty = false;
      msg.className = "cal-msg cal-ok";
      msg.replaceChildren(`Saved ${pts.size} points. Now run:`, h("code.cal-cmd", `python3 pipeline/run.py calibrate --match ${id}`));
    } catch (err) {
      msg.className = "cal-msg cal-err";
      msg.textContent = `Not saved: ${err.message}`;
    } finally { saveBtn.disabled = false; }
  });
  window.addEventListener("beforeunload", (e) => { if (dirty) e.preventDefault(); });
  draw();
}

main();
