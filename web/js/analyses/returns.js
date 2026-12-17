// Return of serve: the first shot after the serve that counted, per returner and per serve
// side (deuce = the receiver's right box, ad = left; serves.js servingBox).
//
// Depth: how far from the net the return went, in metres. From the return's bounce when
// the ball tracker has one; otherwise from where the serving pair hit the next shot (its
// contact point), which is where the return arrived. Classes follow the depth zones
// (ZONES): "net" = taken by the serving pair inside 4.5 m (a short / intercepted return),
// "mid", "back" = deep. Errors: the return went out or into the net, or ended the point as
// the returner's error.
import { settings } from "./settings.js";
import { zoneOf } from "../config.js";
import { perPlayer, rallies, shotClip, rallyClip, countStat, pctStat, isNum, mean, ERROR_END_REASONS, endingShot, decided } from "./util.js";
import { perTeam, receivingTeam } from "./common/teams.js";

/** Points won by team t on the other team's serve: { v, num, den, clips }. */
export function receivedPoints(match, t) {
  const rec = rallies(match).filter((r) => decided(r) && receivingTeam(r) === t);
  const won = rec.filter((r) => r.winner_team === t);
  return pctStat(won.length, rec.length, won.map((r) => rallyClip(r)).filter(Boolean));
}
import { servingBox } from "./serves.js";

export const SIDES = [{ id: "deuce", label: "Deuce (right box)" }, { id: "ad", label: "Ad (left box)" }];
export const RETURN_DEPTHS = [
  { id: "net", label: "Short (next shot inside 4.5 m)" }, { id: "mid", label: "Mid" }, { id: "back", label: "Deep" },
];
const ERR_OUTCOMES = ["net", "out_left", "out_right", "out_back"];
const ok = (pt) => Array.isArray(pt) && isNum(pt[0]) && isNum(pt[1]);

/** The return of a rally: the shot after its last serve, with that serve. */
export function returnOf(r) {
  const list = r?.shots ?? [];
  let last = -1;
  list.forEach((x, i) => { if (x.type === "serve") last = i; });
  if (last < 0 || !list[last + 1]) return null;
  return { serve: list[last], ret: list[last + 1], next: list[last + 2] ?? null };
}

/** Depth of a return in metres from the net, and where it came from ("bounce" | "next"), or null. */
export function returnDepth(o) {
  const { ret, next } = o;
  const b = ret.bounce?.court;
  // A bounce on the returner's own half (y on the same side as the contact) is not a landing.
  if (ok(b) && ok(ret.contact_court) && Math.sign(b[1]) !== Math.sign(ret.contact_court[1])) return { m: Math.abs(b[1]), source: "bounce" };
  if (next && next.team && ret.team && next.team !== ret.team && ok(next.contact_court)
      && (!ok(ret.contact_court) || Math.sign(next.contact_court[1]) !== Math.sign(ret.contact_court[1]))) {
    return { m: Math.abs(next.contact_court[1]), source: "next" };
  }
  return null;
}

export default {
  id: "returns",
  title: "Returns",
  description: "Return of serve per player and per serve side (deuce / ad): returns hit, % in, errors, depth (from the bounce, else where the serving pair hit the next shot), and points won when that player returned.",
  compute(match, opts) {
    const s = settings(opts);
    const list = [];
    for (const r of rallies(match)) {
      const o = returnOf(r);
      if (!o) continue;
      const known = o.ret.outcome && o.ret.outcome !== "unknown";
      const endedByReturner = r.last_hitter && r.last_hitter === o.ret.player && endingShot(r) === o.ret;
      const error = ERR_OUTCOMES.includes(o.ret.outcome) || (endedByReturner && ERROR_END_REASONS.includes(r.end_reason));
      const d = returnDepth(o);
      list.push({
        rally_id: r.id, shot_id: o.ret.id, t: o.ret.t ?? null, player: o.ret.player ?? null, team: o.ret.team ?? null,
        server: o.serve.player ?? null, side: servingBox(match, r, o.serve), attempt: o.serve.attempt ?? null,
        outcome: o.ret.outcome ?? null, known: known || error, in: error ? false : known ? true : null, error,
        depth: d?.m ?? null, depthSource: d?.source ?? null, depthZone: d ? zoneOf(d.m, s.zones) : null,
        won: decided(r) ? r.winner_team === o.ret.team : null,
        clip: shotClip(match, o.ret, s.clip, `${o.ret.player ?? "?"} return (rally ${r.index ?? r.id})`), rallyClip: rallyClip(r),
      });
    }
    const summarise = (mine) => {
      const c = (l) => l.map((e) => e.clip).filter(Boolean);
      const known = mine.filter((e) => e.known), ins = known.filter((e) => e.in), errs = mine.filter((e) => e.error);
      const decided = mine.filter((e) => e.won !== null), won = decided.filter((e) => e.won);
      const deep = mine.filter((e) => e.depthZone);
      return {
        returns: countStat(c(mine)),
        inPct: pctStat(ins.length, known.length, c(ins)),
        errors: pctStat(errs.length, mine.length, c(errs)),
        pointsWon: pctStat(won.length, decided.length, won.map((e) => e.rallyClip).filter(Boolean)),
        pointsLost: pctStat(decided.length - won.length, decided.length, decided.filter((e) => !e.won).map((e) => e.rallyClip).filter(Boolean)),
        depth: { v: mean(deep.map((e) => e.depth)), num: deep.length, den: mine.length },
        depthZones: Object.fromEntries(RETURN_DEPTHS.map((z) => {
          const m = deep.filter((e) => e.depthZone === z.id);
          return [z.id, pctStat(m.length, deep.length, c(m))];
        })),
        depthFromBounce: { v: deep.filter((e) => e.depthSource === "bounce").length },
        // Points won by the depth of the return (does a deep return pay off?).
        wonByDepth: Object.fromEntries(RETURN_DEPTHS.map((z) => {
          const m = deep.filter((e) => e.depthZone === z.id && e.won !== null), w = m.filter((e) => e.won);
          return [z.id, pctStat(w.length, m.length, m.map((e) => e.rallyClip).filter(Boolean))];
        })),
      };
    };
    const withSides = (mine) => ({
      ...summarise(mine),
      sides: Object.fromEntries(SIDES.map((sd) => [sd.id, summarise(mine.filter((e) => e.side === sd.id))])),
    });
    const players = perPlayer(match, (pid) => withSides(list.filter((e) => e.player === pid)));
    // Pair: its returners' returns, and pointsWon = every point the pair received (with or
    // without a return shot: aces and double faults count), the same definition as
    // serves.teams.returnPointsWon and the partnerships table (servingTeam / receivingTeam).
    const teams = perTeam(match, (t, pl) => ({
      ...withSides(list.filter((e) => pl.includes(e.player))),
      pointsWon: receivedPoints(match, t),
    }));
    return { sides: SIDES, depths: RETURN_DEPTHS, returns: list, players, teams };
  },
};
