// The players step: one frame with all four tracked players (GET /api/jobs/<m>/players), a still per
// player cropped from it, the names. Names are saved like every rename (corrections.js persist, the
// app's one writer of overrides.json: players.<id>.name), then `confirm players` goes to the worker.
import { h } from "../ui/dom.js";
import { persist } from "../corrections.js";
import { playerCheck, sendRequest } from "../jobs/api.js";
import { teamsText } from "../jobs/status.js";

const PAD = 0.18;        // margin around a player's box in a crop (share of the box height)

/**
 * CSS for a crop of `box` ([x, y, w, h] in source px) out of an image of `size` ([w, h] source px),
 * `height` px tall: {width, height, backgroundSize, backgroundPosition} in px.
 */
export function cropStyle(box, size, height = 150) {
  const [x, y, w, bh] = box;
  const pad = bh * PAD;
  const y0 = Math.max(0, y - pad), y1 = Math.min(size[1], y + bh + pad);
  const cw = Math.max(w + 2 * pad, (y1 - y0) * 0.6);
  const x0 = Math.max(0, Math.min(size[0] - cw, x + w / 2 - cw / 2));
  const s = height / (y1 - y0);
  const r = (v) => `${Math.round(v * 10) / 10}px`;
  return { width: r(cw * s), height: r(height), backgroundSize: `${r(size[0] * s)} ${r(size[1] * s)}`, backgroundPosition: `${r(-x0 * s)} ${r(-y0 * s)}` };
}

/** The names to save: only those typed and changed, as an overrides patch ({players: {P1: {name}}}) or null. */
export function namesPatch(typed, known) {
  const players = {};
  for (const [id, name] of Object.entries(typed)) {
    const n = String(name ?? "").trim().slice(0, 40);
    if (n && n !== known[id]) players[id] = { name: n };
  }
  return Object.keys(players).length ? { players } : null;
}

/** The players step into `el`. st: GET /api/jobs/<m>; names: {P1: "Scott"}; onSaved(): refresh. */
export function renderPlayers(el, st, { names = {}, onSaved = () => {} } = {}) {
  const m = st.match;
  let k = 0, of = 1;
  const body = h("div.wz-players-body", h("p.wz-hint", "Finding a moment with all four players…"));
  const msg = h("p.wz-msg", { role: "status" });
  const inputs = {};
  const another = h("button.wz-btn.wz-ghost", { type: "button" }, "Another frame");
  const confirm = h("button.wz-btn.wz-primary", { type: "button" }, "Save names and confirm the players");

  const draw = (pc) => {
    of = pc.of;
    const frame = h("div.wz-frame", { style: { aspectRatio: `${pc.source_size[0]} / ${pc.source_size[1]}` } },
      h("img", { src: pc.image, alt: `All four players at ${Math.round(pc.t)} s` }),
      pc.players.map((p) => h(`div.wz-box.wz-team-${(p.team ?? "a").toLowerCase()}`, {
        style: { left: `${(100 * p.box[0]) / pc.source_size[0]}%`, top: `${(100 * p.box[1]) / pc.source_size[1]}%`,
          width: `${(100 * p.box[2]) / pc.source_size[0]}%`, height: `${(100 * p.box[3]) / pc.source_size[1]}%` } }, h("span", p.id))));
    const cards = pc.players.map((p) => {
      inputs[p.id] ??= h("input.wz-name", { value: names[p.id] ?? "", placeholder: `Name of ${p.id}`, maxlength: 40, "aria-label": `Name of ${p.id}` });
      const cs = cropStyle(p.box, pc.source_size);
      return h("div.wz-player",
        h("div.wz-crop", { role: "img", "aria-label": `${p.id} at ${Math.round(pc.t)} s`,
          style: { backgroundImage: `url("${pc.image}")`, ...cs } }),
        h("div.wz-player-meta",
          h("strong", p.id, " ", h(`span.wz-team.wz-team-${(p.team ?? "a").toLowerCase()}`, `Team ${p.team ?? "?"}`)),
          p.appearance ? h("span.wz-hint", p.colour ? h("i.wz-swatch", { style: { background: p.colour } }) : null, p.appearance) : null,
          inputs[p.id]));
    });
    body.replaceChildren(frame, h("p.wz-hint", `Frame ${pc.k + 1} of ${pc.of}, at ${Math.floor(pc.t / 60)}:${String(Math.floor(pc.t % 60)).padStart(2, "0")}. `,
      teamsText(pc.lineup, names).hint, " If two players are mixed up in every frame, do not confirm: say so (the tracking needs a rerun)."),
    h("div.wz-player-grid", cards));
  };

  const load = async () => {
    another.disabled = true;
    try { draw(await playerCheck(m, k)); msg.textContent = ""; }
    catch (err) { body.replaceChildren(h("p.wz-error", `No player frame: ${err.message}`)); }
    finally { another.disabled = false; }
  };
  another.addEventListener("click", () => { k = (k + 1) % of; load(); });   // `of`: the server's frame count
  confirm.addEventListener("click", async () => {
    confirm.disabled = true; msg.className = "wz-msg"; msg.textContent = "Saving…";
    try {
      const patch = namesPatch(Object.fromEntries(Object.entries(inputs).map(([id, i]) => [id, i.value])), names);
      if (patch) {
        const r = await persist(m, { patch });
        if (r?.saved !== "server") throw new Error(r?.why ?? "the names were not saved");
      }
      await sendRequest(m, { kind: "confirm", items: ["players"] });
      msg.textContent = "Saved and confirmed.";
      onSaved();
    } catch (err) { msg.textContent = `Not saved: ${err.message}`; msg.className = "wz-msg wz-error"; }
    finally { confirm.disabled = false; }
  });
  el.replaceChildren(h("div.wz-players", body, h("div.wz-actions", another, confirm), msg));
  load();
}
