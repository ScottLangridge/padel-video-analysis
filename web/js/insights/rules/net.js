// Net play after lobs: does the lobber follow the lob in? Each player against the other
// lobbers (Fisher), plus one descriptive match-level observation of how often anyone did.
import { frac, pct, name, pairName, vsOthers, isNum, TYPE_NOTE } from "../util.js";
import { kn, rate } from "../../analyses/common/stats.js";

const lobFollow = {
  id: "lob-follow", category: "Net play", needs: ["net-gaining"],
  title: "Following the lob in",
  evaluate({ "net-gaining": N }, match, cfg) {
    if (!N.available) return [{ note: "Net-gaining: no player tracks, so lob follow-up findings are skipped." }];
    const out = [];
    const what = `moved ${N.advance} m or more toward the net within ${N.window} s`;
    for (const x of vsOthers(Object.fromEntries(Object.entries(N.players).map(([p, v]) => [p, v.followed])))) {
      if (!(x.a.n >= cfg.minN && x.b.n >= cfg.minN)) continue;
      const p = N.players[x.pid];
      const typeShare = isNum(p.typeConf.v) ? p.typeConf.v : 0.7;
      const more = rate(x.a) > rate(x.b);
      out.push({
        polarity: more ? "strength" : "weakness", players: [x.pid],
        headline: `After lobbing, ${name(match, x.pid)} ${what} ${frac(x.a.k, x.a.n)} times, vs ${pct(rate(x.b))} for the other players.`,
        detail: `Lobs whose rally lasted the whole ${N.window} s, hit from outside the net zone. The lob pushes the opponents back: that is the moment to move up. Clips: ${more ? "the lobs followed in" : "the lobs not followed"}.`,
        magnitude: Math.min(1, Math.abs(rate(x.a) - rate(x.b)) * 1.5), confidence: 0.85 * (0.5 + 0.5 * typeShare),
        n: Math.min(x.a.n, x.b.n), evidence: { a: x.a, b: x.b },
        clips: more ? p.followed.clips : p.notFollowed.clips, dataNote: typeShare < 0.7 ? TYPE_NOTE : undefined,
      });
    }
    return out;
  },
};

const lobFollowMatch = {
  id: "lob-follow-match", category: "Net play", needs: ["net-gaining"],
  title: "Following the lob in (whole match)",
  evaluate({ "net-gaining": N }, match, cfg) {
    if (!N.available) return [];
    const all = kn(N.all.followed);
    if (!(all.n >= cfg.minN)) return [];
    const pairs = Object.values(N.pairs).filter((x) => x.netWon.den > 0)
      .map((x) => `${pairName(match, x.players)}: both players up after ${frac(x.netWon.num, x.netWon.den)} lobs`).join("; ");
    return [{
      polarity: "info", players: [], key: "lob-follow-match", evidence: { descriptive: true },
      headline: `Across the match the lobber moved ${N.advance} m or more toward the net after ${frac(all.k, all.n)} lobs (within ${N.window} s).`,
      detail: `Descriptive: how often the lobbing side moved up after a lob, for every player together. ${pairs ? `${pairs}.` : ""} Clips: lobs not followed in.`,
      magnitude: Math.max(0.01, 1 - rate(all)), confidence: 0.8, n: all.n, clips: N.all.notFollowed.clips,
    }];
  },
};

export default [lobFollow, lobFollowMatch];
