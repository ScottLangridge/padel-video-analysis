// Player roster with click-to-rename names.
//
// A rename updates the loaded match in place, emits state "players" (labels everywhere
// redraw), saves to the localStorage override layer, and also tries to write
// data/<id>/overrides.json through the server (PUT, localhost only).

import { h } from "./dom.js";
import { saveLocalOverride, mergePatch } from "../model.js";
import { DATA_BASE as DATA_BASE_URL } from "../config.js";
import { toast } from "./toast.js";

export function renderPlayers(el, match, state) {
  const draw = () => {
    el.replaceChildren(...["A", "B"].map((team) =>
      h("div.team-roster",
        h("div.team-name", { style: { "--c": `var(--team-${team.toLowerCase()})` } }, match.teams[team]?.name ?? `Team ${team}`),
        match.players.filter((p) => p.team === team).map((p) => playerRow(p)))));
  };

  const playerRow = (p) => {
    const btn = h("button.pname", { title: "Rename", on: { click: () => edit() } }, p.name);
    const row = h("div.player-row", h("span.chip", { style: { background: p.colour } }, p.id.slice(1)), btn);
    const edit = () => {
      const input = h("input.pname-input", { value: p.name, maxlength: 40, "aria-label": `Name for ${p.id}` });
      let done = false;
      const finish = (save) => {
        if (done) return; done = true;
        const name = input.value.trim();
        if (save && name && name !== p.name) rename(match, state, p, name);
        else draw();
      };
      input.addEventListener("keydown", (e) => {
        e.stopPropagation();
        if (e.key === "Enter") finish(true);
        if (e.key === "Escape") finish(false);
      });
      input.addEventListener("blur", () => finish(true));
      btn.replaceWith(input);
      input.focus(); input.select();
    };
    return row;
  };

  state.on("players", draw);
  draw();
}

export async function rename(match, state, p, name) {
  p.name = name;
  const patch = { players: { [p.id]: { name } } };
  saveLocalOverride(match.id, patch);
  state.emit("players");
  try {
    const url = `${DATA_BASE_URL}/${match.id}/overrides.json`;
    const cur = await fetch(url).then((r) => (r.ok ? r.json() : {})).catch(() => ({}));
    const next = mergePatch(cur, patch, { keepNulls: true });
    const res = await fetch(url, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(next) });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    toast(`Renamed to ${name}`);
  } catch {
    toast(`Renamed to ${name} in this browser only`, { kind: "warn" });
  }
}
