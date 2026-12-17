// Highlights: automatic playlists of rallies (the Highlights view plays them as condensed
// reels; a deep link ?playlist=<id> restores one).
//
//   longest      the 10 longest rallies by duration
//   most-hits    the 10 rallies with the most shots (no faulted or let serves)
//   best         the 10 best points: score = length × winner confidence × variety
//                length = shots / the match's longest rally, winner confidence of the rally
//                (manual = 1), variety = mean of (distinct hitters / 4) and (distinct named
//                shot types / 4, capped at 1), floored at 0.25
//   winners-<P>  every rally a player ended with a winner, in match order
//   comebacks    games won after trailing by 2 or more points: the rallies from the low point
//                to the game-winning point (games from score_before; points from the rally
//                winners, so it needs no score confidence beyond the game grouping)
import { rallies, rallyClip, isNum, playerIds, decided, playerNameOrUndefined } from "./util.js";
import { NAMED_SHOT_TYPES } from "./common/vocab.js";
import { winnerConfidence, isManual } from "../confidence.js";
import { setOf } from "./lineups.js";
import { goldenForSet, gameWonAt } from "../score.js";
import { rallyShotCount } from "../model.js";

const TOP = 10;

/** Banner label of a playlist: "Best points", "Ann: winners". */
export function playlistLabel(match, pl) {
  if (!pl) return "Highlights";
  if (!pl.player) return pl.title;
  return `${playerNameOrUndefined(match, pl.player) ?? pl.player}: winners`;
}

/**
 * A playlist to install from a deep link (?playlist=<id>): { id, rallyIds, label }, or null when
 * the match has no such playlist or it is empty. `result` = run(match, "highlights") (memoised);
 * without it the playlists are computed here.
 */
export function resolvePlaylist(match, id, result = null) {
  const pl = (result ?? highlights.compute(match))?.byId?.[id];
  return pl?.rallyIds?.length ? { id: pl.id, rallyIds: pl.rallyIds, label: playlistLabel(match, pl) } : null;
}

/** Score of a rally for the "best points" reel, with its parts. */
export function bestScore(r, maxLen) {
  const shots = (r.shots ?? []).filter((x) => x.type !== "serve");
  const hitters = new Set(shots.map((x) => x.player).filter(Boolean)).size;
  const types = new Set(shots.map((x) => x.type).filter((t) => NAMED_SHOT_TYPES.includes(t))).size;
  const variety = Math.max(0.25, (hitters / 4 + Math.min(1, types / 4)) / 2);
  const conf = isManual(r, "winner_team") ? 1 : decided(r) ? (winnerConfidence(r) ?? 0.5) : 0.2;
  const length = maxLen > 0 ? rallyShotCount(r) / maxLen : 0;
  return { score: length * conf * variety, length, conf, variety };
}

/** Games as runs of rallies with the same (set, games) score key, in match order. */
export function gamesOf(match) {
  const out = [];
  let cur = null;
  for (const r of [...rallies(match)].filter((x) => isNum(x.start_t)).sort((a, b) => a.start_t - b.start_t)) {
    const g = r.score_before?.games;
    const key = Array.isArray(g) ? `${setOf(r)}|${g.join("-")}` : null;
    if (!key) { cur = null; continue; }
    if (!cur || cur.key !== key) out.push((cur = { key, rallies: [] }));
    cur.rallies.push(r);
  }
  return out;
}

/** Comebacks in one game: { team, deficit, from (index of the low point), rallies } or null. */
export function comebackIn(game, minDeficit = 2, { golden = false } = {}) {
  const pts = game.rallies.filter(decided);
  if (pts.length < minDeficit + 2) return null;
  // A normal game cannot have a deficit above 3 (0-40), nor more than 7 points with golden
  // point: such a group mixes games (a wrong score_before), so it is skipped. Tie-breaks can.
  const tiebreak = /\|6-6$/.test(game.key);
  if (!tiebreak && golden && pts.length > 7) return null;
  const winner = pts[pts.length - 1].winner_team;   // the game-winning point goes to the game winner
  let a = 0, b = 0, worst = 0, from = -1;
  pts.forEach((r, i) => {
    const deficit = winner === "A" ? b - a : a - b;
    if (i < pts.length - 1 && deficit > worst) { worst = deficit; from = i; }   // never the winning point itself
    if (r.winner_team === "A") a++; else b++;
  });
  // The rally winners must add up to a won game: ahead by 2 (or by 1 at 3-3 with golden point,
  // or by 2 at 7+ in a tie-break). Otherwise the rally winners and the grouping disagree.
  const [w, l] = winner === "A" ? [a, b] : [b, a];
  const done = gameWonAt(w, l, { tiebreak, golden });
  if (!done || worst < minDeficit || (!tiebreak && worst > 3)) return null;
  return { team: winner, deficit: worst, rallies: pts.slice(from) };
}

