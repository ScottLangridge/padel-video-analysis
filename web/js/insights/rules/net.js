// Net play after lobs: does the lobber follow the lob in, and does the pair take the net?
import { ZONES } from "../../config.js";
import { kn, frac, pct, name, pairName, excludes, isNum, TYPE_NOTE } from "../util.js";

const NET_MAX = ZONES.find((z) => z.id === "net")?.max ?? 4.5;

const lobFollow = {
  id: "lob-follow", category: "Net play", needs: ["net-gaining"], minN: 10,
  title: "Following the lob to the net",
  evaluate({ "net-gaining": N }, match) {
    if (!N.available) return [{ note: "Net-gaining: no player tracks, so lob follow-up findings are skipped." }];
    const out = [];
    for (const [pid, p] of Object.entries(N.players)) {
      const st = p.followed;
      if (!(st.den >= this.minN) || st.v === null) continue;
      const pairs = Object.values(N.pairs).filter((x) => x.players.includes(pid) && x.netWon.den > 0);
      const pairText = pairs.map((x) => `${pairName(match, x.players)} got both players up after ${frac(x.netWon.num, x.netWon.den)} of their lobs`).join("; ");
      const typeShare = isNum(p.typeConf.v) ? p.typeConf.v : 0.7;
      const base = {
        players: [pid], n: st.den, evidence: { a: kn(st), p0: 0.5 }, magnitude: Math.abs(st.v - 0.5) * 1.2,
        confidence: 0.85 * (0.5 + 0.5 * typeShare), dataNote: typeShare < 0.7 ? TYPE_NOTE : undefined,
      };
      if (st.v < 0.35) {
        out.push({ ...base, polarity: "weakness",
          headline: `After lobbing, ${name(match, pid)} followed the ball up to the net only ${st.num} of ${st.den} times (${pct(st.v)}).`,
          detail: `Moving within ${NET_MAX} m of the net in the ${N.window} s after the lob. The lob pushes the opponents back: that is the moment to take the net. ${pairText}.`,
          clips: p.notFollowed.clips });
      } else if (st.v > 0.6) {
        out.push({ ...base, polarity: "strength",
          headline: `${name(match, pid)} followed ${pct(st.v)} of their lobs up to the net (${st.num}/${st.den}).`,
          detail: `Within ${N.window} s of the lob. ${pairText}.`, clips: st.clips });
      }
    }
    return out;
  },
};

export default [lobFollow];
