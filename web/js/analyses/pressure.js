// Pressure points from the score before each point (rally.score_before): game points
// (the serving pair one point from holding), break points (the receivers one point from a
// break), deuce (40-40; with golden point it is a deciding point) and tie-break points
// where one pair can win the set. Rallies whose score confidence is below
// CONFIDENCE.score (config.js) are skipped and counted, never guessed.
import { CONFIDENCE } from "../config.js";
import { fieldConfidence } from "../confidence.js";
import { rallies, rallyClip, pctStat, playerIds, TEAMS, decided } from "./util.js";
import { rallyPair } from "./common/teams.js";
import { pairId, setOf } from "./lineups.js";
import { goldenForSet } from "../score.js";

const PV = { 0: 0, 15: 1, 30: 2, 40: 3, AD: 4 };
export const SITUATIONS = [
  { id: "breakPointFaced", label: "break points faced (on serve)" },
  { id: "breakPointChance", label: "break points on return" },
  { id: "gamePoint", label: "game points on serve" },
  { id: "deuce", label: "deuce / deciding points" },
  { id: "pressure", label: "pressure points (any of the above)" },
  { id: "normal", label: "other points" },
];

/**
 * Classify a score: { gamePoint: team|null (serving pair can hold), breakPoint: team|null (receivers
 * can break), deuce: bool, tiebreak: bool } or null when the score cannot be read.
 */
export function classifyScore(sb, servingTeam, format = {}) {
  const pts = sb?.points;
  const srv = sb?.serving_team ?? servingTeam;
  if (!Array.isArray(pts) || pts.length !== 2 || !TEAMS.includes(srv)) return null;
  const rcv = srv === "A" ? "B" : "A";
  const idx = { A: 0, B: 1 };
  if (pts.every((p) => typeof p === "number")) {       // tie-break: a pair with >= 6 points and a lead can win it
    const can = (t) => pts[idx[t]] >= 6 && pts[idx[t]] > pts[idx[t === "A" ? "B" : "A"]];
    return { gamePoint: can(srv) ? srv : null, breakPoint: can(rcv) ? rcv : null, deuce: pts[0] === pts[1] && pts[0] >= 6, tiebreak: true };
  }
  const v = pts.map((p) => PV[String(p)]);
  if (v.some((x) => x === undefined)) return null;
  const golden = !!format?.golden_point;
  const gp = (t) => {
    const me = v[idx[t]], them = v[idx[t === "A" ? "B" : "A"]];
    return me === 4 || (me === 3 && them < 3) || (golden && me === 3 && them === 3);
  };
  return { gamePoint: gp(srv) ? srv : null, breakPoint: gp(rcv) ? rcv : null, deuce: v[0] === 3 && v[1] === 3, tiebreak: false };
}

export default {
  id: "pressure",
  title: "Pressure points",
  description: "Points won on game points, break points (faced and on return) and deuce, from the reconstructed score. Rallies whose score is low confidence are skipped and counted.",
  compute(match, opts) {
    const minConf = opts?.pressure?.minScoreConfidence ?? CONFIDENCE.score;
    const acc = new Map();   // key (player id or pair id) -> situation -> {won, n, clips}
    const add = (key, sit, won, clip) => {
      if (!acc.has(key)) acc.set(key, Object.fromEntries(SITUATIONS.map((x) => [x.id, { won: [], n: 0, clips: [] }])));
      const a = acc.get(key)[sit];
      a.n++;
      if (clip) { a.clips.push(clip); if (won) a.won.push(clip); }
    };
    let withScore = 0, skipped = 0, used = 0;
    const skippedClips = [];
    for (const r of rallies(match)) {
      if (!r.score_before || !decided(r)) continue;
      withScore++;
      const conf = fieldConfidence(r, "score_before");
      if (conf == null || conf < minConf) { skipped++; const c = rallyClip(r); if (c) skippedClips.push(c); continue; }
      const k = classifyScore(r.score_before, r.serving_team, { golden_point: goldenForSet(match?.format, setOf(r)) });
      if (!k) { skipped++; continue; }
      used++;
      const clip = rallyClip(r);
      for (const t of TEAMS) {
        const pair = rallyPair(match, r, t);
        if (!pair.length) continue;
        const won = r.winner_team === t;
        const sits = [];
        const serving = (r.score_before.serving_team ?? r.serving_team) === t;
        if (k.breakPoint && serving) sits.push("breakPointFaced");
        if (k.breakPoint === t) sits.push("breakPointChance");
        if (k.gamePoint === t) sits.push("gamePoint");
        if (k.deuce) sits.push("deuce");
        sits.push(sits.length ? "pressure" : "normal");
        for (const key of [...pair, pairId(pair)]) for (const sit of sits) add(key, sit, won, clip);
      }
    }
    const out = (key) => Object.fromEntries(SITUATIONS.map((x) => {
      const a = acc.get(key)?.[x.id];
      return [x.id, a ? { ...pctStat(a.won.length, a.n, a.won), allClips: a.clips } : { ...pctStat(0, 0, []), allClips: [] }];
    }));
    const players = Object.fromEntries(playerIds(match).map((p) => [p, out(p)]));
    const pairs = Object.fromEntries([...acc.keys()].filter((k) => k.includes("+")).map((k) => [k, { id: k, players: k.split("+"), ...out(k) }]));
    return { minConfidence: minConf, withScore, skipped, used, skippedClips, available: used > 0, players, pairs, situations: SITUATIONS };
  },
};
