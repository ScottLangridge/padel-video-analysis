// Partner spacing and formation shares per team letter (Stats table columns). The formation
// shares are the `formations` analysis's numbers for the pair playing as that team, so the
// two never drift; spacing comes from the same joined partner samples (common/formation.js).
// On a whole match whose partners rotate there are no team values (common/teams.js): the
// Stats table runs this on each line-up slice instead.
import { settings } from "./settings.js";
import { mean, median, dist, hasTracks } from "./util.js";
import { perTeam, pairId } from "./common/teams.js";
import { FORMATIONS as FORMATION_LIST, pairRows } from "./common/formation.js";
import formations from "./formations.js";

const LABELS = { bothNet: "Both at net", bothBack: "Both back", split: "Split (one up, one back)", other: "Other (someone in no-man's land)" };
const FORMATIONS = FORMATION_LIST.map((f) => ({ id: f.id, label: LABELS[f.id] }));

export default {
  id: "partners",
  title: "Partner spacing and formations",
  description: "Distance between teammates during play, and the share of play in each pair formation (both at net, both back, split, in transition; from 1.5 s after the serve, as in the formations analysis). Uses only moments where both partners are tracked.",
  needs: ["formations"],
  compute(match, opts, ctx) {
    const s = settings(opts);
    const available = hasTracks(match, s.tracks.group);
    const F = available ? (ctx?.deps?.formations ?? formations.compute(match, opts)) : null;
    const rows = available ? pairRows(match, s) : [];
    const na = () => ({ spacing: { v: null }, spacingMedian: { v: null }, lateral: { v: null }, depthGap: { v: null },
                        time: { v: null }, formationShare: Object.fromEntries(FORMATIONS.map((f) => [f.id, { v: null }])) });
    const teams = perTeam(match, (t, pl) => {
      if (!F || pl.length !== 2) return na();
      const id = pairId(pl);
      const mine = rows.filter((e) => e.id === id).flatMap((e) => e.rows);
      const P = F.pairs[id];
      if (!mine.length || !P) return na();
      const d = mine.map((q) => dist([q.a.x, q.a.y], [q.b.x, q.b.y]));
      return {
        players: [...pl],
        spacing: { v: mean(d) }, spacingMedian: { v: median(d) },
        lateral: { v: mean(mine.map((q) => Math.abs(q.a.x - q.b.x))) },
        depthGap: { v: mean(mine.map((q) => Math.abs(Math.abs(q.a.y) - Math.abs(q.b.y)))) },
        time: P.time,
        formationShare: Object.fromEntries(FORMATIONS.map((f) => [f.id, P.share[f.id]])),
        anyNet: P.share.anyNet,
      };
    });
    return { available, formations: FORMATIONS, teams };
  },
};
