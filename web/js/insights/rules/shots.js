// Shot rules from the shot-outcome chains: for one player's shot type against the rest of
// their rally shots, is the point won more or less often, do they err or hit winners more,
// and what do the opponents do with the reply?
import { name, typeName, pct, separated, clipsConfidence, COACHABLE_TYPES, TYPE_NOTE } from "../util.js";

/** For each player and coachable type: { pid, type, a: {k, n}, b: {k, n}, cell, rest } for one stat key. */
function contrasts(C, key, minN) {
  const out = [];
  for (const [pid, p] of Object.entries(C.players)) {
    const all = p.rally[key];
    for (const t of COACHABLE_TYPES) {
      const cell = p.types[t]?.[key];
      if (!cell || !(cell.den >= minN)) continue;
      const a = { k: cell.num, n: cell.den }, b = { k: all.num - cell.num, n: all.den - cell.den };
      if (!(b.n >= minN)) continue;
      out.push({ pid, type: t, a, b, cell, pa: a.k / a.n, pb: b.k / b.n, typeConf: p.types[t].typeConf.v ?? 0.5, nShots: p.types[t].n });
    }
  }
  return out;
}

const conf = (match, clips, typeConf) => clipsConfidence(match, clips) * (0.5 + 0.5 * typeConf);
const note = (typeConf) => (typeConf < 0.7 ? TYPE_NOTE : undefined);

const shotPoints = {
  id: "shot-points", category: "Shots", needs: ["chains"], minN: 12,
  title: "Points won after a shot type",
  evaluate({ chains: C }, match) {
    return contrasts(C, "pointWon", this.minN).filter((x) => separated(x.a, x.b)).map((x) => {
      const who = name(match, x.pid), strong = x.pa > x.pb;
      const clips = strong ? x.cell.clips : C.players[x.pid].types[x.type].pointLost.clips;
      return {
        polarity: strong ? "strength" : "weakness", players: [x.pid], key: `shot-points|${x.pid}|${x.type}`,
        headline: `After ${who}'s ${typeName(x.type, 2)}, their pair won ${x.a.k}/${x.a.n} points (${pct(x.pa)}), vs ${pct(x.pb)} after their other shots.`,
        detail: strong ? `A shot that sets up the point: keep using it.` : `Watch the points lost after this shot: is it the shot choice or the position it leaves?`,
        magnitude: Math.abs(x.pa - x.pb), confidence: conf(match, x.nShots.clips, x.typeConf), n: Math.min(x.a.n, x.b.n),
        evidence: { a: x.a, b: x.b }, clips, dataNote: note(x.typeConf),
      };
    });
  },
};

const shotErrors = {
  id: "shot-errors", category: "Errors", needs: ["chains"], minN: 12,
  title: "Error-prone shot",
  evaluate({ chains: C }, match) {
    return contrasts(C, "error", this.minN).filter((x) => x.pa > x.pb && x.a.k >= 3 && separated(x.a, x.b)).map((x) => ({
      polarity: "weakness", players: [x.pid], key: `shot-errors|${x.pid}|${x.type}`,
      headline: `${name(match, x.pid)} lost the point outright on ${x.a.k} of ${x.a.n} ${typeName(x.type, 2)} (${pct(x.pa)}), vs ${pct(x.pb)} of their other shots.`,
      detail: `Point-ending errors (net or out) with this shot. Safer height and margin first, pace second.`,
      magnitude: Math.min(1, (x.pa - x.pb) * 2.5), confidence: conf(match, x.cell.clips, x.typeConf), n: Math.min(x.a.n, x.b.n),
      evidence: { a: x.a, b: x.b }, clips: x.cell.clips, dataNote: note(x.typeConf),
    }));
  },
};

const shotWinners = {
  id: "shot-winners", category: "Shots", needs: ["chains"], minN: 12,
  title: "Winning shot",
  evaluate({ chains: C }, match) {
    return contrasts(C, "winner", this.minN).filter((x) => x.pa > x.pb && x.a.k >= 3 && separated(x.a, x.b)).map((x) => ({
      polarity: "strength", players: [x.pid], key: `shot-winners|${x.pid}|${x.type}`,
      headline: `${name(match, x.pid)} hit ${x.a.k} winners from ${x.a.n} ${typeName(x.type, 2)} (${pct(x.pa)}), vs ${pct(x.pb)} from their other shots.`,
      detail: `The point-finishing shot of their game.`,
      magnitude: Math.min(1, (x.pa - x.pb) * 2.5), confidence: conf(match, x.cell.clips, x.typeConf), n: Math.min(x.a.n, x.b.n),
      evidence: { a: x.a, b: x.b }, clips: x.cell.clips, dataNote: note(x.typeConf),
    }));
  },
};

const replies = {
  id: "shot-replies", category: "Shots", needs: ["chains"], minN: 12,
  title: "What the opponents do with the reply",
  evaluate({ chains: C }, match) {
    const out = [];
    for (const x of contrasts(C, "oppError", this.minN)) {
      if (!(x.pa > x.pb && x.a.k >= 3 && separated(x.a, x.b))) continue;
      out.push({ polarity: "strength", players: [x.pid], key: `shot-replies|${x.pid}|${x.type}|err`,
        headline: `${name(match, x.pid)}'s ${typeName(x.type, 2)} drew an error on the reply ${x.a.k}/${x.a.n} times (${pct(x.pa)}), vs ${pct(x.pb)} for their other shots.`,
        detail: `A shot that puts the opponents under pressure.`,
        magnitude: Math.min(1, (x.pa - x.pb) * 2.5), confidence: conf(match, x.cell.clips, x.typeConf), n: Math.min(x.a.n, x.b.n),
        evidence: { a: x.a, b: x.b }, clips: x.cell.clips, dataNote: note(x.typeConf) });
    }
    for (const x of contrasts(C, "oppWinner", this.minN)) {
      if (!(x.pa > x.pb && x.a.k >= 3 && separated(x.a, x.b))) continue;
      out.push({ polarity: "weakness", players: [x.pid], key: `shot-replies|${x.pid}|${x.type}|win`,
        headline: `The opponents hit a winner straight off ${x.a.k} of ${name(match, x.pid)}'s ${x.a.n} ${typeName(x.type, 2)} (${pct(x.pa)}), vs ${pct(x.pb)} of their other shots.`,
        detail: `This shot is being punished: too short, too high, or too central?`,
        magnitude: Math.min(1, (x.pa - x.pb) * 2.5), confidence: conf(match, x.cell.clips, x.typeConf), n: Math.min(x.a.n, x.b.n),
        evidence: { a: x.a, b: x.b }, clips: x.cell.clips, dataNote: note(x.typeConf) });
    }
    return out;
  },
};

export default [shotPoints, shotErrors, shotWinners, replies];
