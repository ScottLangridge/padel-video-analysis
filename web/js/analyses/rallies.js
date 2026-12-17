// Rally stats: one row per rally, length distributions (shots and seconds),
// win % by rally length, and the longest rallies.
import { settings } from "./settings.js";
import { allRallies, rallyClip, countStat, pctStat, isNum, mean, median, sum, TEAMS, isServeLet, isPoint, hasShots, decided } from "./util.js";
import { isServeFault } from "../model.js";
import { lineups, rallyLineup, lineupKey } from "./lineups.js";

/** Shots played in the point: faulted and let serves do not count (a double fault is 0). */
export function rallyLength(r) {
  if (isNum(r?.rally_length)) return r.rally_length;
  const list = r?.shots ?? [];
  if (!list.length) return isNum(r?.n_shots) ? r.n_shots : null;
  return list.filter((x) => !isServeFault(x) && !isServeLet(x)).length;
}

const binLabel = ([lo, hi], unit) => (hi === Infinity ? `${lo}+${unit}` : unit === "" ? (lo === hi ? `${lo}` : `${lo}-${hi}`) : `${lo}-${hi}${unit}`);

export default {
  id: "rallies",
  title: "Rallies",
  description: "Every rally (duration, shots, server, winner, end reason), length distributions, win % by rally length and the longest rallies.",
  compute(match, opts) {
    const s = settings(opts);
    // Every rally is a row (the table marks the ones that are not a point); the summary and the
    // histograms count points only.
    const known = hasShots(match);
    const rows = allRallies(match).map((r) => ({
      id: r.id, index: r.index ?? null, start_t: num0(r.start_t), end_t: num0(r.end_t),
      duration: isNum(r.end_t) && isNum(r.start_t) ? r.end_t - r.start_t : null,
      shots: known ? rallyLength(r) : null, server: r.server ?? null, serving_team: r.serving_team ?? null, point: isPoint(r),
      lineup: lineupKey(rallyLineup(match, r)),
      winner_team: r.winner_team ?? null, end_reason: r.end_reason ?? "unknown", last_hitter: r.last_hitter ?? null,
      score: scoreText(r.score_before), clip: rallyClip(r),
    }));
    const played = rows.filter((r) => r.point);
    const lus = lineups(match);

    const dist = (bins, key, unit, inclusive) => bins.map((b) => {
      const inBin = played.filter((r) => isNum(r[key]) && r[key] >= b[0] && (inclusive ? r[key] <= b[1] : r[key] < b[1]));
      const dec = inBin.filter(decided);
      const winOf = (list) => Object.fromEntries(TEAMS.map((t) => {
        const w = list.filter((r) => r.winner_team === t);
        return [t, pctStat(w.length, list.length, w.map((r) => r.clip).filter(Boolean))];
      }));
      return {
        label: binLabel(b, unit), lo: b[0], hi: b[1],
        count: countStat(inBin.map((r) => r.clip).filter(Boolean)),
        // By team letter: one pair each only while the line-up is fixed; else per line-up.
        win: lus.length > 1 ? null : winOf(dec),
        lineupWin: lus.map((lu) => ({ key: lu.key, teams: lu.teams, sets: lu.sets, ...winOf(dec.filter((r) => r.lineup === lu.key)) })),
      };
    });

    const longest = [...played].filter((r) => isNum(r.shots))
      .sort((a, b) => b.shots - a.shots || (b.duration ?? 0) - (a.duration ?? 0)).slice(0, s.rally.longestN);
    const durations = played.map((r) => r.duration);
    return {
      rows,
      summary: {
        count: { v: played.length }, rallies: { v: rows.length }, notPoints: { v: rows.length - played.length },
        meanShots: { v: mean(played.map((r) => r.shots)) }, medianShots: { v: median(played.map((r) => r.shots)) },
        meanDuration: { v: mean(durations) }, playTime: { v: durations.some(isNum) ? sum(durations) : null },
      },
      byShots: known ? dist(s.rally.shotBins, "shots", "", true) : null,
      bySeconds: dist(s.rally.secondBins, "duration", " s", false),
      longest,
    };
  },
};

function num0(x) { return isNum(x) ? x : null; }
function scoreText(sb) {
  if (!sb) return null;
  const g = Array.isArray(sb.games) ? sb.games.join("-") : "";
  const p = Array.isArray(sb.points) ? sb.points.join("-") : "";
  const sets = Array.isArray(sb.sets) && sb.sets.length ? sb.sets.map((x) => x.join("-")).join(" ") + " " : "";
  return `${sets}${g}${p ? ` (${p})` : ""}`.trim() || null;
}
