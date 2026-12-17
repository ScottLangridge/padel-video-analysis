// Match summary for the Insights view: the score set by set (with the pairs of each set),
// points won per pair, duration, rally counts, the longest rally and how sure the data is.
// Pure, no DOM.
import { rallies, allRallies, rallyClip, isNum, TEAMS, decided as isDecided, hasShots, shots, isPoint } from "../analyses/util.js";
import { CONFIDENCE } from "../config.js";
import { rallyLineup, setOf } from "../analyses/lineups.js";
import { rallyLength } from "../analyses/rallies.js";
import { isTentative, fieldConfidence } from "../confidence.js";
import { typeConfidence } from "../analyses/moments.js";
import { goldenForSet } from "../score.js";

const PV = { 0: 0, 15: 1, 30: 2, 40: 3, AD: 4 };

/** Does winning this point win the game? (score_before points, the winner, the format) */
export function winsGame(points, w, format = {}) {
  if (!Array.isArray(points) || points.length !== 2 || !TEAMS.includes(w)) return false;
  const i = w === "A" ? 0 : 1, me = points[i], them = points[1 - i];
  if (typeof me === "number" && typeof them === "number") return me + 1 >= 7 && me + 1 - them >= 2;
  const a = PV[String(me)], b = PV[String(them)];
  if (a === undefined || b === undefined) return false;
  return a === 4 || (a === 3 && b < 3) || (!!format?.golden_point && a === 3 && b === 3);
}

const setDone = ([a, b]) => (a >= 6 || b >= 6) && (Math.abs(a - b) >= 2 || a === 7 || b === 7);
/** Is [a, b] a possible final set score (6-x by 2, 7-5, 7-6)? */
export const validSet = ([a, b]) => {
  const [hi, lo] = a >= b ? [a, b] : [b, a];
  return (hi === 6 && lo <= 4) || (hi === 7 && (lo === 5 || lo === 6));
};

/**
 * The score at the end: completed sets from the last point's score_before, plus that point.
 * Returns { sets: [{ games: [a, b], pairs: {A, B}, set, done, invalid }], confidence, sure,
 * invalid } or null. `invalid` marks a "completed" set whose games are not a possible set
 * result (e.g. 6-6 after rallies were deleted): the view says the set is incomplete instead of
 * showing an impossible score as final. `confidence` is the mean score confidence over all
 * points with a score (the last rally alone says little).
 */
export function finalScore(match) {
  const rs = rallies(match).filter((r) => r.score_before);
  const last = rs[rs.length - 1];
  if (!last) return null;
  const sb = last.score_before;
  const sets = (sb.sets ?? []).map((g) => [...g]);
  let games = Array.isArray(sb.games) ? [...sb.games] : [0, 0];
  if (winsGame(sb.points, last.winner_team, { golden_point: goldenForSet(match?.format, sets.length + 1) })) games[last.winner_team === "A" ? 0 : 1]++;
  const done = setDone(games);
  const all = [...sets, games];
  const pairsOfSet = (n) => {
    const r = rallies(match).find((x) => setOf(x) === n);
    return r ? rallyLineup(match, r) : rallyLineup(match, null);
  };
  const confs = rs.map((r) => fieldConfidence(r, "score_before")).filter(isNum);
  const confidence = confs.length ? confs.reduce((a, b) => a + b, 0) / confs.length : null;
  const out = all.map((g, i) => {
    const completed = i < sets.length || done;
    return { set: i + 1, games: g, pairs: pairsOfSet(i + 1), done: completed, invalid: i < sets.length && !validSet(g) };
  });
  return { sets: out, confidence, sure: isNum(confidence) && confidence >= CONFIDENCE.score, invalid: out.some((x) => x.invalid) };
}

/** Summary numbers for the top of the report. */
export function matchSummary(match, results = {}) {
  const rs = rallies(match);
  const timed = allRallies(match).filter((r) => isNum(r.start_t) && isNum(r.end_t));
  const decided = rs.filter(isDecided);
  const unsure = decided.filter((r) => isTentative(r)).length + rs.filter((r) => !isDecided(r)).length;
  const scoreConf = rs.filter((r) => r.score_before).map((r) => fieldConfidence(r, "score_before")).filter(isNum);
  const typed = shots(match).filter((x) => x.type && x.type !== "serve").map(typeConfidence).filter(isNum);
  let longest = null;
  for (const r of hasShots(match) ? rs : []) {
    const n = rallyLength(r);
    if (!isNum(n)) continue;
    const d = isNum(r.end_t) && isNum(r.start_t) ? r.end_t - r.start_t : 0;
    if (!longest || n > longest.shots || (n === longest.shots && d > longest.duration)) longest = { rally: r, shots: n, duration: d, clip: rallyClip(r, `Longest rally (rally ${r.index ?? r.id})`) };
  }
  const durations = timed.filter(isPoint).map((r) => r.end_t - r.start_t);
  return {
    title: match?.title ?? match?.id ?? "Match",
    recorded: match?.recorded_at ?? null,
    duration: timed.length ? timed[timed.length - 1].end_t - timed[0].start_t : null,
    playTime: durations.length ? durations.reduce((a, b) => a + b, 0) : null,
    rallies: rs.length, decided: decided.length, unsure, notPoints: allRallies(match).filter((r) => !isPoint(r)).length,
    hasShots: hasShots(match),
    pairs: (results.partnerships?.pairs ?? []).map((p) => ({ id: p.id, players: p.players, sets: p.sets, won: p.winPct, clips: p.won.clips, tentative: p.tentative.v })),
    longest,
    score: finalScore(match),
    confidence: {
      winner: decided.length ? decided.reduce((a, r) => a + (fieldConfidence(r, "winner_team") ?? 0.5), 0) / decided.length : null,
      score: scoreConf.length ? scoreConf.reduce((a, b) => a + b, 0) / scoreConf.length : null,
      types: typed.length ? typed.reduce((a, b) => a + b, 0) / typed.length : null,
    },
  };
}
