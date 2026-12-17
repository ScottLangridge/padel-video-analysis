// Scoreboard: the score going into the rally on screen, plus a rally counter.
// Uses rally.score_before (optional in the schema); without it, shows points won so far.
// The score is reconstructed from rally results, so it is only as good as they are: when
// its confidence is below CONFIDENCE.score it is drawn muted with a "?" (confidence.js).
// When partners rotate, the rows are named after the pair on court in that rally.
import { h } from "./dom.js";
import { scoreSure, fieldConfidence, confText } from "../confidence.js";
import { rallyLineup, rotates } from "../analyses/lineups.js";
import { shortPair } from "./names.js";
export { shortPair };

/** "3-6 7-5 · 1-2 · 30-15" style text of a score_before. */
export function scoreLine(sb) {
  if (!sb) return "";
  const sets = (sb.sets ?? []).map((s) => s.join("–")).join(" ");
  const games = sb.games ? sb.games.join("–") : "";
  const pts = sb.points ? sb.points.join("–") : "";
  return [sets, games, pts].filter(Boolean).join(" · ");
}

export function renderScoreboard(el, match, player, state) {
  const rs = match.index.ralliesSorted;
  const hasScore = rs.some((r) => r.score_before);
  const rotating = rotates(match);

  const draw = (r) => {
    // Between rallies, show the rally that comes next (its score_before is "now").
    const ref = r ?? rs.find((x) => x.start_t > player.t) ?? rs[rs.length - 1];
    const sb = hasScore ? ref?.score_before : null;
    const sure = sb ? scoreSure(ref) : true;
    const won = { A: 0, B: 0 };
    for (const x of rs) { if (x.start_t >= (ref?.start_t ?? 0)) break; if (x.winner_team) won[x.winner_team]++; }
    const lu = ref ? rallyLineup(match, ref) : null;
    const label = (team) => {
      const full = rotating && lu ? lu[team].map((id) => match.index.players.get(id)?.name ?? id).join(" & ")
        : match.teams[team]?.name ?? team;
      const short = rotating && lu ? shortPair(match, lu[team]) : full;
      return h("span.sb-team", { title: full }, short);
    };
    const row = (team, i) => h("div.sb-row", { style: { "--c": `var(--team-${team.toLowerCase()})` } },
      h("span.sb-serve", { title: "Serving", hidden: (sb?.serving_team ?? ref?.serving_team) !== team }),
      label(team),
      sb
        ? [ ...(sb.sets ?? []).map((s) => h(`span.sb-set${s[i] > s[1 - i] ? ".won" : ""}`, s[i])),
            h("span.sb-games", sb.games?.[i] ?? 0),
            h("span.sb-points", sb.points?.[i] ?? "0") ]
        : h("span.sb-games", { title: "Points won so far" }, won[team]));
    const conf = sb ? fieldConfidence(ref, "score_before") : null;
    el.classList.toggle("unsure", !sure);
    el.replaceChildren(...[      // (replaceChildren would print a null as "null")
      h("div.sb-grid", row("A", 0), row("B", 1)),
      sb && !sure ? h("span.sb-q", {
        title: `Score reconstructed from the rally results (${confText(conf)} confidence): treat it as a guess. ` +
               "Correcting rally winners does not recompute it yet.",
      }, "?") : null,
      h("div.sb-rally", h("span", r ? "Rally" : "Next"), h("b", { title: ref ? `Rally ${ref.index}` : null }, ref ? rs.indexOf(ref) + 1 || ref.index : "–"), h("span", `/ ${rs.length}`))].filter(Boolean));
  };
  player.on("rally", draw);
  state.on("players", () => draw(player.rallyNow()));
  state.on("results", () => draw(player.rallyNow()));
  draw(player.rallyNow());
}
