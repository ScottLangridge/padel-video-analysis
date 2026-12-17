// Scoreboard: the score going into the rally on screen, plus a rally counter.
// Uses rally.score_before (optional in the schema); without it, shows points won so far.
import { h } from "./dom.js";

export function renderScoreboard(el, match, player, state) {
  const rs = match.index.ralliesSorted;
  const hasScore = rs.some((r) => r.score_before);

  const draw = (r) => {
    // Between rallies, show the rally that comes next (its score_before is "now").
    const ref = r ?? rs.find((x) => x.start_t > player.t) ?? rs[rs.length - 1];
    const sb = ref?.score_before;
    const won = { A: 0, B: 0 };
    for (const x of rs) { if (x.start_t >= (ref?.start_t ?? 0)) break; if (x.winner_team) won[x.winner_team]++; }
    const row = (team, i) => h("div.sb-row", { style: { "--c": `var(--team-${team.toLowerCase()})` } },
      h("span.sb-serve", { title: "Serving", hidden: (sb?.serving_team ?? ref?.serving_team) !== team }),
      h("span.sb-team", match.teams[team]?.name ?? team),
      hasScore && sb
        ? [ ...(sb.sets ?? []).map((s) => h("span.sb-set", s[i])),
            h("span.sb-games", sb.games?.[i] ?? 0),
            h("span.sb-points", sb.points?.[i] ?? "0") ]
        : h("span.sb-games", won[team]));
    el.replaceChildren(
      h("div.sb-grid", row("A", 0), row("B", 1)),
      h("div.sb-rally", h("span", r ? "Rally" : "Next"), h("b", ref ? ref.index : "–"), h("span", `/ ${rs.length}`)));
  };
  player.on("rally", draw);
  state.on("players", () => draw(player.rallyNow()));
  draw(player.rallyNow());
}
