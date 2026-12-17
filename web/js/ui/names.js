// Short player names for tight spots (minimap, overlay labels, scoreboard): the first name
// when first names tell the four players apart, else the full name; capped in length.

const first = (n) => String(n ?? "").trim().split(/\s+/)[0];

/** Short name of one player. */
export function shortName(match, id, max = 14) {
  const P = match?.index?.players;
  const name = String(P?.get?.(id)?.name ?? id ?? "?").trim();
  const firsts = (match?.players ?? []).map((p) => first(P?.get?.(p.id)?.name ?? p.name).toLowerCase());
  const n = new Set(firsts).size === firsts.length ? first(name) : name;
  return n.length > max ? `${n.slice(0, max - 1)}…` : n;
}

/** "Ann & Bob" */
export const shortPair = (match, ids, max = 14) => ids.map((id) => shortName(match, id, max)).join(" & ");
