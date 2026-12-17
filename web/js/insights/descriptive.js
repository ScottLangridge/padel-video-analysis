// Descriptive player profile: a player's rates next to the match average, with their sample.
// Not a test and not a strength / weakness: the Player card shows it, clearly labelled, when
// the tested findings (engine.js) have nothing personal to say about the player.
//
//   describePlayer(cmp, pid, { minN, top }) -> [{ id, label, group, better, v, num, den, avg, diff, clips }]
//   cmp = run(match, "comparison"). Only rate rows (fmt "pct") with a direction and at least
//   minN in the player's denominator; avg = all players pooled (sum num / sum den); sorted by
//   the size of the difference, at most `top`.
const isNum = (x) => typeof x === "number" && Number.isFinite(x);

export const DESCRIPTIVE = { minN: 15, top: 6 };

export function describePlayer(cmp, pid, { minN = DESCRIPTIVE.minN, top = DESCRIPTIVE.top } = {}) {
  const out = [];
  for (const row of cmp?.rows ?? []) {
    if (row.fmt !== "pct" || !row.better) continue;
    const st = row.players?.[pid];
    if (!st || !isNum(st.v) || !isNum(st.den) || st.den < minN) continue;
    const all = Object.values(row.players).filter((x) => isNum(x?.num) && isNum(x?.den) && x.den > 0);
    const den = all.reduce((a, x) => a + x.den, 0), num = all.reduce((a, x) => a + x.num, 0);
    if (!den || all.length < 2) continue;
    const avg = num / den;
    out.push({ id: row.id, label: row.label, group: row.group, better: row.better, v: st.v, num: st.num, den: st.den,
      avg, diff: st.v - avg, clips: st.clips ?? [] });
  }
  return out.sort((a, b) => Math.abs(b.diff) - Math.abs(a.diff)).slice(0, top);
}
