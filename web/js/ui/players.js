// Player roster with click-to-rename names.
//
// A rename updates the loaded match in place, emits state "players" (labels everywhere
// redraw), saves to the localStorage override layer, then PATCHes the whole local layer
// into data/<id>/overrides.json through the server (merge under a lock, localhost only).
// On success the local layer is cleared: the file holds the edits, and a local layer that
// lingers would mask later hand edits of the same field forever. On failure the local
// layer stays as the fallback and is retried with the next rename.
// "Reset local edits" drops the local layer and reloads.

import { h } from "./dom.js";
import { saveLocalOverride, readLocalOverrides, clearLocalOverrides } from "../model.js";
import { DATA_BASE as DATA_BASE_URL } from "../config.js";
import { toast } from "./toast.js";
import { lineups, pairName, setsLabel } from "../analyses/lineups.js";

/** The roster with click-to-rename into `el`. Returns the "Reset local edits" button for the caller to place. */
export function renderPlayers(el, match, state) {
  const rotating = lineups(match).length > 1;
  const draw = () => {
    // Partners that rotate have no fixed team: list the line-ups instead of two teams.
    if (rotating) {
      el.replaceChildren(
        h("div.team-roster", match.players.map((p) => playerRow(p))),
        h("p.hint.roster-lineups", lineups(match).map((lu, i) =>
          h("span", `${setsLabel(lu.sets) || `Line-up ${i + 1}`}: ${pairName(match, lu.teams.A)} vs ${pairName(match, lu.teams.B)}`))));
      return;
    }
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

  const resetBtn = h("button.link.reset-local", {
    title: "Forget edits (renames, results) saved only in this browser, then reload",
    on: { click: () => {
      if (!confirm("Forget the edits saved only in this browser and reload?")) return;
      clearLocalOverrides(match.id);
      location.reload();
    } },
  }, "Reset local edits");
  const syncReset = () => { resetBtn.hidden = !readLocalOverrides(match.id); };

  state.on("players", () => { draw(); syncReset(); });
  state.on("results", () => setTimeout(syncReset, 1500));   // after the save settles
  draw();
  syncReset();
  return resetBtn;
}

export async function rename(match, state, p, name) {
  p.name = name;
  const layer = saveLocalOverride(match.id, { players: { [p.id]: { name } } });
  state.emit("players");
  let why = "";
  try {
    // PATCH merges on the server under a lock, so concurrent edits (or a hand edit) are not lost.
    const url = `${DATA_BASE_URL}/${match.id}/overrides.json`;
    const res = await fetch(url, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(layer) });
    if (res.ok) {
      clearLocalOverrides(match.id);
      state.emit("players");
      toast(`Renamed to ${name}`);
      return;
    }
    why = res.status === 403 ? " (the server only accepts edits from localhost)"
        : res.status === 409 ? " (overrides.json has a syntax error; fix it by hand)"
        : ` (server said ${res.status})`;
  } catch { why = " (server not reachable)"; }
  toast(`Renamed to ${name} in this browser only${why}`, { kind: "warn", ms: 5000 });
}
