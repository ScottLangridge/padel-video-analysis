// Deterministic padel score tally: recompute rally.score_before from the rally winners, so a
// corrected winner reaches the scoreboard, momentum, pressure points and Insights.
// Port: pipeline/score.py (same algorithm, same outputs; tests/model/score.mjs checks parity).
// docs/SCHEMA.md §5 "Recomputed score" has the rules; summary:
//
// * Rules: a game goes to 4 points, by 2 (advantage) or with a deciding point at 40-40 (golden
//   point, per set: format.golden_point_by_set); a tie-break at 6-6, first to 7 by 2; a set is
//   won at 6 by 2 or 7-5 / 7-6. Points are stored like pipeline/score_model.py: deuce is 3-3,
//   advantage 4-3, a tie-break past 10-10 is shifted down by 4 (parity and server phase kept).
// * The pipeline's score (fuse) is the reference. Its games (runs of rallies with the same
//   games count; a new game is a server change) are kept as fixed boundaries: the tally
//   recounts the points inside each game, so a corrected point never shifts the game
//   boundaries of the rest of the set. When the corrected points do not finish a game that
//   fuse finished, the game goes to the pair ahead on points, else to fuse's game winner; when
//   they finish it early, the rest of fuse's game is played as a new game that only counts if
//   it is finished too. Both cases are marked `reconciled` (the score is then less sure).
// * Phantom points: fuse inserts points nobody saw (flag suspected_missing_point_before). They
//   show as jumps between fuse's consecutive scores; the plan replays them (the shortest winner
//   sequence, A before B, as score_model.final_games does) so the tally keeps them. A jump no
//   sequence of <= 3 points explains re-anchors the tally to fuse's score at that rally.
// * The winner the tally counts: a manual winner_team (null = not a point); else the winner on
//   fuse's score path (ext.score.map_winner; ext.score.map_not_a_point / no winner = not a
//   point), which can differ from winner_team where the posterior is near 0.5; else winner_team.
// Without manual changes the tally reproduces fuse's score_before exactly (tests).

export const DONE = "DONE";
const TEAMS = ["A", "B"];
const POINT_NAMES = ["0", "15", "30", "40"];
const POINT_VALUES = { 0: 0, 15: 1, 30: 2, 40: 3 };
const isTeam = (t) => t === "A" || t === "B";
const other = (t) => (t === "A" ? "B" : t === "B" ? "A" : null);
/** Confidence of a recomputed score in a game with a manual winner (unless reconciled). */
export const MANUAL_GAME_CONFIDENCE = 0.9;
/** Upper bound of the confidence of a reconciled game (shown with a "?"). */
export const RECONCILED_CONFIDENCE = 0.4;
const MAX_PHANTOMS = 3;

/** Golden point in set `setNo` (1-based)? format.golden_point_by_set, then format.golden_point. */
export function goldenForSet(format, setNo) {
  const by = format?.golden_point_by_set ?? format?.ext?.golden_point_by_set;
  const v = by?.[String(setNo)];
  return typeof v === "boolean" ? v : !!format?.golden_point;
}

const tiebreak = (s) => s !== DONE && s[0] === 6 && s[1] === 6;
const sameState = (a, b) => a === b || (a !== DONE && b !== DONE && a.every((x, i) => x === b[i]));

/** The state after point w ("A" | "B") from state s = [gA, gB, pA, pB]; DONE when the set ends. */
export function point(s, w, golden) {
  let [gA, gB, pA, pB] = s;
  if (w === "A") pA++; else pB++;
  if (tiebreak(s)) {
    if (Math.max(pA, pB) >= 7 && Math.abs(pA - pB) >= 2) return DONE;
    if (pA >= 10 && pB >= 10) { pA -= 4; pB -= 4; }
    return [gA, gB, pA, pB];
  }
  const hi = Math.max(pA, pB), lo = Math.min(pA, pB);
  if (!(hi >= 4 && (hi - lo >= 2 || golden))) {
    if (pA >= 3 && pB >= 3) { const a = 3 + (pA > pB), b = 3 + (pB > pA); pA = a; pB = b; }
    return [gA, gB, pA, pB];
  }
  if (pA > pB) gA++; else gB++;
  return setOver([gA, gB]) ? DONE : [gA, gB, 0, 0];
}

const setOver = ([a, b]) => { const hi = Math.max(a, b), lo = Math.min(a, b); return (hi >= 6 && hi - lo >= 2) || hi === 7; };
const addGame = ([a, b], w) => (w === "A" ? [a + 1, b] : [a, b + 1]);

