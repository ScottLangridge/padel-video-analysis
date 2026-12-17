// Error rules: where errors come from (court zone), what kind they are (net / long) and
// the winners-to-errors balance against the other players.
import { ZONES } from "../../config.js";
import { nameOrId, pct, frac, clipsConfidence, CLIP_BLEND, blendConfidence, bothBig, versus } from "../util.js";
import { rate } from "../../analyses/common/stats.js";

const ZONE_TEXT = (() => {
  const out = {};
  let lo = 0;
  for (const z of ZONES) {
    const range = Number.isFinite(z.max) ? `${lo}–${z.max} m from the net` : `${lo}+ m from the net`;
    out[z.id] = z.id === "net" ? `at the net (${range})` : z.id === "back" ? `the back of the court (${range})` : `no-man's land (${range})`;
    lo = z.max;
  }
  return out;
})();

const errorZone = {
  id: "error-zone", category: "Errors", needs: ["error-map"],
  title: "Where the errors come from",
  evaluate({ "error-map": E }, match, cfg) {
    const out = [];
    for (const [pid, p] of Object.entries(E.players)) {
      const zones = Object.entries(p.byZone).filter(([, z]) => z.shots.v >= cfg.minN);
      if (zones.length < 2) continue;
      zones.sort((a, b) => (b[1].rate.v ?? 0) - (a[1].rate.v ?? 0));
      const [zid, z] = zones[0];
      const rest = zones.slice(1).reduce((acc, [, q]) => ({ k: acc.k + q.errors.v, n: acc.n + q.shots.v }), { k: 0, n: 0 });
      const a = { k: z.errors.v, n: z.shots.v };
      if (a.k < cfg.minK || !(rest.n >= cfg.minN)) continue;
      out.push({
        polarity: "weakness", players: [pid],
        headline: `${nameOrId(match, pid)} made a point-ending error on ${frac(a.k, a.n)} shots from ${ZONE_TEXT[zid] ?? zid}, vs ${pct(rest.k / rest.n)} from elsewhere.`,
        detail: `Contact position of the shot (the hitter's feet). Clips: those errors.`,
        magnitude: Math.min(1, (a.k / a.n - rest.k / rest.n) * 2.5), confidence: blendConfidence(CLIP_BLEND.zone, clipsConfidence(match, z.errors.clips)),
        ...versus(a, rest), clips: z.errors.clips,
      });
    }
    return out;
  },
};

const KIND_TEXT = { net: "went into the net", out_back: "went long (out the back)" };
const errorKind = {
  id: "error-kind", category: "Errors", needs: ["error-map"],
  title: "Kind of error",
  evaluate({ "error-map": E }, match, cfg) {
    const out = [];
    const players = Object.entries(E.players);
    for (const kind of Object.keys(KIND_TEXT)) {
      for (const [pid, p] of players) {
        const a = { k: p.byKind[kind].v, n: p.errors.v };
        const b = players.filter(([q]) => q !== pid).reduce((acc, [, q]) => ({ k: acc.k + q.byKind[kind].v, n: acc.n + q.errors.v }), { k: 0, n: 0 });
        if (!bothBig(a, b, cfg.minN) || rate(a) <= rate(b)) continue;
        out.push({
          polarity: "weakness", players: [pid], key: `error-kind|${pid}|${kind}`,
          headline: `${a.k} of ${nameOrId(match, pid)}'s ${a.n} errors (${pct(a.k / a.n)}) ${KIND_TEXT[kind]}, vs ${pct(b.k / b.n)} for the other players.`,
          detail: kind === "net" ? "More height over the net: in padel the glass forgives a deep ball, the net never does." : "Less pace or more spin: let the ball die before the back glass.",
          magnitude: Math.min(1, (a.k / a.n - b.k / b.n) * 2), confidence: blendConfidence(CLIP_BLEND.errors, clipsConfidence(match, p.byKind[kind].clips)),
          ...versus(a, b), clips: p.byKind[kind].clips,
        });
      }
    }
    return out;
  },
};

const balance = {
  id: "winner-error-balance", category: "Errors", needs: ["outcomes"],
  title: "Winners against errors",
  evaluate({ outcomes: O }, match, cfg) {
    const out = [];
    const players = Object.entries(O.players);
    for (const [pid, p] of players) {
      if (!Number.isFinite(p.winners.v) || !Number.isFinite(p.errors.v)) continue;
      const a = { k: p.winners.v, n: p.winners.v + p.errors.v };
      const others = players.filter(([q, x]) => q !== pid && Number.isFinite(x.winners.v) && Number.isFinite(x.errors.v));
      const b = others.reduce((acc, [, q]) => ({ k: acc.k + q.winners.v, n: acc.n + q.winners.v + q.errors.v }), { k: 0, n: 0 });
      if (!bothBig(a, b, cfg.minN)) continue;
      const good = a.k / a.n > b.k / b.n;
      const W = (b.k / others.length).toFixed(0), Er = ((b.n - b.k) / others.length).toFixed(0);
      out.push({
        polarity: good ? "strength" : "weakness", players: [pid],
        headline: `${nameOrId(match, pid)} hit ${p.winners.v} winners for ${p.errors.v} errors; the other players averaged ${W} winners for ${Er} errors.`,
        detail: good ? "They finish points without giving many away." : "Too many points given away for the ones won outright: build the point before going for it.",
        magnitude: Math.abs(a.k / a.n - b.k / b.n) * 1.5, confidence: blendConfidence(CLIP_BLEND.errors, clipsConfidence(match, [...p.winners.clips, ...p.errors.clips])),
        ...versus(a, b), clips: good ? p.winners.clips : p.errors.clips,
      });
    }
    return out;
  },
};

export default [errorZone, errorKind, balance];
