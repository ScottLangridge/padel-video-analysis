// Player and team labels for the views. Identity is never colour-only: tags pair a dot with a name.

import { TEAM_COLOURS, PLAYER_COLOURS } from "../../config.js";
import { hAttr } from "./dom.js";

export const playerOf = (match, id) => match?.index?.players?.get?.(id) ?? (match?.players ?? []).find((p) => p.id === id) ?? null;
/** A player's label in a view: the name, else the id; "?" when there is no id. */
export const playerLabel = (match, id) => (id ? playerOf(match, id)?.name ?? id : "?");
export const playerColour = (match, id) => playerOf(match, id)?.colour ?? PLAYER_COLOURS[id] ?? "#9aa0a6";
export const teamName = (match, t) => (t ? match?.teams?.[t]?.name ?? `Team ${t}` : "n/a");
export const teamColour = (t) => TEAM_COLOURS[t] ?? "#9aa0a6";
export const playerIds = (match) => (match?.players ?? []).map((p) => p.id);

/** Coloured dot + name: identity is never colour-only. */
export function playerTag(match, id, { short = false } = {}) {
  const name = playerLabel(match, id);
  return hAttr("span.pv-ptag", hAttr("i.pv-dot", { style: { background: playerColour(match, id) } }),
    short ? id : name);
}
export function teamTag(match, t) {
  return hAttr("span.pv-ptag", hAttr("i.pv-dot.pv-dot-sq", { style: { background: teamColour(t) } }), teamName(match, t));
}