/** Games of the set after point w from s (a set-winning point included). */
export function gamesAfter(s, w, golden) {
  const s2 = point(s, w, golden);
  if (s2 !== DONE) return [s2[0], s2[1]];
  return addGame([s[0], s[1]], w);
}

/** Index into the service order of the server of the next point (score_model.server_index). */
export function serverIndex(s) {
  const g = s[0] + s[1];
  return tiebreak(s) ? (g + Math.floor((s[2] + s[3] + 1) / 2)) % 4 : g % 4;
}

/** Points label: ["30", "15"], ["AD", "40"], or tie-break integers. */
export function label(s) {
  const [, , pA, pB] = s;
  if (tiebreak(s)) return [pA, pB];
  if (pA >= 3 && pB >= 3) return pA > pB ? ["AD", "40"] : pB > pA ? ["40", "AD"] : ["40", "40"];
  return [POINT_NAMES[pA], POINT_NAMES[pB]];
}

/** score_before -> state, or null when it cannot be read. */
export function parseScore(sb) {
  const g = sb?.games, p = sb?.points;
  if (!Array.isArray(g) || g.length !== 2 || !Array.isArray(p) || p.length !== 2) return null;
  if (!g.every((x) => Number.isInteger(x) && x >= 0)) return null;
  if (g[0] === 6 && g[1] === 6) return p.every((x) => Number.isInteger(x) && x >= 0) ? [6, 6, p[0], p[1]] : null;
  const [a, b] = p.map(String);
  if (a === "AD" || b === "AD") return a === "AD" && b === "40" ? [g[0], g[1], 4, 3] : b === "AD" && a === "40" ? [g[0], g[1], 3, 4] : null;
  const va = POINT_VALUES[a], vb = POINT_VALUES[b];
  return va === undefined || vb === undefined ? null : [g[0], g[1], va, vb];
}

/** Winner sequences of length k, A before B (itertools.product("AB", repeat=k) order). */
function* sequences(k) {
  for (let n = 0; n < 1 << k; n++) {
    const seq = [];
    for (let i = k - 1; i >= 0; i--) seq.push((n >> i) & 1 ? "B" : "A");
    yield seq;
  }
}

/** The shortest winner sequence (<= MAX_PHANTOMS points) leading from state `from` to `to`. */
export function phantomPoints(from, to, golden) {
  for (let k = 1; k <= MAX_PHANTOMS; k++) {
    for (const seq of sequences(k)) {
      let cur = from;
      for (const w of seq) { if (cur === DONE) break; cur = point(cur, w, golden); }
      if (sameState(cur, to)) return seq;
    }
  }
  return null;
}

/** The shortest winner sequence (0..MAX_PHANTOMS points) after which the set's games are `games`. */
function phantomsToGames(from, games, golden) {
  if (from[0] === games[0] && from[1] === games[1]) return [];
  for (let k = 1; k <= MAX_PHANTOMS; k++) {
    for (const seq of sequences(k)) {
      let cur = from, g = null;
      for (const w of seq) { if (cur === DONE) { g = null; break; } g = gamesAfter(cur, w, golden); cur = point(cur, w, golden); }
      if (g && g[0] === games[0] && g[1] === games[1]) return seq;
    }
  }
  return null;
}

/** The winner the pipeline's score path counted for a rally: "A" | "B" | "skip" (not a point). */
export function pipelineAct(r) {
  const s = r?.ext?.score;
  if (s && typeof s === "object" && "map_winner" in s) return isTeam(s.map_winner) && !s.map_not_a_point ? s.map_winner : "skip";
  return isTeam(r?.winner_team) ? r.winner_team : "skip";
}

const isManualWinner = (r) => r?.prov?.winner_team?.source === "manual";

/** The winner the tally counts for a rally: manual winner_team, else the pipeline's act. */
export function tallyAct(r, pipelineActOf = null) {
  if (isManualWinner(r)) return isTeam(r.winner_team) ? r.winner_team : "skip";
  if (pipelineActOf) return pipelineActOf;
  return isTeam(r?.winner_team) ? r.winner_team : "skip";
}

/**
 * The pipeline's score as a plan: per set, fuse's games as segments of points (rallies and
 * phantom points, plus re-anchors), each with whether fuse finished it and who won it.
 * items: [{ id, score_before, act, serving_team?, set? }] in pipeline order (set: 0-based,
 * default score_before.sets.length, else the previous rally's). setFinals: fuse's final games
 * per set (ext.fuse.score.sets[].games), used for points missed after a set's last rally.
 */