const highlights = {
  id: "highlights",
  title: "Highlights",
  description: "Automatic playlists: longest rallies, most hits, best points (length × winner confidence × variety), winners per player and comebacks (games won from 2+ points down).",
  compute(match) {
    const all = rallies(match).filter((r) => isNum(r.start_t) && isNum(r.end_t));
    const maxLen = Math.max(0, ...all.map(rallyShotCount));
    const byTime = (list) => [...list].sort((a, b) => a.start_t - b.start_t);
    const item = (r, note, score) => ({ rally_id: r.id, index: r.index ?? null, note, score: score ?? null, clip: rallyClip(r) });
    const playlist = (id, title, description, items, extra = {}) => ({
      id, title, description, items, rallyIds: items.map((i) => i.rally_id),
      clips: items.map((i) => i.clip).filter(Boolean), duration: items.reduce((s, i) => s + ((i.clip?.t1 ?? 0) - (i.clip?.t0 ?? 0)), 0), ...extra,
    });
    const lists = [];

    const longest = [...all].sort((a, b) => b.end_t - b.start_t - (a.end_t - a.start_t)).slice(0, TOP);
    lists.push(playlist("longest", "Longest rallies", `The ${TOP} longest rallies by duration.`,
      longest.map((r) => item(r, `${(r.end_t - r.start_t).toFixed(0)} s, ${rallyShotCount(r)} shots`, r.end_t - r.start_t))));

    const most = [...all].filter((r) => rallyShotCount(r) > 0).sort((a, b) => rallyShotCount(b) - rallyShotCount(a) || a.start_t - b.start_t).slice(0, TOP);
    lists.push(playlist("most-hits", "Most hits", `The ${TOP} rallies with the most shots.`, most.map((r) => item(r, `${rallyShotCount(r)} shots`, rallyShotCount(r)))));

    const scored = all.filter(decided).map((r) => ({ r, ...bestScore(r, maxLen) })).filter((x) => x.score > 0)
      .sort((a, b) => b.score - a.score).slice(0, TOP);
    lists.push(playlist("best", "Best points", "Long, varied rallies with a sure result: length × winner confidence × variety (hitters and shot types).",
      scored.map((x) => item(x.r, `${rallyShotCount(x.r)} shots · ${Math.round(x.conf * 100)}% sure · variety ${x.variety.toFixed(2)}`, x.score))));

    for (const pid of playerIds(match)) {
      const mine = byTime(all.filter((r) => r.end_reason === "winner" && r.last_hitter === pid));
      lists.push(playlist(`winners-${pid}`, "Winners", `Every rally ${pid} ended with a winner.`,
        mine.map((r) => { const x = [...(r.shots ?? [])].reverse().find((s) => s.player === pid); return item(r, x?.type && x.type !== "unknown" ? x.type : "winner"); }),
        { player: pid }));
    }

    const comebacks = [];
    for (const g of gamesOf(match)) {
      const golden = goldenForSet(match?.format, g.key.split("|")[0]);
      const c = comebackIn(g, 2, { golden });
      if (c) comebacks.push({ ...c, game: g.key });
    }
    const cbItems = comebacks.flatMap((c) => c.rallies.map((r, i) => item(r, i === 0 ? `${c.deficit} points down (game ${c.game.split("|")[1]}, set ${c.game.split("|")[0]})` : i === c.rallies.length - 1 ? "wins the game" : "", c.deficit)));
    lists.push(playlist("comebacks", "Comebacks", "Games won after trailing by 2 or more points: from the low point to the game-winning point.", cbItems,
      { games: comebacks.map((c) => ({ team: c.team, deficit: c.deficit, game: c.game, rallyIds: c.rallies.map((r) => r.id) })) }));

    return { playlists: lists, byId: Object.fromEntries(lists.map((l) => [l.id, l])) };
  },
};

export default highlights;
