// Per-match caches of the analyses, with one way to forget them.
//
//   const cache = matchCache();   // module level
//   cache.of(match)                // Map for this match object, created on first use
//   forgetMatch(match)             // drop the entries of every matchCache for this match
//
// analyses/index.js invalidate(match) calls forgetMatch on the match and each of its line-up
// slices after the match changed in place (a corrected result). Users besides the analyses: the
// Shot Explorer records (views/shotdata.js) and the Insights report (insights/engine.js).
// Exempt on purpose: lineups.js (the line-ups and slices of a match; a correction never changes
// rally.teams or the set of rallies, and keeping the slice objects keeps every slice key stable)
// and its per-rally line-up memo (checked against the rally's teams and the players on every read).
const registry = [];

/** A cache with one Map per match object (WeakMap: dropped with the match), cleared by forgetMatch. */
export function matchCache() {
  const byMatch = new WeakMap();
  const c = {
    of(match) {
      let m = byMatch.get(match);
      if (!m) byMatch.set(match, (m = new Map()));
      return m;
    },
    peek: (match) => byMatch.get(match),
    forget(match) { if (match && typeof match === "object") byMatch.delete(match); },
  };
  registry.push(c);
  return c;
}

/** Drop the entries of every matchCache for this match object. */
export function forgetMatch(match) {
  for (const c of registry) c.forget(match);
}