export function buildPlan(items, { format = null, setFinals = [] } = {}) {
  const groups = [];
  let prev = 0;
  for (const it of items) {
    const k = Number.isInteger(it.set) ? it.set : Array.isArray(it.score_before?.sets) ? it.score_before.sets.length : prev;
    prev = k;
    if (!groups.length || groups[groups.length - 1].set !== k) groups.push({ set: k, items: [] });
    groups[groups.length - 1].items.push(it);
  }
  const finals = new Map();
  for (const it of items) {
    (it.score_before?.sets ?? []).forEach((g, i) => { if (!finals.has(i) && Array.isArray(g)) finals.set(i, [g[0], g[1]]); });
  }
  (setFinals ?? []).forEach((g, i) => { if (!finals.has(i) && Array.isArray(g)) finals.set(i, [g[0], g[1]]); });
  return groups.map((g) => planSet(g, goldenForSet(format, g.set + 1), finals.get(g.set) ?? null));
}

function planSet({ set, items }, golden, final) {
  const segments = [];
  const fresh = () => ({ points: [], closed: false, winner: null });
  let seg = fresh(), F = [0, 0, 0, 0], firstTeam = null;
  const advance = (w) => {
    const F2 = point(F, w, golden);
    const ended = F2 === DONE || F2[0] !== F[0] || F2[1] !== F[1];
    F = F2;
    if (ended) { seg.closed = true; seg.winner = w; segments.push(seg); seg = fresh(); }
  };
  for (const it of items) {
    const T = parseScore(it.score_before);
    if (T && firstTeam === null && isTeam(it.score_before.serving_team)) {
      firstTeam = serverIndex(T) % 2 === 0 ? it.score_before.serving_team : other(it.score_before.serving_team);
    }
    if (T && !sameState(F, T)) {
      const seq = F === DONE ? null : phantomPoints(F, T, golden);
      if (seq) for (const w of seq) { seg.points.push({ phantom: w }); advance(w); }
      else {
        if (F === DONE || F[0] !== T[0] || F[1] !== T[1]) { if (seg.points.length) segments.push(seg); seg = fresh(); }
        seg.points.push({ anchor: [...T] });
        F = [...T];
      }
    }
    seg.points.push({ rally: it.id });
    if (F !== DONE && isTeam(it.act)) advance(it.act);
  }
  if (final && F !== DONE) {
    const seq = phantomsToGames(F, final, golden);
    if (seq) for (const w of seq) { seg.points.push({ phantom: w }); advance(w); }
  }
  if (seg.points.length) segments.push(seg);
  if (firstTeam === null && isTeam(items[0]?.serving_team)) firstTeam = items[0].serving_team;
  return { set, golden, firstTeam, segments };
}

function scoreOf(s, completed, firstTeam) {
  const team = firstTeam ? (serverIndex(s) % 2 === 0 ? firstTeam : other(firstTeam)) : null;
  return { sets: completed.map((g) => [...g]), games: [s[0], s[1]], points: label(s), serving_team: team };
}

/**
 * Tally the rallies over a plan. rallies: [{ id, act }] in their current order (act: "A" | "B" |
 * "skip"); plan rallies missing from it were deleted, rallies not in the plan were added (they
 * join the game of the rally before them). Returns { rallies: Map id -> { set, game,
 * score_before, score_after, reconciled, reanchored }, sets: [{ set, games, finished }] }.
 */
