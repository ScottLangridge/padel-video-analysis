// Match summary for the Insights view: the score set by set (with the pairs of each set),
// points won per pair, duration, rally counts, the longest rally and how sure the data is.
// Pure, no DOM.
import { rallies, allRallies, rallyClip, isNum, TEAMS, decided as isDecided, hasShots, shots, isPoint } from "../analyses/util.js";
import { typeConfidence } from "../analyses/common/shots.js";
import { CONFIDENCE } from "../config.js";
import { rallyLineup, setOf } from "../analyses/lineups.js";
import { rallyLength } from "../analyses/rallies.js";
import { isTentative, fieldConfidence } from "../confidence.js";
import { goldenForSet, winsGameOn, setFinished, validSetScore } from "../score.js";

/**
 * Does winning this point win the game? (score_before points, the winner, the format) The
 * match-format form of score.js winsGameOn, which takes the golden-point flag.
 */
export const winsGame = (points, w, format = {}) => winsGameOn(points, w, format?.golden_point);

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
  const done = setFinished(games);
  const all = [...sets, games];
  const pairsOfSet = (n) => {
    const r = rallies(match).find((x) => setOf(x) === n);
    return r ? rallyLineup(match, r) : rallyLineup(match, null);
  };
  const confs = rs.map((r) => fieldConfidence(r, "score_before")).filter(isNum);
  const confidence = confs.length ? confs.reduce((a, b) => a + b, 0) / confs.length : null;
  const out = all.map((g, i) => {
    const completed = i < sets.length || done;
    return { set: i + 1, games: g, pairs: pairsOfSet(i + 1), done: completed, invalid: i < sets.length && !validSetScore(g) };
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