export function tally(plan, rallies) {
  const acts = new Map(rallies.map((r) => [r.id, r.act]));
  const planned = new Set();
  for (const ps of plan) for (const seg of ps.segments) for (const p of seg.points) if (p.rally) planned.add(p.rally);
  const extras = new Map();
  let last = "^";
  for (const r of rallies) {
    if (planned.has(r.id)) last = r.id;
    else { if (!extras.has(last)) extras.set(last, []); extras.get(last).push(r.id); }
  }
  const expand = (points, first) => {
    const out = first ? (extras.get("^") ?? []).map((id) => ({ rally: id })) : [];
    for (const p of points) {
      if (!p.rally) { out.push(p); continue; }
      if (acts.has(p.rally)) out.push(p);
      for (const id of extras.get(p.rally) ?? []) out.push({ rally: id });
    }
    return out;
  };
  const res = new Map(), sets = [], completed = [];
  if (!plan.length && rallies.length) {           // no pipeline rallies at all: one set
    plan = [{ set: 0, golden: false, firstTeam: null, segments: [{ points: [], closed: false, winner: null }] }];
  }
  plan.forEach((ps, si) => {
    const { golden, firstTeam } = ps;
    let G = [0, 0], done = false, final = null;
    ps.segments.forEach((seg, gi) => {
      const game = `${ps.set}:${gi}`;
      let s = done ? DONE : [G[0], G[1], 0, 0], won = 0, reanchored = false;
      const ids = [];
      for (const p of expand(seg.points, si === 0 && gi === 0)) {
        if (p.anchor) {
          if (!done) { s = [...p.anchor]; G = [s[0], s[1]]; reanchored = true; }
          continue;
        }
        const w = p.phantom ?? acts.get(p.rally);
        const before = s;
        if (!done && isTeam(w)) {
          const s2 = point(s, w, golden);
          if (s2 === DONE) { final = gamesAfter(s, w, golden); done = true; won++; }
          else if (s2[0] !== s[0] || s2[1] !== s[1]) { won++; G = [s2[0], s2[1]]; }
          s = s2;
        }
        if (p.rally) {
          ids.push(p.rally);
          const after = s === DONE ? { sets: [...completed, final].map((g) => [...g]), games: [0, 0], points: ["0", "0"], serving_team: null }
            : scoreOf(s, completed, firstTeam);
          res.set(p.rally, { set: ps.set, game, score_before: before === DONE ? null : scoreOf(before, completed, firstTeam),
                             score_after: before === DONE ? null : after, reconciled: false, reanchored });
        }
      }
      let reconciled = false;
      if (!done) {
        if (seg.closed && won === 0) {
          // fuse finished this game but the counted points do not: the pair ahead, else fuse's winner
          reconciled = true;
          const w = s[2] > s[3] ? "A" : s[3] > s[2] ? "B" : seg.winner;
          if (isTeam(w)) {
            const g2 = addGame(G, w);
            if (setOver(g2)) { done = true; final = g2; } else G = g2;
          }
        } else if (won > 1 || (won === 1 && s[2] + s[3] > 0)) reconciled = true;   // finished early
      }
      for (const id of ids) { const x = res.get(id); x.reconciled = reconciled; x.reanchored = reanchored; }
    });
    const fin = done ? final : G;
    sets.push({ set: ps.set, games: [...fin], finished: done });
    completed.push([...fin]);
  });
  return { rallies: res, sets };
}

// ---------------------------------------------------------------------------
// Padel-rule predicates for the analyses (JS-only, not in score.py: Python never needs them).
// They read a score as stored in score_before, so they are lenient with malformed input
// (false, never a throw). On whole-number games setFinished agrees with the tally's setOver.
// ---------------------------------------------------------------------------
const POINT_RANK = { 0: 0, 15: 1, 30: 2, 40: 3, AD: 4 };

/** Is p a game-point label of score_before.points ("0", "15", "30", "40", "AD", or the numbers)? */
export const isPointLabel = (p) => POINT_RANK[String(p)] !== undefined;

/**
 * Does winning the next point win the game for w ("A" | "B")? points = score_before.points:
 * labels ("0".."40", "AD") or tie-break integers (first to 7, by 2). golden: deciding point at 40-40.
 */
export function winsGameOn(points, w, golden) {
  if (!Array.isArray(points) || points.length !== 2 || !isTeam(w)) return false;
  const i = w === "A" ? 0 : 1, me = points[i], them = points[1 - i];
  if (typeof me === "number" && typeof them === "number") return me + 1 >= 7 && me + 1 - them >= 2;
  const a = POINT_RANK[String(me)], b = POINT_RANK[String(them)];
  if (a === undefined || b === undefined) return false;
  return a === 4 || (a === 3 && b < 3) || (!!golden && a === 3 && b === 3);
}

/** Is a game over when its winner has won `w` points and the loser `l` (tie-break: first to 7 by 2)? */
export const gameWonAt = (w, l, { tiebreak = false, golden = false } = {}) =>
  (tiebreak ? w >= 7 && w - l >= 2 : (w >= 4 && w - l >= 2) || (golden && w === 4 && l === 3));

/** Is a set with games [a, b] finished (6 by 2, or 7)? */
export const setFinished = ([a, b]) => (a >= 6 || b >= 6) && (Math.abs(a - b) >= 2 || a === 7 || b === 7);

/** Is [a, b] a possible final set score (6-x by 2, 7-5, 7-6)? */
export const validSetScore = ([a, b]) => {
  const [hi, lo] = a >= b ? [a, b] : [b, a];
  return (hi === 6 && lo <= 4) || (hi === 7 && (lo === 5 || lo === 6));
};

/** A rally of the scored match: no `phase`, or phase "match" (SCHEMA.md §3.3). Practice and
 *  warm-up rallies are never tallied and keep their score_before. Same as score.py is_scored. */
export const isScored = (r) => r?.phase == null || r.phase === "match";

/** The pipeline's score inputs, taken from the (scored) rallies before any override is applied. */
export function pipelineSnapshot(m) {
  return {
    rallies: (m.rallies ?? []).filter(isScored).map((r) => ({
      id: r.id, score_before: r.score_before ? structuredClone(r.score_before) : null,
      prov: r.prov?.score_before ? structuredClone(r.prov.score_before) : null,
      act: pipelineAct(r), serving_team: r.serving_team ?? null,
    })),
    setFinals: (m.ext?.fuse?.score?.sets ?? []).map((s) => (Array.isArray(s?.games) ? [...s.games] : null)),
  };
}

/** Do the corrections change what the tally counts? (a manual winner, an added or deleted rally) */
export function needsRescore(m, snap) {
  const rs = (m.rallies ?? []).filter(isScored);
  if (rs.some(isManualWinner)) return true;
  const ids = new Set((snap?.rallies ?? []).map((r) => r.id));
  return rs.length !== ids.size || rs.some((r) => !ids.has(r.id));
}

const sameScore = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
// Private copy of analyses/common/num.js isNum: the core modules never import the analyses.
const isNum = (x) => typeof x === "number" && Number.isFinite(x);

/**
 * Recompute rally.score_before in place after corrections (docs/SCHEMA.md §5 "Recomputed
 * score"). Without manual winners or added / deleted rallies the pipeline's values are put
 * back (so it can run after every correction). prov.score_before of a rally whose score
 * changed, or whose game has a manual winner, becomes { source: "recomputed", confidence }:
 * reconciled game -> min(pipeline, 0.4); game with a manual winner -> max(pipeline, 0.9);
 * otherwise the pipeline's confidence. Returns the tally, or null when nothing was recomputed.
 */
export function rescore(m, snap) {
  if (!snap) return null;
  const pipe = new Map(snap.rallies.map((r) => [r.id, r]));
  const scored = (m.rallies ?? []).filter(isScored);
  if (!needsRescore(m, snap)) {
    for (const r of scored) {
      const p = pipe.get(r.id);
      if (!p || r.prov?.score_before?.source !== "recomputed") continue;
      r.score_before = p.score_before ? structuredClone(p.score_before) : null;
      r.prov = { ...r.prov };
      if (p.prov) r.prov.score_before = structuredClone(p.prov); else delete r.prov.score_before;
    }
    return null;
  }
  snap.plan ??= buildPlan(snap.rallies, { format: m.format, setFinals: snap.setFinals });
  const result = tally(snap.plan, scored.map((r) => ({ id: r.id, act: tallyAct(r, pipe.get(r.id)?.act) })));
  const manualGames = new Set();
  for (const r of scored) if (isManualWinner(r) && result.rallies.has(r.id)) manualGames.add(result.rallies.get(r.id).game);
  for (const r of scored) {
    if (r.prov?.score_before?.source === "manual") continue;          // a hand-set score wins
    const x = result.rallies.get(r.id), p = pipe.get(r.id);
    const sb = x?.score_before ?? null;
    const pConf = isNum(p?.prov?.confidence) ? p.prov.confidence : null;
    const manualGame = x && manualGames.has(x.game);
    r.prov = { ...(r.prov ?? {}) };
    if (p && !manualGame && !x?.reconciled && sameScore(sb, p.score_before)) {
      r.score_before = p.score_before ? structuredClone(p.score_before) : null;
      if (p.prov) r.prov.score_before = structuredClone(p.prov); else delete r.prov.score_before;
      continue;
    }
    r.score_before = sb;
    const conf = x?.reconciled ? Math.min(pConf ?? RECONCILED_CONFIDENCE, RECONCILED_CONFIDENCE)
      : manualGame ? Math.max(pConf ?? 0, MANUAL_GAME_CONFIDENCE) : pConf;
    r.prov.score_before = {
      source: "recomputed", confidence: conf,
      note: x?.reconciled ? "recomputed from the corrected winners; the game was reconciled with the pipeline's game boundaries"
        : "recomputed from the corrected winners (padel scoring over the pipeline's games)",
    };
  }
  return result;
}
